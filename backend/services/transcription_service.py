from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


def transcribe_video(
    source_path: Path,
    *,
    language: Optional[str] = None,
    model_name: str = "tiny",
    beam_size: int = 1,
    vad_filter: bool = True,
) -> dict[str, Any]:
    if not source_path.exists():
        raise FileNotFoundError(f"Video source file does not exist: {source_path}")

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # pragma: no cover - optional dependency path
        raise RuntimeError("faster-whisper is not installed in the current environment") from exc

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, info = model.transcribe(
        str(source_path),
        language=language or None,
        beam_size=max(1, beam_size),
        vad_filter=vad_filter,
        condition_on_previous_text=False,
    )

    normalized_segments: list[dict[str, Any]] = []
    text_parts: list[str] = []
    for seq_no, segment in enumerate(segments, start=1):
        text = (segment.text or "").strip()
        if not text:
            continue

        start_seconds = round(max(float(segment.start), 0.0), 3)
        end_seconds = round(max(float(segment.end), start_seconds + 0.1), 3)
        normalized_segments.append(
            {
                "seq_no": len(normalized_segments) + 1,
                "start_seconds": start_seconds,
                "end_seconds": end_seconds,
                "text": text,
            }
        )
        text_parts.append(text)

    transcript_text = "\n".join(text_parts).strip()
    if not normalized_segments or not transcript_text:
        raise RuntimeError("faster-whisper did not return usable transcript segments")

    language_probability = getattr(info, "language_probability", None)
    return {
        "mode": "faster_whisper",
        "model": model_name,
        "language": getattr(info, "language", language),
        "language_probability": (
            round(float(language_probability), 4) if language_probability is not None else None
        ),
        "text": transcript_text,
        "segments": normalized_segments,
    }
