"""Funciones puras de post-proceso (sin dependencias de whisperx/torch).

Se pueden testear sin GPU, sin modelos y sin instalar WhisperX.
"""
from __future__ import annotations

from typing import Any, Iterable


def format_timestamp(seconds: float) -> str:
    """Segundos -> HH:MM:SS (segundos truncados)."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_srt_timestamp(seconds: float) -> str:
    """Segundos -> HH:MM:SS,mmm (formato SRT)."""
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def clean_segments(raw_segments: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normaliza los segmentos de WhisperX: solo texto, tiempos y hablante.

    Se descartan words/avg_logprob para que el JSON de resultado sea pequeño.
    """
    cleaned: list[dict[str, Any]] = []
    for seg in raw_segments or []:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = round(float(seg.get("start", 0.0)), 2)
        end = round(float(seg.get("end", start)), 2)
        if end < start:
            end = start
        item: dict[str, Any] = {"start": start, "end": end, "text": text}
        speaker = seg.get("speaker")
        if speaker:
            item["speaker"] = str(speaker)
        cleaned.append(item)
    return cleaned


def build_turns(
    segments: Iterable[dict[str, Any]], max_gap: float = 1.5
) -> list[dict[str, Any]]:
    """Agrupa segmentos consecutivos del mismo hablante en turnos legibles.

    Dos segmentos consecutivos del mismo hablante se fusionan si el hueco entre
    ellos es <= max_gap segundos. Si el segmento no tiene hablante (diarización
    desactivada), se fusionan igualmente por cercanía temporal.
    """
    turns: list[dict[str, Any]] = []
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        speaker = seg.get("speaker")
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        if turns and turns[-1].get("speaker") == speaker and (start - turns[-1]["end"]) <= max_gap:
            turns[-1]["end"] = round(max(turns[-1]["end"], end), 2)
            turns[-1]["text"] = (turns[-1]["text"] + " " + text).strip()
        else:
            turn: dict[str, Any] = {
                "start": round(start, 2),
                "end": round(end, 2),
                "text": text,
            }
            if speaker:
                turn["speaker"] = str(speaker)
            turns.append(turn)
    return turns


def render_transcript(turns: Iterable[dict[str, Any]]) -> str:
    """Genera el texto que se envía al LLM y se muestra al usuario.

    Formato por turno:
        [SPEAKER_00 00:00:03-00:00:18] Hola, quería pedirte presupuesto...
    Si no hay diarización:
        [00:00:03-00:00:18] Hola, quería pedirte presupuesto...
    """
    lines: list[str] = []
    for turn in turns:
        ts = f"{format_timestamp(turn.get('start', 0.0))}-{format_timestamp(turn.get('end', 0.0))}"
        speaker = turn.get("speaker")
        if speaker:
            lines.append(f"[{speaker} {ts}] {turn.get('text', '').strip()}")
        else:
            lines.append(f"[{ts}] {turn.get('text', '').strip()}")
    return "\n".join(lines)


def segments_to_srt(segments: Iterable[dict[str, Any]]) -> str:
    """Genera subtítulos SRT sencillos a partir de los segmentos."""
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start = format_srt_timestamp(float(seg.get("start", 0.0)))
        end = format_srt_timestamp(float(seg.get("end", 0.0)))
        speaker = seg.get("speaker")
        text = str(seg.get("text") or "").strip()
        if speaker:
            text = f"{speaker}: {text}"
        blocks.append(f"{idx}\n{start} --> {end}\n{text}\n")
    return "\n".join(blocks)
