import asyncio
import json

import httpx
import pytest

from app.services import evaluator
from app.services.fact_guard import check_rubric_point
from app.services.practice_grading import question_breakdown
from app.services.practice_rubric import prepare_practice_rubric


@pytest.mark.parametrize("point", [
    "Stack là cấu trúc LIFO", "Khóa chính là định danh duy nhất",
    "Lớp là khuôn mẫu", "Gradient descent là phương pháp tối ưu",
])
def test_direct_negation_is_scoped_to_one_course_point(point):
    question = {"question": "Giải thích khái niệm", "reference_answer": point, "key_points": [point]}
    negative = point.replace(" là ", " không phải là ")
    assert check_rubric_point(question, negative, point).status == "contradicted"
    assert check_rubric_point(question, f"Phát biểu '{negative}' là sai. {point}.", point).status == "supported"
    assert check_rubric_point(question, f"Nếu {negative} thì sao?", point).status == "unknown"


def test_one_wrong_point_does_not_erase_other_correct_points(test_settings, monkeypatch):
    test_settings.evaluator_mode = "ollama"
    points = ["Lớp là khuôn mẫu", "Đối tượng là thể hiện cụ thể"]
    question = {"question": "Lớp và đối tượng khác nhau thế nào?", "language": "vi",
                "reference_answer": "; ".join(points), "key_points": points}

    async def llm(_settings, pending, answer):
        assert pending["key_points"] == [points[1]]
        return evaluator._coerce_llm_result({"confidence": 0.9, "point_assessments": [
            {"point": points[1], "status": "met", "evidence_quote": "Đối tượng là thể hiện cụ thể"}]},
            pending, "test", answer)

    monkeypatch.setattr(evaluator, "evaluate_with_ollama", llm)
    answer = "Lớp không phải là khuôn mẫu. Đối tượng là thể hiện cụ thể của lớp."
    result = asyncio.run(evaluator.evaluate_answer(test_settings, question, answer))
    assert result["score"] == 50
    assert result["contradicted_points"] == [points[0]]
    assert result["matched_points"] == [points[1]]


def test_numeric_rules_do_not_reward_unrelated_course_point():
    question = {"question": "Bộ nhớ A có 2 TB, B có 1 TB. So sánh và giải thích index.",
                "reference_answer": "A lớn hơn B. Index tăng tốc truy vấn.",
                "key_points": ["A lớn hơn B", "Index tăng tốc truy vấn"]}
    assert check_rubric_point(question, "B nhỏ hơn A.", question["key_points"][0]).status == "supported"
    assert check_rubric_point(question, "B nhỏ hơn A.", question["key_points"][1]).status == "unknown"
    assert check_rubric_point(question, "A lớn hơn B. B lớn hơn A.", question["key_points"][0]).status == "conflicted"


def test_comparison_negation_is_not_a_strict_inverse():
    question = {"question": "A có 2 GB, B có 2 GB.", "reference_answer": "A bằng B", "key_points": ["A bằng B"]}
    assert check_rubric_point(question, "A không lớn hơn B.", "A bằng B").status == "supported"
    question["question"] = "A có 3 GB, B có 2 GB."
    assert check_rubric_point(question, "A không lớn hơn B.", "A lớn hơn B").status == "contradicted"


def test_duplicate_llm_points_are_rejected():
    item = {"point": "P", "status": "missing", "evidence_quote": ""}
    with pytest.raises(ValueError, match="duplicate"):
        evaluator._coerce_llm_result({"point_assessments": [item, item]}, {"key_points": ["P"]}, "test", "answer")


def test_course_regressions_cover_all_four_supplied_subjects(project_root):
    from tools.course_regressions import course_cases
    cases = course_cases(project_root / "data" / "rubricguard_training")
    assert len(cases) == 20
    assert {case["question"]["subject_code"] for case in cases} == {"AI101", "DB101", "DSA101", "OOP101"}
    assert all(case["source"]["question_id"] for case in cases)


