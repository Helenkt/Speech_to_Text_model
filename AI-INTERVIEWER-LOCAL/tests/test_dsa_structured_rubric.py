import asyncio
import copy
import json
from pathlib import Path

import pytest

from app.services import evaluator as scoring
from app.services.evaluator import evaluate_answer
from app.services.dsa_rubric import ACCESS_VERSION, COMPONENT_VERSION, access_order_meanings
from app.services.fact_guard import check_rubric_point
from app.services.grade_state import effective_grade
from app.services.interview_engine import apply_voice_assurance
from app.services.practice_rubric import prepare_practice_rubric
from app.services.rubric_contract import rubric_hash


ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("vi", "Q_DSA_009", "Queue dùng FIFO, còn Stack dùng LIFO.", ("met", "met"), None),
    ("vi", "Q_DSA_009", "Queue dùng LIFO, còn Stack dùng FIFO.", ("contradicted", "contradicted"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO.", ("met", "missing"), None),
    ("vi", "Q_DSA_009", "Queue lấy phần tử thêm vào đầu tiên ra trước. Stack lấy cái đặt vào sau cùng ra trước.", ("met", "met"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Stack dùng LIFO.", ("unresolved", "met"), "FIFO"),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Stack dùng LIFO. Em đính chính: Queue dùng LIFO và Queue dùng FIFO.",
     ("contradicted", "met"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Queue không dùng LIFO. Stack dùng LIFO.",
     ("unresolved", "met"), "không"),
    ("vi", "Q_DSA_009", "Queue dùng FIFO và Stack dùng LIFO, hai mệnh đề này đều sai.",
     ("contradicted", "contradicted"), None),
    ("vi", "Q_DSA_009", "Tất cả ví dụ sau đều sai: Queue dùng FIFO. Stack dùng LIFO. Em rút lại ý về Stack, Stack dùng LIFO.",
     ("contradicted", "met"), None),
    ("vi", "Q_DSA_009", "Queue dùng first in first out Stack dùng last in first out", ("met", "met"), None),
    ("vi", "Q_DSA_009", "Hàng đợi nhận phần tử mới ở cuối hàng rồi lấy phần tử ở đầu hàng ra. Stack dùng LIFO.",
     ("met", "met"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Stack dùng LIFO. Ý Stack ở trên sai.",
     ("met", "contradicted"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Stack cũng dùng FIFO.", ("met", "contradicted"), None),
    ("vi", "Q_DSA_009", "Hàng đợi vào trước ra trước, ngăn xếp thì ngược lại.", ("met", "met"), None),
    ("vi", "Q_DSA_009", "Em cho A, B rồi C vào cả hai. Hàng đợi trả C, B, A, còn ngăn xếp trả A, B, C.",
     ("contradicted", "contradicted"), None),
    ("vi", "Q_DSA_009", "Queue dùng FIFO. Stack dùng LIFO. Em đính chính: Queue dùng LIFO.",
     ("contradicted", "met"), None),
    ("vi", "Q_DSA_009", "Hàng đợi lấy phần tử đưa vào đầu tiên ra trước. Stack dùng LIFO.",
     ("unresolved", "met"), "đầu tiên"),
    ("vi", "Q_DSA_009", "Em đã học chủ đề này trong bài 2. Queue dùng FIFO. Stack dùng LIFO.",
     ("met", "met"), None),
    ("en", "Q_DSA_009", "A queue uses FIFO while a stack uses LIFO.", ("met", "met"), None),
    ("en", "Q_DSA_009", "A queue uses FIFO. A stack uses FIFO.", ("met", "contradicted"), None),
    ("vi", "Q_DSA_089", "Duyệt qua mọi đỉnh. Bắt đầu BFS từ đỉnh chưa thăm. "
     "Mỗi khi gặp đỉnh chưa thăm, tăng biến đếm. Đánh dấu mọi đỉnh cùng thành phần liên thông. "
     "Giá trị cuối của biến đếm là số thành phần liên thông.", ("met",) * 5, None),
    ("vi", "Q_DSA_089", "Duyệt qua mọi đỉnh. Chạy DFS từ đỉnh chưa thăm.", ("met", "met", "missing", "missing", "missing"), None),
    ("vi", "Q_DSA_089", "Chạy BFS từ đỉnh đã thăm. Tăng biến đếm mỗi lần thăm một đỉnh. "
     "Biến đếm cuối cùng là số đỉnh.", ("missing", "contradicted", "contradicted", "missing", "contradicted"), None),
    ("vi", "Q_DSA_089", "Chạy BFS từ đỉnh chưa thăm. Biến đếm cuối cùng là số thành phần liên thông.",
     ("unresolved", "unresolved", "unresolved", "unresolved", "met"), "chưa"),
    ("vi", "Q_DSA_089", "Duyệt qua mọi đỉnh. Bắt đầu BFS từ đỉnh chưa thăm. Chạy DFS từ mỗi đỉnh chưa được thăm. "
     "Tăng biến đếm mỗi khi gặp đỉnh chưa thăm. Đánh dấu mọi đỉnh cùng thành phần liên thông. "
     "Biến đếm cuối cùng là số thành phần liên thông.",
     ("met", "unresolved", "met", "met", "met"), "chưa được thăm"),
    ("vi", "Q_DSA_089", "Duyệt qua mọi đỉnh, gặp đỉnh chưa thăm thì tăng biến đếm lên 1 rồi chạy BFS từ đỉnh đó, "
     "đánh dấu mọi đỉnh thuộc cùng thành phần liên thông. Biến đếm cuối cùng là số thành phần liên thông.",
     ("met",) * 5, None),
    ("vi", "Q_DSA_089", "Duyệt qua mọi đỉnh. Chạy BFS từ đỉnh đã thăm. Em đính chính: Bắt đầu BFS từ đỉnh chưa thăm. "
     "Tăng biến đếm mỗi khi gặp đỉnh chưa thăm. Đánh dấu mọi đỉnh cùng thành phần liên thông. "
     "Biến đếm cuối cùng là số thành phần liên thông.", ("met",) * 5, None),
    ("en", "Q_DSA_089", "Iterate through all vertices. Start BFS or DFS from each unvisited vertex. "
     "Increment the counter once for each new traversal from an unvisited vertex. "
     "Mark every vertex in the current connected component as visited. The final counter is the number of connected components.",
     ("met",) * 5, None),
]


def source_question(language, identifier):
    rows = json.loads((ROOT / "data" / f"question_bank_{language}.json").read_text(encoding="utf-8"))
    return {**next(row for row in rows if row["id"] == identifier), "uid": f"{language}:{identifier}"}


def grade_transcript(settings, question, answer, span):
    evaluation = asyncio.run(evaluate_answer(settings, question, answer))
    voice = {"corrected_text": answer, "metrics": {"quality_score": .9},
             "uncertain_spans": [span] if span else [],
             "transcript_status": "needs_review" if span else "verified"}
    apply_voice_assurance(settings, evaluation, question, voice, "practice")
    grade = effective_grade({
        "question_json": json.dumps(question),
        "score": evaluation["score"],
        "final_score": None if evaluation["score_provisional"] else evaluation["score"],
        "score_provisional": evaluation["score_provisional"],
        "assessment_json": json.dumps(evaluation["point_assessments"]),
        "voice_metadata_json": json.dumps(voice),
    }, interview_mode="practice")
    return evaluation, grade["score_breakdown"]


@pytest.mark.parametrize("case", json.loads((ROOT / "tests/fixtures/criterion_evidence_cases.json")
                        .read_text(encoding="utf-8"))["groups"][0]["cases"], ids=lambda c: c[0])
def test_access_order_practice_and_independent_verification(test_settings, case):
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    _, _, answer, expected = case
    first = asyncio.run(evaluate_answer(test_settings, question, answer))
    assert first["scoring_decision"]["score"] == expected
    initial = scoring._coerce_llm_result({"point_assessments": [
        {"point": point, "status": "missing"} for point in question["key_points"]]}, question, "test", answer)
    review = asyncio.run(scoring._verify_llm_evidence(test_settings, question, initial, answer))
    assert review["scoring_decision"]["score"] == expected
    assert all(p["model_judgment"]["status"] == "missing" for p in review["point_assessments"])
    assert all(q in answer for item in review["point_assessments"] for q in item["evidence_quotes"])


def test_verified_analogy_requires_both_arrival_and_removal():
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    point = question["key_points"][0]
    assert check_rubric_point(question, "Queue giống xếp hàng.", point).grading_status != "met"
    assert check_rubric_point(question, "Queue giống xếp hàng mua vé, ai tới sớm thì được phục vụ trước.", point).grading_status == "met"
    assert check_rubric_point(question, "Queue giống xếp hàng mua vé, ai tới muộn nhất thì được phục vụ trước.", point).grading_status == "contradicted"


def test_citations_separate_explicit_subjects_but_keep_a_dependent_comparison():
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    fifo, lifo = question["key_points"]
    answer = "Queue vào trước ra trước, còn Stack dùng LIFO."
    assert check_rubric_point(question, answer, fifo).evidence == "Queue vào trước ra trước"
    assert check_rubric_point(question, answer, lifo).evidence == "Stack dùng LIFO"
    comparative = "Queue vào trước ra trước, còn Stack thì ngược lại"
    assert check_rubric_point(question, comparative, lifo).evidence == comparative


@pytest.mark.parametrize("language,identifier,answer,expected,span", CASES)
def test_dsa_practice_rubric_grades_and_preserves_clear_voice_evidence(
    test_settings, language, identifier, answer, expected, span,
):
    question = prepare_practice_rubric(source_question(language, identifier))
    evaluation, breakdown = grade_transcript(test_settings, question, answer, span)
    assert evaluation["evaluator"] == "factguard-v2"
    assert tuple(item["status"] for item in breakdown["criteria"]) == expected
    if span:
        assert breakdown["score"] is None
        confirmed = round(sum(item["max_points"] for item in breakdown["criteria"] if item["status"] == "met"), 2)
        possible = round(sum(item["max_points"] for item in breakdown["criteria"]
                             if item["status"] in {"met", "unresolved"}), 2)
        assert breakdown["confirmed_points"] == confirmed
        assert breakdown["possible_score_interval"] == [confirmed, possible]
    else:
        if "unresolved" in expected:
            assert breakdown["score"] is None
        else:
            assert breakdown["status"] == "final"
            assert breakdown["score"] == round(sum(
                item["max_points"] for item in breakdown["criteria"] if item["status"] == "met"
            ), 2)


@pytest.mark.parametrize("answer,expected_checks,expected_status", [
    ("Queue dùng FIFO. Stack dùng LIFO. Không phải như vậy.",
     ("unknown", "unknown"), ("unresolved", "unresolved")),
    ("Queue dùng FIFO nếu ta lấy phần tử mới nhất trước. Stack dùng LIFO.",
     ("unknown", "supported"), ("unresolved", "met")),
    ('"Queue dùng FIFO" là một phát biểu sai. Stack dùng LIFO.',
     ("unknown", "unknown"), ("unresolved", "unresolved")),
    ("Queue dùng FIFO. Stack dùng LIFO. Em học chủ đề này trong bài 2, nhưng cả hai ý trên đều sai.",
     ("unknown", "unknown"), ("unresolved", "unresolved")),
])
def test_dsa_closed_rules_defer_ambiguous_scope(test_settings, answer, expected_checks, expected_status):
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    assert tuple(check_rubric_point(question, answer, point).status
                 for point in question["key_points"]) == expected_checks
    evaluation = asyncio.run(evaluate_answer(test_settings, question, answer))
    assert evaluation["score_provisional"]
    assert tuple(item["status"] for item in evaluation["point_assessments"]) == expected_status


def test_queue_stack_disclaimer_has_zero_points_and_missing_status(test_settings):
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    _, breakdown = grade_transcript(test_settings, question, "Em không biết câu này.", None)
    assert breakdown["score"] == 0
    assert [item["status"] for item in breakdown["criteria"]] == ["missing", "missing"]


def test_queue_stack_only_sends_unresolved_criterion_to_qwen(test_settings, monkeypatch):
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    answer = "Queue dùng FIFO. Stack thì em lấy phần tử theo cách đã học."
    test_settings.evaluator_mode = "auto"

    async def judge(_settings, pending, transcript):
        assert pending["key_points"] == [question["key_points"][1]]
        assert transcript == answer
        return scoring._compose_result(pending, [], evaluator="test-qwen")

    monkeypatch.setattr(scoring, "evaluate_with_ollama", judge)
    _, breakdown = grade_transcript(test_settings, question, answer, None)
    assert [item["status"] for item in breakdown["criteria"]] == ["met", "unresolved"]
    assert breakdown["possible_score_interval"] == [5, 10]


def test_queue_stack_checks_the_model_quote_and_its_full_context(test_settings):
    question = prepare_practice_rubric(source_question("vi", "Q_DSA_009"))
    point = question["key_points"][0]
    question = scoring.rubric_subset(question, [point])
    quote = "Em học ở chương đầu"
    answer = f"Hàng đợi xử lý người tới đầu tiên. {quote}."
    result = scoring._compose_result(question, [{"point": point, "status": "met",
        "evidence_quote": quote}], evaluator="test-qwen")
    checked = []

    async def infer(_operation, _model_dir, _question, transcript):
        checked.append(transcript)
        probabilities = ({"entailment": .96, "neutral": .03, "contradiction": .01}
                         if transcript == answer else {"entailment": .03, "neutral": .96, "contradiction": .01})
        return {"acceptance_eligible": True, "acceptance_threshold": .91,
                "point_assessments": [{"truncated": False, "probabilities": probabilities}]}

    verified = asyncio.run(scoring._verify_llm_evidence(
        test_settings, question, result, answer, inference_runner=infer,
    ))
    assert checked == [answer, quote]
    assert verified["point_assessments"][0]["status"] == "unresolved"


def test_dsa_structure_preserves_parent_credit_and_source_binding():
    original = source_question("vi", "Q_DSA_089")
    original["key_point_weights"] = dict(zip(original["key_points"], (8, 2)))
    before = copy.deepcopy(original)
    prepared = prepare_practice_rubric(original)
    criteria = prepared["rubric_snapshot"]["contract"]["criteria"]
    assert sum(c["weight"] for c in criteria if c["source_quote"] == original["key_points"][0]) == 8
    assert criteria[-1]["weight"] == 2
    assert rubric_hash(prepared) == prepared["rubric_snapshot"]["sha256"]
    assert original == before
    assert prepare_practice_rubric(prepared) is prepared
    edited = {**original, "reference_answer": original["reference_answer"] + " (Bản mới)"}
    assert prepare_practice_rubric(edited)["rubric_snapshot"]["contract"]["schema_version"] != "dsa-structured-v1"


def test_imported_weights_drive_practice_grade_and_conflict_only_zeros_its_criterion(test_settings):
    from app.database import database, init_database
    from app.services.account_importer import seed_demo_accounts
    from app.services.interview_engine import start_interview
    from app.services.question_importer import import_question_bank

    init_database(test_settings.database_path)
    seed_demo_accounts(test_settings.database_path, ROOT / "data")
    question = source_question("vi", "Q_DSA_009")
    weights = dict(zip(question["key_points"], (7, 3), strict=True))
    for payload in ({**question, "key_point_weights": weights}, question):
        import_question_bank(test_settings.database_path, json.dumps([payload]).encode(), filename="weighted.json")
    session = start_interview(test_settings, user_id=2, candidate_name="Fixture", language="vi",
                              subject=question["subject"], question_count=1, starting_difficulty="Easy")
    with database(test_settings.database_path) as connection:
        row = connection.execute("SELECT current_question_json FROM interview_sessions WHERE session_id=?",
                                 (session["session_id"],)).fetchone()
        saved = json.loads(row[0])
    assert list(saved["key_point_weights"].values()) == [7, 3]

    answer = "Queue dùng FIFO. Queue dùng LIFO. Stack dùng LIFO."
    evaluation, grade = grade_transcript(test_settings, saved, answer, None)
    assert grade["score"] == 3
    assert [(item["status"], item["earned_points"]) for item in grade["criteria"]] == [
        ("contradicted", 0), ("met", 3)]
    assert evaluation["point_assessments"][0]["evidence_quotes"] == ["Queue dùng FIFO", "Queue dùng LIFO"]

    _, corrected = grade_transcript(test_settings, saved,
        "Queue dùng LIFO. Stack dùng LIFO. Em đính chính: Queue dùng FIFO.", None)
    assert corrected["score"] == 10

    _, uncertain = grade_transcript(test_settings, saved,
        "Queue dùng FIFO. Queue dùng LIFO. Stack dùng LIFO.", "Queue dùng LIFO")
    assert uncertain["score"] is None
    assert uncertain["possible_score_interval"] == [3, 10]


@pytest.mark.parametrize("language,identifier,version,difficulty", [
    ("vi", "Q_DSA_009", ACCESS_VERSION, "Easy"),
    ("en", "Q_DSA_009", ACCESS_VERSION, "Easy"),
    ("vi", "Q_DSA_089", COMPONENT_VERSION, "Medium"),
    ("en", "Q_DSA_089", COMPONENT_VERSION, "Medium"),
])
def test_dsa_rules_bind_before_recording_and_keep_the_published_exam_rubric(
    test_settings, language, identifier, version, difficulty,
):
    from app.database import database, init_database
    from app.services.account_importer import seed_demo_accounts
    from app.services.interview_engine import start_interview
    from app.services.question_importer import import_question_bank

    init_database(test_settings.database_path)
    seed_demo_accounts(test_settings.database_path, ROOT / "data")
    question = source_question(language, identifier)
    import_question_bank(test_settings.database_path, json.dumps([question], ensure_ascii=False).encode(),
                         filename="dsa.json")
    test_settings.defer_grading_until_finish = True
    options = dict(user_id=2, candidate_name="Fixture", language=language, subject=question["subject"],
                   question_count=1, starting_difficulty=difficulty)
    practice = start_interview(test_settings, **options)
    exam = start_interview(test_settings, **options, interview_mode="real")
    with database(test_settings.database_path) as connection:
        row = connection.execute("SELECT current_question_json, question_plan_json FROM interview_sessions "
                                 "WHERE session_id=?", (practice["session_id"],)).fetchone()
        planned = json.loads(row["current_question_json"])
        assert planned == json.loads(row["question_plan_json"])[0]
        assert planned["rubric_snapshot"]["contract"]["schema_version"] == version
        if version == ACCESS_VERSION:
            assert set(access_order_meanings(planned)) == set(planned["key_points"])
        else:
            assert list(planned["key_point_weights"].values()) == [1, 3, 3, 2, 1]
        row = connection.execute("SELECT current_question_json FROM interview_sessions WHERE session_id=?",
                                 (exam["session_id"],)).fetchone()
        assert json.loads(row[0])["key_points"] == question["key_points"]
