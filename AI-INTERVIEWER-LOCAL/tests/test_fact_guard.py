import pytest

from app.services.fact_guard import (
    analyze_fact_consistency,
    check_rubric_point,
    contradiction_evaluation,
    extract_entity_values,
)


SCORE_QUESTION = {
    "language": "vi",
    "question": "Minh được 9 điểm, Lan được 7 điểm. Ai có điểm cao hơn?",
    "reference_answer": "Minh có điểm cao hơn Lan vì 9 lớn hơn 7.",
    "key_points": ["Xác định đúng Minh có điểm cao hơn Lan"],
}


def test_extracts_numbers_and_units_from_question():
    assert extract_entity_values(SCORE_QUESTION["question"]) == {
        "minh": (9.0, "point"),
        "lan": (7.0, "point"),
    }


@pytest.mark.parametrize("answer,expected", [
    ("90 gói tin chiếm 720 byte. 30 gói tin chiếm 120 byte.", "contradicted"),
    ("90 gói tin chiếm 240 byte.", "unknown"),
    ("30 gói ảnh chiếm 240 byte.", "unknown"),
    ("90 gói tin cần 720 byte. Với 30 gói tin thì em chưa biết.", "missing"),
    ("30 gói tin chiếm 240 bit.", "unknown"),
    ("Nếu 30 gói tin chiếm 240 byte.", "unknown"),
    ("30 gói tin chiếm 240 byte?", "unknown"),
    ("90 gói tin chiếm 720 byte. 030 gói tin cần 0240 bytes.", "supported"),
    ("30 gói tin cần 240 byte. 30 gói tin cần 120 byte.", "conflicted"),
    ("30 gói tin cần 240 byte. 30 gói tin không cần 240 byte.", "conflicted"),
    ("30 gói tin không cần 120 byte.", "unknown"),
    ("30 gói tin cần 240 byte. 30 gói tin có thể cần 7 byte.", "unknown"),
    ("30 gói tin cần 240 byte. 30 gói tin luôn cần 120 byte.", "conflicted"),
    ("30 gói tin cần 240 byte. 30 gói tin thường chỉ cần 120 byte.", "unknown"),
])
def test_measure_is_bound_to_its_input_and_unit(answer, expected):
    point = "30 gói tin chiếm 240 byte."
    fact = check_rubric_point({"key_points": [point]}, answer, point)
    assert fact.status == expected
    if fact.status == "conflicted":
        assert fact.conflict_confirmed and len(fact.evidence_quotes) == 2
    if fact.grading_status:
        assert fact.evidence and fact.evidence in answer


def test_measure_does_not_award_unexplained_multiplier():
    point = "30 gói tin chiếm 240 bit, gấp đôi dung lượng của 15 gói tin."
    question = {"key_points": [point]}
    for suffix, expected in [("", "unknown"), (", gấp ba lần dung lượng của 15 gói tin", "contradicted"),
                             (", gấp hai lần dung lượng của 15 gói tin", "supported")]:
        answer = "30 gói tin cần 240 bits" + suffix
        assert check_rubric_point(question, answer, point).status == expected


@pytest.mark.parametrize("answer,expected", [
    ("Tôi thích chơi thể thao và đọc sách vào buổi chiều. Hôm qua trời mưa.", "missing"),
    ("Xin chào thầy. Cuối tuần thời tiết mát mẻ.", "missing"),
    ("Em thích đi bộ. 30 gói tin chiếm 240 bit, gấp hai lần dung lượng của 15 gói tin.", "supported"),
    ("15 gói tin cần 120 bit. Trời nắng. 30 gói tin cần 240 bit, gấp đôi.", "supported"),
    ("Em thích xem phim. 30 gói tin chiếm 400 bit.", "contradicted"),
    ("30 gói tin cần 240 bit, gấp đôi dung lượng của 15 gói tin. Em thích đá bóng. 30 gói tin cần 120 bit.", "conflicted"),
    ("Trời nắng. Bằng hai lần lượng ở trường hợp đầu.", "unknown"),
    ("Em thích nghe nhạc nên em lấy số gói nhân với độ dài mỗi gói.", "unknown"),
    ("Tôi thích đi bộ. Ba mươi nhân tám.", "unknown"),
    ("Hôm nay trời mưa. Điều em vừa nói là sai.", "unknown"),
    ("Em thích nghe nhạc?", "unknown"),
    ("", "unknown"),
])
def test_quantity_asides_require_complete_clauses(answer, expected):
    point = "30 gói tin chiếm 240 bit, gấp đôi dung lượng của 15 gói tin."
    result = check_rubric_point({"key_points": [point]}, answer, point)
    assert result.status == expected
    if result.evidence_quotes:
        assert all(quote in answer for quote in result.evidence_quotes)


