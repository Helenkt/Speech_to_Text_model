import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.config import Settings
from app.database import database, init_database
from app.services.teacher_review import (
    TeacherReviewError,
    ai_review_history,
    list_review_queue,
    review_answer,
    review_history,
    review_reanalysis_context,
    save_review_reanalysis,
)


def _settings(tmp_path):
    return Settings(
        root_dir=tmp_path,
        database_path=tmp_path / "test.db",
        static_dir=tmp_path,
        demo_data_dir=tmp_path,
        whisper_download_root=tmp_path / "models",
        audio_storage_dir=tmp_path / "audio",
        auto_seed_demo=False,
        evaluator_mode="rule",
    )


def _seed_voice_answer(settings):
    init_database(settings.database_path)
    question = {
        "id": "AI101:q1",
        "difficulty": "Easy",
        "uid": "vi:AI101:q1",
        "language": "vi",
        "subject": "AI101",
        "competency": "Khái niệm",
        "topic": "HTTP",
        "concept": "HTTP",
        "difficulty": "Easy",
        "question": "HTTP là gì?",
        "reference_answer": "HTTP là giao thức truyền tải siêu văn bản.",
        "key_points": ["giao thức", "truyền tải siêu văn bản"],
    }
    audio_dir = settings.audio_storage_dir / "session-1"
    audio_dir.mkdir(parents=True)
    (audio_dir / "voice.webm").write_bytes(b"voice")
    with database(settings.database_path) as connection:
        connection.execute(
            """
            INSERT INTO users (
                user_id, username, password_hash, full_name, role, active,
                created_at, updated_at
            ) VALUES
                (1, 'teacher', 'hash', 'Teacher', 'teacher', 1, 'now', 'now'),
                (2, 'candidate', 'hash', 'Candidate', 'candidate', 1, 'now', 'now')
            """
        )
        connection.execute(
            """
            INSERT INTO interview_sessions (
                session_id, user_id, candidate_name, interview_mode, answer_mode,
                language, subject, requested_count, answered_count,
                current_difficulty_rank, evaluator_requested, status, created_at
            ) VALUES (
                'session-1', 2, 'Candidate', 'real', 'voice', 'vi', 'AI101',
                1, 1, 1, 'rule', 'completed', 'now'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO speech_transcriptions (
                transcription_id, session_id, user_id, question_uid, raw_text,
                corrected_text, model, runtime, confidence, metadata_json,
                audio_path, audio_mime_type, audio_size, consumed, created_at
            ) VALUES (
                'stt-1', 'session-1', 2, 'vi:AI101:q1', 'hát tê tê pê',
                'HTTP', 'medium', 'cpu/int8', 0.8, '{}',
                'session-1/voice.webm', 'audio/webm', 5, 1, 'now'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO interview_answers (
                answer_id, session_id, sequence_number, question_uid, question_json,
                answer_text, score, verdict, matched_points_json,
                missing_points_json, feedback, confidence, evaluator,
                assessment_json, review_required, transcription_id, ai_score,
                final_score, created_at
            ) VALUES (
                1, 'session-1', 1, 'vi:AI101:q1', ?, 'HTTP', 20, 'Cần bổ sung',
                '[]', '[]', 'Thiếu ý', 0.8, 'rule', '[]', 1, 'stt-1', 20, 20, 'now'
            )
            """,
            (json.dumps(question, ensure_ascii=False),),
        )
    return question


def _save_result(settings, score):
    statuses = {
        0: ("missing", "missing"), 25: ("partial", "missing"),
        50: ("met", "missing"), 75: ("met", "partial"), 100: ("met", "met"),
    }.get(score, ("met", "met"))
    return save_review_reanalysis(
        settings,
        answer_id=1,
        transcription_id="stt-1",
        transcription={
            "original_transcript": "HTTP",
            "text": "HTTP là giao thức truyền tải siêu văn bản.",
            "model": "large-v3",
            "runtime": "cpu/int8",
            "metrics": {"confidence": 0.96},
        },
        evaluation={
            "score": score,
            "feedback": "Kết quả chấm lại từ transcript model mạnh.",
            # Workflow fixtures must still agree with the saved rubric's arithmetic.
            "point_assessments": [
                {"point": "giao thức", "status": statuses[0]},
                {"point": "truyền tải siêu văn bản", "status": statuses[1]},
            ],
        },
    )


