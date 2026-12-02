from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_path(root_dir: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root_dir / path


@dataclass(slots=True)
class Settings:
    root_dir: Path
    database_path: Path
    static_dir: Path
    demo_data_dir: Path
    whisper_download_root: Path
    audio_storage_dir: Path | None = None
    auto_seed_demo: bool = True
    evaluator_mode: str = "auto"
    rubric_transformer_path: Path | None = None
    rubric_transformer_min_confidence: float = 0.68
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_cpu_only: bool = False
    ollama_timeout_seconds: float = 120.0
    ollama_evaluator_timeout_seconds: float = 20.0
    ollama_correction_timeout_seconds: float = 20.0
    ollama_keep_alive: str = "30m"
    question_generation_model: str = "qwen3:8b"
    runtime_profile: str = "auto"
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    review_whisper_model: str = "large-v3"
    review_grading_model: str = "qwen3:8b"
    review_auto_enabled: bool = True
    review_grading_cpu_only: bool = True
    review_grading_timeout_seconds: float = 90.0
    review_model_cache_policy: str = "auto"
    transcript_correction_mode: str = "auto"
    stt_min_confidence: float = 0.48
    stt_max_ambient_noise_dbfs: float = -28.0
    teacher_review_score_threshold: float = 50.0
    max_upload_mb: int = 25
    active_session_ttl_hours: int = 24
    runtime_warmup: bool = False
    inference_worker: bool = False
    defer_grading_until_finish: bool = False

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> "Settings":
        root = (root_dir or Path(__file__).resolve().parent.parent).resolve()
        load_dotenv(root / ".env", override=False)

        evaluator_mode = os.getenv("EVALUATOR_MODE", "auto").strip().lower()
        if evaluator_mode not in {"auto", "transformer", "ollama", "rule"}:
            evaluator_mode = "auto"

        correction_mode = os.getenv("TRANSCRIPT_CORRECTION_MODE", "auto").strip().lower()
        if correction_mode not in {"auto", "ollama", "off"}:
            correction_mode = "auto"

        runtime_profile = os.getenv("RUNTIME_PROFILE", "auto").strip().lower()
        if runtime_profile not in {
            "auto",
            "low",
            "balanced",
            "performance",
            "high_accuracy",
        }:
            runtime_profile = "auto"

        review_cache_policy = os.getenv(
            "REVIEW_MODEL_CACHE_POLICY", "auto"
        ).strip().lower()
        if review_cache_policy not in {"auto", "keep", "release"}:
            review_cache_policy = "auto"

        return cls(
            root_dir=root,
            database_path=_resolve_path(
                root, os.getenv("AI_DATABASE_PATH", "data/ai_interviewer.db")
            ),
            static_dir=root / "app" / "static",
            demo_data_dir=root / "data",
            whisper_download_root=_resolve_path(
                root, os.getenv("WHISPER_DOWNLOAD_ROOT", "models/whisper")
            ),
            audio_storage_dir=_resolve_path(
                root, os.getenv("AUDIO_STORAGE_DIR", "data/audio")
            ),
            auto_seed_demo=_as_bool(os.getenv("AUTO_SEED_DEMO"), True),
            runtime_warmup=_as_bool(os.getenv("RUNTIME_WARMUP"), True),
            inference_worker=_as_bool(os.getenv("INFERENCE_WORKER"), True),
            defer_grading_until_finish=_as_bool(os.getenv("DEFER_GRADING_UNTIL_FINISH"), True),
            evaluator_mode=evaluator_mode,
            rubric_transformer_path=_resolve_path(
                root,
                os.getenv("RUBRIC_TRANSFORMER_PATH", "models/rubricguard-lite"),
            ),
            rubric_transformer_min_confidence=min(
                0.95,
                max(
                    0.5,
                    float(os.getenv("RUBRIC_TRANSFORMER_MIN_CONFIDENCE", "0.68")),
                ),
            ),
            ollama_base_url=os.getenv(
                "OLLAMA_BASE_URL", "http://127.0.0.1:11434"
            ).rstrip("/"),
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
            review_grading_model=os.getenv("REVIEW_GRADING_MODEL", "qwen3:8b").strip() or "qwen3:8b",
            review_auto_enabled=_as_bool(os.getenv("REVIEW_AUTO_ENABLED"), True),
            review_grading_cpu_only=_as_bool(os.getenv("REVIEW_GRADING_CPU_ONLY"), True),
            review_grading_timeout_seconds=float(os.getenv("REVIEW_GRADING_TIMEOUT_SECONDS", "90")),
            ollama_timeout_seconds=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120")),
            ollama_evaluator_timeout_seconds=float(
                os.getenv("OLLAMA_EVALUATOR_TIMEOUT_SECONDS", "20")
            ),
            ollama_correction_timeout_seconds=float(
                os.getenv("OLLAMA_CORRECTION_TIMEOUT_SECONDS", "20")
            ),
            ollama_keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "30m").strip() or "30m",
            question_generation_model=os.getenv(
                "QUESTION_GENERATION_MODEL", "qwen3:8b"
            ).strip() or "qwen3:8b",
            runtime_profile=runtime_profile,
            whisper_model=os.getenv("WHISPER_MODEL", "auto").strip().lower(),
            whisper_device=os.getenv("WHISPER_DEVICE", "auto").strip().lower(),
            whisper_compute_type=os.getenv(
                "WHISPER_COMPUTE_TYPE", "auto"
            ).strip().lower(),
            review_whisper_model=os.getenv(
                "REVIEW_WHISPER_MODEL", "large-v3"
            ).strip() or "large-v3",
            review_model_cache_policy=review_cache_policy,
            transcript_correction_mode=correction_mode,
            stt_min_confidence=min(
                0.95, max(0.1, float(os.getenv("STT_MIN_CONFIDENCE", "0.48")))
            ),
            stt_max_ambient_noise_dbfs=min(
                -5.0,
                max(-80.0, float(os.getenv("STT_MAX_AMBIENT_NOISE_DBFS", "-28"))),
            ),
            teacher_review_score_threshold=min(
                100.0,
                max(0.0, float(os.getenv("TEACHER_REVIEW_SCORE_THRESHOLD", "50"))),
            ),
            max_upload_mb=max(1, int(os.getenv("MAX_UPLOAD_MB", "25"))),
            active_session_ttl_hours=max(
                1, int(os.getenv("ACTIVE_SESSION_TTL_HOURS", "24"))
            ),
        )
