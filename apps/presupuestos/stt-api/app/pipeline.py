"""Pipeline de transcripción con WhisperX (CPU): ASR + alineación + diarización.

Las importaciones de whisperx/torch son perezosas para que el proceso FastAPI
arranque rápido y para poder testear el resto del código sin instalar los modelos.

Modelos usados (por defecto):
  - ASR: faster-whisper `large-v3-turbo` en int8 (configurable por MODEL_NAME).
  - Alineación: wav2vec2 (torchaudio VOXPOPULI_ASR_BASE_10K_ES para español).
  - Diarización: pyannote/speaker-diarization-community-1 (requiere HF_TOKEN y
    haber aceptado las condiciones del modelo en Hugging Face).
  - VAD: Silero (se descarga vía torch.hub la primera vez y queda en TORCH_HOME).
"""
from __future__ import annotations

import gc
import logging
import time
from typing import Any, Callable

from .config import Settings
from .postprocess import build_turns, clean_segments, render_transcript, segments_to_srt

logger = logging.getLogger("stt-api.pipeline")

ProgressFn = Callable[[str, float], None]


class PipelineError(RuntimeError):
    """Error controlado del pipeline (se devuelve al usuario tal cual)."""


class TranscriptionPipeline:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._asr_model: Any = None
        self._asr_language: str | None = None
        self._align_models: dict[str, tuple[Any, dict[str, Any]]] = {}
        self._diar_model: Any = None

    # ------------------------------------------------------------------ #
    # Carga de modelos (con caché en memoria; se puede vaciar tras cada job)
    # ------------------------------------------------------------------ #
    def _load_asr(self, language: str) -> Any:
        import torch
        import whisperx

        torch.set_num_threads(self.settings.omp_num_threads)
        asr_options: dict[str, Any] = {
            "beam_size": self.settings.beam_size,
            "best_of": self.settings.beam_size,
            "condition_on_previous_text": False,
        }
        if self.settings.initial_prompt:
            asr_options["initial_prompt"] = self.settings.initial_prompt
        logger.info(
            "Cargando modelo ASR %s (compute_type=%s, threads=%s, vad=%s)",
            self.settings.model_name,
            self.settings.compute_type,
            self.settings.omp_num_threads,
            self.settings.vad_method,
        )
        return whisperx.load_model(
            self.settings.model_name,
            device="cpu",
            compute_type=self.settings.compute_type,
            asr_options=asr_options,
            language=language,
            vad_method=self.settings.vad_method,
            download_root=str(self.settings.whisper_dir),
            threads=self.settings.omp_num_threads,
        )

    def _get_asr(self, language: str) -> Any:
        if self._asr_model is None or self._asr_language != language:
            self._asr_model = None
            self._asr_language = None
            self._asr_model = self._load_asr(language)
            self._asr_language = language
        return self._asr_model

    def _get_align(self, language: str) -> tuple[Any, dict[str, Any]]:
        import whisperx

        if language not in self._align_models:
            logger.info("Cargando modelo de alineación para '%s'", language)
            self._align_models[language] = whisperx.load_align_model(
                language_code=language, device="cpu"
            )
        return self._align_models[language]

    def _get_diarization(self) -> Any:
        from whisperx.diarize import DiarizationPipeline

        if self._diar_model is None:
            logger.info("Cargando modelo de diarización %s", self.settings.diarize_model)
            self._diar_model = DiarizationPipeline(
                model_name=self.settings.diarize_model,
                token=self.settings.hf_token,
                device="cpu",
                cache_dir=str(self.settings.hf_cache_dir),
            )
        return self._diar_model

    @property
    def loaded_models(self) -> dict[str, bool]:
        return {
            "asr": self._asr_model is not None,
            "align": bool(self._align_models),
            "diarization": self._diar_model is not None,
        }

    def unload(self) -> None:
        """Libera los modelos de RAM (en CPU el pico de memoria importa)."""
        had_models = self._asr_model is not None or bool(self._align_models) or self._diar_model is not None
        self._asr_model = None
        self._asr_language = None
        self._align_models.clear()
        self._diar_model = None
        if had_models:
            gc.collect()
            try:
                import torch

                torch.cuda.empty_cache()
            except Exception:  # pragma: no cover - torch puede no estar en tests unitarios
                pass

    # ------------------------------------------------------------------ #
    # Ejecución
    # ------------------------------------------------------------------ #
    def run(
        self,
        audio_path: str,
        *,
        language: str | None = None,
        diarize: bool = True,
        num_speakers: int | None = None,
        min_speakers: int | None = None,
        max_speakers: int | None = None,
        progress_cb: ProgressFn | None = None,
    ) -> dict[str, Any]:
        import whisperx

        settings = self.settings
        language = (language or settings.language).lower()
        warnings: list[str] = []
        t0 = time.time()

        def progress(stage: str, pct: float) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(stage, max(0.0, min(100.0, float(pct))))
                except Exception:  # nunca debe tumbar la transcripción
                    logger.exception("Error en progress_cb")

        if diarize and not settings.hf_token:
            raise PipelineError(
                "La diarización está activada pero no hay HF_TOKEN configurado en stt-api. "
                "Añade el token al Secret 'stt-secrets' (clave 'hf-token') o envía diarize=false."
            )

        progress("loading_model", 1)
        audio = whisperx.load_audio(str(audio_path))
        duration_s = round(float(len(audio)) / 16000.0, 2)
        if duration_s <= 0:
            raise PipelineError("El audio no contiene muestras de audio válidas (duración 0).")
        logger.info("Audio cargado: %.1f s (job en curso)", duration_s)

        # 1) Transcripción -------------------------------------------------
        progress("loading_model", 3)
        asr = self._get_asr(language)
        progress("transcribing", 5)

        def asr_progress(pct: float) -> None:
            # 5%..78% del total
            progress("transcribing", 5 + (float(pct) / 100.0) * 73.0)

        result = asr.transcribe(
            audio,
            batch_size=settings.batch_size,
            language=language,
            progress_callback=asr_progress,
        )
        detected_language = str(result.get("language") or language)
        raw_segments = list(result.get("segments") or [])
        if not raw_segments:
            warnings.append(
                "No se ha detectado voz inteligible en el audio (¿volumen muy bajo, ruido o silencio?)."
            )

        # 2) Alineación (mejores timestamps; opcional, con fallback) --------
        if settings.align_enabled and raw_segments:
            progress("aligning", 80)
            try:
                align_model, align_metadata = self._get_align(detected_language)
                aligned = whisperx.align(
                    raw_segments,
                    align_model,
                    align_metadata,
                    audio,
                    "cpu",
                    return_char_alignments=False,
                    progress_callback=lambda pct: progress("aligning", 80 + float(pct) * 0.09),
                )
                result = aligned
                raw_segments = list(aligned.get("segments") or raw_segments)
            except Exception as exc:  # la alineación no debe impedir la transcripción
                logger.exception("Fallo en la alineación; se continúa sin alinear")
                warnings.append(
                    f"No se pudo alinear el texto con precisión ({type(exc).__name__}); "
                    "los tiempos son aproximados."
                )

        # 3) Diarización (pyannote) -----------------------------------------
        diarized = False
        if diarize:
            progress("diarizing", 90)
            try:
                diar_model = self._get_diarization()
                kwargs: dict[str, Any] = {}
                if num_speakers:
                    kwargs["num_speakers"] = int(num_speakers)
                else:
                    if min_speakers:
                        kwargs["min_speakers"] = int(min_speakers)
                    if max_speakers:
                        kwargs["max_speakers"] = int(max_speakers)
                diarize_df = diar_model(
                    audio,
                    progress_callback=lambda pct: progress("diarizing", 90 + float(pct) * 0.09),
                    **kwargs,
                )
                result = whisperx.assign_word_speakers(diarize_df, result, fill_nearest=True)
                raw_segments = list(result.get("segments") or raw_segments)
                diarized = True
            except Exception as exc:
                logger.exception("Fallo en la diarización")
                raise PipelineError(
                    "Error en la diarización con pyannote: "
                    f"{type(exc).__name__}: {str(exc)[:400]}. "
                    "Comprueba que HF_TOKEN es válido y que has aceptado las condiciones de "
                    f"'{settings.diarize_model}' en Hugging Face."
                ) from exc

        # 4) Post-proceso y resultado ---------------------------------------
        progress("writing_result", 99)
        segments = clean_segments(raw_segments)
        turns = build_turns(segments, settings.turn_merge_gap_s)
        speakers = sorted({s["speaker"] for s in segments if s.get("speaker")})
        transcript = render_transcript(turns)
        text = " ".join(t["text"] for t in turns).strip()
        if diarize and diarized and len(speakers) < 2:
            warnings.append(
                "La diarización solo ha detectado un hablante. Si en la conversación participaban "
                "dos personas, revisa la grabación (volumen, solapamiento) o ajusta min/max_speakers."
            )

        output: dict[str, Any] = {
            "language": detected_language,
            "audio_duration_s": duration_s,
            "diarized": diarized,
            "model": settings.model_name,
            "compute_type": settings.compute_type,
            "diarization_model": settings.diarize_model if diarized else None,
            "speakers": speakers,
            "segments": segments,
            "turns": turns,
            "transcript": transcript,
            "text": text,
            "srt": segments_to_srt(segments),
            "warnings": warnings,
            "speaker_count": len(speakers),
            "processing_seconds": round(time.time() - t0, 2),
        }
        progress("done", 100)

        if not settings.keep_models_loaded:
            self.unload()
        return output