def test_terminology_hints_are_traceable_to_supplied_data(project_root):
    terms = json.loads((project_root / "data" / "grading_terminology.json").read_text(encoding="utf-8"))["terms"]
    for term in terms:
        rows = json.loads((project_root / "data" / "rubricguard_training" / term["source"]).read_text(encoding="utf-8"))
        source = json.dumps([row for row in rows if row["question_id"] == term["question_id"]], ensure_ascii=False).casefold()
        assert all(alias.casefold() in source for alias in term["aliases"])
        assert term["canonical"].casefold() in source


def test_complete_assertion_not_substring_or_keyword_overlap():
    question = {"question": "Lớp là gì?", "reference_answer": "Lớp là khuôn mẫu", "key_points": ["Lớp là khuôn mẫu"]}
    assert check_rubric_point(question, "Lớp là khuôn mẫu.", "Lớp là khuôn mẫu").status == "supported"
    for answer in ("Khuôn mẫu là lớp.", "Tôi nghĩ sai khi nói lớp là khuôn mẫu.",
                   "Lớp là khuôn mẫu nhưng nhận định này là sai.", "Nếu lớp là khuôn mẫu thì sao?"):
        assert check_rubric_point(question, answer, "Lớp là khuôn mẫu").status == "unknown"


def test_open_ownership_qualifier_requires_semantic_adjudication():
    point = "Đối tượng là thể hiện cụ thể"
    question = {"question": "Giải thích", "reference_answer": point, "key_points": [point]}
    # Correct meaning may be verified by the semantic model; a partial copula match is not proof.
    assert check_rubric_point(question, f"Em không nhớ phần khác. Tuy nhiên {point} của lớp.", point).status == "unknown"


