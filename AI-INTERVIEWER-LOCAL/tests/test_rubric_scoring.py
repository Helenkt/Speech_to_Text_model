"""Contract tests for the shared grade ledger and inference routing."""
import asyncio
from copy import deepcopy
from itertools import product

import pytest

from app.services import evaluator
from app.services.fact_guard import FactCheck
from app.services.practice_grading import question_breakdown
from app.services.interview_engine import apply_voice_assurance
from app.services.rubric_contract import digest, rubric_draft
from app.services.rubric_scoring import RubricScorer, rubric_subset


QUESTION = {"question": "Explain the three required concepts.", "language": "en",
            "key_points": ["First concept.", "Second concept.", "Third concept."],
            "key_point_weights": {"First concept.": 6, "Second concept.": 3, "Third concept.": 1}}


def test_all_criterion_outcomes_agree_between_grader_and_report():
    credits = {"met": 1, "partial": .5, "missing": 0, "contradicted": 0, "unresolved": 0}
    for states in product(credits, repeat=3):
        assessments = [{"point": point, "status": state}
                       for point, state in zip(QUESTION["key_points"], states)]
        original = deepcopy(assessments)
        result = evaluator._compose_result(QUESTION, assessments, evaluator="test")
        expected = sum(weight * credits[state] for weight, state in zip([6, 3, 1], states))
        grade = question_breakdown(QUESTION, {**result, "final_score": result["score"]}, completed=True)
        assert result["score"] == expected * 10
        assert grade["confirmed_points"] == expected
        assert grade["temporary_score"] == expected
        assert grade["score"] == (None if "unresolved" in states else expected)
        assert assessments == original


def test_model_suggestion_does_not_earn_verified_credit():
    result = evaluator._compose_result(QUESTION, [
        {"point": QUESTION["key_points"][0], "status": "met", "needs_review": True},
        {"point": QUESTION["key_points"][1], "status": "met"},
        {"point": QUESTION["key_points"][2], "status": "contradicted"},
    ], evaluator="test")
    assert result["score"] == 30 and result["matched_points"] == [QUESTION["key_points"][1]]
    assert result["scoring_decision"]["uncertainty_flag"]
    assert result["scoring_decision"]["possible_score_interval"] == [3, 9]


def test_technical_failure_keeps_earned_points_and_requests_retry():
    result = evaluator._compose_result(QUESTION, [
        {"point": QUESTION["key_points"][0], "status": "met"},
        {"point": QUESTION["key_points"][1], "status": "unresolved", "review_reason": "model_timeout"},
        {"point": QUESTION["key_points"][2], "status": "missing"},
    ], evaluator="test")
    assert result["score"] == 60
    assert result["scoring_decision"]["decision_state"] == "retry"
    assert result["scoring_decision"]["temporary_score"] is None
    assert result["scoring_decision"]["criteria"][0]["earned_points"] == 6


def test_evidence_disagreement_has_separate_proposed_and_confirmed_points(test_settings, tmp_path):
    test_settings.rubric_transformer_path = tmp_path
    (tmp_path / "tokenizer.json").touch()
    question = {"key_points": ["Criterion A", "Criterion B"], "key_point_weights": {"Criterion A": 7, "Criterion B": 3}}
    answer = "Here is my explanation."
    initial = evaluator._coerce_llm_result({"point_assessments": [
        {"point": "Criterion A", "status": "met", "evidence_quote": answer},
        {"point": "Criterion B", "status": "missing"},
    ]}, question, "test", answer)

    async def neutral(*args, **kwargs):
        return {"acceptance_eligible": True, "point_assessments": [{"truncated": False, "probabilities":
            {"entailment": .1, "neutral": .85, "contradiction": .05}}]}

    result = asyncio.run(evaluator._verify_llm_evidence(test_settings, question, initial, answer, inference_runner=neutral))
    report = question_breakdown(question, result, completed=True)
    assert report["score"] is None and report["confirmed_points"] == 0
    assert report["temporary_score"] == 7 and report["uncertainty_flag"]
    assert report["criteria"][0]["needs_verification"] and report["criteria"][0]["earned_points"] is None
    result["point_assessments"][0]["voice_evidence_status"] = "unverified"
    assert question_breakdown(question, result, completed=True)["temporary_score"] == 0


def test_malformed_model_status_is_a_structural_error():
    ledger = RubricScorer(QUESTION).score([
        {"point": point, "status": "met" if index == 0 else {"invalid": "status"}}
        for index, point in enumerate(QUESTION["key_points"])
    ])
    assert ledger["decision_state"] == "invalid_assessment"
    assert ledger["temporary_score"] is None and ledger["confirmed_points"] == 6


