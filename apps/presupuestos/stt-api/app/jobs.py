"""Worker secuencial en segundo plano para los trabajos de transcripción."""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .pipeline import PipelineError, TranscriptionPipeline
from .storage import JobStore

logger = logging.getLogger("stt-api.worker")


class JobWorker:
    def __init__(self, store: JobStore, settings: Settings, pipeline: TranscriptionPipeline):
        self.store = store
        self.settings = settings
        self.pipeline = pipeline
        self._queue: "queue.Queue[tuple[str, dict[str, Any]] | None]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cleanup_every = 20  # cada N trabajos se revisa la retención
        self._processed_since_cleanup = 0

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="stt-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=10)

    def submit(self, job_id: str, params: dict[str, Any]) -> None:
        self._queue.put((job_id, params))

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    # ------------------------------------------------------------------ #
    def _loop(self) -> None:
        logger.info("Worker de transcripción arrancado")
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            job_id, params = item
            try:
                self._process(job_id, params)
            except Exception:  # pragma: no cover - protección del worker
                logger.exception("Error inesperado procesando el trabajo %s", job_id)
            self._processed_since_cleanup += 1
            if self._processed_since_cleanup >= self._cleanup_every:
                self._processed_since_cleanup = 0
                try:
                    cleanup_old_jobs(self.store, self.settings)
                except Exception:
                    logger.exception("Error en la limpieza de retención")
        logger.info("Worker de transcripción detenido")

    def _process(self, job_id: str, params: dict[str, Any]) -> None:
        upload_path = Path(params.get("upload_path", ""))
        started = time.time()
        self.store.update_job(
            job_id,
            status="running",
            stage="loading_model",
            progress=0,
            error=None,
            started_ts=started,
        )
        logger.info("Trabajo %s: inicio (%s)", job_id, params.get("filename"))

        last = {"ts": 0.0, "stage": "", "pct": -1.0}

        def progress_cb(stage: str, pct: float) -> None:
            now = time.time()
            if stage != last["stage"] or pct - last["pct"] >= 1.0 or now - last["ts"] >= 2.0:
                self.store.update_job(job_id, stage=stage, progress=round(pct, 1))
                last.update(ts=now, stage=stage, pct=pct)

        try:
            if not upload_path.is_file():
                raise PipelineError("No se encuentra el archivo de audio subido (¿se limpió por retención?).")
            result = self.pipeline.run(
                str(upload_path),
                language=params.get("language"),
                diarize=bool(params.get("diarize", True)),
                num_speakers=params.get("num_speakers"),
                min_speakers=params.get("min_speakers"),
                max_speakers=params.get("max_speakers"),
                progress_cb=progress_cb,
            )
            payload = {"job_id": job_id, **result}
            results_path = self.settings.results_dir / f"{job_id}.json"
            tmp_path = results_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(results_path)

            finished = time.time()
            self.store.update_job(
                job_id,
                status="done",
                stage="done",
                progress=100,
                finished_ts=finished,
                processing_seconds=round(finished - started, 2),
                duration_s=result.get("audio_duration_s"),
                result_meta={
                    "language": result.get("language"),
                    "diarized": result.get("diarized"),
                    "speakers": result.get("speakers", []),
                    "speaker_count": result.get("speaker_count", 0),
                    "warnings": result.get("warnings", []),
                },
            )
            logger.info(
                "Trabajo %s: completado en %.1f s (audio %.1f s, %s hablantes)",
                job_id,
                finished - started,
                result.get("audio_duration_s") or 0.0,
                result.get("speaker_count", 0),
            )
        except PipelineError as exc:
            logger.warning("Trabajo %s: error controlado: %s", job_id, exc)
            self._fail(job_id, str(exc), started)
        except Exception as exc:
            logger.exception("Trabajo %s: error inesperado", job_id)
            self._fail(job_id, f"Error interno del servidor de transcripción: {type(exc).__name__}: {str(exc)[:500]}", started)
        finally:
            # El audio original se borra en cuanto termina el trabajo (RGPD / espacio).
            try:
                if upload_path.is_file():
                    upload_path.unlink()
            except OSError:
                logger.warning("No se pudo borrar el audio temporal %s", upload_path)

    def _fail(self, job_id: str, message: str, started: float) -> None:
        self.store.update_job(
            job_id,
            status="error",
            stage="error",
            error=message[:2000],
            finished_ts=time.time(),
            processing_seconds=round(time.time() - started, 2),
        )


def cleanup_old_jobs(store: JobStore, settings: Settings) -> int:
    """Borra resultados y registros de trabajos terminados más antiguos que RETENTION_DAYS."""
    if settings.retention_days <= 0:
        return 0
    cutoff = time.time() - settings.retention_days * 86400
    removed = 0
    for job in store.old_jobs(cutoff):
        job_id = job["id"]
        try:
            result_path = settings.results_dir / f"{job_id}.json"
            if result_path.is_file():
                result_path.unlink()
            params = job.get("params") or {}
            upload = params.get("upload_path") if isinstance(params, dict) else None
            if upload and Path(upload).is_file():
                Path(upload).unlink()
            store.delete_job(job_id)
            removed += 1
        except OSError:
            logger.warning("No se pudo limpiar el trabajo antiguo %s", job_id)
    if removed:
        logger.info("Retención: eliminados %s trabajos antiguos (> %s días)", removed, settings.retention_days)
    return removed
