"""Deterministic rubric arithmetic shared by inference and stored-result reports."""
from __future__ import annotations

import math
from copy import deepcopy

from app.services.assessment_feedback import has_technical_grading_failure, normalize_assessments
from app.services.rubric_contract import digest, rubric_hash, validate_rubric_points


VERSION = "weighted-criteria-v2"
CREDITS = {"met": 1.0, "partial": .5, "missing": 0.0, "contradicted": 0.0}


def rubric_subset(question: dict, points: list[str]) -> dict:
    """Make an inference-only view while retaining weights and atomic credit policy."""
    if not points or len(set(points)) != len(points) or not set(points) <= set(question["key_points"]):
        raise ValueError("Invalid rubric subset")
    result = {**question, "key_points": points}
    if question.get("key_point_weights"):
        result["key_point_weights"] = {point: question["key_point_weights"][point] for point in points}
    if question.get("rubric_snapshot"):
        rubric_hash(question)
        snapshot = deepcopy(question["rubric_snapshot"])
        criteria = {item["claim"]: item for item in snapshot["contract"]["criteria"]}
        snapshot["contract"]["criteria"] = [criteria[point] for point in points]
        snapshot["sha256"] = digest(snapshot["contract"])
        result["rubric_snapshot"] = snapshot
    return result


class RubricScorer:
    """Compute weighted criterion totals for production grading and stored reports."""

    def __init__(self, question: dict):
        self.points = question.get("key_points")
        supplied = question.get("key_point_weights")
        validate_rubric_points(self.points, supplied)
        self.rubric_sha256 = rubric_hash(question)
        self.weights = {point: (supplied or {}).get(point, 1.0) for point in self.points}
        snapshot = question.get("rubric_snapshot") or {}
        self.atomic = {item["claim"]: item for item in snapshot.get("contract", {}).get("criteria", [])}

    def ordered_assessments(self, assessments: list[dict]) -> list[dict]:
        rows = normalize_assessments(assessments)
        names = [item["point"] for item in rows]
        if len(names) != len(set(names)) or not set(names) <= set(self.points):
            raise ValueError("Duplicate or unknown assessment criterion")
        by_point = {item["point"]: item for item in rows}
        ordered = []
        for point in self.points:
            item = dict(by_point.get(point, {
                "point": point, "status": "unresolved", "needs_review": True,
                "reason": "Thiếu kết quả đối chiếu.", "evidence_quote": "",
            }))
            item["needs_review"] = bool(item.get("needs_review")) or item["status"] == "unresolved"
            if point in self.atomic:
                item["criterion_id"] = self.atomic[point]["id"]
                if item["status"] == "partial":
                    item.update(status="unresolved", needs_review=True,
                                reason="Cần xác minh đầy đủ tiêu chí đơn trước khi cộng điểm.")
            ordered.append(item)
        return ordered

    def score(self, assessments, *, pending: bool = False, blocked_audio: bool = False) -> dict:
        rows = normalize_assessments(assessments)
        valid = (len(rows) == len(self.points) and {item["point"] for item in rows} == set(self.points))
        by_point = {item["point"]: item for item in rows} if valid else {}
        technical_failure = has_technical_grading_failure(rows)
        malformed = not valid or any(item.get("review_reason") == "invalid_assessment" for item in rows)
        numeric = not malformed and not pending and not blocked_audio and not technical_failure
        total = math.fsum(self.weights.values())
        criteria, earned, estimates, uncertain = [], [], [], []
        for point in self.points:
            item = by_point.get(point, {})
            status = item.get("status", "unresolved")
            if (pending or blocked_audio or item.get("needs_review") or status not in CREDITS
                    or (point in self.atomic and status == "partial")):
                status = "unresolved"
            weight = self.weights[point]
            maximum = 10 * weight / total
            credit = CREDITS.get(status)
            awarded = maximum * credit if credit is not None else None
            earned.append(awarded or 0.0)
            estimate = awarded or 0.0
            if (numeric and credit is None and item.get("review_reason") == "evidence_disagreement"
                    and item.get("voice_evidence_status") != "unverified" and item.get("evidence_quote")
                    and item.get("proposed_status") == "met"):
                estimate = maximum
            estimates.append(estimate)
            uncertain.append(weight if credit is None else 0.0)
            criteria.append({
                "point": point, "criterion_id": self.atomic.get(point, {}).get("id"),
                "weight": weight, "max_points": round(maximum, 4), "status": status,
                "credit_policy": "binary" if point in self.atomic else "legacy_status_credit",
                "earned_points": round(awarded, 4) if awarded is not None else None,
                "display_points": round(estimate, 4) if numeric else None,
                "needs_verification": credit is None, "reason": item.get("reason", ""),
            })
        lower = math.fsum(earned)
        unknown_weight = math.fsum(uncertain)
        unresolved = sum(item["needs_verification"] for item in criteria)
        state = ("pending" if pending else "needs_audio" if blocked_audio else
                 "retry" if technical_failure else "invalid_assessment" if malformed else
                 "estimated" if unresolved else "graded")
        return {
            "scoring_version": VERSION, "scale": 10, "score": round(lower, 2) if state == "graded" else None,
            "status": "final" if state == "graded" else "pending" if pending else "insufficient_evidence",
            "decision_state": state, "rubric_sha256": self.rubric_sha256,
            "confirmed_points": round(lower, 2),
            "possible_score_interval": [round(lower, 2), round(lower + 10 * unknown_weight / total, 2)],
            "temporary_score": round(math.fsum(estimates), 2) if numeric else None,
            "criteria": criteria, "resolved_criterion_count": len(criteria) - unresolved,
            "unresolved_criterion_count": unresolved,
            "uncertain_weight_percent": round(100 * unknown_weight / total, 4) if not pending else None,
            "uncertainty_flag": not pending and unknown_weight > total / 2,
            "confidence_is_accuracy": False,
        }