def test_voice_gate_invalidates_the_pre_audio_score_ledger(test_settings):
    evaluation = evaluator._compose_result(QUESTION, [
        {"point": point, "status": "met", "evidence_quote": "A spoken answer."}
        for point in QUESTION["key_points"]
    ], evaluator="test")
    assert evaluation["scoring_decision"]["score"] == 10
    apply_voice_assurance(test_settings, evaluation, QUESTION, {"needs_retry": True}, "practice")
    assert evaluation["scoring_decision"]["decision_state"] == "needs_audio"
    assert evaluation["scoring_decision"]["score"] is None
    assert evaluation["scoring_decision"]["temporary_score"] is None


def test_weighted_subset_preserves_atomic_policy_and_original_snapshot():
    contract = rubric_draft(QUESTION)
    question = {**QUESTION, "rubric_snapshot": {"contract": contract, "sha256": digest(contract)}}
    original = deepcopy(question)
    subset = rubric_subset(question, [QUESTION["key_points"][1]])
    result = evaluator._compose_result(subset, [{"point": subset["key_points"][0], "status": "partial"}],
                                       evaluator="test")
    assert result["score_provisional"] and result["score"] == 0
    assert subset["key_point_weights"] == {"Second concept.": 3}
    assert question == original
    assert RubricScorer(question).rubric_sha256 == original["rubric_snapshot"]["sha256"]


@pytest.mark.parametrize("weights", [
    {"First concept.": 6}, {"First concept.": True, "Second concept.": 3, "Third concept.": 1},
])
def test_invalid_rubric_is_rejected_before_inference(test_settings, monkeypatch, weights):
    async def forbidden(*args, **kwargs):
        pytest.fail("Invalid rubric reached model inference")
    monkeypatch.setattr(evaluator, "_evaluate_answer_impl", forbidden)
    with pytest.raises(ValueError):
        asyncio.run(evaluator.evaluate_answer(test_settings, {**QUESTION, "key_point_weights": weights}, "Answer"))


def test_secondary_models_receive_only_unresolved_points_and_preserve_total(test_settings, monkeypatch):
    test_settings.evaluator_mode = "auto"
    points = QUESTION["key_points"]
    calls = []
    monkeypatch.setattr(evaluator, "check_rubric_point",
                        lambda question, answer, point: FactCheck("supported", .99, evidence=answer)
                        if point == points[0] else FactCheck("unknown", 0))

    def transformer(_path, question, answer, **kwargs):
        calls.append(("transformer", question["key_points"]))
        assert question["key_point_weights"] == {points[1]: 3, points[2]: 1}
        return evaluator._compose_result(question, [
            {"point": points[1], "status": "contradicted"},
            {"point": points[2], "status": "unresolved", "needs_review": True},
        ], evaluator="test-transformer")

    async def llm(_settings, question, answer, **kwargs):
        calls.append(("llm", question["key_points"]))
        return evaluator._compose_result(question, [{"point": points[2], "status": "met"}], evaluator="test-llm")

    monkeypatch.setattr(evaluator, "evaluate_with_transformer", transformer)
    monkeypatch.setattr(evaluator, "evaluate_with_ollama", llm)
    result = asyncio.run(evaluator.evaluate_answer(test_settings, QUESTION, "A complete answer."))
    assert calls == [("transformer", points[1:]), ("llm", [points[2]])]
    assert result["score"] == 70 and not result["score_provisional"]
    assert result["scoring_decision"]["confirmed_points"] == 7


def test_explicit_abstention_about_one_idea_is_scored_independently(test_settings):
    order = "Stack lấy phần tử vào sau ra trước (LIFO)."
    operations = "PUSH thêm phần tử vào đỉnh và POP lấy bỏ phần tử ở đỉnh."
    question = {"question": "Stack hoạt động thế nào?", "key_points": [order, operations],
                "key_point_weights": {order: 6, operations: 4}}
    answer = "Stack vào sau ra trước. Push và pop thì em không nhớ."
    model = evaluator._compose_result(question, [
        {"point": order, "status": "met", "evidence_quote": "Stack vào sau ra trước"},
        {"point": operations, "status": "met", "evidence_quote": "Push và pop thì em không nhớ"},
    ], evaluator="test-strong")
    result = asyncio.run(evaluator._verify_llm_evidence(test_settings, question, model, answer))
    assert result["score"] == 60 and not result["score_provisional"]
    assert [item["status"] for item in result["point_assessments"]] == ["met", "missing"]
