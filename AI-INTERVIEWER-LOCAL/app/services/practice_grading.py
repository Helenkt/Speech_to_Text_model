"""Read-only practice scores from the saved rubric and effective grading decisions."""
from __future__ import annotations

from collections import defaultdict
import math

from app.services.rubric_scoring import RubricScorer


SCALE = 10


def valid_score(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0 <= value <= 100 and math.isfinite(value))


def question_breakdown(question: dict, evaluation: dict, *, completed: bool) -> dict:
    """Unresolved evidence keeps its original denominator and never earns a made-up zero."""
    pending = not completed or bool(evaluation.get("grading_pending"))
    result = {"scale": SCALE, "score": None, "status": "pending" if pending else "insufficient_evidence",
              "confirmed_points": 0.0, "possible_score_interval": [0.0, float(SCALE)],
              "criteria": [], "resolved_criterion_count": 0, "unresolved_criterion_count": 0,
              "temporary_score": None, "uncertain_weight_percent": None, "uncertainty_flag": False,
              "confidence_is_accuracy": False}
    try:
        scorer = RubricScorer(question)
    except (ValueError, KeyError, TypeError):
        return {**result, "status": "invalid_rubric"}
    blocked_audio = evaluation.get("recognition_status") == "needs_review"
    result = scorer.score(evaluation.get("point_assessments"), pending=pending, blocked_audio=blocked_audio)
    result.update(score=None, status="pending" if pending else "insufficient_evidence")
    final = evaluation.get("final_score")
    eligible = (result["decision_state"] == "graded"
                and not evaluation.get("score_provisional")
                and valid_score(final))
    if eligible:
        if abs(final / SCALE - result["confirmed_points"]) <= .011:
            result.update(score=round(final / SCALE, 2), status="final")
        else:
            result.update(status="score_mismatch", temporary_score=None)
    return result


def validate_ai_grade(question: dict, evaluation: dict) -> dict:
    """A persisted AI total cannot override its saved rubric outcomes."""
    breakdown = question_breakdown(question, {**evaluation, "final_score": evaluation.get("score")}, completed=True)
    if breakdown["status"] != "final":
        evaluation.update(score_provisional=True, review_required=True,
                          grade_validation_error=breakdown["status"])
    return breakdown


def teacher_total_breakdown(score: float) -> dict:
    """Keep a legacy teacher total without inventing criterion-level decisions."""
    total = round(score / 10, 2)
    return {"scale": SCALE, "score": total, "status": "final", "basis": "teacher_total_only",
            "confirmed_points": total, "possible_score_interval": [total, total],
            "criteria": [], "resolved_criterion_count": 0, "unresolved_criterion_count": 0,
            "criterion_details_available": False, "confidence_is_accuracy": False}


def practice_summary(answers: list[dict], *, completed: bool) -> dict:
    """Questions have equal weight, matching the existing session-average policy."""
    def aggregate(rows):
        count = len(rows)
        finalized = [row["score"] for row in rows if row["status"] == "final"]
        numeric = [row["score"] if row["status"] == "final" else row.get("temporary_score") for row in rows]
        complete = completed and count > 0 and len(finalized) == count
        pending = not completed or any(row["status"] == "pending" for row in rows)
        return {"scale": SCALE, "score": round(sum(finalized) / count, 2) if complete else None,
                "temporary_score": round(sum(numeric) / count, 2) if
                    completed and count and all(value is not None for value in numeric) else None,
                "status": "final" if complete else "pending" if pending else "insufficient_evidence",
                "question_count": count, "processed_question_count": sum(row["status"] != "pending" for row in rows),
                "scored_question_count": len(finalized),
                "unscored_question_count": count - len(finalized),
                "scored_only_average": round(sum(finalized) / len(finalized), 2) if finalized else None,
                "confirmed_points": round(sum(row["confirmed_points"] for row in rows) / count, 2) if count else 0.0,
                "possible_score_interval": [round(sum(row["possible_score_interval"][i] for row in rows) / count, 2)
                                            for i in (0, 1)] if count else [0.0, float(SCALE)]}

    subjects, competencies = defaultdict(list), defaultdict(list)
    for answer in answers:
        breakdown = answer["evaluation"]["score_breakdown"]
        question = answer["question"]
        subject = question.get("subject", "unknown")
        subjects[subject].append(breakdown)
        competencies[(subject, question.get("competency", "unknown"))].append(breakdown)
    return {"schema_version": "practice-grading-breakdown-v1", "grading_owner": "ai",
            "grading_time": "end_of_session", "aggregation": "equal_question_weight",
            "scope": "answered_questions", "confidence_is_accuracy": False,
            "session": aggregate([a["evaluation"]["score_breakdown"] for a in answers]),
            "subjects": [{"subject": subject, **aggregate(rows)} for subject, rows in sorted(subjects.items())],
            "competencies": [{"subject": subject, "competency": name, **aggregate(rows)}
                             for (subject, name), rows in sorted(competencies.items())]}
