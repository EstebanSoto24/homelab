"""API HTTP de stt-api.

Endpoints:
  GET  /health                  -> estado del servicio (sin auth; para probes de k8s)
  GET  /                        -> información del servicio
  POST /v1/jobs                 -> sube un audio y encola la transcripción (auth Bearer)
  GET  /v1/jobs/{job_id}        -> estado / resultado del trabajo (auth Bearer)
  GET  /v1/jobs                 -> últimos trabajos (auth Bearer)

Autenticación: cabecera `Authorization: Bearer <API_KEY>`.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from .config import get_settings
from .jobs import JobWorker, cleanup_old_jobs
from .pipeline import TranscriptionPipeline
from .storage import JobStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("stt-api")

ALLOWED_EXTENSIONS = {
    ".ogg", ".oga", ".opus", ".mp3", ".m4a", ".mp4", ".wav", ".flac",
    ".aac", ".amr", ".webm", ".wma", ".mka", ".mkv", ".3gp",
}
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}$")
CHUNK = 1024 * 1024


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def _check_bearer(authorization: str | None) -> None:
    settings = get_settings()
    expected = settings.api_key
    if not expected:
        raise HTTPException(status_code=503, detail="API_KEY no está configurada en el servidor")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Falta la cabecera Authorization: Bearer <token>")
    token = authorization[7:].strip()
    if not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Token de API inválido")


def require_api_key(authorization: str | None = Header(default=None)) -> None:
    _check_bearer(authorization)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    store = JobStore(settings.db_path)
    store.init()
    store.reset_running_to_queued()
    cleanup_old_jobs(store, settings)

    pipeline = TranscriptionPipeline(settings)
    worker = JobWorker(store, settings, pipeline)
    worker.start()

    app.state.settings = settings
    app.state.store = store
    app.state.pipeline = pipeline
    app.state.worker = worker

    # Re-encolar trabajos que quedaron pendientes tras un reinicio del pod.
    for job in store.pending_jobs():
        params = job.get("params") or {}
        if params.get("upload_path") and Path(params["upload_path"]).is_file():
            worker.submit(job["id"], params)
        else:
            store.update_job(
                job["id"],
                status="error",
                stage="error",
                error="El trabajo se perdió tras un reinicio del servicio (audio temporal no disponible).",
                finished_ts=time.time(),
            )

    logger.info(
        "%s %s listo (modelo=%s, diarización=%s, retención=%s días)",
        settings.service_name,
        settings.version,
        settings.model_name,
        "disponible" if settings.hf_token else "sin HF_TOKEN",
        settings.retention_days,
    )
    try:
        yield
    finally:
        worker.stop()


app = FastAPI(
    title="stt-api",
    version=get_settings().version,
    description="Transcripción de audio a texto con separación de hablantes (WhisperX + pyannote, CPU).",
    lifespan=lifespan,
)


def _store() -> JobStore:
    return app.state.store


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "job_id": job["id"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job.get("progress", 0),
        "filename": job.get("filename"),
        "created_at": _iso(job.get("created_ts")),
        "started_at": _iso(job.get("started_ts")),
        "finished_at": _iso(job.get("finished_ts")),
        "processing_seconds": job.get("processing_seconds"),
        "audio_duration_s": job.get("duration_s"),
    }
    if job.get("result_meta"):
        data["summary"] = job["result_meta"]
    if job.get("error"):
        data["error"] = job["error"]
    return data


@app.get("/")
def root() -> dict[str, Any]:
    settings = get_settings()
    return {
        "service": settings.service_name,
        "version": settings.version,
        "description": "Transcripción de audio con separación de hablantes (CPU, WhisperX + pyannote).",
        "endpoints": ["/health", "/v1/jobs", "/v1/jobs/{job_id}", "docs: /docs"],
    }


@app.get("/health")
def health() -> dict[str, Any]:
    settings = get_settings()
    store: JobStore | None = getattr(app.state, "store", None)
    worker: JobWorker | None = getattr(app.state, "worker", None)
    pipeline: TranscriptionPipeline | None = getattr(app.state, "pipeline", None)
    return {
        "status": "ok",
        "service": settings.service_name,
        "version": settings.version,
        "model": settings.model_name,
        "compute_type": settings.compute_type,
        "device": "cpu",
        "language": settings.language,
        "diarization_model": settings.diarize_model,
        "diarization_available": bool(settings.hf_token),
        "queue_depth": worker.queue_depth if worker is not None else None,
        "jobs_running": store.count_by_status("running") if store is not None else None,
        "jobs_queued": store.count_by_status("queued") if store is not None else None,
        "models_loaded": pipeline.loaded_models if pipeline is not None else None,
    }


@app.post("/v1/jobs", status_code=202, dependencies=[Depends(require_api_key)])
async def create_job(
    file: UploadFile = File(..., description="Audio a transcribir (ogg/opus, mp3, m4a, wav, flac...)"),
    language: str | None = Form(default=None, description="Código ISO 639-1 (por defecto 'es')"),
    diarize: bool = Form(default=True, description="Separar hablantes (requiere HF_TOKEN)"),
    num_speakers: int | None = Form(default=None, description="Número exacto de hablantes (opcional)"),
    min_speakers: int | None = Form(default=None, description="Mínimo de hablantes (opcional)"),
    max_speakers: int | None = Form(default=None, description="Máximo de hablantes (opcional)"),
) -> JSONResponse:
    settings = get_settings()
    store: JobStore = _store()

    lang = (language or settings.language).strip().lower()
    if not LANGUAGE_RE.match(lang):
        raise HTTPException(status_code=400, detail="Idioma inválido: usa un código ISO como 'es' o 'en'.")

    for name, value in (("num_speakers", num_speakers), ("min_speakers", min_speakers), ("max_speakers", max_speakers)):
        if value is not None and not (1 <= value <= 10):
            raise HTTPException(status_code=400, detail=f"{name} debe estar entre 1 y 10.")
    if min_speakers and max_speakers and min_speakers > max_speakers:
        raise HTTPException(status_code=400, detail="min_speakers no puede ser mayor que max_speakers.")

    original_name = Path(file.filename or "audio").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Extensión '{suffix or '(vacía)'}' no soportada. Formatos: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    job_id = uuid.uuid4().hex[:12]
    upload_path = settings.uploads_dir / f"{job_id}{suffix}"
    max_bytes = settings.max_upload_mb * 1024 * 1024
    total = 0
    try:
        with upload_path.open("wb") as out:
            while True:
                chunk = await file.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"El audio supera el máximo permitido ({settings.max_upload_mb} MB).",
                    )
                out.write(chunk)
    except HTTPException:
        upload_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        upload_path.unlink(missing_ok=True)
        logger.exception("Error guardando el audio subido")
        raise HTTPException(status_code=500, detail=f"No se pudo guardar el audio: {type(exc).__name__}") from exc
    finally:
        await file.close()

    if total == 0:
        upload_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="El archivo de audio está vacío.")

    # Si se indica num_speakers, ignoramos min/max para no contradecir a pyannote.
    if num_speakers is not None:
        min_speakers = None
        max_speakers = None

    params: dict[str, Any] = {
        "filename": original_name,
        "upload_path": str(upload_path),
        "language": lang,
        "diarize": bool(diarize),
        "num_speakers": num_speakers,
        "min_speakers": min_speakers,
        "max_speakers": max_speakers,
    }
    store.create_job(job_id, original_name, params)
    app.state.worker.submit(job_id, params)
    logger.info(
        "Trabajo %s encolado: %s (%.2f MB, idioma=%s, diarize=%s, num=%s, min=%s, max=%s)",
        job_id, original_name, total / (1024 * 1024), lang, diarize, num_speakers, min_speakers, max_speakers,
    )
    return JSONResponse(
        status_code=202,
        content={
            "job_id": job_id,
            "status": "queued",
            "language": lang,
            "diarize": bool(diarize),
            "num_speakers": num_speakers,
            "min_speakers": min_speakers,
            "max_speakers": max_speakers,
            "size_mb": round(total / (1024 * 1024), 2),
        },
    )


@app.get("/v1/jobs", dependencies=[Depends(require_api_key)])
def list_jobs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    jobs = [_public_job(j) for j in _store().list_jobs(limit)]
    return {"jobs": jobs, "count": len(jobs)}


@app.get("/v1/jobs/{job_id}", dependencies=[Depends(require_api_key)])
def get_job(job_id: str) -> dict[str, Any]:
    store: JobStore = _store()
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado (o eliminado por retención).")

    data = _public_job(job)
    if job["status"] == "done":
        result_path = get_settings().results_dir / f"{job_id}.json"
        if not result_path.is_file():
            data["status"] = "error"
            data["error"] = "El resultado ya no está disponible (eliminado por retención)."
            return data
        import json

        result = json.loads(result_path.read_text(encoding="utf-8"))
        data.update(result)
        data["status"] = "done"
        data["stage"] = "done"
        data["progress"] = 100
        data["job_id"] = job_id
        data["created_at"] = _iso(job.get("created_ts"))
        data["started_at"] = _iso(job.get("started_ts"))
        data["finished_at"] = _iso(job.get("finished_ts"))
        data["processing_seconds"] = job.get("processing_seconds")
    return data
