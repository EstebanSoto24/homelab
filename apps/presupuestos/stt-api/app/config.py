"""Configuración de stt-api (variables de entorno).

Todos los valores tienen un valor por defecto razonable para el servidor Debian
(CPU-only). Se pueden sobreescribir desde el Deployment de Kubernetes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SERVICE_NAME = "stt-api"
SERVICE_VERSION = "0.1.0"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on", "si", "sí")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    # --- Identidad / HTTP ---
    service_name: str = SERVICE_NAME
    version: str = SERVICE_VERSION
    api_key: str = ""
    # --- Datos ---
    data_dir: Path = Path("/data")
    retention_days: int = 3
    max_upload_mb: int = 200
    # --- Modelo ASR (WhisperX / faster-whisper en CPU) ---
    model_name: str = "large-v3-turbo"
    compute_type: str = "int8"
    language: str = "es"
    omp_num_threads: int = 8
    batch_size: int = 4
    beam_size: int = 2
    align_enabled: bool = True
    vad_method: str = "silero"
    initial_prompt: str = ""
    keep_models_loaded: bool = False
    # --- Diarización (pyannote, gated en Hugging Face) ---
    diarize_model: str = "pyannote/speaker-diarization-community-1"
    hf_token: str = ""
    # --- Post-proceso ---
    turn_merge_gap_s: float = 1.5

    # ---- Rutas derivadas ----
    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def whisper_dir(self) -> Path:
        return self.models_dir / "whisper"

    @property
    def hf_cache_dir(self) -> Path:
        return self.models_dir / "huggingface"

    @property
    def torch_dir(self) -> Path:
        return self.models_dir / "torch"

    @property
    def cache_dir(self) -> Path:
        return self.models_dir / "cache"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def results_dir(self) -> Path:
        return self.data_dir / "results"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobs.db"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.models_dir,
            self.whisper_dir,
            self.hf_cache_dir,
            self.torch_dir,
            self.cache_dir,
            self.uploads_dir,
            self.results_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def _build_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "/data")).resolve()

    # Estas variables las leen huggingface_hub / transformers / torch.hub.
    # Se fijan antes de importar whisperx (import perezoso en pipeline.py) para que
    # todos los modelos queden cacheados en el PVC /data/models.
    os.environ.setdefault("HF_HOME", str(data_dir / "models" / "huggingface"))
    os.environ.setdefault("TORCH_HOME", str(data_dir / "models" / "torch"))
    os.environ.setdefault("XDG_CACHE_HOME", str(data_dir / "models" / "cache"))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

    return Settings(
        api_key=os.getenv("API_KEY", ""),
        data_dir=data_dir,
        retention_days=_env_int("RETENTION_DAYS", 3),
        max_upload_mb=_env_int("MAX_UPLOAD_MB", 200),
        model_name=os.getenv("MODEL_NAME", "large-v3-turbo"),
        compute_type=os.getenv("COMPUTE_TYPE", "int8"),
        language=os.getenv("LANGUAGE", "es"),
        omp_num_threads=_env_int("OMP_NUM_THREADS", 8),
        batch_size=_env_int("ASR_BATCH_SIZE", 4),
        beam_size=_env_int("ASR_BEAM_SIZE", 2),
        align_enabled=_env_bool("ALIGN_ENABLED", True),
        vad_method=os.getenv("VAD_METHOD", "silero"),
        initial_prompt=os.getenv("INITIAL_PROMPT", ""),
        keep_models_loaded=_env_bool("KEEP_MODELS_LOADED", False),
        diarize_model=os.getenv("DIARIZE_MODEL", "pyannote/speaker-diarization-community-1"),
        hf_token=os.getenv("HF_TOKEN", "").strip(),
        turn_merge_gap_s=_env_float("TURN_MERGE_GAP_S", 1.5),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _build_settings()