def test_rejects_reversed_person_score_comparison():
    result = analyze_fact_consistency(SCORE_QUESTION, "Lan cao hơn Minh.")

    assert result.status == "contradicted"
    assert result.confidence >= 0.99
    assert set(result.entities) == {"minh", "lan"}


@pytest.mark.parametrize("answer,expected", [
    ("Mười lăm gói tin cần một trăm hai mươi bit. Ba mươi gói tin cần hai trăm bốn mươi bit, gấp đôi.", "supported"),
    ("Ba mươi gói tin cần hai trăm bốn mươi bit, gấp đôi.", "unknown"),
    ("Mười lăm gói tin cần một trăm hai mươi byte. Ba mươi gói tin cần hai trăm bốn mươi bit, gấp đôi.", "unknown"),
    ("Mười lăm gói tin cần một trăm bit. Ba mươi gói tin cần hai trăm bốn mươi bit, gấp đôi.", "unknown"),
    ("Mười gói tin cần một trăm hai mươi bit. Ba mươi gói tin cần hai trăm bốn mươi bit, gấp đôi.", "unknown"),
    ("15 gói tin cần 120 bit. 30 gói tin cần 240 bit, gấp đôi. 15 gói tin cần 80 bit.", "unknown"),
    ("Ba mươi gói tin cần hai trăm mười bit.", "contradicted"),
])
def test_spoken_measure_preserves_count_unit_and_ratio_evidence(answer, expected):
    point = "30 gói tin cần 240 bit, gấp hai lần dung lượng của 15 gói tin."
    fact = check_rubric_point({"key_points": [point]}, answer, point)
    assert fact.status == expected
    if expected == "supported":
        assert len(fact.evidence_quotes) == 2 and all(quote in answer for quote in fact.evidence_quotes)


def test_thousands_spoken_with_regional_variants():
    point = "2000 bản ghi cần 16000 byte, gấp đôi dung lượng của 1000 bản ghi."
    answer = "Một ngàn bản ghi hết tám nghìn byte. Hai nghìn bản ghi hết mười sáu ngàn byte, tăng gấp hai lần."
    assert check_rubric_point({"key_points": [point]}, answer, point).status == "supported"


def test_accepts_correct_person_score_comparison():
    result = analyze_fact_consistency(SCORE_QUESTION, "Minh cao hơn Lan.")

    assert result.status == "supported"
    assert result.confidence >= 0.99


def test_rejects_changed_numeric_fact():
    result = analyze_fact_consistency(SCORE_QUESTION, "Minh được 6 điểm.")

    assert result.status == "contradicted"
    assert "6" in result.reason
    assert "9" in result.reason


def test_numeric_contradiction_produces_zero_score_and_teacher_review():
    check = analyze_fact_consistency(SCORE_QUESTION, "Lan cao hơn Minh.")
    result = contradiction_evaluation(SCORE_QUESTION, "Lan cao hơn Minh.", check)

    assert result["score"] == 0
    assert result["contradicted_points"] == SCORE_QUESTION["key_points"]
    assert result["review_required"] is True
    assert result["evaluator"] == "factguard-v1"


def test_rejects_direct_vietnamese_negation_of_rubric_claim():
    question = {
        "language": "vi",
        "question": "Lớp là gì?",
        "reference_answer": "Lớp là khuôn mẫu.",
        "key_points": ["Lớp là khuôn mẫu"],
    }

    result = analyze_fact_consistency(question, "Lớp không phải là khuôn mẫu.")

    assert result.status == "contradicted"
    assert result.confidence >= 0.99