@pytest.mark.parametrize("failed_pass", ["base", "strong", "both"])
def test_automatic_review_retries_only_failed_passes(tmp_path, monkeypatch, failed_pass):
    from app.services import evaluator, session_grading

    settings = _settings(tmp_path)
    _seed_voice_answer(settings)

    class Readiness:
        ensure_llm = run_inference = None

        async def begin_grading(self):
            pass

    calls = []

    async def initial(_settings, question, _text, **kwargs):
        calls.append("base")
        if failed_pass in {"base", "both"} and calls.count("base") == 1:
            return evaluator._pending_model_result(question, "model_timeout", {})
        return evaluator._compose_result(question, [
            {"point": question["key_points"][0], "status": "met"},
            {"point": question["key_points"][1], "status": "missing"},
        ], evaluator="test-base")

    async def strong(answer_id):
        calls.append("review")
        context = review_reanalysis_context(settings, answer_id=answer_id, automatic=True, source="auto")
        assert context["review_source"] == "transcript"
        assert context["grading_pending"]
        if failed_pass in {"strong", "both"} and calls.count("review") == 1:
            raise TeacherReviewError("Transient model failure")
        return _save_result(settings, 100)

    monkeypatch.setattr(session_grading, "evaluate_answer", initial)
    worker = session_grading.SessionGrading(settings, Readiness(), exam_review=strong)
    with database(settings.database_path) as db:
        db.execute("UPDATE interview_sessions SET grading_strategy='end_of_session'")
        db.execute("UPDATE interview_answers SET grading_pending=1,final_score=NULL")
        db.execute("""INSERT INTO session_grading_jobs(session_id,state,worker_id)
                      VALUES ('session-1','processing',?)""", (worker.owner,))
    with pytest.raises(session_grading.RetryableGradingFailure):
        worker.grade("session-1").send(None)
    first = list_review_queue(settings)[0]
    assert first["strong_review_ready"] is (failed_pass == "base")
    assert first["grade_comparison"] is None
    if failed_pass in {"base", "both"}:
        assert first["original_ai_score"] is None
        assert first["original_score_breakdown"]["technical_failure"] == "model_timeout"
    with pytest.raises(StopIteration):
        worker.grade("session-1").send(None)
    assert calls == ["base", "review"] + {
        "base": ["base"], "strong": ["review"], "both": ["base", "review"],
    }[failed_pass]
    with database(settings.database_path) as db:
        row = db.execute("""SELECT ai_score,review_ai_score,final_score,grading_pending,
                         auto_review_pending,base_retry_pending FROM interview_answers""").fetchone()
    assert tuple(row) == (50, 100, None, 0, 0, 0)


def test_last_failed_review_preserves_original_and_can_be_rerun(tmp_path):
    from app.services.session_grading import SessionGrading
    from unittest.mock import AsyncMock

    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    worker = SessionGrading(settings, AsyncMock(), exam_review=AsyncMock(side_effect=TeacherReviewError("offline")))
    with database(settings.database_path) as db:
        db.execute("UPDATE interview_sessions SET grading_strategy='end_of_session'")
        db.execute("UPDATE interview_answers SET grading_pending=1,auto_review_pending=1,final_score=NULL")
        db.execute("""INSERT INTO session_grading_jobs(session_id,state,worker_id,attempts)
                      VALUES ('session-1','processing',?,3)""", (worker.owner,))
    with pytest.raises(StopIteration):
        worker.grade("session-1").send(None)
    worker.finish_job("session-1", "completed")
    answer, = list_review_queue(settings)
    assert answer["auto_review_error"] and answer["manual_review_required"]
    assert not answer["can_accept_ai"] and answer["original_ai_score"] == 20
    assert answer["review_ai_score"] is None and answer["final_score"] is None
    assert worker.status("session-1")["state"] == "completed"
    _save_result(settings, 75)
    answer, = list_review_queue(settings)
    assert answer["auto_review_error"] is None and answer["can_accept_ai"]
    assert answer["original_ai_score"] == 20 and answer["review_ai_score"] == 75


