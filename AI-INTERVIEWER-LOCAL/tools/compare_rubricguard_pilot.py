from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from benchmark_rubricguard import acceptance, infer, memory_usage_mb, softmax
from build_bilingual_rubricguard_pilot import LANGUAGES, ROOT
from finetune_rubricguard import LABELS, metrics, save_json

sys.path.insert(0, str(ROOT))
from app.services.practice_rubric import prepare_practice_rubric
from app.services.question_importer import normalize_question


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def open_model(path: Path, threads: int):
    config = read_json(path.parent / "config.json")
    expected = {"0": "entailment", "1": "neutral", "2": "contradiction"}
    if config["id2label"] != expected:
        raise ValueError(f"Unexpected labels in {path.parent}")
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    start = time.perf_counter()
    session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(path.parent / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=config.get("rubric_max_length", 192))
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    return session, tokenizer, time.perf_counter() - start


def fit_threshold(rows: list[dict], logits: np.ndarray) -> tuple[float, float]:
    labels = [row["label"] for row in rows]
    indexes = np.arange(len(labels))
    temperatures = np.linspace(0.5, 4.0, 71)
    temperature = float(min(temperatures, key=lambda value: float(
        -np.log(softmax(logits, value)[indexes, labels] + 1e-12).mean()
    )))
    probabilities = softmax(logits, temperature)
    predicted = probabilities.argmax(1)
    confidence = probabilities.max(1)
    choices = []
    for threshold in np.linspace(0.68, 0.995, 64):
        resolved = (predicted != LABELS["missing"]) & (confidence >= threshold)
        # A threshold that abstains on almost everything is not a qualified operating point.
        if resolved.sum() >= 5 and np.all(predicted[resolved] == np.asarray(labels)[resolved]):
            choices.append((int(resolved.sum()), -float(threshold)))
    return temperature, -max(choices)[1] if choices else 1.01


def summarize(rows: list[dict], logits: np.ndarray, temperature: float, threshold: float):
    labels = [row["label"] for row in rows]
    probabilities = softmax(logits, temperature)
    predictions = probabilities.argmax(1).tolist()
    resolved = [prediction != LABELS["missing"] and float(row.max()) >= threshold
                for prediction, row in zip(predictions, probabilities, strict=True)]
    return {
        "classification": metrics(labels, predictions),
        "threshold_confident_all_labels": acceptance(labels, probabilities, threshold),
        "decisive_criteria": sum(resolved),
        "correct_decisive_criteria": sum(accept and expected == pred
                                       for accept, expected, pred in zip(resolved, labels, predictions, strict=True)),
        "correct_decisive_rate": sum(accept and expected == pred
                                     for accept, expected, pred in zip(resolved, labels, predictions, strict=True))
                                 / len(rows),
        "cases": [
            {**row, "predicted_label": predicted, "confidence": round(float(probs.max()), 5),
             "probabilities": probs.tolist(), "decisive": accepted}
            for row, predicted, probs, accepted in zip(rows, predictions, probabilities, resolved, strict=True)
        ],
    }


def regression_rows(path: Path) -> list[dict]:
    banks = {lang: {q["id"]: q for q in read_json(ROOT / "data" / f"question_bank_{lang}.json")}
             for lang in LANGUAGES}
    rows = []
    for case in read_json(path)["cases"]:
        if case.get("group") != "four_subjects":
            continue
        bank_item = banks[case["language"]][case["question_id"]]
        points = prepare_practice_rubric(normalize_question(bank_item, index=1))["key_points"]
        for claim, status in zip(points, case["expected"], strict=True):
            if status in {"met", "missing", "contradicted"}:
                rows.append({"case_id": case["id"], "question_id": case["question_id"],
                             "language": case["language"], "student_answer": case["answer"],
                             "reference_claim": claim,
                             "label": LABELS["supported" if status == "met" else status]})
    return rows


def compare(checkpoint: Path, model: Path, baseline: Path, regressions: Path, threads: int):
    data = checkpoint / "dataset"
    validation, test = (read_json(data / f"{split}.json") for split in ("validation", "test"))
    legacy = regression_rows(regressions)
    seen = {row["question_id"] for split in ("train", "validation", "test")
            for row in read_json(data / f"{split}.json")}
    if seen & {row["question_id"] for row in legacy}:
        raise ValueError("Regression question appeared in the pilot data")
    results = {}
    for name, path in (("baseline", baseline), ("candidate", model)):
        session, tokenizer, load_seconds = open_model(path, threads)
        report = {"file": str(path), "size_mib": round(path.stat().st_size / 2**20, 2),
                  "cold_load_seconds": round(load_seconds, 3), "languages": {}}
        timing = []
        for lang in LANGUAGES:
            subsets = {split: [row for row in rows if row["language"] == lang]
                       for split, rows in (("validation", validation), ("test", test), ("regression", legacy))}
            outputs = {split: infer(session, tokenizer, rows) for split, rows in subsets.items()}
            if name == "candidate":
                temperature, threshold = fit_threshold(subsets["validation"], outputs["validation"])
            else:
                calibration = read_json(path.parent / "calibration.json")
                temperature, threshold = calibration["temperature"], calibration["min_confidence"]
            report["languages"][lang] = {
                "temperature": temperature, "threshold": threshold,
                **{split: summarize(rows, outputs[split], temperature, threshold)
                   for split, rows in subsets.items()},
            }
            for row in subsets["test"]:
                start = time.perf_counter()
                infer(session, tokenizer, [row])
                timing.append((time.perf_counter() - start) * 1000)
        report["warm_criterion_median_ms"] = round(float(np.median(timing)), 2)
        report["working_set_mib"] = memory_usage_mb().get("working_set")
        if name == "candidate":
            fp32 = read_json(checkpoint / "test_predictions.json")
            int8 = {(row["question_id"], row["language"], row["label"]): row["predicted_label"]
                    for lang in LANGUAGES for row in report["languages"][lang]["test"]["cases"]}
            report["fp32_int8_agreement"] = sum(
                int8[row["question_id"], row["language"], row["label"]] == row["predicted_label"]
                for row in fp32
            ) / len(fp32)
        results[name] = report
        del session, tokenizer
    return {
        "threads": threads, "scope": "offline criterion classification only",
        "threshold_fitted_on": "validation only; no output is production-approved",
        "teacher_validated": False, "production_ready": False,
        "models": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--regressions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    save_json(args.output, compare(args.checkpoint, args.candidate, args.baseline,
                                   args.regressions, args.threads))
