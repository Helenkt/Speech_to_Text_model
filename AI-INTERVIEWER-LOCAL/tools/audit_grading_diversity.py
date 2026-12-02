"""Run a pre-labelled corpus against isolated local graders without touching app data."""
import argparse
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import httpx
from app.config import Settings
from app.services.evaluator import evaluate_answer
from app.services.practice_grading import question_breakdown
from app.services.practice_rubric import prepare_practice_rubric


def build_cases(practice=False, corpus_path=None):
    corpus_path = corpus_path or ROOT / "tests/fixtures/grading_diversity_20261117.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    bank = {q["id"]: q for q in json.loads((ROOT / "data/question_bank_vi.json").read_text(encoding="utf-8"))}
    rows = []
    for group in corpus["groups"]:
        question = group.get("question") or bank[group["question_id"]]
        if practice or group.get("practice"):
            question = prepare_practice_rubric(question)
        for name, kind, text, expected in group["cases"]:
            if practice:
                expected = corpus.get("practice_expected", {}).get(name, expected)
            rows.append({"id": name, "kind": kind, "question": deepcopy(question), "text": text, "expected": expected})
    return rows


async def measure(base, strong, output, rows):
    results = {"label_status": "engineering expectations, no independent teacher validation", "scale": 10,
               "models": {}, "cases": rows}
    def save():
        (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for label, settings in (("base", base), ("strong", strong)):
        meta = {"model": settings.ollama_model, "cpu_only": settings.ollama_cpu_only,
                "mode": settings.evaluator_mode, "timeout_seconds": settings.ollama_evaluator_timeout_seconds}
        results["models"][label] = meta
        stamp = perf_counter()
        try:
            async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
                response = await client.post(settings.ollama_base_url + "/api/generate", json={
                    "model": settings.ollama_model, "stream": False, "keep_alive": "30m",
                    "options": {"num_ctx": 4096, "num_thread": 4, **({"num_gpu": 0} if settings.ollama_cpu_only else {})},
                })
                response.raise_for_status()
        except Exception as exc:
            meta["warmup_error"] = f"{type(exc).__name__}: {exc}"
        meta["warmup_seconds"] = round(perf_counter() - stamp, 3)
        print(label, meta, flush=True)
        save()
        if "warmup_error" in meta:
            for row in rows:
                row[label] = {"outcome": "not_run", "reason": "model_warmup_failed"}
            save()
            continue
        for row in rows:
            stamp = perf_counter()
            try:
                evaluation = await evaluate_answer(settings, deepcopy(row["question"]), row["text"], independent_review=label == "strong")
                breakdown = question_breakdown(row["question"], {**evaluation, "final_score": evaluation["score"]}, completed=True)
                score = breakdown["score"]
                outcome = "unresolved" if score is None else "match" if abs(score - row["expected"]) < .01 else "overcredit" if score > row["expected"] else "undercredit"
                result = {"outcome": outcome, "score": score, "temporary_score": breakdown["temporary_score"],
                          "evaluation": evaluation, "breakdown": breakdown}
            except Exception as exc:
                result = {"outcome": "exception", "error": f"{type(exc).__name__}: {exc}"}
            result["seconds"] = round(perf_counter() - stamp, 3)
            row[label] = result
            print(label, row["id"], row["expected"], result.get("score"), result["outcome"], result["seconds"], flush=True)
            save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--review-cpu-only", action="store_true")
    parser.add_argument("--case", action="append", dest="cases")
    parser.add_argument("--practice-rubric", action="store_true")
    parser.add_argument("--with-criterion-cases", action="store_true",
                        help="Also compare the nine practice cases and the separate four-subject corpus.")
    args = parser.parse_args()
    rows = build_cases(args.practice_rubric)
    if args.with_criterion_cases:
        rows.extend({**r, "id": "practice_" + r["id"]} for r in build_cases(True) if r["id"].startswith("queue_"))
        rows.extend(build_cases(corpus_path=ROOT / "tests/fixtures/criterion_evidence_cases.json"))
    if args.cases:
        rows = [row for row in rows if row["id"] in args.cases]
    if not rows:
        raise SystemExit("No matching cases")
    args.output.mkdir(parents=True, exist_ok=False)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "OLLAMA_HOST": base_url, "OLLAMA_MODELS": str(args.installed / "models/ollama"),
           "OLLAMA_NO_CLOUD": "1", "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1"}
    with (args.output / "ollama.log").open("wb") as log:
        server = subprocess.Popen([str(args.installed / "tools/ollama/ollama.exe"), "serve"], env=env,
                                  cwd=args.output, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = perf_counter() + 20
            models = set()
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                while perf_counter() < deadline and server.poll() is None:
                    try:
                        response = client.get(base_url + "/api/tags")
                        response.raise_for_status()
                        models = {item["name"] for item in response.json()["models"]}
                        break
                    except (httpx.HTTPError, ValueError):
                        sleep(.3)
            if not {"qwen2.5:3b", "qwen3:8b"} <= models:
                raise RuntimeError("Local weights unavailable; see ollama.log")
            base = replace(Settings.from_env(), evaluator_mode="auto", ollama_base_url=base_url,
                           ollama_model="qwen2.5:3b", rubric_transformer_path=args.installed / "models/rubricguard-lite")
            strong = replace(base, evaluator_mode="ollama", ollama_model="qwen3:8b", ollama_cpu_only=args.review_cpu_only,
                             ollama_evaluator_timeout_seconds=base.review_grading_timeout_seconds)
            asyncio.run(measure(base, strong, args.output, rows))
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__ == "__main__":
    main()