def test_independent_review_invokes_selected_model_on_all_points(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from app.services import evaluator

    settings = replace(_settings(tmp_path), evaluator_mode="ollama", ollama_model="another-local-model:8b")
    question = {"key_points": ["A stack uses LIFO.", "A queue uses FIFO."], "language": "en"}
    monkeypatch.setattr(evaluator, "check_rubric_point",
                        lambda *_: pytest.fail("Independent review must not reuse the first pass rules"))
    calls = []

    @asynccontextmanager
    async def immediate_timeout(_seconds):
        yield

    async def judge(chosen, supplied, answer, **_kwargs):
        calls.append((chosen.ollama_model, supplied["key_points"], answer))
        return evaluator._compose_result(supplied, [
            {"point": point, "status": "met", "evidence_quote": answer} for point in supplied["key_points"]
        ], evaluator=chosen.ollama_model)

    monkeypatch.setattr(evaluator, "evaluate_with_ollama", judge)
    monkeypatch.setattr(evaluator.asyncio, "timeout", immediate_timeout)
    answer = "A stack uses LIFO. A queue uses FIFO."
    with pytest.raises(StopIteration) as done:
        evaluator.evaluate_answer(settings, question, answer, independent_review=True).send(None)
    assert done.value.value["score"] == 100
    assert calls == [(settings.ollama_model, question["key_points"], answer)]


def test_strong_review_can_reuse_clear_transcript_and_preserves_each_run(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.services.auth import COOKIE_NAME, create_session

    settings = _settings(tmp_path)
    question = _seed_voice_answer(settings)
    token, _ = create_session(settings.database_path, user_id=1)
    calls = []

    async def grade(review_settings, saved_question, text, *, independent_review):
        from app.services.resource_policy import ollama_request_resources

        assert saved_question == question and text == "HTTP" and independent_review
        assert review_settings.ollama_evaluator_timeout_seconds == settings.review_grading_timeout_seconds
        assert ollama_request_resources(review_settings)["options"]["num_gpu"] == 0
        assert "num_gpu" not in ollama_request_resources(settings)["options"]
        calls.append(review_settings.ollama_model)
        return {"score": 100, "feedback": "Verified", "point_assessments": [
            {"point": point, "status": "met"} for point in question["key_points"]]}

    monkeypatch.setattr(main, "evaluate_answer", grade)
    monkeypatch.setattr(main, "transcribe_review_audio", lambda *args, **kwargs: pytest.fail("Clear transcript was rerecorded"))
    with TestClient(main.create_app(settings)) as client:
        client.cookies.set(COOKIE_NAME, token)
        url = "/api/teacher/answers/1/ai-review?source=auto"
        first = client.post(url)
        assert first.status_code == 200, first.text
        assert first.json()["review_source"] == "transcript" and first.json()["can_accept_ai"]
        assert client.post(url).json()["cached"] is True
        latest = client.post(url + "&retry=true")
        assert latest.status_code == 200
        decision = "/api/teacher/answers/1/review"
        stale = client.patch(decision, json={"action": "accept_ai", "expected_review_ai_at": first.json()["review_ai_at"]})
        assert stale.status_code == 422 and "đã thay đổi" in stale.json()["detail"]
        accepted = client.patch(decision, json={"action": "accept_ai", "expected_review_ai_at": latest.json()["review_ai_at"]})
        assert accepted.status_code == 200 and accepted.json()["final_score"] == 100
    assert calls == [settings.review_grading_model] * 2
    history = ai_review_history(settings, answer_id=1)
    assert [item["kind"] for item in history] == ["original_ai", "ai_review", "ai_review"]
    assert [item["breakdown"]["score"] for item in history[1:]] == [10, 10]


def test_strong_review_below_threshold_requires_manual_teacher_decision(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    result = _save_result(settings, 25)

    assert result["audio_required"] is False
    assert result["below_threshold"] is True
    assert result["can_accept_ai"] is False
    assert result["manual_review_required"] is True
    queue = list_review_queue(settings)
    assert queue[0]["original_transcript"] == "HTTP"
    assert queue[0]["review_transcript"].startswith("HTTP là giao thức")
    assert queue[0]["review_policy"] == "teacher_manual_required"
    cached = review_reanalysis_context(settings, answer_id=1)
    assert cached["cached"] is True
    assert cached["cached_result"]["can_accept_ai"] is False
    assert cached["cached_result"]["manual_review_required"] is True
    with pytest.raises(TeacherReviewError, match="dưới trung bình"):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")
    reviewed = review_answer(
        settings,
        answer_id=1,
        teacher_id=1,
        action="manual",
        score=45,
        feedback="Giảng viên tự chấm theo rubric.",
    )
    assert reviewed["final_score"] == 45


@pytest.mark.parametrize("score", [50, 75])
def test_teacher_can_accept_strong_review_at_or_above_threshold(tmp_path, score):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, score)

    queue = list_review_queue(settings)
    assert queue[0]["can_accept_ai"] is True
    with database(settings.database_path) as connection:
        assert connection.execute(
            "SELECT review_required FROM interview_answers WHERE answer_id = 1"
        ).fetchone()["review_required"] == 1
    reviewed = review_answer(
        settings,
        answer_id=1,
        teacher_id=1,
        action="accept_ai",
        score=None,
        feedback="",
    )

    assert reviewed["ai_score"] == score
    assert reviewed["final_score"] == score
    with database(settings.database_path) as connection:
        assert connection.execute(
            "SELECT review_required FROM interview_answers WHERE answer_id = 1"
        ).fetchone()["review_required"] == 0


def test_teacher_can_grade_without_playing_audio(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 50)

    reviewed = review_answer(
        settings,
        answer_id=1,
        teacher_id=1,
        action="manual",
        score=70,
        feedback="Chấm trực tiếp theo transcript và rubric.",
    )

    assert reviewed["final_score"] == 70
    assert review_history(settings, answer_id=1)[0]["teacher_score"] == 70


def test_provisional_ai_score_cannot_be_adopted_but_manual_review_is_allowed(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 75)
    with database(settings.database_path) as connection:
        connection.execute("UPDATE interview_answers SET review_ai_evaluation_json = ? WHERE answer_id = 1",
                           (json.dumps({"score": 70, "score_provisional": True}),))
    assert list_review_queue(settings)[0]["can_accept_ai"] is False
    with pytest.raises(TeacherReviewError, match="chưa xác minh"):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")
    result = review_answer(settings, answer_id=1, teacher_id=1, action="manual", score=75,
                           feedback="Giảng viên đã đối chiếu từng ý.")
    assert result["final_score"] == 75
    assert len(review_history(settings, answer_id=1)) == 1


def test_outdated_ai_reanalysis_cannot_be_adopted_by_calling_api_directly(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 75)
    settings.ollama_model = "different-model"
    with pytest.raises(TeacherReviewError, match="phiên bản cũ"):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")


@pytest.mark.parametrize("changed", ["rubric", "transcript"])
def test_changed_review_inputs_cannot_reuse_or_accept_previous_score(tmp_path, changed):
    settings = _settings(tmp_path)
    question = _seed_voice_answer(settings)
    _save_result(settings, 100)
    assert review_reanalysis_context(settings, answer_id=1)["cached"]
    with database(settings.database_path) as db:
        if changed == "transcript":
            db.execute("UPDATE interview_answers SET answer_text='HTTPS' WHERE answer_id=1")
        else:
            question["reference_answer"] = "A different reference answer"
            db.execute("UPDATE interview_answers SET question_json=? WHERE answer_id=1", (json.dumps(question),))
    assert not review_reanalysis_context(settings, answer_id=1)["cached"]
    assert not list_review_queue(settings)[0]["can_accept_ai"]
    with pytest.raises(TeacherReviewError, match="phiên bản cũ"):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")


def test_strong_review_cache_is_invalidated_when_model_changes(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 75)
    assert review_reanalysis_context(settings, answer_id=1)["cached"] is True

    settings.review_whisper_model = "large-v3-turbo"

    assert review_reanalysis_context(settings, answer_id=1)["cached"] is False
    assert list_review_queue(settings)[0]["strong_review_ready"] is False
    assert list_review_queue(settings)[0]["ai_score"] == 20


def test_database_migration_keeps_real_voice_score_provisional(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)

    init_database(settings.database_path)

    with database(settings.database_path) as connection:
        row = connection.execute(
            "SELECT ai_score, final_score, review_required FROM interview_answers"
        ).fetchone()
    assert row["ai_score"] == 20
    assert row["final_score"] is None
    assert row["review_required"] == 1


def test_cached_provisional_result_never_offers_adoption(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 75)
    with database(settings.database_path) as connection:
        evaluation = json.loads(connection.execute(
            "SELECT review_ai_evaluation_json FROM interview_answers WHERE answer_id = 1").fetchone()[0])
        evaluation["score_provisional"] = True
        evaluation["point_assessments"][0]["needs_review"] = True
        connection.execute("UPDATE interview_answers SET review_ai_evaluation_json = ? WHERE answer_id = 1",
            (json.dumps(evaluation),))
    result = review_reanalysis_context(settings, answer_id=1)["cached_result"]
    assert result["can_accept_ai"] is False
    assert result["score_provisional"] is True


@pytest.mark.parametrize("payload", [{}, {"score": 70}, {"score": 70, "point_assessments": []}])
def test_incomplete_stored_review_cannot_be_adopted(tmp_path, payload):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    _save_result(settings, 75)
    with database(settings.database_path) as connection:
        connection.execute("UPDATE interview_answers SET review_ai_evaluation_json = ? WHERE answer_id = 1",
                           (json.dumps(payload),))
    assert list_review_queue(settings)[0]["can_accept_ai"] is False
    assert review_reanalysis_context(settings, answer_id=1)["cached"] is False
    with pytest.raises(TeacherReviewError):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -1, 101, True])
