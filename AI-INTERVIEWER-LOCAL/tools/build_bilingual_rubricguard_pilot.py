from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from finetune_rubricguard import normalize, save_json


ROOT = Path(__file__).resolve().parents[1]
SUBJECTS = {"AI": "AI101", "DB1": "DB101", "DB2": "DB101",
            "DSA": "DSA101", "OOP1": "OOP101", "OOP2": "OOP101"}
REGRESSION_IDS = {"Q_AI_034", "Q_DB1_041", "Q_DSA_012", "Q_OOP1_052",
                  "Q_DSA_009", "Q_DSA_089"}
LANGUAGES = ("vi", "en")
RELATIONS = ("supported", "missing", "contradicted")


def subject(question_id: str) -> str:
    return SUBJECTS[question_id.split("_")[1]]


def example(question: dict, language: str, split: str, claim: str,
            answer: str, relation: str, origin: str) -> dict:
    return {
        "question_id": question["id"],
        "question": question["question"],
        "language": language,
        "split": split,
        "reference_claim": claim,
        "student_answer": answer,
        "relation_label": relation,
        "evidence": answer if relation != "missing" else None,
        "data_origin": origin,
    }


def build(output_dir: Path, questions_per_subject: int, seed: int, *, authored_training: bool,
          criterion_pairs: bool = False) -> None:
    paths = {lang: ROOT / "data" / f"question_bank_{lang}.json" for lang in LANGUAGES}
    authored_path = ROOT / "data/rubricguard_bilingual_pilot/heldout.json"
    banks = {lang: {item["id"]: item for item in json.loads(path.read_text(encoding="utf-8-sig"))}
             for lang, path in paths.items()}
    authored = json.loads(authored_path.read_text(encoding="utf-8"))
    authored_train_path = authored_path.with_name("train_cases.json")
    sources = [*paths.values(), authored_path]
    heldout_ids = {row["question_id"] for row in authored}
    reserved = heldout_ids | REGRESSION_IDS
    if len(heldout_ids) != len(authored) or heldout_ids & REGRESSION_IDS:
        raise ValueError("Held-out and regression question IDs must be distinct")

    rows = {name: [] for name in SUBJECTS.values()}
    seen_answers = {lang: set() for lang in LANGUAGES}
    seen_claims = {lang: set() for lang in LANGUAGES}
    blocked_topics = {lang: set() for lang in LANGUAGES}
    for lang, bank in banks.items():
        for question_id in reserved & bank.keys():
            question = bank[question_id]
            blocked_topics[lang].add((subject(question_id), normalize(question["topic"])))
            seen_claims[lang].update(normalize(claim) for claim in question["key_points"])
    for row in authored:
        question_id = row["question_id"]
        for lang in LANGUAGES:
            claim, *answers = row[lang]
            if len(answers) != len(RELATIONS) or row["split"] not in {"validation", "test"}:
                raise ValueError(f"Incomplete held-out examples for {question_id}/{lang}")
            seen_claims[lang].add(normalize(claim))
            seen_answers[lang].update(normalize(answer) for answer in answers)
            rows[subject(question_id)].extend(
                example(banks[lang][question_id], lang, row["split"], claim, answer, label,
                        "authored_heldout_from_internal_bank")
                for answer, label in zip(answers, RELATIONS)
            )

    picked = Counter()
    candidates = []
    if authored_training:
        sources.append(authored_train_path)
        authored_rows = json.loads(authored_train_path.read_text(encoding="utf-8"))
        authored_ids = set()
        for row in authored_rows:
            question_id = row["question_id"]
            if question_id in reserved or question_id in authored_ids:
                raise ValueError(f"Invalid authored training question: {question_id}")
            course = subject(question_id)
            for lang in LANGUAGES:
                question = banks[lang][question_id]
                if (course, normalize(question["topic"])) in blocked_topics[lang]:
                    raise ValueError(f"Held-out topic in training: {question_id}/{lang}")
                claim, *answers = row[lang]
                rows[course].extend(
                    example(question, lang, "train", claim, answer, label, "authored_train_from_internal_bank")
                    for answer, label in zip(answers, RELATIONS, strict=True)
                )
            authored_ids.add(question_id)
            picked[course] += 1
        if not all(picked[course] for course in rows):
            raise ValueError("Authored training requires examples in each subject")
    else:
        candidates = sorted(set.intersection(*(set(bank) for bank in banks.values())) - reserved)
        random.Random(seed).shuffle(candidates)

    for question_id in candidates:
        course = subject(question_id)
        if picked[course] >= questions_per_subject:
            continue
        examples = []
        for lang in LANGUAGES:
            question = banks[lang][question_id]
            if (course, normalize(question["topic"])) in blocked_topics[lang]:
                break
            claim = question["key_points"][0].strip().rstrip(".")
            answer = question["reference_answer"].strip()
            if not 8 <= len(claim.split()) <= 38 or len(answer.split()) > 130:
                break
            if normalize(claim) in seen_claims[lang] or normalize(answer) in seen_answers[lang]:
                break
            # The template labels are weak supervision. Held-out answers use no templates.
            missing = (f"Em nhớ có học phần {question['concept']}, nhưng em chỉ nhớ tên."
                       if lang == "vi" else
                       f"I remember covering {question['concept']}, but I only recall the name.")
            denied = (f"Em cho rằng phát biểu sau là sai: {claim}."
                      if lang == "vi" else f"I think this statement is false: {claim}.")
            if any(normalize(value) in seen_answers[lang] for value in (missing, denied)):
                break
            examples.extend(example(question, lang, "train", claim, value, label, origin)
                            for value, label, origin in zip(
                                (answer, missing, denied), RELATIONS,
                                ("bank_reference", "synthetic_non_answer", "synthetic_denial")))
        if len(examples) != len(LANGUAGES) * len(RELATIONS):
            continue
        for item in examples:
            lang = item["language"]
            seen_answers[lang].add(normalize(item["student_answer"]))
            seen_claims[lang].add(normalize(item["reference_claim"]))
        rows[course].extend(examples)
        picked[course] += 1

    if not authored_training and any(picked[course] != questions_per_subject for course in rows):
        raise ValueError(f"Insufficient eligible questions: {dict(picked)}")
    all_rows = [row for examples in rows.values() for row in examples]
    pairs_file = authored_path.with_name("criterion_pairs_vi.json")
    pairs = []
    if criterion_pairs:
        pairs = json.loads(pairs_file.read_text(encoding="utf-8"))
        train_claims = {(row["question_id"], normalize(row["reference_claim"])) for row in all_rows
                        if row["split"] == "train" and row["language"] == "vi"}
        if not all(row["split"] == "train" and row["language"] == "vi"
                   and row["relation_label"] in RELATIONS
                   and (row["question_id"], normalize(row["reference_claim"])) in train_claims for row in pairs):
            raise ValueError("Additional pairs must belong to the Vietnamese training criteria")
        sources.append(pairs_file)
        all_rows.extend(pairs)
    for course, examples in rows.items():
        save_json(output_dir / f"{course}.json", examples)
    if criterion_pairs or (output_dir / pairs_file.name).exists():
        save_json(output_dir / pairs_file.name, pairs)
    save_json(output_dir / "provenance.json", {
        "sources": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in sources},
        "seed": seed,
        "training_source": "authored" if authored_training else "weak_supervision",
        "reserved_regression_ids": sorted(REGRESSION_IDS),
        "train_questions_by_subject": dict(picked),
        "splits": {split: dict(Counter(row["language"] for row in all_rows if row["split"] == split))
                   for split in ("train", "validation", "test")},
        "teacher_validated": False,
        "production_ready": False,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--questions-per-subject", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261111)
    parser.add_argument("--authored-training", action="store_true")
    parser.add_argument("--criterion-pairs", action="store_true",
                        help="Include the additional Vietnamese relation examples with authored training.")
    args = parser.parse_args()
    if args.criterion_pairs and not args.authored_training:
        parser.error("--criterion-pairs requires --authored-training")
    build(args.output_dir, args.questions_per_subject, args.seed, authored_training=args.authored_training,
          criterion_pairs=args.criterion_pairs)
