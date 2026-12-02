from __future__ import annotations

import asyncio
import functools
import io
import json
import time
import uuid
from weakref import WeakValueDictionary
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

from app.config import Settings
from app.quality_routes import quality_router
from app.database import (
    active_question_count,
    database,
    active_user_count,
    init_database,
    total_user_count,
)
from app.schemas import (
    AccountActiveRequest,
    ConfirmRecordingRequest,
    ExamRoundCreateRequest,
    ExamStatusRequest,
    GeneratedQuestionDecisionRequest,
    LoginRequest,
    PracticeAgainRequest,
    QuestionGenerateRequest,
    StartInterviewRequest,
    SubmitAnswerRequest,
    TeacherAnswerReviewRequest,
)
from app.services.account_importer import (
    AccountImportError,
    import_accounts,
    list_accounts,
    seed_demo_accounts,
    set_account_active,
)
from app.services.auth import (
    COOKIE_NAME,
    AuthError,
    authenticate,
    create_session,
    get_user_by_token,
    revoke_session,
)
from app.services.evaluator import evaluate_answer, ollama_status
from app.services.rubric_transformer import transformer_status
from app.services.transcript_corrector import correct_transcript
from app.services.exam_service import (
    ExamError,
    create_exam_round,
    delete_exam_round,
    find_candidate_exam,
    list_exam_attempts,
    list_exam_rounds,
    set_exam_status,
    start_real_interview,
)
from app.services.interview_engine import (
    InterviewError,
    apply_voice_assurance,
    delete_practice_history,
    delete_real_interview_result,
    finish_interview,
    interview_report,
    list_practice_history,
    question_summary,
    session_metadata,
    start_interview,
    start_practice_again,
    submit_answer,
    resume_interview,
)
from app.services.question_importer import (
    QuestionBankError,
    import_question_bank,
    load_demo_banks,
)
from app.services.question_generator import (
    QuestionGenerationError,
    generate_question_drafts,
    list_generated_questions,
    review_generated_question,
)
from app.services.speech_to_text import (
    analyze_microphone_sample,
    assess_transcription_quality,
    build_recording_report,
    SpeechToTextError,
    stt_status,
    transcribe_bytes,
    transcribe_review_audio,
    transcript_assurance,
)
from app.services.transcription_store import (
    MAX_RECORDING_ATTEMPTS,
    RETAKE_LIMIT_MESSAGE,
    TranscriptionError,
    expire_stale_sessions,
    microphone_check_session,
    save_microphone_check,
    save_transcription,
    transcription_attempt_status,
    transcription_context,
    transcript_sha256,
    draft_transcription,
)
from app.services.teacher_review import (
    TeacherReviewError,
    ReviewNeedsTeacher,
    ai_review_history,
    list_review_queue,
    review_reanalysis_context,
    review_answer,
    review_history,
    save_review_reanalysis,
    transcription_audio,
)
from app.services.speech_jobs import SpeechJobs, SpeechJobError
from app.services.runtime_readiness import RuntimeReadiness
from app.services.grading_retry import retry_practice_grade
from app.services.session_grading import SessionGrading


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings.from_env()
    review_locks: dict[int, asyncio.Lock] = {}
    answer_locks = WeakValueDictionary()
    readiness = RuntimeReadiness(app_settings)
    session_grading = SessionGrading(app_settings, readiness,
        exam_review=lambda answer_id: perform_exam_review(answer_id, automatic=True, source="auto"))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_database(app_settings.database_path)
        expire_stale_sessions(
            app_settings.database_path,
            ttl_hours=app_settings.active_session_ttl_hours,
        )
        if app_settings.auto_seed_demo:
            if active_question_count(app_settings.database_path) == 0:
                load_demo_banks(app_settings.database_path, app_settings.demo_data_dir)
            if total_user_count(app_settings.database_path) == 0:
                seed_demo_accounts(app_settings.database_path, app_settings.demo_data_dir)
        jobs.start()
        session_grading.start()
        try:
            yield
        finally:
            await jobs.stop()
            await session_grading.stop()
            await readiness.stop()

    app = FastAPI(
        title="AI Interview Local",
        version="1.18.0",
        description="Hệ thống AI Interview local với phân quyền Giáo viên và Ứng viên.",
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.readiness = readiness
    app.state.session_grading = session_grading
    app.mount("/static", StaticFiles(directory=app_settings.static_dir), name="static")

    def current_user(request: Request) -> dict[str, Any]:
        user = get_user_by_token(
            app_settings.database_path, request.cookies.get(COOKIE_NAME)
        )
        if not user:
            raise HTTPException(status_code=401, detail="Vui lòng đăng nhập")
        return user

    def teacher_user(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "teacher":
            raise HTTPException(
                status_code=403, detail="Chức năng này chỉ dành cho Giáo viên"
            )
        return user

    app.include_router(quality_router(app_settings, teacher_user))

    def candidate_user(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "candidate":
            raise HTTPException(
                status_code=403, detail="Chức năng này chỉ dành cho Ứng viên"
            )
        return user

    async def read_upload(file: UploadFile) -> bytes:
        maximum = app_settings.max_upload_mb * 1024 * 1024
        content = await file.read(maximum + 1)
        if len(content) > maximum:
            raise HTTPException(
                status_code=413,
                detail=f"Tệp vượt quá giới hạn {app_settings.max_upload_mb} MB",
            )
        if not content:
            raise HTTPException(status_code=400, detail="Tệp rỗng")
        return content

    @app.get("/", include_in_schema=False)
    async def home() -> FileResponse:
        return FileResponse(app_settings.static_dir / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        ollama = await ollama_status(app_settings)
        transformer = await run_in_threadpool(transformer_status,
            app_settings.rubric_transformer_path or app_settings.root_dir / "models" / "rubricguard-lite")
        if readiness.pool is not None:
            transformer["loaded"] = readiness.states["transformer"]["state"] == "ready"
        return {
            "status": "ok",
            "runtime_readiness": readiness.snapshot(),
            "database": {
                "ready": True,
                "questions": active_question_count(app_settings.database_path),
                "users": active_user_count(app_settings.database_path),
            },
            "evaluator_mode": app_settings.evaluator_mode,
            "rubric_transformer": transformer,
            "ollama": ollama,
            "question_generation": {
                "model": app_settings.question_generation_model,
                "source_restricted": True,
                "teacher_approval_required": True,
            },
            "transcript_correction": {
                "mode": app_settings.transcript_correction_mode,
                "engine": f"ollama:{app_settings.ollama_model}",
                "ready": (
                    app_settings.transcript_correction_mode != "off"
                    and ollama["running"]
                    and ollama["model_available"]
                ),
                "raw_transcript_preserved": True,
            },
            "speech_to_text": await run_in_threadpool(stt_status, app_settings),
            "teacher_review": {
                "stt_model": app_settings.review_whisper_model,
                "on_demand": True,
                "result_cached": True,
                "manual_required_below": app_settings.teacher_review_score_threshold,
            },
        }

    @app.get("/api/runtime/readiness")
    async def runtime_readiness(_: dict[str, Any] = Depends(current_user)):
        return readiness.snapshot()

    @app.get("/api/runtime/client-settings")
    def client_settings(_: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {
            "speech_to_text": stt_status(app_settings),
            "question_generation": {"model": app_settings.question_generation_model},
        }

    @app.post("/api/auth/login")
    async def login(payload: LoginRequest) -> JSONResponse:
        try:
            user = authenticate(
                app_settings.database_path, payload.username, payload.password
            )
            token, max_age = create_session(
                app_settings.database_path, user["user_id"]
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        response = JSONResponse({"user": user})
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=max_age,
            httponly=True,
            secure=False,
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/api/auth/me")
    async def me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"user": user}

    @app.post("/api/auth/logout")
    async def logout(request: Request) -> JSONResponse:
        revoke_session(app_settings.database_path, request.cookies.get(COOKIE_NAME))
        response = JSONResponse({"logged_out": True})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    @app.get("/api/questions/summary")
    async def questions_summary(
        _: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return question_summary(app_settings.database_path)

    @app.get("/api/questions/template")
    async def question_template(
        _: dict[str, Any] = Depends(teacher_user),
    ) -> FileResponse:
        return FileResponse(
            app_settings.demo_data_dir / "question_template.json",
            media_type="application/json",
            filename="question_template.json",
        )

    @app.post("/api/questions/import")
    async def import_questions(
        file: UploadFile = File(...),
        mode: str = Form("upsert"),
        default_language: str | None = Form(None),
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        content = await read_upload(file)
        try:
            return import_question_bank(
                app_settings.database_path,
                content,
                filename=file.filename or "questions.json",
                mode=mode,
                default_language=(default_language or "").strip() or None,
            )
        except QuestionBankError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/questions/reload-demo")
    async def reload_demo(
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            results = await run_in_threadpool(
                load_demo_banks,
                app_settings.database_path,
                app_settings.demo_data_dir,
            )
            return {
                "imports": results,
                "summary": question_summary(app_settings.database_path),
            }
        except QuestionBankError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/teacher/questions/generate", status_code=201)
    async def generate_questions(
        payload: QuestionGenerateRequest,
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        failures: list[dict[str, Any]] = []
        try:
            async with readiness.inference_lock:
                await readiness.before_generation()
                try:
                    generated = await generate_question_drafts(
                        app_settings,
                        generated_by=user["user_id"],
                        language=payload.language,
                        subject=payload.subject,
                        topic=payload.topic,
                        failures=failures,
                        counts={
                            "Easy": payload.easy_count,
                            "Medium": payload.medium_count,
                            "Hard": payload.hard_count,
                        },
                    )
                finally:
                    await readiness.after_generation()
            if not generated and failures:
                raise QuestionGenerationError(failures[0]["error"])
            return {
                "questions": generated,
                "failures": failures,
                "model": app_settings.question_generation_model,
                "teacher_approval_required": True,
            }
        except QuestionGenerationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except SpeechToTextError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/teacher/questions/generated")
    async def generated_questions(
        status: str | None = None,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return {"questions": list_generated_questions(app_settings, status=status)}
        except QuestionGenerationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.patch("/api/teacher/questions/generated/{generated_id}")
    async def decide_generated_question(
        generated_id: str,
        payload: GeneratedQuestionDecisionRequest,
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return review_generated_question(
                app_settings,
                generated_id=generated_id,
                action=payload.action,
                teacher_id=user["user_id"],
            )
        except (QuestionGenerationError, QuestionBankError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/teacher/accounts")
    async def accounts(
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        return {"accounts": list_accounts(app_settings.database_path)}

    @app.post("/api/teacher/accounts/import")
    async def import_account_file(
        file: UploadFile = File(...),
        mode: str = Form("upsert"),
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        content = await read_upload(file)
        try:
            result = import_accounts(
                app_settings.database_path,
                content,
                filename=file.filename or "accounts.csv",
                mode=mode,
                imported_by=user["user_id"],
            )
            result["accounts"] = list_accounts(app_settings.database_path)
            return result
        except AccountImportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.patch("/api/teacher/accounts/{user_id}/active")
    async def change_account_active(
        user_id: int,
        payload: AccountActiveRequest,
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return {
                "account": set_account_active(
                    app_settings.database_path,
                    user_id,
                    active=payload.active,
                    changed_by=user["user_id"],
                )
            }
        except AccountImportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/teacher/accounts/template/{file_format}")
    async def account_template(
        file_format: str,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> FileResponse:
        if file_format not in {"xlsx", "csv", "json"}:
            raise HTTPException(status_code=404, detail="Không có định dạng mẫu này")
        path = app_settings.demo_data_dir / f"account_template.{file_format}"
        if not path.exists():
            raise HTTPException(status_code=404, detail="Chưa tạo file mẫu")
        media_types = {
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "csv": "text/csv",
            "json": "application/json",
        }
        return FileResponse(
            path, media_type=media_types[file_format], filename=path.name
        )

    @app.post("/api/interviews/start", status_code=201)
    async def begin_practice_interview(
        payload: StartInterviewRequest,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            session = start_interview(
                app_settings,
                user_id=user["user_id"],
                candidate_name=user["full_name"],
                language=payload.language,
                subject=payload.subject,
                question_count=payload.question_count,
                starting_difficulty=payload.starting_difficulty,
                interview_mode="practice",
                answer_mode="voice",
            )
            readiness.start()
            return {**session, "runtime_readiness": readiness.snapshot()}
        except InterviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/interviews/{session_id}/practice-again", status_code=201)
    async def practice_again(
        session_id: str, payload: PracticeAgainRequest,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            session = start_practice_again(app_settings, session_id, user_id=user["user_id"],
                candidate_name=user["full_name"], answer_id=payload.answer_id)
            readiness.start()
            return {**session, "runtime_readiness": readiness.snapshot()}
        except InterviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/candidate/practice-history")
    async def candidate_practice_history(
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        return {
            "sessions": list_practice_history(
                app_settings.database_path, user_id=user["user_id"]
            )
        }

    @app.delete("/api/candidate/practice-history/{session_id}")
    async def remove_candidate_practice_history(
        session_id: str,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            return delete_practice_history(
                app_settings.database_path,
                session_id=session_id,
                user_id=user["user_id"],
                audio_storage_dir=app_settings.audio_storage_dir,
            )
        except InterviewError as exc:
            message = str(exc)
            status_code = 403 if "không có quyền" in message else 404
            raise HTTPException(status_code=status_code, detail=message) from exc

    @app.get("/api/interviews/{session_id}/resume")
    async def resume_session(session_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            session = resume_interview(app_settings, session_id, user_id=user["user_id"])
            readiness.start()
            return {**session, "runtime_readiness": readiness.snapshot()}
        except InterviewError as exc:
            raise HTTPException(409, str(exc)) from exc

    async def confirm_answer(session_id, user, transcription_id, *, answer="", preview_sha256=None):
        async with answer_locks.setdefault(session_id, asyncio.Lock()):
            metadata = session_metadata(app_settings.database_path, session_id)
            operation = functools.partial(submit_answer, app_settings, session_id, answer,
                user_id=user["user_id"], transcription_id=transcription_id,
                expected_preview_sha256=preview_sha256, ensure_model=readiness.ensure_llm,
                inference_runner=readiness.run_inference)
            if metadata and metadata["grading_strategy"] == "end_of_session":
                result = await operation()
            else:
                async with readiness.inference_lock:
                    result = await operation()
            session_grading.wake.set()
            return result

    @app.get("/api/interviews/{session_id}/draft")
    def get_current_draft(session_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            return draft_transcription(app_settings.database_path, session_id=session_id, user_id=user["user_id"],
                                       audio_storage_dir=app_settings.audio_storage_dir)
        except TranscriptionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/interviews/{session_id}/transcriptions/{transcription_id}/confirm")
    async def confirm_recording(session_id: str, transcription_id: str, payload: ConfirmRecordingRequest,
                                user: dict[str, Any] = Depends(candidate_user)):
        try:
            return await confirm_answer(session_id, user, transcription_id, preview_sha256=payload.preview_sha256)
        except InterviewError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/interviews/{session_id}/answer")
    async def answer_question(
        session_id: str,
        payload: SubmitAnswerRequest,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            return await confirm_answer(session_id, user, payload.transcription_id, answer=payload.answer)
        except InterviewError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/interviews/{session_id}/transcriptions/{transcription_id}/retry-grade")
    async def retry_grade(session_id: str, transcription_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            async with answer_locks.setdefault(session_id, asyncio.Lock()), readiness.inference_lock:
                return await retry_practice_grade(app_settings, session_id, transcription_id, user["user_id"],
                    ensure_model=readiness.ensure_llm, inference_runner=readiness.run_inference)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/interviews/{session_id}/finish")
    async def end_interview(
        session_id: str,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            result = finish_interview(
                app_settings, session_id, user_id=user["user_id"]
            )
            session_grading.wake.set()
            return result
        except InterviewError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/interviews/{session_id}/report")
    async def get_report(
        session_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        metadata = session_metadata(app_settings.database_path, session_id)
        if not metadata:
            raise HTTPException(status_code=404, detail="Không tìm thấy phiên phỏng vấn")
        if user["role"] != "teacher":
            if metadata["user_id"] != user["user_id"]:
                raise HTTPException(status_code=403, detail="Bạn không có quyền xem báo cáo")
            if metadata["interview_mode"] == "real":
                raise HTTPException(
                    status_code=403,
                    detail="Kết quả Interview thật chỉ hiển thị cho Giáo viên",
                )
        report = interview_report(app_settings, session_id)
        report["grading"] = session_grading.status(session_id)
        return report

    def authorize_grading(session_id, user):
        metadata = session_metadata(app_settings.database_path, session_id)
        if not metadata:
            raise HTTPException(404, "Không tìm thấy phiên phỏng vấn")
        if user["role"] != "teacher" and metadata["user_id"] != user["user_id"]:
            raise HTTPException(403, "Bạn không có quyền xem phiên này")

    @app.get("/api/interviews/{session_id}/grading")
    async def session_grading_status(session_id: str, user: dict = Depends(current_user)):
        authorize_grading(session_id, user)
        return await run_in_threadpool(session_grading.status, session_id)

    @app.post("/api/interviews/{session_id}/grading/retry")
    async def session_grading_retry(session_id: str, user: dict = Depends(current_user)):
        authorize_grading(session_id, user)
        try:
            return session_grading.retry(session_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/teacher/exams", status_code=201)
    async def create_exam(
        payload: ExamRoundCreateRequest,
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return {
                "exam": create_exam_round(
                    app_settings.database_path,
                    created_by=user["user_id"],
                    title=payload.title,
                    exam_code=payload.exam_code,
                    language=payload.language,
                    subject=payload.subject,
                    question_count=payload.question_count,
                    starting_difficulty=payload.starting_difficulty,
                    answer_mode="voice",
                    starts_at=payload.starts_at,
                    ends_at=payload.ends_at,
                )
            }
        except ExamError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/teacher/exams")
    async def teacher_exams(
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        return {"exams": list_exam_rounds(app_settings.database_path)}

    @app.delete("/api/teacher/exams/{exam_round_id}")
    async def remove_exam_round(
        exam_round_id: str,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return delete_exam_round(app_settings.database_path, exam_round_id, audio_storage_dir=app_settings.audio_storage_dir)
        except ExamError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/teacher/exams/{exam_round_id}/status")
    async def change_exam_status(
        exam_round_id: str,
        payload: ExamStatusRequest,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return {
                "exam": set_exam_status(
                    app_settings.database_path, exam_round_id, payload.status
                )
            }
        except ExamError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/candidate/exams/{exam_code}")
    async def candidate_exam(
        exam_code: str,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            return {
                "exam": find_candidate_exam(app_settings.database_path, exam_code),
                "candidate": user,
            }
        except ExamError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/candidate/exams/{exam_code}/start", status_code=201)
    async def start_candidate_exam(
        exam_code: str,
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            session = start_real_interview(app_settings, user=user, exam_code=exam_code)
            readiness.start()
            return {**session, "runtime_readiness": readiness.snapshot()}
        except ExamError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/teacher/results")
    async def teacher_results(
        exam_round_id: str | None = None,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        return {
            "results": list_exam_attempts(
                app_settings.database_path, exam_round_id=exam_round_id
            )
        }

    @app.get("/api/teacher/results/{session_id}")
    async def teacher_result_detail(
        session_id: str,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            report = interview_report(app_settings, session_id)
            report["grading"] = session_grading.status(session_id)
            return report
        except InterviewError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/teacher/reviews")
    async def teacher_review_queue(
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        return {
            "answers": list_review_queue(app_settings),
            "score_threshold": app_settings.teacher_review_score_threshold,
        }

    @app.patch("/api/teacher/answers/{answer_id}/review")
    async def submit_teacher_review(
        answer_id: int,
        payload: TeacherAnswerReviewRequest,
        user: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return review_answer(
                app_settings,
                answer_id=answer_id,
                teacher_id=user["user_id"],
                action=payload.action,
                score=payload.score,
                feedback=payload.feedback,
                expected_review_ai_at=payload.expected_review_ai_at,
            )
        except TeacherReviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def perform_exam_review(answer_id: int, *, automatic: bool = False,
                                  source: str = "audio", retry: bool = False) -> dict[str, Any]:
        context = review_reanalysis_context(app_settings, answer_id=answer_id, automatic=automatic,
                                            source=source, retry=retry)
        if context["cached"]:
            return context["cached_result"]
        if context["review_source"] == "transcript":
            transcription = {"text": context["answer_text"], "model": "saved_transcript", "runtime": "local"}
        else:
            content = await run_in_threadpool(context["audio_path_resolved"].read_bytes)
            operation = functools.partial(
                transcribe_review_audio, app_settings, content,
                filename=context["audio_path_resolved"].name, language=context["language"],
                hotwords=context["hotwords"], ambient_noise_dbfs=context["ambient_noise_dbfs"],
            )
            await readiness.before_speech()
            transcription = await readiness.run_inference(operation)
            if transcription.get("model") != app_settings.review_whisper_model:
                raise ReviewNeedsTeacher("Lượt nhận dạng dùng model dự phòng. Giảng viên có thể nghe bản ghi và tự chấm.")
            if not str(transcription.get("text") or "").strip():
                raise ReviewNeedsTeacher("Model nhận dạng lại không thu được lời nói. Giảng viên có thể nghe bản ghi và tự chấm.")
            correction = await correct_transcript(
                app_settings, transcription["text"], language=context["language"],
                approved_terms=context["approved_terms"], question_text=str(context["question"].get("question") or ""),
                uncertain_spans=transcription.get("uncertain_spans", []), allow_llm=False,
            )
            transcription.update(correction)
            transcription["text"] = correction["corrected_text"]
        transcription.update(original_transcript=context["answer_text"], review_source=context["review_source"])
        transcription.update(transcript_assurance(transcription))
        managed = app_settings.runtime_warmup or app_settings.inference_worker
        prepared_grader = False

        async def prepare_grader():
            nonlocal prepared_grader
            prepared_grader = True
            await readiness.before_generation(keep_model=app_settings.review_grading_model)

        try:
            review_settings = replace(
                app_settings, ollama_model=app_settings.review_grading_model, evaluator_mode="ollama",
                ollama_cpu_only=app_settings.review_grading_cpu_only,
                ollama_evaluator_timeout_seconds=app_settings.review_grading_timeout_seconds,
            )
            evaluation = await evaluate_answer(
                review_settings,
                context["question"], transcription["text"],
                independent_review=True,
                **({"ensure_model": prepare_grader, "inference_runner": readiness.run_inference} if managed else {}),
            )
        finally:
            if prepared_grader and not automatic:
                await readiness.end_grading()
        apply_voice_assurance(app_settings, evaluation, context["question"], transcription, "real")
        from app.services.assessment_feedback import has_technical_grading_failure
        if has_technical_grading_failure(evaluation.get("point_assessments")):
            raise TeacherReviewError("Bộ chấm mạnh gặp lỗi kỹ thuật; điểm lượt đầu vẫn được giữ.")
        return save_review_reanalysis(
            app_settings, answer_id=answer_id, transcription_id=context["transcription_id"],
            transcription=transcription, evaluation=evaluation, automatic=automatic,
            expected_input_digest=context["review_input_digest"],
        )

    @app.post("/api/teacher/answers/{answer_id}/ai-review")
    async def run_teacher_ai_review(
        answer_id: int,
        source: Literal["audio", "auto"] = "audio",
        retry: bool = False,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        lock = review_locks.setdefault(answer_id, asyncio.Lock())
        async with lock, readiness.inference_lock:
            try:
                return await perform_exam_review(answer_id, source=source, retry=retry)
            except TeacherReviewError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except SpeechToTextError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/teacher/answers/{answer_id}/reviews")
    async def answer_review_history(
        answer_id: int,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        return {"reviews": review_history(app_settings, answer_id=answer_id),
                "ai_reviews": ai_review_history(app_settings, answer_id=answer_id)}

    @app.get("/api/teacher/transcriptions/{transcription_id}/audio")
    async def teacher_audio(
        transcription_id: str,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> FileResponse:
        try:
            audio = transcription_audio(
                app_settings, transcription_id=transcription_id
            )
            return FileResponse(
                audio["path"],
                media_type=audio["media_type"],
                filename=f"voice-{transcription_id}{audio['path'].suffix}",
                headers={"X-Audio-SHA256": str(audio["sha256"] or "")},
            )
        except TeacherReviewError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/teacher/results/{session_id}")
    async def remove_teacher_result(
        session_id: str,
        _: dict[str, Any] = Depends(teacher_user),
    ) -> dict[str, Any]:
        try:
            return delete_real_interview_result(
                app_settings.database_path, session_id=session_id, audio_storage_dir=app_settings.audio_storage_dir
            )
        except InterviewError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    async def process_recording(
        file: UploadFile, *, user: dict[str, Any], language: str | None = None,
        session_id: str | None = None, ambient_noise_dbfs: float | None = None,
        retry_reason: str | None = None, job: dict | None = None, progress=lambda _: None,
    ) -> dict[str, Any]:
        request_started = time.perf_counter()
        content = await read_upload(file)
        try:
            context = None
            if session_id:
                context = transcription_context(
                    app_settings.database_path,
                    session_id=session_id,
                    user_id=user["user_id"],
                    received_job_id=job["job_id"] if job else None,
                )
                if job and context["question_uid"] != job["question_uid"]:
                    raise TranscriptionError("Câu hỏi đã thay đổi trong lúc chờ xử lý")
                if context["next_attempt_number"] > MAX_RECORDING_ATTEMPTS:
                    raise TranscriptionError(RETAKE_LIMIT_MESSAGE)
                language = context["language"]
            progress("transcribing")
            operation = functools.partial(
                transcribe_bytes,
                app_settings,
                content,
                filename=file.filename or "recording.webm",
                language=language,
                ambient_noise_dbfs=ambient_noise_dbfs,
                **({"hotwords": context["hotwords"]} if context else {}),
                **({"last_attempt": True} if context and context["next_attempt_number"] == MAX_RECORDING_ATTEMPTS
                   and context["grading_strategy"] == "end_of_session" else {}),
            )
            stt_started = time.perf_counter()
            await readiness.before_speech()
            result = await readiness.run_inference(operation)
            stt_seconds = time.perf_counter() - stt_started
            result = assess_transcription_quality(
                result,
                minimum_confidence=app_settings.stt_min_confidence,
                ambient_noise_dbfs=ambient_noise_dbfs,
                maximum_ambient_noise_dbfs=app_settings.stt_max_ambient_noise_dbfs,
            )
            result["recording_report"] = build_recording_report(
                result.get("metrics", {}),
                maximum_ambient_noise_dbfs=app_settings.stt_max_ambient_noise_dbfs,
            )
            enforce_quality = bool(context and context["grading_strategy"] == "end_of_session")
            hard_retry = result.get("needs_retry") or not result["text"].strip()
            if hard_retry and not enforce_quality:
                raise HTTPException(
                    status_code=422,
                    detail=" ".join(result.get("quality_reasons") or [
                        "Không phát hiện được giọng nói. Hãy ghi âm gần microphone và thử lại."
                    ]),
                )

            progress("correcting")
            correction_started = time.perf_counter()
            correction = await correct_transcript(
                app_settings,
                result["text"],
                language=str(result.get("language") or language or "vi"),
                approved_terms=context["approved_terms"] if context else [],
                question_text=context["question_text"] if context else "",
                uncertain_spans=result.get("uncertain_spans", []),
                ensure_model=readiness.ensure_llm,
                allow_llm=context["grading_strategy"] != "end_of_session",
            ) if context and not hard_retry else {
                "raw_text": result["text"],
                "corrected_text": result["text"],
                "correction_applied": False,
                "correction_engine": "none",
                "correction_rejected_reason": None,
                "edit_ratio": 0.0,
                "corrections": [],
                "rejected_corrections": [],
            }
            correction_seconds = time.perf_counter() - correction_started
            result.update(correction)
            result["text"] = correction["corrected_text"]
            result.update(transcript_assurance(result))
            result["processing_time"] = {
                "stt_seconds": round(stt_seconds, 3),
                "correction_seconds": round(correction_seconds, 3),
                "total_seconds": round(time.perf_counter() - request_started, 3),
            }

            if context:
                progress("saving")
                storage_started = time.perf_counter()
                result["transcription_id"] = save_transcription(
                    app_settings.database_path,
                    session_id=context["session_id"],
                    user_id=user["user_id"],
                    question_uid=context["question_uid"],
                    raw_text=correction["raw_text"],
                    corrected_text=correction["corrected_text"],
                    model=str(result.get("model") or "unknown"),
                    runtime=str(result.get("runtime") or "unknown"),
                    confidence=float(result.get("metrics", {}).get("confidence", 0.0)),
                    ambient_noise_dbfs=ambient_noise_dbfs,
                    metadata=result,
                    audio_storage_dir=app_settings.audio_storage_dir,
                    audio_content=content if job is None else None,
                    audio_source_path=jobs.audio_path(job) if job else None,
                    transcription_id=job["job_id"] if job else None,
                    audio_filename=file.filename or "recording.webm",
                    audio_mime_type=file.content_type,
                    retry_reason=retry_reason,
                    enforce_quality=enforce_quality,
                )
                result["attempt"] = transcription_attempt_status(
                    app_settings.database_path,
                    transcription_id=result["transcription_id"],
                )
                result.update(requires_confirmation=True, transcript_editable=False,
                              preview_sha256=transcript_sha256(result["text"]), answer_stage="draft")
                if not await readiness.end_preview():
                    result["resource_warning"] = "Chưa giải phóng được LLM; bản ghi tạm vẫn được giữ"
                result["processing_time"]["storage_seconds"] = round(
                    time.perf_counter() - storage_started, 3
                )
                result["processing_time"]["total_seconds"] = round(
                    time.perf_counter() - request_started, 3
                )
            return result
        except TranscriptionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SpeechToTextError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    async def process_job(job: dict, progress) -> dict:
        with database(app_settings.database_path) as connection:
            saved = connection.execute("""SELECT metadata_json, corrected_text FROM speech_transcriptions
                WHERE transcription_id=? AND session_id=? AND user_id=? AND question_uid=?""",
                (job["job_id"], job["session_id"], job["user_id"], job["question_uid"])).fetchone()
        if saved:
            # A crash after the transcription commit must replay the canonical text, not infer it again.
            progress("saving")
            result = json.loads(saved["metadata_json"])
            result.update(text=saved["corrected_text"], transcription_id=job["job_id"],
                attempt=transcription_attempt_status(app_settings.database_path, transcription_id=job["job_id"]))
            return result
        path = jobs.audio_path(job)
        content = await run_in_threadpool(path.read_bytes)
        upload = UploadFile(filename=path.name, file=io.BytesIO(content),
                            headers=Headers({"content-type": job["audio_mime_type"] or "audio/webm"}))
        try:
            async with readiness.inference_lock:
                return await process_recording(upload, user={"user_id": job["user_id"]}, session_id=job["session_id"],
                    ambient_noise_dbfs=job["ambient_noise_dbfs"], retry_reason=job["retry_reason"], job=job, progress=progress)
        except HTTPException as exc:
            raise SpeechJobError(str(exc.detail), exc.status_code, exc.status_code >= 500) from exc
        finally:
            await upload.close()

    jobs = SpeechJobs(app_settings, process_job)
    app.state.speech_jobs = jobs

    async def enqueue_recording(file, session_id, request_key, ambient_noise_dbfs, retry_reason, user):
        content = await read_upload(file)
        try:
            return jobs.create(user_id=user["user_id"], session_id=session_id, request_key=request_key, content=content,
                filename=file.filename or "recording.webm", mime_type=file.content_type,
                ambient_noise_dbfs=ambient_noise_dbfs, retry_reason=retry_reason)
        except (SpeechJobError, TranscriptionError) as exc:
            raise HTTPException(getattr(exc, "status", 409), str(exc)) from exc

    @app.post("/api/speech/jobs", status_code=202)
    async def create_speech_job(file: UploadFile = File(...), session_id: str = Form(...),
        request_key: str = Form(...), ambient_noise_dbfs: float | None = Form(None, ge=-100, le=0, allow_inf_nan=False),
        retry_reason: str | None = Form(None), user: dict[str, Any] = Depends(candidate_user)):
        return await enqueue_recording(file, session_id, request_key, ambient_noise_dbfs, retry_reason, user)

    @app.get("/api/speech/jobs/{job_id}")
    def speech_job_status(job_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            return jobs.status(job_id, user["user_id"])
        except SpeechJobError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.get("/api/speech/jobs")
    def latest_speech_job(session_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            context = transcription_context(app_settings.database_path, session_id=session_id, user_id=user["user_id"], require_open=False)
            with database(app_settings.database_path) as connection:
                row = connection.execute("SELECT job_id FROM speech_jobs WHERE session_id=? AND user_id=? AND question_uid=? ORDER BY rowid DESC LIMIT 1",
                    (session_id, user["user_id"], context["question_uid"])).fetchone()
            return {"job": jobs.status(row[0], user["user_id"]) if row else None}
        except (SpeechJobError, TranscriptionError) as exc:
            raise HTTPException(getattr(exc, "status", 409), str(exc)) from exc

    @app.post("/api/speech/jobs/{job_id}/retry")
    async def retry_speech_job(job_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            return jobs.retry(job_id, user["user_id"])
        except (SpeechJobError, TranscriptionError) as exc:
            raise HTTPException(getattr(exc, "status", 409), str(exc)) from exc

    @app.post("/api/speech/jobs/{job_id}/cancel")
    async def cancel_speech_job(job_id: str, user: dict[str, Any] = Depends(candidate_user)):
        try:
            return jobs.cancel(job_id, user["user_id"])
        except SpeechJobError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.post("/api/speech/transcribe")
    async def transcribe(file: UploadFile = File(...), language: str | None = Form(None),
        session_id: str | None = Form(None), ambient_noise_dbfs: float | None = Form(None, ge=-100, le=0, allow_inf_nan=False),
        retry_reason: str | None = Form(None), request_key: str | None = Form(None),
        user: dict[str, Any] = Depends(candidate_user)):
        if not session_id:
            async with readiness.inference_lock:
                return await process_recording(file, user=user, language=language, ambient_noise_dbfs=ambient_noise_dbfs)
        job = await enqueue_recording(file, session_id, request_key or str(uuid.uuid4()), ambient_noise_dbfs, retry_reason, user)
        while job["state"] not in {"completed", "failed", "cancelled"}:
            await asyncio.sleep(0.05)
            job = jobs.status(job["job_id"], user["user_id"])
        if job["state"] != "completed":
            raise HTTPException(job["error_status"] or 409, job["error"] or "Đã hủy xử lý bản ghi",
                                headers={"X-Speech-Job-ID": job["job_id"]})
        return job["result"]

    @app.post("/api/speech/microphone-check")
    async def microphone_check(
        file: UploadFile = File(...),
        session_id: str = Form(...),
        ambient_noise_dbfs: float | None = Form(None),
        user: dict[str, Any] = Depends(candidate_user),
    ) -> dict[str, Any]:
        try:
            expire_stale_sessions(
                app_settings.database_path,
                ttl_hours=app_settings.active_session_ttl_hours,
            )
            check_session = microphone_check_session(
                app_settings.database_path,
                user_id=user["user_id"],
                session_id=session_id,
            )
            previous = check_session["result"]
            if previous.get("ready"):
                return {**previous, "already_checked": True}

            content = await read_upload(file)
            operation = functools.partial(
                analyze_microphone_sample,
                content,
                filename=file.filename or "microphone-check.webm",
                ambient_noise_dbfs=ambient_noise_dbfs,
                maximum_ambient_noise_dbfs=app_settings.stt_max_ambient_noise_dbfs,
            )
            result = await run_in_threadpool(operation)
            return save_microphone_check(
                app_settings.database_path,
                session_id=check_session["session_id"],
                user_id=user["user_id"],
                result=result,
            )
        except TranscriptionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SpeechToTextError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"detail": f"Lỗi nội bộ: {type(exc).__name__}"},
        )

    return app


app = create_app()
