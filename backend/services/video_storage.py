from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path

from ..database import DATA_DIR, VIDEO_DIR
from .video_metadata import resolve_ffmpeg_path


TS_VIDEO_SUFFIXES = {".ts", ".mts", ".m2ts"}


def _slugify(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._")
    return normalized or "video"


def _build_unique_video_path(folder: Path, stem: str, suffix: str) -> Path:
    candidate = folder / f"{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = folder / (
            f"{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{stem}_{counter}{suffix}"
        )
        counter += 1
    return candidate


def _remux_transport_stream_to_mp4(source_path: Path, target_path: Path) -> bool:
    ffmpeg_path = resolve_ffmpeg_path()
    if not ffmpeg_path:
        return False

    try:
        completed = subprocess.run(
            [
                ffmpeg_path,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-fflags",
                "+genpts",
                "-i",
                str(source_path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(target_path),
            ],
            capture_output=True,
            text=True,
        )
    except OSError:
        return False

    if completed.returncode == 0 and target_path.exists() and target_path.stat().st_size > 0:
        return True

    if target_path.exists():
        target_path.unlink()
    return False


def save_uploaded_video(file_bytes: bytes, filename: str) -> str:
    suffix = Path(filename).suffix.lower() or ".mp4"
    stem = _slugify(Path(filename).stem)
    folder = VIDEO_DIR / datetime.utcnow().strftime("%Y-%m")
    folder.mkdir(parents=True, exist_ok=True)

    candidate = _build_unique_video_path(folder, stem, suffix)
    candidate.write_bytes(file_bytes)

    if suffix in TS_VIDEO_SUFFIXES:
        remuxed_candidate = _build_unique_video_path(folder, stem, ".mp4")
        if _remux_transport_stream_to_mp4(candidate, remuxed_candidate):
            candidate.unlink()
            return str(remuxed_candidate.relative_to(DATA_DIR))

    return str(candidate.relative_to(DATA_DIR))


def resolve_data_path(relative_path: str) -> Path:
    return DATA_DIR / relative_path
