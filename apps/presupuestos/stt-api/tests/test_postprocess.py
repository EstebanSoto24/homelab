"""Tests unitarios de las funciones puras de post-proceso (sin whisperx/torch)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.postprocess import (  # noqa: E402
    build_turns,
    clean_segments,
    format_srt_timestamp,
    format_timestamp,
    render_transcript,
    segments_to_srt,
)


def test_format_timestamp():
    assert format_timestamp(0) == "00:00:00"
    assert format_timestamp(65.9) == "00:01:05"
    assert format_timestamp(3725) == "01:02:05"
    assert format_timestamp(-3) == "00:00:00"


def test_format_srt_timestamp():
    assert format_srt_timestamp(1.5) == "00:00:01,500"
    assert format_srt_timestamp(3661.234) == "01:01:01,234"


def test_clean_segments_drops_empty_and_words():
    raw = [
        {"start": 0.0, "end": 2.0, "text": " Hola ", "words": [{"word": "Hola"}], "avg_logprob": -0.2},
        {"start": 2.0, "end": 2.5, "text": "   "},
        {"start": 2.6, "end": 3.0, "text": "qué tal", "speaker": "SPEAKER_00"},
    ]
    out = clean_segments(raw)
    assert len(out) == 2
    assert out[0] == {"start": 0.0, "end": 2.0, "text": "Hola"}
    assert "words" not in out[0]
    assert out[1]["speaker"] == "SPEAKER_00"


def test_build_turns_merges_same_speaker_and_respects_gap():
    segments = [
        {"start": 0.0, "end": 3.0, "text": "Buenas", "speaker": "SPEAKER_00"},
        {"start": 3.5, "end": 6.0, "text": "tardes.", "speaker": "SPEAKER_00"},
        {"start": 6.4, "end": 9.0, "text": "Hola.", "speaker": "SPEAKER_01"},
        {"start": 20.0, "end": 22.0, "text": "Otra vez yo.", "speaker": "SPEAKER_01"},
        {"start": 22.2, "end": 25.0, "text": "Quiero un baño nuevo.", "speaker": "SPEAKER_00"},
    ]
    turns = build_turns(segments, max_gap=1.5)
    assert len(turns) == 4
    assert turns[0]["text"] == "Buenas tardes."
    assert turns[0]["end"] == 6.0
    assert turns[1]["speaker"] == "SPEAKER_01"
    assert turns[2]["text"] == "Otra vez yo."
    assert turns[3]["start"] == 22.2


def test_build_turns_without_diarization():
    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hola"},
        {"start": 2.2, "end": 4.0, "text": "mundo"},
        {"start": 10.0, "end": 11.0, "text": "otra frase"},
    ]
    turns = build_turns(segments)
    assert len(turns) == 2
    assert "speaker" not in turns[0]
    assert turns[0]["text"] == "Hola mundo"


def test_render_transcript_and_srt():
    turns = [
        {"start": 3.0, "end": 15.0, "speaker": "SPEAKER_00", "text": "Buenas, quiero reformar el baño."},
        {"start": 16.0, "end": 28.0, "speaker": "SPEAKER_01", "text": "¿Qué medidas tiene?"},
    ]
    transcript = render_transcript(turns)
    assert transcript.splitlines()[0] == "[SPEAKER_00 00:00:03-00:00:15] Buenas, quiero reformar el baño."
    assert transcript.splitlines()[1].startswith("[SPEAKER_01 00:00:16-00:00:28]")
    srt = segments_to_srt(turns)
    assert "1\n00:00:03,000 --> 00:00:15,000" in srt
    assert "SPEAKER_01: ¿Qué medidas tiene?" in srt