def test_disagreement_on_evidence_blocks_automatic_credit(test_settings, tmp_path, monkeypatch):
    test_settings.rubric_transformer_path = tmp_path
    (tmp_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(evaluator, "evaluate_with_transformer", lambda *_args, **_kwargs: {
        "acceptance_eligible": True,
        "point_assessments": [{"probabilities": {"entailment": 0.05, "neutral": 0.04, "contradiction": 0.91}, "truncated": False}]})
    question = {"key_points": ["Lớp là khuôn mẫu"]}
    result = evaluator._coerce_llm_result({"confidence": 0.99, "point_assessments": [
        {"point": "Lớp là khuôn mẫu", "status": "met", "evidence_quote": "Đối tượng là khuôn mẫu"}]},
        question, "test", "Đối tượng là khuôn mẫu.")
    verified = asyncio.run(evaluator._verify_llm_evidence(test_settings, question, result))
    assert verified["score"] == 0
    assert verified["review_required"] is True
    assert verified["score_provisional"] is True


def test_verified_inconsistent_assertions_zero_the_criterion(test_settings):
    question = {"question": "Lớp là gì?", "reference_answer": "Lớp là khuôn mẫu", "key_points": ["Lớp là khuôn mẫu"]}
    result = asyncio.run(evaluator.evaluate_answer(test_settings, question,
                        "Lớp là khuôn mẫu. Lớp không phải là khuôn mẫu."))
    assert result["score"] == 0
    assert result["review_required"] is False
    assert result["score_provisional"] is False
    assert result["point_assessments"][0]["status"] == "contradicted"
    assert result["point_assessments"][0]["evidence_quotes"] == [
        "Lớp là khuôn mẫu", "Lớp không phải là khuôn mẫu"]


def test_llm_generation_is_bounded_and_truncation_is_not_graded(test_settings, monkeypatch):
    question = {"language": "vi", "question": "Stack là gì?", "reference_answer": "Stack là LIFO",
                "key_points": ["Stack là LIFO"]}

    def respond(request):
        payload = json.loads(request.content)
        assert payload["options"]["num_predict"] <= 1536
        assert payload["options"]["temperature"] == 0
        schema = payload["format"]["properties"]["point_assessments"]
        assert schema["minItems"] == schema["maxItems"] == 1
        return httpx.Response(200, json={"done_reason": "length", "message": {"content": "{}"}})

    actual_client = httpx.AsyncClient
    monkeypatch.setattr(evaluator.httpx, "AsyncClient", lambda **kwargs:
                        actual_client(transport=httpx.MockTransport(respond), **kwargs))
    with pytest.raises(ValueError, match="token budget"):
        asyncio.run(evaluator.evaluate_with_ollama(test_settings, question, "Stack là LIFO."))


@pytest.mark.parametrize("qid,answer,statuses,score", [
    ("Q_DSA_009", "Hàng đợi vào trước ra trước. Dạ em không biết phần stack ạ.",
     ["met", "missing"], 5),
    ("Q_DSA_089", "Em đi hết các đỉnh. Gặp đỉnh chưa ghé thì cộng một và chạy DFS từ đỉnh đó, "
     "đánh dấu tất cả các đỉnh có thể tới được. Con số đã cộng là số thành phần liên thông.",
     ["met", "met", "met", "met", "met"], 10),
    ("Q_DB1_064", "SET NULL xóa dòng con khi xóa cha. CASCADE giữ dòng con và cho khóa ngoại về NULL.",
     ["contradicted", "contradicted"], 0),
    ("Q_DB1_064", "CASCADE xóa dòng con liên quan. CASCADE cũng giữ dòng con rồi đặt khóa ngoại thành NULL. "
     "SET NULL giữ dòng con và đặt khóa ngoại thành NULL.", ["contradicted", "met"], 5),
    ("Q_DB1_064", "SET NULL xóa dòng con. Em nói nhầm, SET NULL giữ dòng con và cho khóa ngoại về NULL. "
     "CASCADE xóa luôn dòng con liên quan.", ["met", "met"], 10),
    ("Q_OOP2_002", "Lớp con là loại tổng quát giữ phần chung. Lớp cha kế thừa lớp con rồi thêm cách làm của nó.",
     ["contradicted", "contradicted"], 0),
    ("Q_AI_034", "Học không giám sát lấy dữ liệu không có nhãn rồi tự tìm cụm. Dạ em chưa nhớ phần có giám sát.",
     ["missing", "met"], 5),
    ("Q_AI_034", "Dạ, em chưa nhớ câu này ạ.", ["missing", "missing"], 0),
])
def test_grade_scope_and_roles_across_real_course_rubrics(project_root, test_settings, monkeypatch,
                                                          qid, answer, statuses, score):
    rows = json.loads((project_root / "data/question_bank_vi.json").read_text(encoding="utf-8-sig"))
    row = next(row for row in rows if row["id"] == qid)
    question = prepare_practice_rubric({**row, "uid": f"vi:{qid}", "language": "vi"})
    test_settings.evaluator_mode = "auto"

    def unexpected_model(*args, **kwargs):
        pytest.fail("The transcript and rubric already establish the decision")

    monkeypatch.setattr(evaluator, "evaluate_with_transformer", unexpected_model)
    monkeypatch.setattr(evaluator, "evaluate_with_ollama", unexpected_model)
    result = asyncio.run(evaluator.evaluate_answer(test_settings, question, answer))
    report = question_breakdown(question, {**result, "final_score": result["score"]}, completed=True)
    assert [item["status"] for item in report["criteria"]] == statuses
    assert report["score"] == score
    assert all(span["text"] in answer for item in result["point_assessments"] for span in item["evidence_spans"])


def test_ollama_compact_ids_resolve_to_saved_criteria_and_exact_evidence(test_settings, tmp_path, monkeypatch):
    test_settings.rubric_transformer_path = tmp_path / "absent"
    point = "A sufficiently long rubric claim that the model need not generate again."
    answer = "My statement."
    question = {"question": "What did the student say?", "key_points": [point], "language": "en"}

    def respond(request):
        payload = json.loads(request.content)
        branches = payload["format"]["properties"]["point_assessments"]["items"]["anyOf"]
        assert all(branch["properties"]["point"]["enum"] == ["k1"] for branch in branches)
        content = {"point_assessments": [{"point": "k1", "status": "met", "evidence_ids": ["s1"]}]}
        return httpx.Response(200, json={"message": {"content": json.dumps(content)}})

    actual_client = httpx.AsyncClient
    monkeypatch.setattr(evaluator.httpx, "AsyncClient", lambda **kwargs:
                        actual_client(transport=httpx.MockTransport(respond), **kwargs))
    result = asyncio.run(evaluator.evaluate_with_ollama(test_settings, question, answer, repair_evidence=False))
    assert result["matched_points"] == [point]
    assert result["point_assessments"][0]["evidence_quote"] == "My statement"