def test_invalid_reanalysis_score_is_rejected_before_any_write(tmp_path, score):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    with pytest.raises(TeacherReviewError):
        _save_result(settings, score)
    with database(settings.database_path) as connection:
        assert connection.execute("SELECT review_ai_score FROM interview_answers").fetchone()[0] is None


@pytest.mark.parametrize("mutation", ["score", "duplicate", "unknown_status", "bad_status_type", "missing_timestamp"])
def test_inconsistent_stored_review_cannot_be_adopted(tmp_path, mutation):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    result = _save_result(settings, 75)
    evaluation = result["review_ai_evaluation"]
    if mutation == "score":
        evaluation["score"] = 99
    elif mutation == "duplicate":
        evaluation["point_assessments"][1] = evaluation["point_assessments"][0]
    elif mutation == "unknown_status":
        evaluation["point_assessments"][0]["status"] = "excellent"
    elif mutation == "bad_status_type":
        evaluation["point_assessments"][0]["status"] = ["met"]
    with database(settings.database_path) as connection:
        connection.execute("UPDATE interview_answers SET review_ai_evaluation_json = ? WHERE answer_id = 1",
                           (json.dumps(evaluation),))
        if mutation == "missing_timestamp":
            connection.execute("UPDATE speech_transcriptions SET review_processed_at = NULL")
    assert list_review_queue(settings)[0]["can_accept_ai"] is False
    assert review_reanalysis_context(settings, answer_id=1)["cached"] is False
    with pytest.raises(TeacherReviewError):
        review_answer(settings, answer_id=1, teacher_id=1, action="accept_ai", score=None, feedback="")
    assert review_history(settings, answer_id=1) == []


