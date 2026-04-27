from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import BinaryIO, Optional


_CONTAINER_TYPES = {
    b"moov",
    b"trak",
    b"mdia",
    b"minf",
    b"stbl",
    b"edts",
    b"udta",
    b"dinf",
    b"meta",
}


def _read_atom_header(handle: BinaryIO, boundary: int):
    start = handle.tell()
    if start + 8 > boundary:
        return None

    raw_size = handle.read(4)
    atom_type = handle.read(4)
    if len(raw_size) != 4 or len(atom_type) != 4:
        return None

    size = int.from_bytes(raw_size, "big")
    header_size = 8
    if size == 1:
        extended = handle.read(8)
        if len(extended) != 8:
            return None
        size = int.from_bytes(extended, "big")
        header_size = 16
    elif size == 0:
        size = boundary - start

    if size < header_size:
        return None

    return atom_type, start + header_size, start + size


def _parse_mvhd_duration(handle: BinaryIO, payload_start: int, payload_end: int) -> Optional[float]:
    handle.seek(payload_start)
    payload = handle.read(min(payload_end - payload_start, 32))
    if len(payload) < 20:
        return None

    version = payload[0]
    if version == 1:
        if len(payload) < 32:
            return None
        timescale = int.from_bytes(payload[20:24], "big")
        duration = int.from_bytes(payload[24:32], "big")
    else:
        timescale = int.from_bytes(payload[12:16], "big")
        duration = int.from_bytes(payload[16:20], "big")

    if timescale <= 0 or duration <= 0:
        return None

    return duration / timescale


def _search_mp4_duration(handle: BinaryIO, start: int, end: int) -> Optional[float]:
    handle.seek(start)
    while handle.tell() < end:
        header = _read_atom_header(handle, end)
        if header is None:
            break

        atom_type, payload_start, payload_end = header
        if atom_type == b"mvhd":
            duration = _parse_mvhd_duration(handle, payload_start, payload_end)
            if duration is not None:
                return duration

        if atom_type in _CONTAINER_TYPES:
            child_start = payload_start
            if atom_type == b"meta":
                child_start += 4
            duration = _search_mp4_duration(handle, child_start, payload_end)
            if duration is not None:
                return duration

        handle.seek(payload_end)

    return None


def _resolve_bundled_ffmpeg() -> Optional[str]:
    try:
        import imageio_ffmpeg
    except Exception:  # pragma: no cover - optional dependency path
        return None

    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - optional dependency path
        return None


def resolve_ffmpeg_path() -> Optional[str]:
    return shutil.which("ffmpeg") or _resolve_bundled_ffmpeg()


def resolve_ffprobe_path() -> Optional[str]:
    return shutil.which("ffprobe")


def _probe_with_ffprobe(path: Path, ffprobe_path: str) -> Optional[dict[str, Optional[float]]]:
    try:
        completed = subprocess.run(
            [
                ffprobe_path,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_entries",
                "format=duration:stream=codec_type,width,height",
                str(path),
            ],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None

    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        return None

    streams = payload.get("streams") or []
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        {},
    )
    format_payload = payload.get("format") or {}

    duration_seconds: Optional[float] = None
    raw_duration = format_payload.get("duration")
    if raw_duration is not None:
        try:
            duration_seconds = float(raw_duration)
        except (TypeError, ValueError):
            duration_seconds = None

    width = video_stream.get("width")
    height = video_stream.get("height")
    return {
        "duration_seconds": duration_seconds,
        "width": int(width) if width else None,
        "height": int(height) if height else None,
        "probe_mode": "ffprobe",
    }


def _probe_with_ffmpeg(path: Path, ffmpeg_path: str) -> Optional[dict[str, Optional[float]]]:
    try:
        completed = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
        )
    except OSError:
        return None

    raw_output = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    if not raw_output:
        return None

    duration_seconds: Optional[float] = None
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", raw_output)
    if duration_match:
        hours, minutes, seconds = duration_match.groups()
        duration_seconds = (
            int(hours) * 3600
            + int(minutes) * 60
            + float(seconds)
        )

    width: Optional[int] = None
    height: Optional[int] = None
    resolution_match = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", raw_output, re.DOTALL)
    if resolution_match:
        width = int(resolution_match.group(1))
        height = int(resolution_match.group(2))

    return {
        "duration_seconds": duration_seconds,
        "width": width,
        "height": height,
        "probe_mode": "ffmpeg",
    }


def _probe_with_pyav(path: Path) -> Optional[dict[str, Optional[float]]]:
    try:
        import av
    except Exception:  # pragma: no cover - optional dependency path
        return None

    try:
        with av.open(str(path)) as container:
            video_stream = next(
                (stream for stream in container.streams if stream.type == "video"),
                None,
            )
            duration_seconds: Optional[float] = None
            if container.duration is not None:
                duration_seconds = float(container.duration / av.time_base)
            elif (
                video_stream is not None
                and video_stream.duration is not None
                and video_stream.time_base is not None
            ):
                duration_seconds = float(video_stream.duration * video_stream.time_base)

            return {
                "duration_seconds": duration_seconds,
                "width": int(video_stream.width) if video_stream is not None else None,
                "height": int(video_stream.height) if video_stream is not None else None,
                "probe_mode": "pyav",
            }
    except Exception:
        return None


def probe_video_metadata(path: Path) -> dict[str, Optional[float]]:
    metadata: dict[str, Optional[float]] = {
        "duration_seconds": None,
        "width": None,
        "height": None,
        "probe_mode": None,
    }

    ffprobe_path = resolve_ffprobe_path()
    if ffprobe_path:
        probed = _probe_with_ffprobe(path, ffprobe_path)
        if probed:
            metadata.update(probed)

    if metadata["duration_seconds"] is None:
        probed = _probe_with_pyav(path)
        if probed:
            metadata.update(
                {
                    "duration_seconds": metadata["duration_seconds"] or probed["duration_seconds"],
                    "width": metadata["width"] or probed["width"],
                    "height": metadata["height"] or probed["height"],
                    "probe_mode": metadata["probe_mode"] or probed["probe_mode"],
                }
            )

    if metadata["duration_seconds"] is None:
        ffmpeg_path = resolve_ffmpeg_path()
        if ffmpeg_path:
            probed = _probe_with_ffmpeg(path, ffmpeg_path)
            if probed:
                metadata.update(
                    {
                        "duration_seconds": metadata["duration_seconds"] or probed["duration_seconds"],
                        "width": metadata["width"] or probed["width"],
                        "height": metadata["height"] or probed["height"],
                        "probe_mode": metadata["probe_mode"] or probed["probe_mode"],
                    }
                )

    if metadata["duration_seconds"] is None and path.suffix.lower() in {".mp4", ".m4v", ".mov"}:
        try:
            with path.open("rb") as handle:
                file_size = path.stat().st_size
                metadata["duration_seconds"] = _search_mp4_duration(handle, 0, file_size)
                if metadata["duration_seconds"] is not None:
                    metadata["probe_mode"] = metadata["probe_mode"] or "mp4_container"
        except OSError:
            pass

    return metadata


def detect_video_duration(path: Path) -> Optional[float]:
    metadata = probe_video_metadata(path)
    duration_seconds = metadata.get("duration_seconds")
    return float(duration_seconds) if duration_seconds is not None else None