def test_teacher_can_repair_an_invalid_ai_score_without_invalid_history(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    with database(settings.database_path) as connection:
        connection.execute("UPDATE interview_answers SET final_score = NULL, review_ai_score = ?", (float("inf"),))
    result = review_answer(settings, answer_id=1, teacher_id=1, action="manual", score=75,
                           feedback="Verified directly against the answer.")
    assert result["ai_score"] == result["previous_final_score"] == 20
    assert review_history(settings, answer_id=1)[0]["teacher_score"] == 75


def test_concurrent_teacher_decisions_keep_a_serial_history(tmp_path):
    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    barrier = Barrier(2)

    def submit(score):
        barrier.wait(timeout=10)
        return review_answer(settings, answer_id=1, teacher_id=1, action="manual", score=score,
                             feedback="Concurrent history regression test.")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [65, 85]))
    history = review_history(settings, answer_id=1)
    assert len(history) == 2
    assert history[0]["previous_final_score"] == 20
    assert history[1]["previous_final_score"] == history[0]["teacher_score"]
    assert {item["final_score"] for item in results} == {65, 85}
    with database(settings.database_path) as connection:
        assert connection.execute("SELECT final_score FROM interview_answers").fetchone()[0] == history[-1]["teacher_score"]


def test_report_and_queue_agree_that_a_provisional_strong_score_is_not_final(tmp_path):
    from app.services.interview_engine import interview_report

    settings = _settings(tmp_path)
    _seed_voice_answer(settings)
    result = _save_result(settings, 75)
    result["review_ai_evaluation"]["score_provisional"] = True
    with database(settings.database_path) as connection:
        connection.execute("UPDATE interview_answers SET final_score=NULL, review_ai_evaluation_json=?",
                           (json.dumps(result["review_ai_evaluation"]),))
    evaluation = interview_report(settings, "session-1")["answers"][0]["evaluation"]
    assert evaluation["score_provisional"] is True and evaluation["can_accept_ai"] is False
    assert evaluation["final_score"] is None
    assert list_review_queue(settings)[0]["can_accept_ai"] is False
