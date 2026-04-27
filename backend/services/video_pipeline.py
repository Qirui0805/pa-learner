from __future__ import annotations

import asyncio
import html
import json
import re
import subprocess
from pathlib import Path
from statistics import median
from typing import Any, Dict, Iterable, Optional

import aiosqlite

from ..database import DATA_DIR, FRAME_DIR, TRANSCRIPT_DIR
from .llm_note_service import (
    DEFAULT_DEEPSEEK_REASONER_MODEL,
    DEFAULT_DEEPSEEK_TEXT_MODEL,
    DEFAULT_ZHIPU_TEXT_MODEL,
    DEFAULT_ZHIPU_VISION_MODEL,
    DeepSeekAPIError,
    LLMAPIError,
    ZhipuAPIError,
    critique_chapter_note_with_deepseek,
    critique_chapter_note_with_zhipu,
    generate_chapter_note_with_deepseek,
    generate_chapter_note_with_zhipu,
    generate_video_blueprint_with_deepseek,
    generate_video_blueprint_with_zhipu,
    generate_segment_note_with_deepseek,
    generate_segment_note_with_zhipu,
    refine_segment_note_with_zhipu_vision,
    resolve_deepseek_api_key,
    resolve_zhipu_api_key,
)
from .transcription_service import transcribe_video
from .video_metadata import resolve_ffmpeg_path

try:
    from rapidocr_onnxruntime import RapidOCR
except Exception:  # pragma: no cover - optional dependency in some environments
    RapidOCR = None

STATUS_FIELD_BY_JOB_TYPE = {
    "transcribe": "transcript_status",
    "segment": "segment_status",
    "summarize": "summary_status",
    "align_chart": "align_status",
}
JOB_PREPARING_MESSAGES = {
    "transcribe": "Preparing transcription",
    "segment": "Preparing segmentation",
    "extract_frames": "Preparing frame extraction",
    "summarize": "Preparing notebook generation",
    "align_chart": "Preparing chart alignment",
}
JOB_SUCCESS_MESSAGES = {
    "transcribe": "Transcript ready",
    "segment": "Segments ready",
    "extract_frames": "Frames ready",
    "summarize": "Notebook ready",
    "align_chart": "Chart links ready",
}

FALLBACK_LINK_REGION = {
    "x": 0.08,
    "y": 0.16,
    "w": 0.84,
    "h": 0.58,
}
BAR_NUMBER_MIN = 1
BAR_NUMBER_MAX = 400
OCR_BAR_SCORE_THRESHOLD = 0.95
OCR_BAR_MIN_Y_RATIO = 0.1
OCR_BAR_MAX_Y_RATIO = 0.55
OCR_BAR_MAX_BOX_HEIGHT_RATIO = 0.05
SUMMARY_PROVIDER_HEURISTIC = "heuristic"
SUMMARY_PROVIDER_ZHIPU = "zhipu"
SUMMARY_PROVIDER_DEEPSEEK = "deepseek"
SUMMARY_OUTPUT_LANGUAGE_DEFAULT = "zh"
SUMMARY_DEFAULT_VISION_SEGMENT_LIMIT = 12
_RAPID_OCR_ENGINE: Any = None
JOB_TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class JobCancelledError(RuntimeError):
    pass


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _decode_json_field(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return None


def _get_rapid_ocr_engine():
    global _RAPID_OCR_ENGINE
    if RapidOCR is None:
        return None
    if _RAPID_OCR_ENGINE is None:
        _RAPID_OCR_ENGINE = RapidOCR()
    return _RAPID_OCR_ENGINE


def _extract_bar_references(text: str) -> list[int]:
    cleaned = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if not cleaned:
        return []

    values: set[int] = set()

    for first, second in re.findall(
        r"(?:between\s+)?bar\s+(\d+)\s*(?:-|to|through|and)\s*bar\s+(\d+)",
        cleaned,
    ):
        start = int(first)
        end = int(second)
        if abs(end - start) <= 12:
            values.update(range(min(start, end), max(start, end) + 1))
        else:
            values.update({start, end})

    for chunk in re.findall(
        r"\bbars?\s+((?:\d+\s*(?:,|and|-|to|through)\s*)+\d+)",
        cleaned,
    ):
        numbers = [int(item) for item in re.findall(r"\d+", chunk)]
        if len(numbers) == 2 and re.search(r"-|to|through", chunk):
            start = numbers[0]
            end = numbers[1]
            if abs(end - start) <= 12:
                values.update(range(min(start, end), max(start, end) + 1))
                continue
        values.update(numbers)

    values.update(int(item) for item in re.findall(r"\bbar\s+(\d+)\b", cleaned))

    return sorted(value for value in values if BAR_NUMBER_MIN <= value <= BAR_NUMBER_MAX)


def _format_bar_references(bar_numbers: list[int]) -> Optional[str]:
    if not bar_numbers:
        return None

    chunks: list[str] = []
    start = bar_numbers[0]
    prev = bar_numbers[0]
    for value in bar_numbers[1:]:
        if value == prev + 1:
            prev = value
            continue
        chunks.append(f"{start}-{prev}" if start != prev else str(start))
        start = value
        prev = value
    chunks.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(chunks)


def _inject_bar_reference_into_detail(detail_markdown: str, transcript_text: str) -> str:
    bar_numbers = _extract_bar_references(transcript_text)
    if not bar_numbers:
        return detail_markdown

    bar_line = f"- 对应K线序号：{_format_bar_references(bar_numbers)}"
    existing_lines = [
        line
        for line in (detail_markdown or "").splitlines()
        if not re.match(r"^\s*-\s*对应K线序号[:：]", line)
    ]
    return "\n".join([bar_line, *existing_lines]) if existing_lines else bar_line


def _frame_capture_ratios(frames_per_segment: int) -> list[float]:
    preset_map = {
        1: [0.5],
        2: [0.18, 0.62],
        3: [0.14, 0.36, 0.68],
        4: [0.1, 0.22, 0.46, 0.72],
        5: [0.08, 0.18, 0.34, 0.54, 0.76],
    }
    return preset_map.get(frames_per_segment) or [
        (index + 1) / (frames_per_segment + 1)
        for index in range(frames_per_segment)
    ]


def _coerce_float(value: Any, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _extract_segment_transcript_items(segment: dict[str, Any]) -> list[dict[str, Any]]:
    transcript_payload = _decode_json_field(segment.get("transcript_json"))
    if not isinstance(transcript_payload, dict):
        return []
    items = transcript_payload.get("items")
    if not isinstance(items, list):
        return []

    normalized_items: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = _clean_sentence(str(item.get("text") or ""))
        if not text:
            continue
        start_seconds = _coerce_float(item.get("start_seconds"), float(segment.get("start_seconds") or 0.0))
        end_seconds = _coerce_float(item.get("end_seconds"), start_seconds)
        if end_seconds <= start_seconds:
            end_seconds = start_seconds + 0.8
        visual_score = _coerce_float(item.get("visual_score"), _score_visual_frame_text(text))
        normalized_items.append(
            {
                "text": text,
                "start_seconds": start_seconds,
                "end_seconds": end_seconds,
                "visual_score": visual_score,
            }
        )
    return normalized_items


def _select_frame_capture_plan(segment: dict[str, Any], frames_per_segment: int) -> list[dict[str, Any]]:
    segment_start = float(segment.get("start_seconds") or 0.0)
    segment_end = float(segment.get("end_seconds") or segment_start + 1.0)
    if segment_end <= segment_start:
        segment_end = segment_start + 1.0
    duration = max(segment_end - segment_start, 1.0)

    candidates: list[dict[str, Any]] = []
    for item in _extract_segment_transcript_items(segment):
        midpoint = max(segment_start, min((item["start_seconds"] + item["end_seconds"]) / 2.0, segment_end))
        candidates.append(
            {
                "time": round(midpoint, 3),
                "score": float(item["visual_score"]),
                "source": "transcript",
                "reason": _trim_text(item["text"], 140),
            }
        )

    default_candidates = [
        {
            "time": round(segment_start + duration * ratio, 3),
            "score": 0.05,
            "source": "default_ratio",
            "reason": "Default time-based frame sample",
        }
        for ratio in _frame_capture_ratios(max(frames_per_segment, 1))
    ]

    deduped: dict[float, dict[str, Any]] = {}
    for candidate in [*candidates, *default_candidates]:
        key = round(float(candidate["time"]), 2)
        current = deduped.get(key)
        if current is None or float(candidate["score"]) > float(current["score"]):
            deduped[key] = candidate

    min_spacing = max(1.2, duration / max(frames_per_segment * 2.5, 3))
    ranked_candidates = sorted(
        deduped.values(),
        key=lambda item: (-float(item["score"]), abs(float(item["time"]) - (segment_start + duration * 0.5))),
    )

    selected: list[dict[str, Any]] = []
    for candidate in ranked_candidates:
        if any(abs(float(candidate["time"]) - float(item["time"])) < min_spacing for item in selected):
            continue
        selected.append(candidate)
        if len(selected) >= frames_per_segment:
            break

    if len(selected) < frames_per_segment:
        for candidate in sorted(default_candidates, key=lambda item: float(item["time"])):
            if any(abs(float(candidate["time"]) - float(item["time"])) < 0.75 for item in selected):
                continue
            selected.append(candidate)
            if len(selected) >= frames_per_segment:
                break

    if not selected:
        selected = default_candidates[:frames_per_segment]

    primary_candidate = max(
        selected,
        key=lambda item: (float(item["score"]), -abs(float(item["time"]) - (segment_start + duration * 0.5))),
    )

    ordered = sorted(selected, key=lambda item: float(item["time"]))
    plans: list[dict[str, Any]] = []
    for index, candidate in enumerate(ordered, start=1):
        plans.append(
            {
                **candidate,
                "seq_no": index,
                "is_primary": candidate is primary_candidate,
            }
        )
    return plans


def _ocr_points_bounds(points: Any) -> Optional[tuple[float, float, float, float]]:
    if not isinstance(points, (list, tuple)) or not points:
        return None
    xs: list[float] = []
    ys: list[float] = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            continue
        xs.append(float(point[0]))
        ys.append(float(point[1]))
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _run_frame_ocr_sync(image_path: Path) -> Optional[dict[str, Any]]:
    engine = _get_rapid_ocr_engine()
    if engine is None or not image_path.exists():
        return None

    result, _ = engine(str(image_path))
    detections: list[dict[str, Any]] = []
    lines: list[str] = []

    for item in result or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        bounds = _ocr_points_bounds(item[0])
        if bounds is None:
            continue
        left, top, right, bottom = bounds
        text = str(item[1] or "").strip()
        score = float(item[2] or 0.0)
        detections.append(
            {
                "text": text,
                "score": round(score, 6),
                "left": round(left, 3),
                "top": round(top, 3),
                "right": round(right, 3),
                "bottom": round(bottom, 3),
                "center_x": round((left + right) / 2.0, 3),
                "center_y": round((top + bottom) / 2.0, 3),
            }
        )
        if text:
            lines.append(text)

    return {
        "engine": "rapidocr",
        "detections": detections,
        "text": "\n".join(lines),
    }


async def _get_or_create_frame_ocr(
    frame_row: dict[str, Any],
    db: aiosqlite.Connection,
) -> Optional[dict[str, Any]]:
    cached = _decode_json_field(frame_row.get("ocr_json"))
    if isinstance(cached, dict) and isinstance(cached.get("detections"), list):
        return cached

    image_path = DATA_DIR / (frame_row.get("image_path") or "")
    if not image_path.exists():
        return None

    ocr_payload = await asyncio.to_thread(_run_frame_ocr_sync, image_path)
    if not ocr_payload:
        return None

    await db.execute(
        "UPDATE segment_frames SET ocr_text=?, ocr_json=? WHERE id=?",
        (
            ocr_payload.get("text"),
            _json_dumps(ocr_payload),
            frame_row["id"],
        ),
    )
    frame_row["ocr_json"] = ocr_payload
    frame_row["ocr_text"] = ocr_payload.get("text")
    return ocr_payload


def _extract_visible_bar_candidates(
    ocr_payload: Optional[dict[str, Any]],
    *,
    frame_width: float,
    frame_height: float,
) -> list[dict[str, Any]]:
    detections = (ocr_payload or {}).get("detections")
    if not isinstance(detections, list):
        return []

    lower_y = frame_height * OCR_BAR_MIN_Y_RATIO
    upper_y = frame_height * OCR_BAR_MAX_Y_RATIO
    max_box_height = frame_height * OCR_BAR_MAX_BOX_HEIGHT_RATIO
    by_value: dict[int, dict[str, Any]] = {}

    for detection in detections:
        if not isinstance(detection, dict):
            continue
        text = str(detection.get("text") or "").strip()
        if not re.fullmatch(r"[0-9]{1,3}", text):
            continue
        value = int(text)
        if value < BAR_NUMBER_MIN or value > BAR_NUMBER_MAX:
            continue
        score = float(detection.get("score") or 0.0)
        if score < OCR_BAR_SCORE_THRESHOLD:
            continue

        left = float(detection.get("left") or 0.0)
        right = float(detection.get("right") or 0.0)
        top = float(detection.get("top") or 0.0)
        bottom = float(detection.get("bottom") or 0.0)
        center_x = float(detection.get("center_x") or 0.0)
        center_y = float(detection.get("center_y") or 0.0)

        if center_x <= 0 or center_x >= frame_width:
            continue
        if center_y < lower_y or center_y > upper_y:
            continue
        if bottom <= top or bottom - top > max_box_height:
            continue

        candidate = {
            "bar_no": value,
            "x": center_x,
            "y": center_y,
            "score": score,
        }
        existing = by_value.get(value)
        if existing is None or candidate["score"] > existing["score"]:
            by_value[value] = candidate

    return sorted(by_value.values(), key=lambda item: item["bar_no"])


def _estimate_bar_axis(candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if len(candidates) < 2:
        return None

    slopes: list[float] = []
    for index, left in enumerate(candidates):
        for right in candidates[index + 1 :]:
            delta_bar = right["bar_no"] - left["bar_no"]
            if delta_bar <= 0:
                continue
            slope = (right["x"] - left["x"]) / delta_bar
            if 4.0 <= slope <= 40.0:
                slopes.append(slope)

    if not slopes:
        return None

    px_per_bar = float(median(slopes))
    intercepts = [candidate["x"] - px_per_bar * candidate["bar_no"] for candidate in candidates]
    x_offset = float(median(intercepts))
    errors = [abs((x_offset + px_per_bar * candidate["bar_no"]) - candidate["x"]) for candidate in candidates]

    return {
        "px_per_bar": px_per_bar,
        "x_offset": x_offset,
        "min_bar": min(candidate["bar_no"] for candidate in candidates),
        "max_bar": max(candidate["bar_no"] for candidate in candidates),
        "fit_error_px": float(median(errors)) if errors else 0.0,
    }


def _infer_bar_region_from_candidates(
    target_bars: list[int],
    candidates: list[dict[str, Any]],
    *,
    frame_width: float,
) -> Optional[dict[str, Any]]:
    axis = _estimate_bar_axis(candidates)
    if axis is None or not target_bars:
        return None

    candidate_by_bar = {candidate["bar_no"]: candidate for candidate in candidates}
    min_target = min(target_bars)
    max_target = max(target_bars)
    extrapolation_bars = max(0, axis["min_bar"] - min_target) + max(0, max_target - axis["max_bar"])

    direct_hits = 0
    predicted_xs: list[float] = []
    matched_bars: list[int] = []
    for bar_no in target_bars:
        candidate = candidate_by_bar.get(bar_no)
        if candidate:
            direct_hits += 1
            matched_bars.append(bar_no)
            predicted_xs.append(candidate["x"])
        else:
            predicted_xs.append(axis["x_offset"] + axis["px_per_bar"] * bar_no)

    if not predicted_xs:
        return None

    bar_half_width = max(18.0, axis["px_per_bar"] * 0.8)
    left_px = min(predicted_xs) - bar_half_width
    right_px = max(predicted_xs) + bar_half_width

    if right_px <= 0 or left_px >= frame_width:
        return None
    if direct_hits == 0 and extrapolation_bars > 8:
        return None

    rect_x = max(0.0, min(left_px / frame_width, 1.0))
    rect_w = min(1.0 - rect_x, max((right_px - left_px) / frame_width, 0.035))

    return {
        "image_x": rect_x,
        "image_y": FALLBACK_LINK_REGION["y"],
        "image_w": rect_w,
        "image_h": FALLBACK_LINK_REGION["h"],
        "matched_bars": matched_bars,
        "visible_bars": [candidate["bar_no"] for candidate in candidates],
        "direct_hits": direct_hits,
        "extrapolation_bars": extrapolation_bars,
        "px_per_bar": round(axis["px_per_bar"], 3),
        "fit_error_px": round(axis["fit_error_px"], 3),
    }


def _pick_best_frame_alignment(
    frame_candidates: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    if not frame_candidates:
        return None

    return max(
        frame_candidates,
        key=lambda item: (
            item["alignment"]["direct_hits"],
            -item["alignment"]["extrapolation_bars"],
            -item["alignment"]["fit_error_px"],
            len(item["alignment"]["visible_bars"]),
            -item["frame"]["seq_no"],
        ),
    )


async def _get_video_row(video_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT * FROM videos WHERE id=?", (video_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise ValueError("Video not found")
    return row


async def _get_job_row(job_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)) as cur:
        return await cur.fetchone()


async def _raise_if_job_cancel_requested(job_id: int, db: aiosqlite.Connection):
    job_row = await _get_job_row(job_id, db)
    if not job_row:
        raise JobCancelledError("Processing job no longer exists")

    if job_row["status"] == "cancelled" or job_row["cancel_requested_at"]:
        raise JobCancelledError(job_row["status_message"] or "Stop requested by user")


async def cancel_processing_job(job_id: int, db: aiosqlite.Connection):
    job_row = await _get_job_row(job_id, db)
    if not job_row:
        raise ValueError("Job not found")

    job = dict(job_row)
    status = str(job.get("status") or "").strip().lower()
    if status in JOB_TERMINAL_STATUSES:
        return job_row

    status_message = "Stop requested by user"
    await db.execute(
        """
        UPDATE processing_jobs
        SET status='cancelling',
            status_message=?,
            cancel_requested_at=COALESCE(cancel_requested_at, datetime('now')),
            updated_at=datetime('now')
        WHERE id=?
        """,
        (status_message, job_id),
    )

    status_field = STATUS_FIELD_BY_JOB_TYPE.get(str(job.get("job_type") or ""))
    if status_field:
        await db.execute(
            f"UPDATE videos SET {status_field}='cancelling', updated_at=datetime('now') WHERE id=?",
            (int(job["video_id"]),),
        )
    else:
        await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (int(job["video_id"]),))

    await db.commit()
    updated_job_row = await _get_job_row(job_id, db)
    if not updated_job_row:
        raise ValueError("Job not found after cancellation request")
    return updated_job_row


def _consume_background_task_outcome(task: asyncio.Task[Any]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


def _consume_threadsafe_future_outcome(future) -> None:
    try:
        future.result()
    except Exception:
        pass


async def _await_cancelable_task(
    task: asyncio.Task[Any],
    *,
    job_id: Optional[int],
    db: Optional[aiosqlite.Connection],
    poll_interval_seconds: float = 0.25,
) -> Any:
    if job_id is None or db is None:
        return await task

    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=poll_interval_seconds)
            if task in done:
                return task.result()
            await _raise_if_job_cancel_requested(job_id, db)
    except JobCancelledError:
        task.add_done_callback(_consume_background_task_outcome)
        raise


async def _run_cancelable_thread_call(
    func,
    *args,
    job_id: Optional[int],
    db: Optional[aiosqlite.Connection],
    poll_interval_seconds: float = 0.25,
    **kwargs,
) -> Any:
    task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    return await _await_cancelable_task(
        task,
        job_id=job_id,
        db=db,
        poll_interval_seconds=poll_interval_seconds,
    )


async def _update_running_job_message_if_active(
    video_id: int,
    job_id: int,
    job_type: str,
    db: aiosqlite.Connection,
    *,
    progress: float,
    status_message: str,
) -> None:
    job_row = await _get_job_row(job_id, db)
    if not job_row:
        return
    status = str(job_row["status"] or "").strip().lower()
    if status != "running" or job_row["cancel_requested_at"]:
        return
    await _update_job_status(
        video_id,
        job_id,
        job_type,
        db,
        status="running",
        progress=max(0.0, min(progress, 0.99)),
        status_message=status_message,
    )


def _make_llm_retry_notifier(
    *,
    loop: asyncio.AbstractEventLoop,
    video_id: int,
    job_id: Optional[int],
    job_type: str,
    db: aiosqlite.Connection,
    progress: float,
    label: str,
    retry_stats: dict[str, int],
):
    if job_id is None:
        return None

    def _notify(next_attempt: int, total_attempts: int, error_message: str) -> None:
        retry_stats["count"] += 1
        future = asyncio.run_coroutine_threadsafe(
            _update_running_job_message_if_active(
                video_id,
                job_id,
                job_type,
                db,
                progress=progress,
                status_message=(
                    f"{label} · retry {next_attempt}/{total_attempts}: "
                    f"{_short_reason(error_message, 120)}"
                ),
            ),
            loop,
        )
        future.add_done_callback(_consume_threadsafe_future_outcome)

    return _notify


def _estimate_duration_from_text(text: str) -> float:
    text = text.strip()
    if not text:
        return 60.0
    return max(float(len(text)) / 12.0, 60.0)


def _split_text_chunks(text: str) -> list[str]:
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    paragraphs = [part.strip() for part in re.split(r"\n{2,}", cleaned) if part.strip()]
    if len(paragraphs) > 1:
        return paragraphs

    sentences = [
        part.strip()
        for part in re.split(r"(?<=[。！？!?；;])\s*|\n+", cleaned)
        if part.strip()
    ]
    if sentences:
        return sentences

    return [cleaned]


def _normalize_segment_times(
    texts: Iterable[str],
    duration_seconds: Optional[float],
) -> list[dict[str, Any]]:
    text_list = [text.strip() for text in texts if text and text.strip()]
    if not text_list:
        return []

    total_duration = duration_seconds if duration_seconds and duration_seconds > 0 else None
    if total_duration is None:
        total_duration = _estimate_duration_from_text("\n".join(text_list))

    span = total_duration / max(len(text_list), 1)
    segments: list[dict[str, Any]] = []
    for index, text in enumerate(text_list):
        start = round(index * span, 3)
        end = round((index + 1) * span, 3)
        segments.append(
            {
                "seq_no": index + 1,
                "start_seconds": start,
                "end_seconds": end,
                "text": text,
            }
        )
    return segments


def _normalize_transcript_json(
    payload: Any,
    duration_seconds: Optional[float],
) -> dict[str, Any]:
    if isinstance(payload, dict):
        raw_segments = payload.get("segments")
        if raw_segments is None and isinstance(payload.get("utterances"), list):
            raw_segments = payload.get("utterances")
        raw_text = payload.get("text")
    elif isinstance(payload, list):
        raw_segments = payload
        raw_text = None
    else:
        raise ValueError("transcript_json must be a list or object")

    if not raw_segments:
        if raw_text:
            return _normalize_transcript_text(raw_text, duration_seconds, "provided_json_text")
        raise ValueError("transcript_json does not contain usable transcript segments")

    candidate_items: list[dict[str, Any]] = []
    for index, item in enumerate(raw_segments, start=1):
        if isinstance(item, str):
            candidate_items.append({"seq_no": index, "text": item.strip()})
            continue
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("content") or item.get("utterance") or "").strip()
        candidate_items.append(
            {
                "seq_no": index,
                "text": text,
                "start_seconds": item.get("start_seconds", item.get("start")),
                "end_seconds": item.get("end_seconds", item.get("end")),
            }
        )

    texts = [item["text"] for item in candidate_items if item.get("text")]
    if not texts:
        raise ValueError("transcript_json segments do not contain text")

    has_all_timestamps = all(
        item.get("start_seconds") is not None and item.get("end_seconds") is not None
        for item in candidate_items
        if item.get("text")
    )

    if not has_all_timestamps:
        generated_segments = _normalize_segment_times(texts, duration_seconds)
        return {
            "mode": "provided_json",
            "text": raw_text or "\n".join(texts),
            "segments": generated_segments,
        }

    segments: list[dict[str, Any]] = []
    for index, item in enumerate(candidate_items, start=1):
        text = item.get("text")
        if not text:
            continue
        start = float(item["start_seconds"])
        end = float(item["end_seconds"])
        if end <= start:
            end = start + 1.0
        segments.append(
            {
                "seq_no": index,
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "text": text,
            }
        )

    return {
        "mode": "provided_json",
        "text": raw_text or "\n".join(texts),
        "segments": segments,
    }


def _normalize_transcript_text(
    text: str,
    duration_seconds: Optional[float],
    mode: str,
) -> dict[str, Any]:
    chunks = _split_text_chunks(text)
    segments = _normalize_segment_times(chunks or [text], duration_seconds)
    return {
        "mode": mode,
        "text": text.strip(),
        "segments": segments,
    }


def _short_reason(reason: Optional[str], limit: int = 140) -> Optional[str]:
    if not reason:
        return None
    cleaned = re.sub(r"\s+", " ", reason).strip()
    if not cleaned:
        return None
    return cleaned if len(cleaned) <= limit else f"{cleaned[:limit].rstrip()}..."


def _normalize_language_option(value: Any) -> Optional[str]:
    if value is None:
        return None

    if not isinstance(value, str):
        value = str(value)

    normalized = value.strip().lower()
    if not normalized or normalized in {"auto", "detect", "default", "null", "none"}:
        return None
    return normalized


def _build_fallback_transcript(video: dict[str, Any], reason: Optional[str] = None) -> dict[str, Any]:
    title = video.get("title") or "Untitled video"
    duration_seconds = video.get("duration_seconds")
    if not duration_seconds or duration_seconds <= 0:
        duration_seconds = 60.0

    text = (
        "[Fallback transcript] 当前环境暂未成功完成真实语音转写。"
        f"你仍可提供 transcript_text 或 transcript_json 以提升课程笔记质量。"
        f" 视频标题：{title}"
    )
    short_reason = _short_reason(reason)
    if short_reason:
        text = f"{text} 原因：{short_reason}"
    return {
        "mode": "fallback",
        "text": text,
        "segments": [
            {
                "seq_no": 1,
                "start_seconds": 0.0,
                "end_seconds": round(float(duration_seconds), 3),
                "text": text,
            }
        ],
    }


EN_STOPWORDS = {
    "a",
    "about",
    "after",
    "all",
    "also",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "because",
    "been",
    "before",
    "being",
    "between",
    "both",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "doing",
    "done",
    "for",
    "from",
    "get",
    "go",
    "going",
    "had",
    "has",
    "have",
    "he",
    "her",
    "here",
    "hers",
    "him",
    "his",
    "how",
    "i",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "just",
    "kind",
    "know",
    "let",
    "lets",
    "like",
    "lot",
    "make",
    "maybe",
    "more",
    "most",
    "much",
    "my",
    "new",
    "not",
    "now",
    "of",
    "okay",
    "ok",
    "on",
    "one",
    "or",
    "other",
    "our",
    "out",
    "over",
    "really",
    "right",
    "same",
    "see",
    "she",
    "so",
    "some",
    "sort",
    "still",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "thing",
    "things",
    "this",
    "those",
    "through",
    "to",
    "too",
    "up",
    "very",
    "want",
    "was",
    "we",
    "well",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "with",
    "would",
    "you",
    "your",
}
TITLE_CUES = (
    "breakout",
    "inside bar",
    "outside bar",
    "trend",
    "range",
    "chart",
    "indicator",
    "filter",
    "time frame",
    "session",
    "close",
    "probability",
    "stop order",
    "limit order",
    "moving average",
    "midpoint",
    "opening range",
    "reset",
    "basics",
    "new members",
    "catch up",
    "wedge",
    "pullback",
    "double bottom",
    "signal bar",
    "magnet",
    "gap update",
)
SUMMARY_CUES = (
    "because",
    "definition",
    "example",
    "means",
    "important",
    "point",
    "structure",
    "chart",
    "breakout",
    "stop order",
    "limit order",
    "moving average",
    "opening range",
    "filter",
    "detect",
)
RULE_CUES = (
    "should",
    "need to",
    "needs to",
    "have to",
    "has to",
    "wait",
    "confirm",
    "buy",
    "sell",
    "entry",
    "enter",
    "stop order",
    "limit order",
    "above",
    "below",
    "close",
    "high probability",
    "low probability",
    "detect",
    "filter",
    "painted",
    "designed to show",
    "acceptable",
)
RISK_CUES = (
    "failed",
    "failure",
    "low probability",
    "not ideal",
    "bad",
    "weak",
    "trap",
    "avoid",
    "late",
    "not good",
    "not a good",
    "danger",
    "warning",
    "wrong",
    "back to",
    "back into",
    "not a swing",
    "close of the markets",
    "end of the day",
    "tricky",
    "late",
)
EXAMPLE_CUES = (
    "for example",
    "for instance",
    "between bar",
    "this bar",
    "that bar",
    "here",
    "example",
)
CHAPTER_BOUNDARY_PATTERNS = (
    re.compile(r"^(?:now|so now|right now|next|moving on)\b", flags=re.IGNORECASE),
    re.compile(r"^(?:let['’]s|we['’]re going to|i['’]m going to)\s+(?:talk|start|look|focus|move)\b", flags=re.IGNORECASE),
    re.compile(r"^(?:the first|the next|another|one of the|the opposite)\b", flags=re.IGNORECASE),
    re.compile(r"\b(?:come back to|talk about|focus on|start talking about|switch to|move to)\b", flags=re.IGNORECASE),
)
VISUAL_FRAME_TERMS = (
    "bar",
    "bars",
    "chart",
    "breakout",
    "inside bar",
    "outside bar",
    "signal bar",
    "trend",
    "range",
    "wedge",
    "moving average",
    "double bottom",
    "double top",
    "magnet",
    "opening range",
)
DETAIL_POINT_LABELS = (
    "定义",
    "为什么重要",
    "如何识别",
    "如何交易",
    "图上例子",
    "风险/失效",
)
TOPIC_GENERIC_TOKENS = {
    "bar",
    "bars",
    "chart",
    "charts",
    "video",
    "segment",
    "price",
    "action",
    "example",
    "examples",
    "thing",
    "things",
    "market",
    "trading",
}
TITLE_FILLER_PATTERNS = (
    r"^(?:okay|ok|all right|right|so|and|but|now|well)\b[\s,:-]*",
    r"^(?:for example|for instance)\b[\s,:-]*",
    r"^(?:here(?:'s| is) a chart|let'?s use this chart(?: for instance)?)\b[\s,:-]*",
    r"^one of the things that the bar can do(?:,\s*for example)?[\s,:-]*",
)
LEADING_DISCOURSE_PATTERNS = (
    r"^(?:and|but|so|now|well|anyway|okay|ok|all right)\b[\s,:-]*",
    r"^(?:for example|for instance)\b[\s,:-]*",
    r"^(?:here,?\s*and\s*let\s+me\s+make\s+this\s+bigger)\b[\s,:-]*",
)
TITLE_STOPWORDS = {
    "a",
    "an",
    "and",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "into",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
}
ACTION_LEAD_WORDS = {
    "produce",
    "reset",
    "split",
    "detect",
    "paint",
    "create",
    "show",
    "use",
    "ask",
    "explain",
    "talk",
    "mark",
}
WEAK_TITLE_OPENERS = {
    "painted",
    "closing",
    "ask",
    "much",
    "all",
    "because",
    "if",
    "there",
    "here",
}
BAD_TITLE_PATTERNS = (
    re.compile(r"^bar\s+\d+\b", flags=re.IGNORECASE),
    re.compile(r"\bi think it is right\b", flags=re.IGNORECASE),
    re.compile(r"^much we get to\b", flags=re.IGNORECASE),
)
TRAILING_INCOMPLETE_PATTERN = re.compile(
    r"(?:\b(?:and|or|but|because|so|that|which|to|of|for|with|the|a|an)\b[\s,;:.-]*)+$",
    flags=re.IGNORECASE,
)


def _clean_sentence(sentence: str) -> str:
    cleaned = re.sub(r"\s+", " ", (sentence or "").strip())
    return cleaned.strip(" -")


def _contains_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", text or ""))


def _trim_text(text: str, limit: int) -> str:
    cleaned = _clean_sentence(text)
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit].rstrip()}..."


def _merge_transcript_lines(text: str) -> list[str]:
    raw_lines = [
        _clean_sentence(line)
        for line in (text or "").replace("\r\n", "\n").split("\n")
        if _clean_sentence(line)
    ]
    if not raw_lines:
        return []

    merged: list[str] = []
    buffer = raw_lines[0]
    for line in raw_lines[1:]:
        if re.search(r"[.?!;。！？；:]$", buffer):
            merged.append(buffer)
            buffer = line
            continue

        if (
            len(buffer) >= 120
            and line[:1].isupper()
            and not re.search(
                r"\b(?:and|or|but|because|so|to|of|the|a|an|for|with|if|when|then)$",
                buffer.lower(),
            )
        ):
            merged.append(buffer)
            buffer = line
            continue

        buffer = f"{buffer} {line}"

    if buffer:
        merged.append(buffer)
    return merged


def _extract_meaningful_sentences(text: str) -> list[str]:
    cleaned = (text or "").replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    parts: list[str] = []
    for chunk in _merge_transcript_lines(cleaned):
        split_parts = [
            _clean_sentence(part)
            for part in re.split(r"(?<=[\.\?!;。！？；])\s+", chunk)
            if _clean_sentence(part)
        ]
        parts.extend(split_parts or [chunk])

    if len(parts) <= 1:
        parts = [_clean_sentence(part) for part in _split_text_chunks(cleaned) if _clean_sentence(part)]

    unique_sentences: list[str] = []
    seen: set[str] = set()
    for sentence in parts:
        word_count = len(re.findall(r"[A-Za-z0-9\u3400-\u9fff]+", sentence))
        if len(sentence) < 12 or word_count < 4:
            continue
        lowered = sentence.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        unique_sentences.append(sentence)
    return unique_sentences


def _topic_terms(text: str, *, limit: int = 10) -> list[str]:
    frequencies: dict[str, int] = {}
    for token in _tokenize_content_words(text):
        if token in TOPIC_GENERIC_TOKENS:
            continue
        if token.isdigit():
            continue
        if not _contains_cjk(token) and len(token) < 4:
            continue
        frequencies[token] = frequencies.get(token, 0) + 1
    return [
        token
        for token, _ in sorted(frequencies.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    ][:limit]


def _topic_overlap_ratio(left: str, right: str) -> float:
    left_terms = set(_topic_terms(left))
    right_terms = set(_topic_terms(right))
    if not left_terms or not right_terms:
        return 0.0
    return len(left_terms & right_terms) / float(len(left_terms | right_terms))


def _looks_like_chapter_transition(text: str) -> bool:
    cleaned = _clean_sentence(text)
    if not cleaned:
        return False
    return any(pattern.search(cleaned) for pattern in CHAPTER_BOUNDARY_PATTERNS)


def _infer_segment_key_topic(title: str, text: str) -> str:
    lowered = f"{title} {text}".lower()
    matched_cues = [
        cue for cue in sorted(TITLE_CUES, key=len, reverse=True)
        if cue in lowered and cue not in {"chart", "filter"}
    ]
    if matched_cues:
        return _trim_text(_format_title_case(matched_cues[0]), 72)

    focus_text = _build_focus_text(_extract_meaningful_sentences(text), title)
    if focus_text:
        return _trim_text(focus_text, 72)
    return _trim_text(title or "Chapter", 72)


def _score_visual_frame_text(text: str) -> float:
    lowered = _clean_sentence(text).lower()
    if not lowered:
        return 0.0

    score = 0.0
    bar_refs = _extract_bar_references(lowered)
    if bar_refs:
        score += 4.0 + min(len(bar_refs), 4) * 0.6
    score += sum(1.4 for term in VISUAL_FRAME_TERMS if term in lowered)
    score += sum(1.1 for cue in EXAMPLE_CUES if cue in lowered)
    score += sum(0.6 for cue in RULE_CUES if cue in lowered)
    if any(token in lowered for token in ("look at", "on this chart", "here is", "this bar", "that bar")):
        score += 1.5
    return round(min(score, 12.0), 2)


def _strip_discourse_openers(text: str) -> str:
    cleaned = _clean_sentence(text)
    previous = None
    while cleaned and cleaned != previous:
        previous = cleaned
        for pattern in LEADING_DISCOURSE_PATTERNS:
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
        cleaned = _clean_sentence(cleaned)
    return cleaned


def _strip_trailing_incomplete(text: str) -> str:
    cleaned = _clean_sentence(text)
    previous = None
    while cleaned and cleaned != previous:
        previous = cleaned
        cleaned = TRAILING_INCOMPLETE_PATTERN.sub("", cleaned).strip(" ,;:-")
    return cleaned


def _ensure_terminal_punctuation(text: str) -> str:
    cleaned = _clean_sentence(text)
    if not cleaned:
        return cleaned
    if cleaned[-1] in ".!?。！？":
        return cleaned
    return f"{cleaned}."


def _starts_like_action_clause(text: str) -> bool:
    match = re.match(r"([A-Za-z']+)", _clean_sentence(text))
    if not match:
        return False
    return match.group(1).lower() in ACTION_LEAD_WORDS


def _starts_like_weak_title(text: str) -> bool:
    match = re.match(r"([A-Za-z']+)", _clean_sentence(text))
    if not match:
        return False
    return match.group(1).lower() in WEAK_TITLE_OPENERS


def _sentence_to_note_text(
    sentence: str,
    *,
    limit: int,
    prefer_clause: bool = False,
    drop_chart_context: bool = False,
) -> str:
    cleaned = _strip_discourse_openers(sentence)
    if prefer_clause:
        clause = _extract_focus_clause(cleaned)
        clause = re.sub(r"^(?:is to|are to|to)\s+", "", clause, flags=re.IGNORECASE)
        clause = _strip_discourse_openers(clause)
        if 10 <= len(clause) <= len(cleaned):
            cleaned = clause

    if drop_chart_context:
        cleaned = re.sub(r"\b(?:on|in)\s+this\s+chart\b", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(?:for example|for instance)\b", "", cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"\s+,", ",", cleaned)
    cleaned = re.sub(r"\s+([.;:!?])", r"\1", cleaned)
    cleaned = _strip_trailing_incomplete(cleaned)
    cleaned = cleaned.strip(" ,;:-")
    if not cleaned:
        return ""
    if cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return _trim_text(cleaned, limit)


def _format_title_case(text: str) -> str:
    pieces = re.split(r"(\s+|[-/])", _clean_sentence(text))
    formatted: list[str] = []
    first_word = True
    for piece in pieces:
        if not piece or re.fullmatch(r"\s+|[-/]", piece):
            formatted.append(piece)
            continue
        if not re.search(r"[A-Za-z]", piece):
            formatted.append(piece)
            continue

        lowered = piece.lower()
        if piece.isupper() and len(piece) <= 4:
            formatted.append(piece)
        elif not first_word and lowered in TITLE_STOPWORDS:
            formatted.append(lowered)
        else:
            formatted.append(lowered.capitalize())
        first_word = False
    return "".join(formatted).strip()


def _pick_first_distinct_sentence(
    sentences: list[str],
    *,
    cue_words: Iterable[str] = (),
    exclude: Iterable[str] = (),
    require_bar_reference: bool = False,
    require_cue_match: bool = False,
) -> Optional[str]:
    excluded = {_clean_sentence(item).lower() for item in exclude if item}
    normalized_cues = tuple(cue.lower() for cue in cue_words)
    candidates = [
        sentence
        for sentence in sentences
        if _clean_sentence(sentence).lower() not in excluded
        and (not require_bar_reference or bool(_extract_bar_references(sentence)))
    ]
    if not candidates:
        return None

    if require_cue_match and normalized_cues:
        cue_matched = [
            sentence for sentence in candidates if any(cue in sentence.lower() for cue in normalized_cues)
        ]
        if not cue_matched:
            return None
        candidates = cue_matched

    selected = _select_focus_sentences(candidates, limit=1, cue_words=cue_words)
    return selected[0] if selected else candidates[0]


def _pick_focus_sentence(sentences: list[str]) -> Optional[str]:
    return _pick_first_distinct_sentence(sentences, cue_words=TITLE_CUES + SUMMARY_CUES)


def _build_focus_text(sentences: list[str], fallback_title: str) -> str:
    focus_sentence = _pick_focus_sentence(sentences)
    if not focus_sentence:
        return fallback_title

    focus_text = _sentence_to_note_text(
        focus_sentence,
        limit=140,
        prefer_clause=True,
        drop_chart_context=True,
    )
    return focus_text or fallback_title


def _tokenize_content_words(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z'-]{1,}|[\u3400-\u9fff]{1,}", (text or "").lower())
    return [token for token in tokens if token not in EN_STOPWORDS]


def _build_content_frequency(sentences: list[str]) -> dict[str, int]:
    frequencies: dict[str, int] = {}
    for sentence in sentences:
        for token in set(_tokenize_content_words(sentence)):
            frequencies[token] = frequencies.get(token, 0) + 1
    return frequencies


def _sentence_salience(sentence: str, frequencies: dict[str, int]) -> float:
    tokens = set(_tokenize_content_words(sentence))
    if not tokens:
        return 0.0
    return float(sum(frequencies.get(token, 0) for token in tokens)) / max(len(tokens), 1)


def _select_focus_sentences(
    sentences: list[str],
    *,
    limit: int,
    cue_words: Iterable[str] = (),
    preserve_order: bool = True,
) -> list[str]:
    if not sentences:
        return []

    frequencies = _build_content_frequency(sentences)
    scored: list[tuple[float, int, str]] = []
    lowered_cues = tuple(cue.lower() for cue in cue_words)
    for index, sentence in enumerate(sentences):
        lowered = sentence.lower()
        cue_hits = sum(1 for cue in lowered_cues if cue in lowered)
        position_bonus = max(0.0, 1.3 - index * 0.1)
        length_bonus = min(len(sentence), 160) / 160.0
        digit_penalty = 0.35 if len(re.findall(r"\b\d+\b", sentence)) > 6 else 0.0
        score = (
            _sentence_salience(sentence, frequencies)
            + cue_hits * 3.2
            + position_bonus
            + length_bonus
            - digit_penalty
        )
        scored.append((score, index, sentence))

    selected = sorted(scored, key=lambda item: (-item[0], item[1]))[:limit]
    if not preserve_order:
        return [sentence for _, _, sentence in selected]
    return [sentence for _, _, sentence in sorted(selected, key=lambda item: item[1])]


def _strip_title_fillers(sentence: str) -> str:
    cleaned = _clean_sentence(sentence)
    for pattern in TITLE_FILLER_PATTERNS:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    return _clean_sentence(cleaned)


def _extract_focus_clause(sentence: str) -> str:
    cleaned = _strip_title_fillers(sentence)
    patterns = (
        r"\b(?:is to|are to)\s+([^.;!?]+)",
        r"\b(?:means|mean|showing|explaining|describing|demonstrating)\s+([^.;!?]+)",
        r"\b(?:is|are)\s+([^.;!?]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, cleaned, flags=re.IGNORECASE)
        if not match:
            continue
        clause = _clean_sentence(match.group(1))
        if 8 <= len(clause) <= 96:
            return clause

    clause = re.split(r"[;:。！？!?]", cleaned, maxsplit=1)[0].strip()
    if len(clause) > 88:
        clause = clause[:88].rsplit(" ", 1)[0].strip() or clause[:88].strip()
    return _clean_sentence(clause)


def _make_segment_title(text: str, seq_no: int) -> str:
    cleaned = _clean_sentence(text)
    if not cleaned:
        return f"Segment {seq_no}"

    sentences = _extract_meaningful_sentences(cleaned)
    title_sentences = sentences[: min(len(sentences), 6)]
    filtered_title_sentences = [
        sentence for sentence in title_sentences if len(re.findall(r"\b\d+\b", sentence)) <= 2
    ]
    title_source_sentences = filtered_title_sentences or title_sentences
    candidates = _select_focus_sentences(
        title_source_sentences,
        limit=3,
        cue_words=TITLE_CUES,
        preserve_order=False,
    ) or title_source_sentences[:3]
    title = ""
    for candidate in candidates:
        clause_title = _sentence_to_note_text(
            candidate,
            limit=84,
            prefer_clause=True,
            drop_chart_context=True,
        )
        sentence_title = _sentence_to_note_text(
            candidate,
            limit=84,
            prefer_clause=False,
            drop_chart_context=True,
        )
        title_options = (sentence_title, clause_title) if _starts_like_weak_title(clause_title) else (clause_title, sentence_title)
        for raw_title in title_options:
            raw_title = re.sub(r"^(?:i['’]m going to|we['’]re going to)\s+", "", raw_title, flags=re.IGNORECASE)
            raw_title = re.sub(
                r"^produce\s+a\s+breakout\b",
                "breakout",
                raw_title,
                flags=re.IGNORECASE,
            )
            raw_title = raw_title.strip(" .,:;-")
            if len(raw_title) < 8:
                continue
            if any(pattern.search(raw_title) for pattern in BAD_TITLE_PATTERNS):
                continue
            title = _format_title_case(_trim_text(raw_title, 72))
            if title:
                break
        if title:
            break

    return title if title else f"Segment {seq_no}"


def _summarize_text(text: str, fallback_title: str) -> str:
    cleaned = _clean_sentence(text)
    if not cleaned:
        return f"{fallback_title} 的核心内容待补充。"

    sentences = _extract_meaningful_sentences(cleaned)
    if not sentences:
        return f"{fallback_title} 的核心内容待补充。"

    parts: list[str] = []
    focus_sentence = _pick_focus_sentence(sentences)
    focus_text = _build_focus_text(sentences, fallback_title)
    if focus_text:
        lead_text = focus_text
        if (
            fallback_title
            and not fallback_title.startswith("Segment ")
            and (_starts_like_action_clause(focus_text) or fallback_title.lower() in focus_text.lower())
        ):
            lead_text = fallback_title
        parts.append(_ensure_terminal_punctuation(lead_text))

    example_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=EXAMPLE_CUES + SUMMARY_CUES,
        exclude=[focus_sentence or ""],
        require_bar_reference=True,
        require_cue_match=True,
    ) or _pick_first_distinct_sentence(
        sentences,
        cue_words=EXAMPLE_CUES,
        exclude=[focus_sentence or ""],
        require_bar_reference=True,
    ) or _pick_first_distinct_sentence(
        sentences,
        cue_words=RULE_CUES,
        exclude=[focus_sentence or ""],
        require_cue_match=True,
    ) or _pick_first_distinct_sentence(
        sentences,
        cue_words=RISK_CUES,
        exclude=[focus_sentence or ""],
        require_cue_match=True,
    )
    if example_sentence:
        example_text = _sentence_to_note_text(example_sentence, limit=140)
        if example_text and example_text.lower() not in {part.lower().rstrip(".") for part in parts}:
            parts.append(_ensure_terminal_punctuation(example_text))

    summary = " ".join(parts) if parts else fallback_title
    bar_refs = _format_bar_references(_extract_bar_references(cleaned))
    if bar_refs and "bars:" not in summary.lower():
        summary = f"{summary} Bars: {bar_refs}."
    return _trim_text(summary, 220)


def _build_markdown_detail(text: str) -> str:
    cleaned = _clean_sentence(text)
    sentences = _extract_meaningful_sentences(cleaned)
    if not sentences:
        return _inject_bar_reference_into_detail("暂无详细转写内容。", cleaned)

    definition_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=("definition", "means", "is when", "call this", "concept"),
    ) or _pick_focus_sentence(sentences)
    importance_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=("important", "because", "central concept", "primary focus", "responsible"),
        exclude=[definition_sentence or ""],
        require_cue_match=True,
    )
    recognition_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=("detect", "identify", "recognize", "above", "below", "inside bar", "outside bar", "breakout"),
        exclude=[definition_sentence or "", importance_sentence or ""],
    )
    execution_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=RULE_CUES,
        exclude=[definition_sentence or "", importance_sentence or "", recognition_sentence or ""],
        require_cue_match=True,
    )
    example_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=EXAMPLE_CUES,
        exclude=[
            definition_sentence or "",
            importance_sentence or "",
            recognition_sentence or "",
            execution_sentence or "",
        ],
        require_bar_reference=True,
        require_cue_match=True,
    )
    rule_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=RULE_CUES,
        exclude=[
            definition_sentence or "",
            importance_sentence or "",
            recognition_sentence or "",
            execution_sentence or "",
            example_sentence or "",
        ],
        require_cue_match=True,
    )
    risk_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=RISK_CUES,
        exclude=[
            definition_sentence or "",
            importance_sentence or "",
            recognition_sentence or "",
            execution_sentence or "",
            example_sentence or "",
            rule_sentence or "",
        ],
        require_cue_match=True,
    )

    bullet_specs = (
        ("定义", definition_sentence, True),
        ("为什么重要", importance_sentence, True),
        ("如何识别", recognition_sentence, False),
        ("如何交易", execution_sentence or rule_sentence, False),
        ("图上例子", example_sentence, False),
        ("风险/失效", risk_sentence, False),
    )
    bullets: list[str] = []
    seen: set[str] = set()
    for label, sentence, prefer_clause in bullet_specs:
        if not sentence:
            continue
        bullet_text = _sentence_to_note_text(sentence, limit=220, prefer_clause=prefer_clause)
        lowered = bullet_text.lower()
        if not bullet_text or lowered in seen:
            continue
        seen.add(lowered)
        bullets.append(f"- {label}：{bullet_text}")
        if len(bullets) >= 6:
            break

    if not bullets:
        fallback_sentences = _select_focus_sentences(sentences, limit=3, cue_words=SUMMARY_CUES) or sentences[:3]
        bullets = [
            f"- {_format_structured_detail_point(_sentence_to_note_text(sentence, limit=220), index=index)}"
            for index, sentence in enumerate(fallback_sentences)
            if _sentence_to_note_text(sentence, limit=220)
        ]

    return _inject_bar_reference_into_detail("\n".join(bullets), cleaned)


def _build_trading_rule(text: str) -> str:
    cleaned = _clean_sentence(text)
    sentences = _extract_meaningful_sentences(cleaned)
    rule_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=RULE_CUES,
        require_cue_match=True,
    )
    if rule_sentence:
        return _sentence_to_note_text(rule_sentence, limit=220)

    focus_text = _build_focus_text(sentences, "")
    if focus_text:
        return _trim_text(f"No direct trading instruction appears here; the segment is explaining {focus_text.lower()}.", 220)
    return "No direct trading instruction appears in this excerpt."


def _build_risk_warning(text: str) -> str:
    cleaned = _clean_sentence(text)
    sentences = _extract_meaningful_sentences(cleaned)
    risk_sentence = _pick_first_distinct_sentence(
        sentences,
        cue_words=RISK_CUES,
        require_cue_match=True,
    )
    if risk_sentence:
        return _sentence_to_note_text(risk_sentence, limit=220)
    return "No explicit risk warning appears in this excerpt."


def _build_teacher_intent(title: str, text: str = "") -> str:
    cleaned = _clean_sentence(text)
    sentences = _extract_meaningful_sentences(cleaned)
    focus_text = _build_focus_text(sentences, title)
    if not focus_text:
        return f"Explains {title.lower()}."

    bar_refs = _format_bar_references(_extract_bar_references(cleaned))
    if bar_refs:
        return _trim_text(f"Uses bars {bar_refs} to walk through this setup on the chart: {focus_text.lower()}.", 180)
    return _trim_text(f"Explains the chart logic behind {focus_text.lower()}.", 180)


def _normalize_summary_provider(value: Any) -> str:
    if value is None:
        return SUMMARY_PROVIDER_HEURISTIC
    normalized = str(value).strip().lower()
    if not normalized:
        return SUMMARY_PROVIDER_HEURISTIC
    if normalized in {"heuristic"}:
        return SUMMARY_PROVIDER_HEURISTIC
    if normalized in {"glm-4.7-flash", "glm-4.7", "glm"}:
        return SUMMARY_PROVIDER_ZHIPU
    if normalized in {"zhipu", "bigmodel", "glm-4.7-flash+glm-4.6v-flash"}:
        return SUMMARY_PROVIDER_ZHIPU
    if normalized in {
        "deepseek",
        "deepseek-chat",
        "deepseek-reasoner",
        "deepseek-v3",
        "deepseek-r1",
        "deepseek-v4-flash",
        "deepseek-v4-pro",
    }:
        return SUMMARY_PROVIDER_DEEPSEEK
    if normalized in {"auto"}:
        return "auto"
    raise ValueError(f"Unsupported summary provider or model hint: {value}")


def _normalize_summary_output_language(value: Any) -> str:
    if value is None:
        return SUMMARY_OUTPUT_LANGUAGE_DEFAULT
    normalized = str(value).strip().lower()
    if normalized in {"zh", "zh-cn", "cn", "chinese"}:
        return "zh"
    if normalized in {"en", "en-us", "english"}:
        return "en"
    return SUMMARY_OUTPUT_LANGUAGE_DEFAULT


def _normalize_summary_options(options: dict[str, Any]) -> dict[str, Any]:
    provider_hint = options.get("summary_provider")
    if provider_hint is None and options.get("summary_model"):
        provider_hint = options.get("summary_model")

    requested_provider = _normalize_summary_provider(provider_hint)
    zhipu_api_key = resolve_zhipu_api_key()
    deepseek_api_key = resolve_deepseek_api_key()
    provider_resolution_error = None
    if requested_provider == "auto":
        if zhipu_api_key:
            provider = SUMMARY_PROVIDER_ZHIPU
        elif deepseek_api_key:
            provider = SUMMARY_PROVIDER_DEEPSEEK
        else:
            provider = SUMMARY_PROVIDER_HEURISTIC
            provider_resolution_error = (
                "Summarize step is configured to use auto LLM selection, "
                "but no Zhipu or DeepSeek API key was found."
            )
    else:
        provider = requested_provider
    default_summary_model = (
        DEFAULT_ZHIPU_TEXT_MODEL
        if provider == SUMMARY_PROVIDER_ZHIPU
        else DEFAULT_DEEPSEEK_REASONER_MODEL
        if provider == SUMMARY_PROVIDER_DEEPSEEK
        else DEFAULT_ZHIPU_TEXT_MODEL
    )

    return {
        "provider": provider,
        "requested_provider": requested_provider,
        "provider_resolution_error": provider_resolution_error,
        "api_key": (
            zhipu_api_key
            if provider == SUMMARY_PROVIDER_ZHIPU
            else deepseek_api_key
            if provider == SUMMARY_PROVIDER_DEEPSEEK
            else None
        ),
        "summary_model": str(options.get("summary_model") or default_summary_model).strip() or default_summary_model,
        "vision_model": str(options.get("summary_vision_model") or DEFAULT_ZHIPU_VISION_MODEL).strip() or DEFAULT_ZHIPU_VISION_MODEL,
        "enable_vision_refinement": provider == SUMMARY_PROVIDER_ZHIPU and bool(options.get("enable_vision_refinement", False)),
        "output_language": _normalize_summary_output_language(options.get("summary_output_language")),
        "max_vision_segments": max(0, int(options.get("max_vision_segments", SUMMARY_DEFAULT_VISION_SEGMENT_LIMIT))),
    }


def _raise_llm_step_error(step_name: str, error: LLMAPIError) -> None:
    raise type(error)(
        f"{step_name}: {error}",
        status_code=getattr(error, "status_code", None),
        retryable=bool(getattr(error, "retryable", False)),
    ) from error


CHAPTER_POINT_TYPE_BY_LABEL = {
    "定义": "definition",
    "本质": "definition",
    "为什么重要": "importance",
    "重要性": "importance",
    "如何识别": "recognition",
    "识别方法": "recognition",
    "图上例子": "example",
    "图上证据": "example",
    "例子": "example",
    "如何交易": "execution",
    "交易方法": "execution",
    "风险": "risk",
    "风险/失效": "risk",
    "失效条件": "risk",
    "边界": "risk",
}


def _looks_like_housekeeping_text(text: str) -> bool:
    lowered = _clean_sentence(text).lower()
    if not lowered:
        return False
    housekeeping_terms = (
        "new members",
        "introductions",
        "catch up",
        "options trading",
        "sit tight",
        "thank you",
        "next week",
        "good to see you",
        "hard stop",
        "post it in the group",
    )
    hits = sum(1 for term in housekeeping_terms if term in lowered)
    return hits >= 2


def _target_chapter_count(duration_seconds: float, segment_count: int) -> int:
    if segment_count <= 0:
        return 0
    if segment_count <= 4:
        return segment_count

    normalized_duration = max(duration_seconds, float(segment_count) * 60.0)
    if normalized_duration <= 1800:
        target = round(normalized_duration / 600.0)
        return max(3, min(5, target, segment_count))
    if normalized_duration <= 3600:
        target = round(normalized_duration / 900.0)
        return max(4, min(6, target, segment_count))
    if normalized_duration <= 9000:
        target = round(normalized_duration / 1200.0)
        return max(5, min(8, target, segment_count))

    target = round(normalized_duration / 1500.0)
    return max(6, min(8, target, segment_count))


def _chapter_boundary_score(current_segment: dict[str, Any], next_segment: dict[str, Any]) -> float:
    current_title = _clean_sentence(
        f"{current_segment.get('title') or ''} {current_segment.get('key_topic') or ''}"
    )
    next_title = _clean_sentence(
        f"{next_segment.get('title') or ''} {next_segment.get('key_topic') or ''}"
    )
    overlap = _topic_overlap_ratio(current_title, next_title)
    next_transcript = _clean_sentence(str(next_segment.get("transcript_text") or ""))
    current_transcript = _clean_sentence(str(current_segment.get("transcript_text") or ""))
    gap_seconds = max(
        0.0,
        float(next_segment.get("start_seconds") or 0.0) - float(current_segment.get("end_seconds") or 0.0),
    )

    score = 0.0
    score += max(0.0, 1.2 - overlap * 2.0)
    if gap_seconds >= 8:
        score += 1.8
    elif gap_seconds >= 4:
        score += 0.8
    if _looks_like_chapter_transition(next_transcript):
        score += 1.6
    if _looks_like_housekeeping_text(current_transcript) != _looks_like_housekeeping_text(next_transcript):
        score += 0.6
    if current_title and next_title and current_title.lower() != next_title.lower():
        score += 0.35
    return score


def _merge_small_chapter_groups(
    groups: list[list[dict[str, Any]]],
    *,
    target_count: int,
    minimum_duration: float,
) -> list[list[dict[str, Any]]]:
    if not groups:
        return groups

    def _group_duration(group: list[dict[str, Any]]) -> float:
        return float(group[-1].get("end_seconds") or 0.0) - float(group[0].get("start_seconds") or 0.0)

    while len(groups) > 1 and len(groups) > target_count:
        smallest_index = min(range(len(groups)), key=lambda index: _group_duration(groups[index]))
        if smallest_index == 0:
            groups[1] = groups[0] + groups[1]
            groups.pop(0)
        else:
            groups[smallest_index - 1].extend(groups[smallest_index])
            groups.pop(smallest_index)

    if len(groups) > 1 and _group_duration(groups[-1]) < minimum_duration * 0.55:
        groups[-2].extend(groups.pop())
    return groups


def _group_segments_into_chapters(
    segment_rows: list[dict[str, Any]],
    *,
    duration_seconds: float,
) -> list[dict[str, Any]]:
    if not segment_rows:
        return []

    if len(segment_rows) == 1:
        segment = segment_rows[0]
        transcript_text = _clean_sentence(str(segment.get("transcript_text") or ""))
        return [
            {
                "seq_no": 1,
                "segment_rows": [segment],
                "segment_ids": [int(segment["id"])],
                "start_seconds": float(segment.get("start_seconds") or 0.0),
                "end_seconds": float(segment.get("end_seconds") or 0.0),
                "title_hint": str(segment.get("title") or _make_segment_title(transcript_text, 1)),
                "topic_hint": str(segment.get("key_topic") or segment.get("title") or ""),
                "transcript_text": transcript_text,
            }
        ]

    target_count = _target_chapter_count(duration_seconds, len(segment_rows))
    total_duration = max(
        float(segment_rows[-1].get("end_seconds") or 0.0) - float(segment_rows[0].get("start_seconds") or 0.0),
        1.0,
    )
    target_duration = total_duration / max(target_count, 1)
    minimum_duration = max(240.0, target_duration * 0.6)
    maximum_duration = max(540.0, target_duration * 1.5)

    grouped_segments: list[list[dict[str, Any]]] = []
    current_group: list[dict[str, Any]] = []
    final_end = float(segment_rows[-1].get("end_seconds") or 0.0)

    for index, segment in enumerate(segment_rows):
        current_group.append(segment)
        next_segment = segment_rows[index + 1] if index + 1 < len(segment_rows) else None
        current_start = float(current_group[0].get("start_seconds") or 0.0)
        current_end = float(current_group[-1].get("end_seconds") or current_start)
        current_duration = max(current_end - current_start, 1.0)

        if next_segment is None:
            grouped_segments.append(current_group)
            break

        boundary_score = _chapter_boundary_score(segment, next_segment)
        remaining_duration = max(final_end - float(next_segment.get("start_seconds") or current_end), 0.0)
        remaining_slots = max(target_count - len(grouped_segments) - 1, 1)
        should_split = False

        if current_duration >= maximum_duration:
            should_split = True
        elif current_duration >= minimum_duration and boundary_score >= 1.9:
            should_split = True
        elif current_duration >= target_duration and boundary_score >= 1.1:
            should_split = True
        elif current_duration >= target_duration * 1.1 and remaining_duration / remaining_slots <= target_duration * 1.25:
            should_split = True

        if should_split:
            grouped_segments.append(current_group)
            current_group = []

    grouped_segments = _merge_small_chapter_groups(
        grouped_segments,
        target_count=target_count,
        minimum_duration=minimum_duration,
    )

    chapter_groups: list[dict[str, Any]] = []
    for index, group in enumerate(grouped_segments, start=1):
        transcript_text = "\n\n".join(
            _clean_sentence(str(item.get("transcript_text") or ""))
            for item in group
            if _clean_sentence(str(item.get("transcript_text") or ""))
        )
        topic_hints = [
            _clean_sentence(str(item.get("key_topic") or item.get("title") or ""))
            for item in group
            if _clean_sentence(str(item.get("key_topic") or item.get("title") or ""))
        ]
        title_hint = topic_hints[0] if topic_hints else _make_segment_title(transcript_text, index)
        chapter_groups.append(
            {
                "seq_no": index,
                "segment_rows": group,
                "segment_ids": [int(item["id"]) for item in group],
                "start_seconds": float(group[0].get("start_seconds") or 0.0),
                "end_seconds": float(group[-1].get("end_seconds") or 0.0),
                "title_hint": title_hint,
                "topic_hint": title_hint,
                "transcript_text": transcript_text,
            }
        )
    return chapter_groups


def _extract_bullets_from_markdown(detail_markdown: str) -> list[str]:
    bullets: list[str] = []
    for raw_line in (detail_markdown or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("- "):
            continue
        cleaned = line[2:].strip()
        if not cleaned or cleaned.startswith("对应K线序号"):
            continue
        bullets.append(cleaned)
    return bullets


def _normalize_chapter_point_type(label: str, body: str) -> str:
    normalized_label = _clean_sentence(label).lower()
    for key, point_type in CHAPTER_POINT_TYPE_BY_LABEL.items():
        if normalized_label == key.lower():
            return point_type

    lowered_body = _clean_sentence(body).lower()
    if any(token in lowered_body for token in ("important", "worth", "关键", "重要")):
        return "importance"
    if any(token in lowered_body for token in ("risk", "fail", "caution", "谨慎", "风险")):
        return "risk"
    if any(token in lowered_body for token in ("buy", "sell", "entry", "stop", "trade", "交易")):
        return "execution"
    if _extract_bar_references(lowered_body):
        return "example"
    return "insight"


def _build_chapter_points(
    *,
    detail_points: Iterable[str],
    transcript_text: str,
    source_segment_ids: list[int],
) -> list[dict[str, Any]]:
    candidates = list(detail_points)
    if not candidates:
        candidates = _extract_bullets_from_markdown(_build_markdown_detail(transcript_text))

    points: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, candidate in enumerate(candidates, start=1):
        cleaned = _clean_sentence(str(candidate or ""))
        if not cleaned:
            continue
        match = re.match(r"^([^:：-]{1,18})\s*[:：-]\s*(.+)$", cleaned)
        if match:
            point_title = _clean_sentence(match.group(1))
            point_body = _clean_sentence(match.group(2))
        else:
            point_title = f"要点 {index}"
            point_body = cleaned
        lowered = f"{point_title}::{point_body}".lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        bar_numbers = _merge_bar_numbers(point_body, _extract_bar_references(transcript_text))
        point_type = _normalize_chapter_point_type(point_title, point_body)
        points.append(
            {
                "seq_no": len(points) + 1,
                "point_title": point_title,
                "point_body": point_body,
                "point_type": point_type,
                "evidence_json": {
                    "source_segment_ids": source_segment_ids,
                    "referenced_bars": bar_numbers,
                },
                "bar_numbers_json": bar_numbers,
                "importance_score": 0.95
                if point_type in {"definition", "execution"}
                else 0.88
                if point_type in {"importance", "recognition", "example"}
                else 0.78,
            }
        )
        if len(points) >= 6:
            break
    return points


def _segment_text_preview(text: str, *, limit: int = 200) -> str:
    preview = _summarize_text(text, "")
    if not preview:
        preview = _trim_text(_clean_sentence(text), limit)
    return _trim_text(preview, limit)


def _build_segment_inventory_for_planner(
    segment_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    inventory: list[dict[str, Any]] = []
    for row in segment_rows:
        transcript_text = _clean_sentence(str(row.get("transcript_text") or ""))
        inventory.append(
            {
                "seq_no": int(row.get("seq_no") or len(inventory) + 1),
                "start_seconds": round(float(row.get("start_seconds") or 0.0), 3),
                "end_seconds": round(float(row.get("end_seconds") or 0.0), 3),
                "title": _clean_sentence(str(row.get("title") or "")),
                "key_topic": _clean_sentence(str(row.get("key_topic") or "")),
                "text_preview": _segment_text_preview(transcript_text, limit=180),
                "bar_numbers": _extract_bar_references(transcript_text),
            }
        )
    return inventory


def _heuristic_chapter_role(index: int, total: int, transcript_text: str) -> str:
    lowered = _clean_sentence(transcript_text).lower()
    if index == 0:
        return "建立后续判断所需的前提框架"
    if index == total - 1:
        return "收束整节课并提炼最终执行结论"
    if _looks_like_housekeeping_text(lowered):
        return "过渡或行政信息，不应成为最终重点章节"
    if _extract_bar_references(lowered):
        return "用图上 bars 演示前面提到的交易逻辑"
    if any(token in lowered for token in ("risk", "avoid", "trap", "fail", "谨慎", "风险")):
        return "补充前面逻辑的失败条件和边界"
    return "推进课程主线，补充新的判断条件"


def _build_video_blueprint_heuristic(
    *,
    segment_rows: list[dict[str, Any]],
    duration_seconds: float,
) -> dict[str, Any]:
    chapter_groups = _group_segments_into_chapters(
        segment_rows,
        duration_seconds=duration_seconds,
    )
    full_text = "\n\n".join(
        _clean_sentence(str(row.get("transcript_text") or ""))
        for row in segment_rows
        if _clean_sentence(str(row.get("transcript_text") or ""))
    )
    video_thesis = _trim_text(
        _build_focus_text(_extract_meaningful_sentences(full_text), "课程主线"),
        240,
    ) or "本节课围绕一个核心交易判断框架展开。"

    chapters: list[dict[str, Any]] = []
    for index, chapter in enumerate(chapter_groups, start=1):
        transcript_text = _clean_sentence(str(chapter.get("transcript_text") or ""))
        title = _make_segment_title(transcript_text, index)
        theme = _trim_text(
            _build_focus_text(_extract_meaningful_sentences(transcript_text), title),
            220,
        ) or title
        role_in_video = _heuristic_chapter_role(index - 1, len(chapter_groups), transcript_text)
        why_it_matters = _trim_text(_build_teacher_intent(title, transcript_text), 220)
        importance_score = 0.18 if _looks_like_housekeeping_text(transcript_text) else 0.72
        chapters.append(
            {
                "seq_no": index,
                "title": title,
                "theme": theme,
                "role_in_video": role_in_video,
                "why_it_matters": why_it_matters,
                "novelty": _trim_text(theme, 180),
                "start_segment_seq_no": int(chapter["segment_rows"][0]["seq_no"]),
                "end_segment_seq_no": int(chapter["segment_rows"][-1]["seq_no"]),
                "importance_score": importance_score,
                "should_keep": importance_score >= 0.35,
                "key_evidence": _select_focus_sentences(
                    _extract_meaningful_sentences(transcript_text),
                    limit=2,
                    cue_words=TITLE_CUES + SUMMARY_CUES,
                ),
            }
        )

    teaching_arc = [
        _trim_text(chapter["theme"], 140)
        for chapter in chapters
        if chapter["should_keep"]
    ][:6]
    return {
        "video_thesis": video_thesis,
        "teaching_arc": teaching_arc,
        "chapters": chapters,
        "provider": SUMMARY_PROVIDER_HEURISTIC,
    }


def _prepare_blueprint_chapters(
    blueprint: dict[str, Any],
    *,
    segment_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not segment_rows:
        return []

    segment_count = len(segment_rows)
    candidate_rows = [
        item
        for item in (blueprint.get("chapters") or [])
        if isinstance(item, dict) and item.get("should_keep", True)
    ]
    candidate_rows = sorted(
        candidate_rows,
        key=lambda item: (
            int(item.get("start_segment_seq_no") or 1),
            int(item.get("end_segment_seq_no") or 1),
        ),
    )
    if not candidate_rows:
        return []

    normalized: list[dict[str, Any]] = []
    previous_end = 0
    for raw_item in candidate_rows:
        start_seq = max(int(raw_item.get("start_segment_seq_no") or previous_end + 1), previous_end + 1)
        end_seq = max(int(raw_item.get("end_segment_seq_no") or start_seq), start_seq)
        if start_seq > segment_count:
            continue
        end_seq = min(end_seq, segment_count)
        normalized.append(
            {
                **raw_item,
                "seq_no": len(normalized) + 1,
                "start_segment_seq_no": start_seq,
                "end_segment_seq_no": end_seq,
            }
        )
        previous_end = end_seq

    if not normalized:
        return []

    normalized[0]["start_segment_seq_no"] = 1
    normalized[-1]["end_segment_seq_no"] = segment_count
    for index in range(1, len(normalized)):
        prev_item = normalized[index - 1]
        current_item = normalized[index]
        current_item["start_segment_seq_no"] = prev_item["end_segment_seq_no"] + 1
        if current_item["start_segment_seq_no"] > current_item["end_segment_seq_no"]:
            current_item["end_segment_seq_no"] = current_item["start_segment_seq_no"]

    return normalized


def _select_segments_for_blueprint_chapter(
    segment_rows: list[dict[str, Any]],
    chapter_plan: dict[str, Any],
) -> list[dict[str, Any]]:
    start_seq = int(chapter_plan.get("start_segment_seq_no") or 1)
    end_seq = int(chapter_plan.get("end_segment_seq_no") or start_seq)
    return [
        row
        for row in segment_rows
        if start_seq <= int(row.get("seq_no") or 0) <= end_seq
    ]


def _build_chapter_evidence_packet(
    chapter_segments: list[dict[str, Any]],
    frames_by_segment: dict[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    packet_segments: list[dict[str, Any]] = []
    visible_bars: set[int] = set()
    frame_summaries: list[dict[str, Any]] = []

    for segment in chapter_segments:
        transcript_text = _clean_sentence(str(segment.get("transcript_text") or ""))
        bars = _extract_bar_references(transcript_text)
        visible_bars.update(bars)
        packet_segments.append(
            {
                "seq_no": int(segment.get("seq_no") or len(packet_segments) + 1),
                "title": _clean_sentence(str(segment.get("title") or "")),
                "key_topic": _clean_sentence(str(segment.get("key_topic") or "")),
                "text_preview": _segment_text_preview(transcript_text, limit=180),
                "bar_numbers": bars,
            }
        )

        for frame in frames_by_segment.get(int(segment["id"]), [])[:2]:
            vision_json = _decode_json_field(frame.get("vision_json"))
            if not isinstance(vision_json, dict):
                vision_json = {}
            frame_summaries.append(
                {
                    "segment_seq_no": int(segment.get("seq_no") or 0),
                    "frame_seq_no": int(frame.get("seq_no") or 0),
                    "time_seconds": round(float(frame.get("frame_time_seconds") or 0.0), 3),
                    "content_type": str(vision_json.get("content_type") or "unknown"),
                    "chart_readability_score": float(vision_json.get("chart_readability_score") or 0.0),
                    "visual_quality_score": float(vision_json.get("visual_quality_score") or 0.0),
                }
            )

    return {
        "segments": packet_segments,
        "bar_numbers": sorted(visible_bars),
        "frame_candidates": sorted(
            frame_summaries,
            key=lambda item: (
                float(item["chart_readability_score"]),
                float(item["visual_quality_score"]),
            ),
            reverse=True,
        )[:6],
    }


def _heuristic_key_points_for_chapter(
    transcript_text: str,
    chapter_segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    source_segment_seq_nos = [int(segment["seq_no"]) for segment in chapter_segments]
    heuristic_points = _build_chapter_points(
        detail_points=[],
        transcript_text=transcript_text,
        source_segment_ids=[int(segment["id"]) for segment in chapter_segments],
    )
    key_points: list[dict[str, Any]] = []
    for point in heuristic_points[:4]:
        key_points.append(
            {
                "title": point["point_title"],
                "body": point["point_body"],
                "point_type": point["point_type"],
                "evidence_segment_seq_nos": source_segment_seq_nos[:2],
                "bar_numbers": list(point["bar_numbers_json"] or []),
            }
        )
    return key_points


def _build_heuristic_chapter_note(
    *,
    chapter_plan: dict[str, Any],
    transcript_text: str,
    chapter_segments: list[dict[str, Any]],
) -> dict[str, Any]:
    title = _clean_sentence(str(chapter_plan.get("title") or "")) or _make_segment_title(
        transcript_text,
        int(chapter_plan.get("seq_no") or 1),
    )
    theme = _clean_sentence(str(chapter_plan.get("theme") or "")) or _build_focus_text(
        _extract_meaningful_sentences(transcript_text),
        title,
    )
    role_in_video = _clean_sentence(str(chapter_plan.get("role_in_video") or ""))
    why_it_matters = _clean_sentence(str(chapter_plan.get("why_it_matters") or "")) or _build_teacher_intent(
        title,
        transcript_text,
    )
    summary = _summarize_text(transcript_text, title)
    key_points = _heuristic_key_points_for_chapter(transcript_text, chapter_segments)
    core_takeaway = key_points[0]["body"] if key_points else theme or summary
    return {
        "title": _trim_text(title, 88),
        "theme": _trim_text(theme or title, 220),
        "role_in_video": _trim_text(role_in_video or "推进课程主线的一个关键章节。", 220),
        "why_it_matters": _trim_text(why_it_matters, 220),
        "summary": _trim_text(summary, 420),
        "core_takeaway": _trim_text(core_takeaway, 220),
        "key_points": key_points,
        "bar_numbers": _merge_bar_numbers(transcript_text),
        "visual_focus": "",
    }


def _merge_chapter_critic_result(
    draft_note: dict[str, Any],
    critic_note: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(draft_note)
    for key in (
        "title",
        "theme",
        "role_in_video",
        "why_it_matters",
        "summary",
        "core_takeaway",
        "visual_focus",
    ):
        value = critic_note.get(key)
        if isinstance(value, str) and value.strip():
            merged[key] = value
    if isinstance(critic_note.get("key_points"), list) and critic_note["key_points"]:
        merged["key_points"] = critic_note["key_points"]
    if isinstance(critic_note.get("bar_numbers"), list) and critic_note["bar_numbers"]:
        merged["bar_numbers"] = critic_note["bar_numbers"]
    merged["critic_issues"] = critic_note.get("issues") or []
    merged["critic_approved"] = bool(critic_note.get("approved"))
    merged["drop_chapter"] = bool(critic_note.get("drop_chapter"))
    return merged


def _point_type_from_chapter_note(point_type: str) -> str:
    normalized = _clean_sentence(point_type).lower()
    if normalized in {"definition", "importance", "recognition", "execution", "risk", "example"}:
        return normalized
    return "insight"


def _build_points_from_chapter_note(
    *,
    chapter_note: dict[str, Any],
    transcript_text: str,
    chapter_segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    segment_id_by_seq = {int(segment["seq_no"]): int(segment["id"]) for segment in chapter_segments}
    source_segment_ids = [int(segment["id"]) for segment in chapter_segments]
    points: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw_point in chapter_note.get("key_points") or []:
        if not isinstance(raw_point, dict):
            continue
        point_title = _clean_sentence(str(raw_point.get("title") or ""))
        point_body = _clean_sentence(str(raw_point.get("body") or ""))
        if not point_title or not point_body:
            continue
        dedupe_key = f"{point_title}::{point_body}".lower()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        evidence_seq_nos = [
            int(seq_no)
            for seq_no in raw_point.get("evidence_segment_seq_nos") or []
            if isinstance(seq_no, int) and seq_no in segment_id_by_seq
        ]
        point_source_segment_ids = [segment_id_by_seq[seq_no] for seq_no in evidence_seq_nos] or source_segment_ids
        point_type = _point_type_from_chapter_note(str(raw_point.get("point_type") or ""))
        bar_numbers = _merge_bar_numbers(
            point_body,
            raw_point.get("bar_numbers") or [],
        )
        points.append(
            {
                "seq_no": len(points) + 1,
                "point_title": point_title,
                "point_body": point_body,
                "point_type": point_type,
                "evidence_json": {
                    "source_segment_ids": point_source_segment_ids,
                    "source_segment_seq_nos": evidence_seq_nos,
                    "referenced_bars": bar_numbers,
                },
                "bar_numbers_json": bar_numbers,
                "importance_score": 0.96
                if point_type in {"definition", "execution", "importance"}
                else 0.84,
            }
        )
        if len(points) >= 5:
            break

    if points:
        return points

    return _build_chapter_points(
        detail_points=[],
        transcript_text=transcript_text,
        source_segment_ids=source_segment_ids,
    )


def _derive_trading_rule_from_chapter_note(
    chapter_note: dict[str, Any],
    transcript_text: str,
) -> str:
    for point in chapter_note.get("key_points") or []:
        if not isinstance(point, dict):
            continue
        if str(point.get("point_type") or "").lower() == "execution":
            return _trim_text(_clean_sentence(str(point.get("body") or "")), 220)
    return _build_trading_rule(transcript_text)


def _derive_risk_warning_from_chapter_note(
    chapter_note: dict[str, Any],
    transcript_text: str,
) -> str:
    for point in chapter_note.get("key_points") or []:
        if not isinstance(point, dict):
            continue
        if str(point.get("point_type") or "").lower() == "risk":
            return _trim_text(_clean_sentence(str(point.get("body") or "")), 220)
    return _build_risk_warning(transcript_text)


def _chapter_segment_visual_score(
    segment_index: int,
    segment: dict[str, Any],
    *,
    target_bars: set[int],
) -> dict[str, Any]:
    transcript_text = _clean_sentence(str(segment.get("transcript_text") or ""))
    segment_bars = set(_extract_bar_references(transcript_text))
    score = _score_visual_frame_text(transcript_text) * 0.35
    if target_bars and segment_bars:
        score += min(len(target_bars & segment_bars), 6) * 0.7
    elif not target_bars and segment_bars:
        score += min(len(segment_bars), 5) * 0.25
    if _looks_like_housekeeping_text(transcript_text):
        score -= 1.2
    if segment_index == 0:
        score += 0.15
    return {
        "transcript_text": transcript_text,
        "segment_bars": sorted(segment_bars),
        "score": round(score, 4),
    }


def _frame_content_type(vision_json: dict[str, Any]) -> str:
    content_type = str(vision_json.get("content_type") or "").strip().lower()
    return content_type or "unknown"


def _frame_is_chart_like(vision_json: dict[str, Any]) -> bool:
    content_type = _frame_content_type(vision_json)
    if content_type == "chart":
        return True
    chart_score = float(vision_json.get("chart_score") or 0.0)
    whiteboard_score = float(vision_json.get("whiteboard_score") or 0.0)
    chart_readability_score = float(vision_json.get("chart_readability_score") or 0.0)
    return content_type == "mixed" and (
        chart_readability_score >= 0.3 or chart_score >= max(0.42, whiteboard_score + 0.05)
    )


def _frame_is_whiteboard_like(vision_json: dict[str, Any]) -> bool:
    content_type = _frame_content_type(vision_json)
    if content_type == "whiteboard":
        return True
    whiteboard_score = float(vision_json.get("whiteboard_score") or 0.0)
    chart_score = float(vision_json.get("chart_score") or 0.0)
    return content_type == "mixed" and whiteboard_score >= max(0.6, chart_score + 0.08)


def _score_frame_for_chapter_candidate(
    *,
    frame: dict[str, Any],
    segment: dict[str, Any],
    segment_index: int,
    segment_meta: dict[str, Any],
    target_bars: set[int],
    prefer_chart: bool,
) -> dict[str, Any]:
    vision_json = _decode_json_field(frame.get("vision_json"))
    if not isinstance(vision_json, dict):
        vision_json = {}

    content_type = _frame_content_type(vision_json)
    selection_source = str(vision_json.get("selection_source") or "")
    selection_score = min(float(vision_json.get("selection_score") or 0.0), 10.0)
    chart_score = float(vision_json.get("chart_score") or 0.0)
    whiteboard_score = float(vision_json.get("whiteboard_score") or 0.0)
    desktop_noise_score = float(vision_json.get("desktop_noise_score") or 0.0)
    occlusion_score = float(vision_json.get("occlusion_score") or 0.0)
    chart_readability_score = float(vision_json.get("chart_readability_score") or 0.0)
    visual_quality_score = float(vision_json.get("visual_quality_score") or 0.0)

    is_chart_like = _frame_is_chart_like(vision_json)
    is_whiteboard_like = _frame_is_whiteboard_like(vision_json)
    segment_score = float(segment_meta["score"])
    score = segment_score
    score += selection_score * 0.45
    score += visual_quality_score * 1.8
    score += chart_score * (2.9 if prefer_chart else 1.4)
    score += chart_readability_score * (3.2 if prefer_chart else 1.8)
    score += whiteboard_score * (1.55 if not prefer_chart else 0.4)
    score -= desktop_noise_score * 3.2
    score -= occlusion_score * 2.1

    if bool(frame.get("is_primary")):
        score += 1.15
    if selection_source.startswith("transcript"):
        score += 0.25

    if content_type == "placeholder":
        score -= 4.2
    elif content_type == "desktop_noise":
        score -= 3.4
    elif is_chart_like:
        score += 3.2 if prefer_chart else 1.4
    elif is_whiteboard_like:
        score += 1.25 if not prefer_chart else -0.25
    else:
        score += 0.35

    overlap_bars = sorted(target_bars & set(segment_meta.get("segment_bars") or []))
    reason_bits: list[str] = []
    if is_chart_like:
        reason_bits.append("chart-forward")
    elif is_whiteboard_like:
        reason_bits.append("whiteboard")
    else:
        reason_bits.append(content_type)
    if bool(frame.get("is_primary")):
        reason_bits.append("primary frame")
    if selection_source:
        reason_bits.append(f"source={selection_source}")
    if chart_readability_score >= 0.55:
        reason_bits.append("readable chart")
    elif visual_quality_score >= 0.65:
        reason_bits.append("clear frame")
    if overlap_bars:
        reason_bits.append(f"bars {(_format_bar_references(overlap_bars) or '')}")
    if desktop_noise_score >= 0.5:
        reason_bits.append("noise penalty")

    return {
        "frame": frame,
        "segment_id": int(segment["id"]),
        "segment_seq_no": int(segment.get("seq_no") or segment_index + 1),
        "segment_index": segment_index,
        "frame_seq_no": int(frame.get("seq_no") or 0),
        "segment_score": round(segment_score, 4),
        "frame_score": round(score - segment_score, 4),
        "score": round(score, 4),
        "vision_json": vision_json,
        "content_type": content_type,
        "is_chart_like": is_chart_like,
        "is_whiteboard_like": is_whiteboard_like,
        "reason": "; ".join(bit for bit in reason_bits if bit),
    }


def _rank_frame_candidates_for_chapter(
    chapter_segments: list[dict[str, Any]],
    frames_by_segment: dict[int, list[dict[str, Any]]],
    *,
    referenced_bars: Iterable[int] = (),
    prefer_chart: bool,
) -> list[dict[str, Any]]:
    target_bars = set(int(item) for item in referenced_bars if isinstance(item, int))
    candidates: list[dict[str, Any]] = []

    for segment_index, segment in enumerate(chapter_segments):
        segment_meta = _chapter_segment_visual_score(
            segment_index,
            segment,
            target_bars=target_bars,
        )
        for frame in frames_by_segment.get(int(segment["id"]), []):
            candidates.append(
                _score_frame_for_chapter_candidate(
                    frame=frame,
                    segment=segment,
                    segment_index=segment_index,
                    segment_meta=segment_meta,
                    target_bars=target_bars,
                    prefer_chart=prefer_chart,
                )
            )

    return sorted(
        candidates,
        key=lambda item: (
            float(item["score"]),
            1 if item["is_chart_like"] else 0,
            1 if item["is_whiteboard_like"] else 0,
            1 if bool(item["frame"].get("is_primary")) else 0,
            -int(item["segment_index"]),
            -int(item["frame_seq_no"]),
        ),
        reverse=True,
    )


def _build_chapter_asset_plan(
    chapter_segments: list[dict[str, Any]],
    frames_by_segment: dict[int, list[dict[str, Any]]],
    *,
    referenced_bars: Iterable[int] = (),
) -> list[dict[str, Any]]:
    ranked_chart_first = _rank_frame_candidates_for_chapter(
        chapter_segments,
        frames_by_segment,
        referenced_bars=referenced_bars,
        prefer_chart=True,
    )
    if not ranked_chart_first:
        return []

    chart_candidates = [candidate for candidate in ranked_chart_first if candidate["is_chart_like"]]
    ranked_context_first = _rank_frame_candidates_for_chapter(
        chapter_segments,
        frames_by_segment,
        referenced_bars=referenced_bars,
        prefer_chart=False,
    )
    whiteboard_candidates = [
        candidate
        for candidate in ranked_context_first
        if candidate["is_whiteboard_like"] and candidate["content_type"] != "desktop_noise"
    ]

    primary_candidate = chart_candidates[0] if chart_candidates else ranked_chart_first[0]
    primary_role = (
        "whiteboard"
        if not chart_candidates and primary_candidate["is_whiteboard_like"]
        else "cover_chart"
    )
    asset_plan = [{"asset_role": primary_role, "candidate": primary_candidate}]
    used_frame_ids = {int(primary_candidate["frame"]["id"])}
    used_segment_ids = {int(primary_candidate["segment_id"])}

    if chart_candidates:
        support_chart = next(
            (
                candidate
                for candidate in chart_candidates[1:]
                if int(candidate["frame"]["id"]) not in used_frame_ids
                and (
                    int(candidate["segment_id"]) not in used_segment_ids
                    or float(candidate["score"]) >= float(primary_candidate["score"]) - 1.35
                )
            ),
            None,
        )
        if support_chart is not None:
            asset_plan.append({"asset_role": "support_chart", "candidate": support_chart})
            used_frame_ids.add(int(support_chart["frame"]["id"]))
            used_segment_ids.add(int(support_chart["segment_id"]))

    whiteboard_candidate = next(
        (
            candidate
            for candidate in whiteboard_candidates
            if int(candidate["frame"]["id"]) not in used_frame_ids
            and float(candidate["vision_json"].get("whiteboard_score") or 0.0) >= 0.56
        ),
        None,
    )
    if whiteboard_candidate is not None and primary_candidate["content_type"] != "whiteboard":
        asset_plan.append({"asset_role": "whiteboard", "candidate": whiteboard_candidate})

    return asset_plan[:3]


def _pick_point_id_for_chapter_asset(
    asset_role: str,
    chapter_points: list[dict[str, Any]],
    point_ids_by_seq: dict[int, int],
) -> Optional[int]:
    preferred_types = (
        ("example", "recognition", "execution", "importance")
        if asset_role in {"cover_chart", "support_chart"}
        else ("definition", "importance", "insight")
    )
    for point_type in preferred_types:
        for point in chapter_points:
            if point.get("point_type") != point_type:
                continue
            point_id = point_ids_by_seq.get(int(point["seq_no"]))
            if point_id is not None:
                return point_id

    for point in chapter_points:
        point_id = point_ids_by_seq.get(int(point["seq_no"]))
        if point_id is not None:
            return point_id
    return None


def _build_chapter_asset_caption(
    chapter_title: str,
    asset_role: str,
    candidate: dict[str, Any],
    *,
    referenced_bars: Iterable[int] = (),
) -> str:
    role_label = {
        "cover_chart": "章节主图",
        "support_chart": "补充K线图",
        "whiteboard": "讲解白板",
    }.get(asset_role, "章节图像")
    parts = [f"{role_label}：{chapter_title}"]
    formatted_bars = _format_bar_references(
        [int(item) for item in referenced_bars if isinstance(item, int)]
    )
    if formatted_bars and asset_role != "whiteboard":
        parts.append(f"Bars {formatted_bars}")
    if candidate.get("segment_seq_no"):
        parts.append(f"segment {candidate['segment_seq_no']}")
    if candidate.get("content_type") == "mixed":
        parts.append("mixed frame")
    return " · ".join(parts)


def _select_cover_frame_for_chapter(
    chapter_segments: list[dict[str, Any]],
    frames_by_segment: dict[int, list[dict[str, Any]]],
    *,
    referenced_bars: Iterable[int] = (),
) -> Optional[dict[str, Any]]:
    ranked_candidates = _rank_frame_candidates_for_chapter(
        chapter_segments,
        frames_by_segment,
        referenced_bars=referenced_bars,
        prefer_chart=True,
    )
    if not ranked_candidates:
        return None
    chart_candidate = next((candidate for candidate in ranked_candidates if candidate["is_chart_like"]), None)
    return (chart_candidate or ranked_candidates[0])["frame"]


def _classify_chapter_type(transcript_text: str) -> str:
    lowered = _clean_sentence(transcript_text).lower()
    if _looks_like_housekeeping_text(lowered):
        return "housekeeping"
    if "question" in lowered or "any questions" in lowered:
        return "qa"
    if any(token in lowered for token in ("for example", "for instance", "bar ", "bars ")):
        return "chart_walkthrough"
    return "lesson"


def _merge_bar_numbers(transcript_text: str, llm_bar_numbers: Iterable[int] = ()) -> list[int]:
    values = set(_extract_bar_references(transcript_text))
    values.update(
        int(item)
        for item in llm_bar_numbers
        if isinstance(item, int) and BAR_NUMBER_MIN <= item <= BAR_NUMBER_MAX
    )
    return sorted(values)


def _inject_explicit_bar_references_into_detail(
    detail_markdown: str,
    *,
    transcript_text: str,
    bar_numbers: Iterable[int] = (),
) -> str:
    merged_bars = _merge_bar_numbers(transcript_text, bar_numbers)
    if not merged_bars:
        return detail_markdown

    bar_line = f"- 对应K线序号：{_format_bar_references(merged_bars)}"
    existing_lines = [
        line
        for line in (detail_markdown or "").splitlines()
        if not re.match(r"^\s*-\s*对应K线序号[:：]", line)
    ]
    return "\n".join([bar_line, *existing_lines]) if existing_lines else bar_line


def _format_structured_detail_point(point: str, *, index: int) -> str:
    cleaned = _trim_text(_clean_sentence(str(point or "")), 220)
    if not cleaned:
        return ""
    if re.match(
        r"^(?:定义|本质|为什么重要|重要性|如何识别|识别方法|如何交易|交易方法|图上例子|图上证据|例子|风险|风险/失效|失效条件|边界)\s*[:：-]",
        cleaned,
        flags=re.IGNORECASE,
    ):
        return cleaned
    label = DETAIL_POINT_LABELS[min(max(index, 0), len(DETAIL_POINT_LABELS) - 1)]
    return f"{label}：{cleaned}"


def _build_markdown_detail_from_points(
    detail_points: Iterable[str],
    *,
    transcript_text: str,
    bar_numbers: Iterable[int] = (),
) -> str:
    bullets: list[str] = []
    seen: set[str] = set()
    for index, point in enumerate(detail_points):
        cleaned = _format_structured_detail_point(str(point or ""), index=index)
        lowered = cleaned.lower()
        if not cleaned or lowered in seen:
            continue
        seen.add(lowered)
        bullets.append(f"- {cleaned}")
    if not bullets:
        return _inject_explicit_bar_references_into_detail(
            _build_markdown_detail(transcript_text),
            transcript_text=transcript_text,
            bar_numbers=bar_numbers,
        )
    return _inject_explicit_bar_references_into_detail(
        "\n".join(bullets),
        transcript_text=transcript_text,
        bar_numbers=bar_numbers,
    )


def _normalize_note_text_from_llm(value: Any, fallback: str, limit: int) -> str:
    cleaned = _clean_sentence(str(value or ""))
    return _trim_text(cleaned, limit) if cleaned else fallback


def _should_use_vision_refinement(
    transcript_text: str,
    llm_note: dict[str, Any],
    frame_row: Optional[dict[str, Any]],
    *,
    remaining_budget: int,
) -> bool:
    if remaining_budget <= 0 or not frame_row or not frame_row.get("image_path"):
        return False
    if llm_note.get("need_visual_refinement"):
        return True

    lower_text = (transcript_text or "").lower()
    visual_terms = (
        "bar",
        "chart",
        "breakout",
        "inside bar",
        "outside bar",
        "signal bar",
        "wedge",
        "moving average",
        "double bottom",
        "magnet",
    )
    return bool(_merge_bar_numbers(transcript_text, llm_note.get("bar_numbers") or [])) and any(
        term in lower_text for term in visual_terms
    )


def _merge_llm_note_drafts(base_note: dict[str, Any], refined_note: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_note)
    for key in ("title", "summary", "trading_rule", "risk_warning", "teacher_intent", "visual_focus"):
        value = refined_note.get(key)
        if isinstance(value, str) and value.strip():
            merged[key] = value

    refined_detail_points = refined_note.get("detail_points")
    if isinstance(refined_detail_points, list) and refined_detail_points:
        merged["detail_points"] = refined_detail_points

    merged["bar_numbers"] = _merge_bar_numbers(
        "",
        list(base_note.get("bar_numbers") or []) + list(refined_note.get("bar_numbers") or []),
    )
    merged["need_visual_refinement"] = bool(refined_note.get("need_visual_refinement", base_note.get("need_visual_refinement")))
    if refined_note.get("usage"):
        merged["vision_usage"] = refined_note.get("usage")
    if refined_note.get("model"):
        merged["vision_model"] = refined_note.get("model")
    return merged


async def _cleanup_frame_files_for_video(video_id: int, db: aiosqlite.Connection):
    async with db.execute(
        """
        SELECT sf.image_path, sf.chart_crop_path
        FROM segment_frames sf
        JOIN video_segments vs ON vs.id = sf.segment_id
        WHERE vs.video_id=?
        """,
        (video_id,),
    ) as cur:
        rows = await cur.fetchall()

    for row in rows:
        for key in ("image_path", "chart_crop_path"):
            relative_path = row[key]
            if not relative_path:
                continue
            try:
                (DATA_DIR / relative_path).unlink(missing_ok=True)
            except TypeError:
                path = DATA_DIR / relative_path
                if path.exists():
                    path.unlink()


async def _load_latest_transcript(video_id: int, db: aiosqlite.Connection) -> dict[str, Any]:
    async with db.execute(
        """
        SELECT output_json
        FROM processing_jobs
        WHERE video_id=? AND job_type='transcribe' AND status='succeeded'
        ORDER BY id DESC
        LIMIT 1
        """,
        (video_id,),
    ) as cur:
        row = await cur.fetchone()

    if not row or not row["output_json"]:
        raise ValueError("No transcript found. Run /process/transcribe first.")

    output = json.loads(row["output_json"])
    transcript_path = output.get("transcript_path")
    if transcript_path:
        transcript_file = DATA_DIR / transcript_path
        if transcript_file.exists():
            return json.loads(transcript_file.read_text(encoding="utf-8"))

    transcript_payload = output.get("transcript")
    if transcript_payload:
        return transcript_payload

    raise ValueError("Transcript artifact is missing")


def _split_transcript_segment_into_sentences(text: str) -> list[str]:
    cleaned = _clean_sentence(text)
    if not cleaned:
        return []

    parts = [
        _clean_sentence(part)
        for part in re.split(r"(?<=[。！？!?；;])\s+|(?<=[\.\?!;])\s+", cleaned)
        if _clean_sentence(part)
    ]
    if len(parts) <= 1 and len(cleaned) > 220:
        parts = [
            _clean_sentence(part)
            for part in re.split(r"(?<=[,:，])\s+|\s+(?:and|but|so|then)\s+", cleaned)
            if _clean_sentence(part)
        ] or [cleaned]

    normalized: list[str] = []
    for part in parts or [cleaned]:
        if normalized and len(part) < 14:
            normalized[-1] = _clean_sentence(f"{normalized[-1]} {part}")
            continue
        normalized.append(part)
    return normalized


def _build_sentence_semantic_tags(text: str) -> dict[str, Any]:
    lowered = _clean_sentence(text).lower()
    bar_numbers = _extract_bar_references(text)
    return {
        "bar_numbers": bar_numbers,
        "topic_terms": _topic_terms(text, limit=8),
        "visual_score": _score_visual_frame_text(text),
        "chapter_cue": _looks_like_chapter_transition(text),
        "housekeeping": _looks_like_housekeeping_text(text),
        "rule_cue": any(cue in lowered for cue in RULE_CUES),
        "risk_cue": any(cue in lowered for cue in RISK_CUES),
        "example_cue": any(cue in lowered for cue in EXAMPLE_CUES),
        "summary_cue": any(cue in lowered for cue in SUMMARY_CUES),
    }


def _build_sentence_timeline(
    transcript_payload: dict[str, Any],
    *,
    language: Optional[str],
    duration_seconds: Optional[float],
) -> list[dict[str, Any]]:
    transcript_segments = transcript_payload.get("segments") or []
    if not isinstance(transcript_segments, list):
        transcript_segments = []

    sentence_rows: list[dict[str, Any]] = []
    for raw_segment in transcript_segments:
        if not isinstance(raw_segment, dict):
            continue
        text = _clean_sentence(str(raw_segment.get("text") or ""))
        if not text:
            continue
        segment_start = _coerce_float(raw_segment.get("start_seconds"), 0.0)
        segment_end = _coerce_float(raw_segment.get("end_seconds"), segment_start)
        if segment_end <= segment_start:
            segment_end = segment_start + 0.8
        sentence_parts = _split_transcript_segment_into_sentences(text)
        if not sentence_parts:
            continue

        segment_duration = max(segment_end - segment_start, 0.8)
        total_weight = sum(max(len(part), 1) for part in sentence_parts) or len(sentence_parts)
        cursor = segment_start
        for index, part in enumerate(sentence_parts, start=1):
            remaining_parts = len(sentence_parts) - index
            weight = max(len(part), 1)
            if remaining_parts == 0:
                sentence_end = segment_end
            else:
                estimated_span = max(segment_duration * (weight / total_weight), 0.45)
                sentence_end = min(segment_end, cursor + estimated_span)
                min_remaining = remaining_parts * 0.35
                if segment_end - sentence_end < min_remaining:
                    sentence_end = max(cursor + 0.35, segment_end - min_remaining)
            if sentence_end <= cursor:
                sentence_end = min(segment_end, cursor + max(segment_duration / len(sentence_parts), 0.45))
            tags = _build_sentence_semantic_tags(part)
            sentence_rows.append(
                {
                    "seq_no": len(sentence_rows) + 1,
                    "start_seconds": round(cursor, 3),
                    "end_seconds": round(max(sentence_end, cursor + 0.2), 3),
                    "text": part,
                    "speaker": None,
                    "language": language,
                    "tokens_json": _tokenize_content_words(part),
                    "semantic_tags_json": tags,
                }
            )
            cursor = sentence_end

    if sentence_rows:
        return sentence_rows

    fallback_text = _clean_sentence(str(transcript_payload.get("text") or ""))
    if not fallback_text:
        return []
    fallback_end = float(duration_seconds or _estimate_duration_from_text(fallback_text) or 60.0)
    return [
        {
            "seq_no": 1,
            "start_seconds": 0.0,
            "end_seconds": round(max(fallback_end, 1.0), 3),
            "text": fallback_text,
            "speaker": None,
            "language": language,
            "tokens_json": _tokenize_content_words(fallback_text),
            "semantic_tags_json": _build_sentence_semantic_tags(fallback_text),
        }
    ]


def _story_packet_settings(duration_seconds: float, sentence_count: int) -> tuple[float, float]:
    normalized_duration = max(duration_seconds, float(sentence_count) * 8.0, 120.0)
    target_packets = max(5, min(14, round(normalized_duration / 180.0)))
    target_duration = normalized_duration / max(target_packets, 1)
    min_packet_seconds = max(20.0, min(70.0, target_duration * 0.5))
    max_packet_seconds = max(55.0, min(180.0, target_duration * 1.45))
    return min_packet_seconds, max_packet_seconds


def _group_sentence_rows_into_story_packets(
    sentence_rows: list[dict[str, Any]],
    *,
    duration_seconds: float,
) -> list[dict[str, Any]]:
    if not sentence_rows:
        return []

    if len(sentence_rows) == 1:
        sentence = sentence_rows[0]
        text = _clean_sentence(str(sentence.get("text") or ""))
        title = _make_segment_title(text, 1)
        return [
            {
                "id": 1,
                "seq_no": 1,
                "start_seconds": float(sentence.get("start_seconds") or 0.0),
                "end_seconds": float(sentence.get("end_seconds") or 0.0),
                "title": title,
                "key_topic": _infer_segment_key_topic(title, text),
                "transcript_text": text,
                "sentence_rows": [sentence],
                "sentence_ids": [int(sentence["id"])],
                "sentence_seq_nos": [int(sentence["seq_no"])],
                "start_sentence_seq_no": int(sentence["seq_no"]),
                "end_sentence_seq_no": int(sentence["seq_no"]),
            }
        ]

    min_packet_seconds, max_packet_seconds = _story_packet_settings(duration_seconds, len(sentence_rows))
    groups: list[list[dict[str, Any]]] = []
    current_group: list[dict[str, Any]] = []

    for sentence in sentence_rows:
        if not current_group:
            current_group = [sentence]
            continue

        if _should_split_transcript_group(
            current_group,
            sentence,
            max_segment_seconds=max_packet_seconds,
            min_segment_seconds=min_packet_seconds,
        ):
            groups.append(current_group)
            current_group = [sentence]
        else:
            current_group.append(sentence)

    if current_group:
        groups.append(current_group)

    if len(groups) > 1:
        last_group = groups[-1]
        group_duration = float(last_group[-1].get("end_seconds") or 0.0) - float(last_group[0].get("start_seconds") or 0.0)
        if group_duration < min_packet_seconds * 0.55:
            groups[-2].extend(groups.pop())

    packets: list[dict[str, Any]] = []
    for index, group in enumerate(groups, start=1):
        transcript_text = "\n".join(
            _clean_sentence(str(sentence.get("text") or ""))
            for sentence in group
            if _clean_sentence(str(sentence.get("text") or ""))
        )
        title = _make_segment_title(transcript_text, index)
        key_topic = _infer_segment_key_topic(title, transcript_text)
        packets.append(
            {
                "id": index,
                "seq_no": index,
                "start_seconds": float(group[0].get("start_seconds") or 0.0),
                "end_seconds": float(group[-1].get("end_seconds") or 0.0),
                "title": title,
                "key_topic": key_topic,
                "transcript_text": transcript_text,
                "sentence_rows": group,
                "sentence_ids": [int(sentence["id"]) for sentence in group],
                "sentence_seq_nos": [int(sentence["seq_no"]) for sentence in group],
                "start_sentence_seq_no": int(group[0]["seq_no"]),
                "end_sentence_seq_no": int(group[-1]["seq_no"]),
            }
        )
    return packets


def _select_anchor_sentence_for_packet(packet: dict[str, Any]) -> Optional[dict[str, Any]]:
    sentence_rows = packet.get("sentence_rows") or []
    if not sentence_rows:
        return None

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for index, sentence in enumerate(sentence_rows):
        tags = sentence.get("semantic_tags_json") or {}
        if not isinstance(tags, dict):
            tags = {}
        bar_numbers = tags.get("bar_numbers") if isinstance(tags.get("bar_numbers"), list) else []
        score = float(tags.get("visual_score") or 0.0)
        score += min(len(bar_numbers), 6) * 0.45
        if tags.get("example_cue"):
            score += 0.5
        if tags.get("rule_cue"):
            score += 0.25
        if tags.get("housekeeping"):
            score -= 0.75
        scored.append((score, index, sentence))
    return sorted(scored, key=lambda item: (-item[0], item[1]))[0][2]


async def _capture_visual_span_for_packet(
    *,
    video_id: int,
    packet: dict[str, Any],
    source_path: Optional[Path],
    ffmpeg_path: Optional[str],
) -> dict[str, Any]:
    anchor_sentence = _select_anchor_sentence_for_packet(packet)
    if anchor_sentence is None:
        frame_time_seconds = (
            float(packet.get("start_seconds") or 0.0) + float(packet.get("end_seconds") or 0.0)
        ) / 2.0
    else:
        frame_time_seconds = (
            float(anchor_sentence.get("start_seconds") or 0.0)
            + float(anchor_sentence.get("end_seconds") or 0.0)
        ) / 2.0

    packet_dir = FRAME_DIR / f"video_{video_id}" / "notebook" / f"span_{int(packet['seq_no']):03d}"
    packet_dir.mkdir(parents=True, exist_ok=True)
    fallback_reason = None
    if source_path is None or not source_path.exists():
        fallback_reason = "Video source file is missing"
    elif not ffmpeg_path:
        fallback_reason = "No ffmpeg executable is available"

    if fallback_reason is None and source_path is not None:
        try:
            artifact = await asyncio.to_thread(
                _extract_real_frame,
                source_path=source_path,
                segment_dir=packet_dir,
                frame_index=1,
                frame_time_seconds=max(frame_time_seconds, 0.0),
            )
        except Exception as exc:
            artifact = _write_placeholder_frame(
                segment=packet,
                segment_dir=packet_dir,
                frame_index=1,
                fallback_reason=str(exc),
            )
    else:
        artifact = _write_placeholder_frame(
            segment=packet,
            segment_dir=packet_dir,
            frame_index=1,
            fallback_reason=fallback_reason,
        )

    artifact_vision_json = artifact.get("vision_json")
    if isinstance(artifact_vision_json, dict):
        artifact_vision_json = {
            **artifact_vision_json,
            "source_packet_seq_no": int(packet["seq_no"]),
            "source_sentence_seq_no": int(anchor_sentence["seq_no"]) if anchor_sentence else None,
            "target_time_seconds": round(frame_time_seconds, 3),
        }
    else:
        artifact_vision_json = {
            "source_packet_seq_no": int(packet["seq_no"]),
            "source_sentence_seq_no": int(anchor_sentence["seq_no"]) if anchor_sentence else None,
            "target_time_seconds": round(frame_time_seconds, 3),
        }
    image_path = DATA_DIR / artifact["image_path"]
    artifact_vision_json = _build_frame_analysis_metadata(image_path, artifact_vision_json)
    ocr_payload = await asyncio.to_thread(_run_frame_ocr_sync, image_path)
    width = int(artifact.get("width") or 0)
    height = int(artifact.get("height") or 0)
    visible_bar_candidates = _extract_visible_bar_candidates(
        ocr_payload,
        frame_width=float(width or 0),
        frame_height=float(height or 0),
    )
    packet_bar_numbers = set()
    for sentence in packet.get("sentence_rows") or []:
        tags = sentence.get("semantic_tags_json") or {}
        if isinstance(tags, dict):
            packet_bar_numbers.update(
                int(value)
                for value in tags.get("bar_numbers") or []
                if isinstance(value, int)
            )
    packet_bar_numbers.update(candidate["bar_no"] for candidate in visible_bar_candidates)

    return {
        "seq_no": int(packet["seq_no"]),
        "packet_id": int(packet["id"]),
        "packet_seq_no": int(packet["seq_no"]),
        "start_seconds": round(float(packet.get("start_seconds") or 0.0), 3),
        "end_seconds": round(float(packet.get("end_seconds") or 0.0), 3),
        "frame_time_seconds": round(float(frame_time_seconds), 3),
        "image_path": artifact.get("image_path"),
        "width": artifact.get("width"),
        "height": artifact.get("height"),
        "ocr_text": (ocr_payload or {}).get("text"),
        "ocr_json": ocr_payload,
        "vision_json": artifact_vision_json,
        "content_type": str(artifact_vision_json.get("content_type") or "unknown"),
        "chart_score": float(artifact_vision_json.get("chart_score") or 0.0),
        "whiteboard_score": float(artifact_vision_json.get("whiteboard_score") or 0.0),
        "noise_score": float(artifact_vision_json.get("desktop_noise_score") or 0.0),
        "readability_score": float(artifact_vision_json.get("chart_readability_score") or 0.0),
        "bar_refs_json": sorted(packet_bar_numbers),
        "payload_json": {
            "packet_seq_no": int(packet["seq_no"]),
            "sentence_seq_nos": list(packet.get("sentence_seq_nos") or []),
            "anchor_sentence_seq_no": int(anchor_sentence["seq_no"]) if anchor_sentence else None,
            "anchor_text": _trim_text(_clean_sentence(str(anchor_sentence.get("text") or "")), 220)
            if anchor_sentence
            else None,
            "visible_bar_candidates": visible_bar_candidates,
        },
    }


def _build_visual_inventory_for_planner(
    packet_rows: list[dict[str, Any]],
    visual_spans: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    inventory = _build_segment_inventory_for_planner(packet_rows)
    span_by_packet_seq = {
        int(span["packet_seq_no"]): span
        for span in visual_spans
        if isinstance(span.get("packet_seq_no"), int)
    }
    for item in inventory:
        span = span_by_packet_seq.get(int(item["seq_no"]))
        if not span:
            continue
        item["visual_support"] = {
            "content_type": span.get("content_type"),
            "chart_score": round(float(span.get("chart_score") or 0.0), 4),
            "readability_score": round(float(span.get("readability_score") or 0.0), 4),
            "bar_refs": list(span.get("bar_refs_json") or []),
        }
    return inventory


def _build_sentence_support_quotes(
    sentence_rows: list[dict[str, Any]],
    *,
    limit: int,
    cue_words: Iterable[str] = (),
) -> list[dict[str, Any]]:
    selected_texts = _select_focus_sentences(
        [str(sentence.get("text") or "") for sentence in sentence_rows],
        limit=limit,
        cue_words=cue_words,
    )
    selected_lookup = {_clean_sentence(text).lower() for text in selected_texts}
    quotes: list[dict[str, Any]] = []
    for sentence in sentence_rows:
        text = _clean_sentence(str(sentence.get("text") or ""))
        if text.lower() not in selected_lookup:
            continue
        tags = sentence.get("semantic_tags_json") or {}
        quotes.append(
            {
                "sentence_id": int(sentence["id"]),
                "sentence_seq_no": int(sentence["seq_no"]),
                "text": text,
                "bar_numbers": list(tags.get("bar_numbers") or []) if isinstance(tags, dict) else [],
            }
        )
        if len(quotes) >= limit:
            break
    return quotes


def _pick_supporting_sentence_rows(
    sentence_rows: list[dict[str, Any]],
    *,
    point_body: str,
    point_type: str,
    bar_numbers: list[int],
    limit: int = 3,
) -> list[dict[str, Any]]:
    if not sentence_rows:
        return []

    target_bars = set(bar_numbers)
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for index, sentence in enumerate(sentence_rows):
        text = _clean_sentence(str(sentence.get("text") or ""))
        tags = sentence.get("semantic_tags_json") or {}
        if not isinstance(tags, dict):
            tags = {}
        sentence_bars = set(
            int(value)
            for value in tags.get("bar_numbers") or []
            if isinstance(value, int)
        )
        score = _topic_overlap_ratio(point_body, text) * 4.0
        if target_bars and sentence_bars:
            score += min(len(target_bars & sentence_bars), 4) * 1.4
        elif not target_bars and sentence_bars:
            score += 0.45
        if point_type == "risk" and tags.get("risk_cue"):
            score += 0.8
        if point_type == "execution" and tags.get("rule_cue"):
            score += 0.8
        if point_type in {"example", "recognition"} and tags.get("example_cue"):
            score += 0.6
        if tags.get("summary_cue"):
            score += 0.25
        scored.append((score, index, sentence))

    selected = sorted(scored, key=lambda item: (-item[0], item[1]))[:limit]
    if not selected:
        return sentence_rows[:limit]
    return [sentence for _, _, sentence in sorted(selected, key=lambda item: item[1])]


def _build_grounded_claims_from_chapter_note(
    *,
    chapter_note: dict[str, Any],
    transcript_text: str,
    chapter_packets: list[dict[str, Any]],
    allow_fallback: bool = True,
) -> list[dict[str, Any]]:
    packets_by_seq = {int(packet["seq_no"]): packet for packet in chapter_packets}
    chapter_sentence_rows = [
        sentence
        for packet in chapter_packets
        for sentence in packet.get("sentence_rows") or []
    ]
    claims: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw_point in chapter_note.get("key_points") or []:
        if not isinstance(raw_point, dict):
            continue
        point_title = _clean_sentence(str(raw_point.get("title") or ""))
        point_body = _clean_sentence(str(raw_point.get("body") or ""))
        if not point_title or not point_body:
            continue
        dedupe_key = f"{point_title}::{point_body}".lower()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        point_type = _point_type_from_chapter_note(str(raw_point.get("point_type") or ""))
        packet_seq_nos = [
            int(seq_no)
            for seq_no in raw_point.get("evidence_segment_seq_nos") or []
            if isinstance(seq_no, int) and seq_no in packets_by_seq
        ]
        source_packets = [packets_by_seq[seq_no] for seq_no in packet_seq_nos] or chapter_packets
        source_sentence_rows = [
            sentence
            for packet in source_packets
            for sentence in packet.get("sentence_rows") or []
        ] or chapter_sentence_rows
        bar_numbers = _merge_bar_numbers(point_body, raw_point.get("bar_numbers") or [])
        supporting_rows = _pick_supporting_sentence_rows(
            source_sentence_rows,
            point_body=point_body,
            point_type=point_type,
            bar_numbers=bar_numbers,
            limit=3,
        )
        claims.append(
            {
                "seq_no": len(claims) + 1,
                "point_title": point_title,
                "point_body": point_body,
                "point_type": point_type,
                "packet_seq_nos": packet_seq_nos or [int(packet["seq_no"]) for packet in source_packets[:2]],
                "sentence_ids": [int(sentence["id"]) for sentence in supporting_rows],
                "sentence_seq_nos": [int(sentence["seq_no"]) for sentence in supporting_rows],
                "supporting_quotes": [
                    _trim_text(_clean_sentence(str(sentence.get("text") or "")), 220)
                    for sentence in supporting_rows
                ],
                "bar_numbers_json": bar_numbers,
                "needs_visual_support": bool(
                    bar_numbers or point_type in {"example", "recognition", "execution"}
                ),
                "importance_score": 0.96
                if point_type in {"definition", "execution", "importance"}
                else 0.86,
            }
        )
        if len(claims) >= 5:
            break

    if claims:
        return claims

    if not allow_fallback:
        raise ValueError("Chapter note did not produce any usable grounded key points.")

    fallback_points = _build_chapter_points(
        detail_points=[],
        transcript_text=transcript_text,
        source_segment_ids=[int(packet["id"]) for packet in chapter_packets],
    )
    for point in fallback_points[:4]:
        supporting_rows = _pick_supporting_sentence_rows(
            chapter_sentence_rows,
            point_body=point["point_body"],
            point_type=point["point_type"],
            bar_numbers=list(point["bar_numbers_json"] or []),
            limit=3,
        )
        claims.append(
            {
                "seq_no": len(claims) + 1,
                "point_title": point["point_title"],
                "point_body": point["point_body"],
                "point_type": point["point_type"],
                "packet_seq_nos": [int(packet["seq_no"]) for packet in chapter_packets[:2]],
                "sentence_ids": [int(sentence["id"]) for sentence in supporting_rows],
                "sentence_seq_nos": [int(sentence["seq_no"]) for sentence in supporting_rows],
                "supporting_quotes": [
                    _trim_text(_clean_sentence(str(sentence.get("text") or "")), 220)
                    for sentence in supporting_rows
                ],
                "bar_numbers_json": list(point["bar_numbers_json"] or []),
                "needs_visual_support": bool(point["bar_numbers_json"]),
                "importance_score": float(point["importance_score"]),
            }
        )
    return claims


def _build_chapter_evidence_summary(
    *,
    sentence_rows: list[dict[str, Any]],
    visual_span_ids: list[int],
    bar_numbers: list[int],
) -> str:
    if not sentence_rows:
        return "当前章节缺少有效证据。"
    sentence_start = int(sentence_rows[0]["seq_no"])
    sentence_end = int(sentence_rows[-1]["seq_no"])
    bits = [f"证据覆盖句子 {sentence_start}-{sentence_end}"]
    if visual_span_ids:
        bits.append(f"{len(visual_span_ids)} 个视觉证据窗口")
    formatted_bars = _format_bar_references(bar_numbers)
    if formatted_bars:
        bits.append(f"bars {formatted_bars}")
    return "，".join(bits) + "。"


def _visual_span_region_for_bars(
    visual_span: dict[str, Any],
    *,
    target_bars: list[int],
    asset_role: str,
) -> dict[str, float]:
    if asset_role == "whiteboard":
        return {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    width = float(visual_span.get("width") or 0.0)
    height = float(visual_span.get("height") or 0.0)
    ocr_payload = visual_span.get("ocr_json")
    if not isinstance(ocr_payload, dict):
        ocr_payload = _decode_json_field(ocr_payload)
    candidates = _extract_visible_bar_candidates(
        ocr_payload if isinstance(ocr_payload, dict) else None,
        frame_width=width,
        frame_height=height,
    )
    alignment = _infer_bar_region_from_candidates(target_bars, candidates, frame_width=width) if target_bars else None
    if alignment is not None:
        return {
            "x": float(alignment["image_x"]),
            "y": float(alignment["image_y"]),
            "w": float(alignment["image_w"]),
            "h": float(alignment["image_h"]),
        }
    return dict(FALLBACK_LINK_REGION)


async def _cleanup_zero_based_notebook(video_id: int, db: aiosqlite.Connection):
    async with db.execute(
        """
        SELECT image_path
        FROM video_visual_spans
        WHERE video_id=?
        """,
        (video_id,),
    ) as cur:
        span_rows = await cur.fetchall()
    async with db.execute(
        """
        SELECT image_path
        FROM chapter_visuals
        WHERE chapter_id IN (SELECT id FROM note_chapters WHERE video_id=?)
        """,
        (video_id,),
    ) as cur:
        visual_rows = await cur.fetchall()

    for row in [*span_rows, *visual_rows]:
        relative_path = row["image_path"]
        if not relative_path:
            continue
        try:
            (DATA_DIR / relative_path).unlink(missing_ok=True)
        except TypeError:
            path = DATA_DIR / relative_path
            if path.exists():
                path.unlink()

    await db.execute("DELETE FROM chapter_visuals WHERE chapter_id IN (SELECT id FROM note_chapters WHERE video_id=?)", (video_id,))
    await db.execute("DELETE FROM chapter_evidence_links WHERE chapter_id IN (SELECT id FROM note_chapters WHERE video_id=?)", (video_id,))
    await db.execute("DELETE FROM chapter_claims WHERE chapter_id IN (SELECT id FROM note_chapters WHERE video_id=?)", (video_id,))
    await db.execute("DELETE FROM note_chapters WHERE video_id=?", (video_id,))
    await db.execute("DELETE FROM video_story_maps WHERE video_id=?", (video_id,))
    await db.execute("DELETE FROM video_visual_spans WHERE video_id=?", (video_id,))
    await db.execute("DELETE FROM video_sentences WHERE video_id=?", (video_id,))

def _normalize_grouped_transcript_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized_items: list[dict[str, Any]] = []
    for item in items:
        text = _clean_sentence(str(item.get("text") or ""))
        if not text:
            continue
        start_seconds = _coerce_float(item.get("start_seconds"), 0.0)
        end_seconds = _coerce_float(item.get("end_seconds"), start_seconds)
        if end_seconds <= start_seconds:
            end_seconds = start_seconds + 0.8
        normalized_items.append(
            {
                "text": text,
                "start_seconds": round(start_seconds, 3),
                "end_seconds": round(end_seconds, 3),
                "visual_score": _score_visual_frame_text(text),
                "chapter_cue": _looks_like_chapter_transition(text),
            }
        )
    return normalized_items


def _build_segment_frame_hints(
    items: list[dict[str, Any]],
    *,
    segment_start: float,
    segment_end: float,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if not items:
        return []

    duration = max(segment_end - segment_start, 1.0)
    min_spacing = max(1.2, duration / max(limit * 2.5, 3))
    candidates = sorted(
        (
            {
                "time": round(
                    max(
                        segment_start,
                        min((float(item["start_seconds"]) + float(item["end_seconds"])) / 2.0, segment_end),
                    ),
                    3,
                ),
                "score": float(item.get("visual_score") or 0.0),
                "reason": _trim_text(str(item.get("text") or ""), 120),
            }
            for item in items
            if float(item.get("visual_score") or 0.0) > 0
        ),
        key=lambda entry: (-entry["score"], entry["time"]),
    )

    hints: list[dict[str, Any]] = []
    for candidate in candidates:
        if any(abs(candidate["time"] - hint["time"]) < min_spacing for hint in hints):
            continue
        hints.append(candidate)
        if len(hints) >= limit:
            break
    return hints


def _should_split_transcript_group(
    current_group: list[dict[str, Any]],
    next_item: dict[str, Any],
    *,
    max_segment_seconds: float,
    min_segment_seconds: float,
) -> bool:
    if not current_group:
        return False

    current_start = _coerce_float(current_group[0].get("start_seconds"), 0.0)
    current_end = _coerce_float(current_group[-1].get("end_seconds"), current_start)
    next_start = _coerce_float(next_item.get("start_seconds"), current_end)
    next_end = _coerce_float(next_item.get("end_seconds"), next_start)
    if next_end <= next_start:
        next_end = next_start + 0.8

    current_duration = max(current_end - current_start, 0.0)
    projected_duration = max(next_end - current_start, current_duration)
    if projected_duration > max_segment_seconds:
        return True

    if current_duration < min_segment_seconds:
        return False

    gap_seconds = max(0.0, next_start - current_end)
    next_text = _clean_sentence(str(next_item.get("text") or ""))
    recent_text = " ".join(_clean_sentence(str(item.get("text") or "")) for item in current_group[-4:])
    topic_overlap = _topic_overlap_ratio(recent_text, next_text)
    transition_cue = _looks_like_chapter_transition(next_text)
    next_visual_score = _score_visual_frame_text(next_text)

    if gap_seconds >= 6.0:
        return True
    if transition_cue and gap_seconds >= 2.5:
        return True
    if transition_cue and topic_overlap < 0.34:
        return True
    if projected_duration >= max_segment_seconds * 0.72 and topic_overlap < 0.16:
        return True
    if projected_duration >= max_segment_seconds * 0.65 and transition_cue and next_visual_score >= 2.4:
        return True
    return False


def _group_transcript_segments(
    transcript_segments: list[dict[str, Any]],
    max_segment_seconds: float,
    min_segment_seconds: float,
) -> list[dict[str, Any]]:
    if not transcript_segments:
        return []

    groups: list[list[dict[str, Any]]] = []
    current_group: list[dict[str, Any]] = []

    for raw_item in transcript_segments:
        item = {
            **raw_item,
            "text": _clean_sentence(str(raw_item.get("text") or "")),
        }
        if not item["text"]:
            continue

        if not current_group:
            current_group = [item]
            continue

        if _should_split_transcript_group(
            current_group,
            item,
            max_segment_seconds=max_segment_seconds,
            min_segment_seconds=min_segment_seconds,
        ):
            groups.append(current_group)
            current_group = [item]
        else:
            current_group.append(item)

    if current_group:
        groups.append(current_group)

    if len(groups) > 1:
        last_group = groups[-1]
        first_start = float(last_group[0].get("start_seconds", 0.0))
        last_end = float(last_group[-1].get("end_seconds", first_start))
        if last_end - first_start < min_segment_seconds:
            groups[-2].extend(groups.pop())

    normalized_groups: list[dict[str, Any]] = []
    for index, items in enumerate(groups, start=1):
        text = "\n".join(item.get("text", "").strip() for item in items if item.get("text"))
        start = float(items[0].get("start_seconds", 0.0))
        end = float(items[-1].get("end_seconds", start + 1.0))
        title = _make_segment_title(text, index)
        key_topic = _infer_segment_key_topic(title, text)
        transcript_items = _normalize_grouped_transcript_items(items)
        normalized_groups.append(
            {
                "seq_no": index,
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "segment_type": "chapter",
                "title": title,
                "transcript_text": text.strip(),
                "transcript_json": {
                    "source": "transcript",
                    "chapter_focus": key_topic,
                    "items": transcript_items,
                    "frame_hints": _build_segment_frame_hints(
                        transcript_items,
                        segment_start=start,
                        segment_end=end,
                    ),
                },
                "speaker_notes": f"Auto-generated chapter focus: {key_topic}",
                "key_topic": key_topic,
            }
        )
    return normalized_groups


def _build_placeholder_svg(
    title: str,
    subtitle: str,
    transcript_snippet: str,
    width: int = 1280,
    height: int = 720,
) -> str:
    safe_title = html.escape(title)
    safe_subtitle = html.escape(subtitle)
    safe_body = html.escape(transcript_snippet or "No transcript preview available.")
    lines = []
    max_line_length = 38
    for index in range(0, len(safe_body), max_line_length):
        lines.append(safe_body[index:index + max_line_length])
    if not lines:
        lines = ["No transcript preview available."]

    text_spans = []
    base_y = 250
    for idx, line in enumerate(lines[:6]):
        text_spans.append(
            f'<tspan x="100" y="{base_y + idx * 42}" font-size="28" fill="#cbd5e1">{line}</tspan>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="bg" x1="0" x2="1" y1="0" y2="1">
      <stop offset="0%" stop-color="#0f172a" />
      <stop offset="100%" stop-color="#1e293b" />
    </linearGradient>
  </defs>
  <rect width="{width}" height="{height}" fill="url(#bg)" />
  <rect x="72" y="112" width="{width - 144}" height="{height - 224}" rx="24" fill="#111827" stroke="#334155" stroke-width="2" />
  <rect x="120" y="160" width="{width - 240}" height="320" rx="18" fill="#020617" stroke="#475569" stroke-dasharray="10 8" />
  <text x="100" y="84" font-size="42" font-weight="700" fill="#f8fafc">{safe_title}</text>
  <text x="100" y="132" font-size="24" fill="#94a3b8">{safe_subtitle}</text>
  <text>{''.join(text_spans)}</text>
  <text x="{width - 220}" y="{height - 60}" font-size="22" fill="#64748b">Placeholder frame</text>
</svg>
"""


def _load_image_size(path: Path) -> tuple[Optional[int], Optional[int]]:
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - optional dependency path
        return None, None

    try:
        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception:
        return None, None


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _analyze_frame_image(image_path: Path) -> Optional[dict[str, Any]]:
    try:
        from PIL import Image, ImageStat
    except Exception:  # pragma: no cover - optional dependency path
        return None

    try:
        with Image.open(image_path) as image:
            rgb_image = image.convert("RGB")
            sample = rgb_image.resize((160, 90))
            grayscale = sample.convert("L")
            width, height = sample.size
            pixels = list(sample.getdata())
            brightness_values = [sum(pixel) / 3.0 for pixel in pixels]
            pixel_count = max(len(pixels), 1)

            dark_ratio = sum(1 for value in brightness_values if value <= 42.0) / pixel_count
            bright_ratio = sum(1 for value in brightness_values if value >= 224.0) / pixel_count
            near_white_ratio = (
                sum(1 for red, green, blue in pixels if red >= 235 and green >= 235 and blue >= 235) / pixel_count
            )
            near_black_ratio = (
                sum(1 for red, green, blue in pixels if red <= 26 and green <= 26 and blue <= 26) / pixel_count
            )
            colorful_ratio = (
                sum(
                    1
                    for red, green, blue in pixels
                    if max(red, green, blue) - min(red, green, blue) >= 34 and max(red, green, blue) >= 78
                )
                / pixel_count
            )

            gray_pixels = list(grayscale.getdata())
            edge_hits = 0
            edge_total = 0
            for y in range(height):
                row_offset = y * width
                for x in range(width):
                    current = gray_pixels[row_offset + x]
                    if x + 1 < width:
                        edge_total += 1
                        if abs(current - gray_pixels[row_offset + x + 1]) >= 24:
                            edge_hits += 1
                    if y + 1 < height:
                        edge_total += 1
                        if abs(current - gray_pixels[row_offset + x + width]) >= 24:
                            edge_hits += 1
            edge_density = edge_hits / max(edge_total, 1)

            def _crop_stats(left_ratio: float, top_ratio: float, right_ratio: float, bottom_ratio: float) -> tuple[float, float]:
                left = max(0, min(width - 1, int(width * left_ratio)))
                top = max(0, min(height - 1, int(height * top_ratio)))
                right = max(left + 1, min(width, int(width * right_ratio)))
                bottom = max(top + 1, min(height, int(height * bottom_ratio)))
                crop = sample.crop((left, top, right, bottom))
                stat = ImageStat.Stat(crop.convert("L"))
                mean_value = float(stat.mean[0]) if stat.mean else 0.0
                stddev_value = float(stat.stddev[0]) if stat.stddev else 0.0
                crop_pixels = list(crop.getdata())
                crop_dark_ratio = (
                    sum(1 for red, green, blue in crop_pixels if (red + green + blue) / 3.0 <= 42.0)
                    / max(len(crop_pixels), 1)
                )
                return crop_dark_ratio, stddev_value + mean_value * 0.02

            central_dark_ratio, central_contrast = _crop_stats(0.18, 0.16, 0.86, 0.9)
            header_dark_ratio, header_contrast = _crop_stats(0.0, 0.0, 1.0, 0.15)
            right_axis_dark_ratio, right_axis_contrast = _crop_stats(0.88, 0.05, 1.0, 0.95)
            bottom_axis_dark_ratio, bottom_axis_contrast = _crop_stats(0.06, 0.82, 0.96, 1.0)

            chart_score = _clamp_unit(
                edge_density * 3.1
                + colorful_ratio * 1.4
                + min((right_axis_contrast + bottom_axis_contrast) / 90.0, 0.9)
                - central_dark_ratio * 0.9
                - near_white_ratio * 0.25
            )
            whiteboard_score = _clamp_unit(
                near_white_ratio * 1.25
                + bright_ratio * 0.45
                + header_dark_ratio * 0.4
                - edge_density * 0.45
                - colorful_ratio * 0.4
                - central_dark_ratio * 0.15
            )
            desktop_noise_score = _clamp_unit(
                central_dark_ratio * 1.55
                + near_black_ratio * 0.9
                + dark_ratio * 0.4
                + max(header_dark_ratio - 0.45, 0.0) * 0.6
                - bright_ratio * 0.2
            )
            occlusion_score = _clamp_unit(central_dark_ratio * 1.2 + max(header_dark_ratio - 0.35, 0.0) * 0.55)
            chart_readability_score = _clamp_unit(
                chart_score * 0.8
                + min(right_axis_contrast / 70.0, 0.45)
                + min(bottom_axis_contrast / 75.0, 0.35)
                - occlusion_score * 0.6
            )
            visual_quality_score = _clamp_unit(
                max(chart_readability_score, whiteboard_score * 0.92) - desktop_noise_score * 0.7
            )

            content_type = "mixed"
            if desktop_noise_score >= max(0.7, chart_score + 0.12, whiteboard_score + 0.12):
                content_type = "desktop_noise"
            elif whiteboard_score >= max(0.62, chart_score + 0.08):
                content_type = "whiteboard"
            elif chart_score >= 0.46:
                content_type = "chart"

            return {
                "analysis_version": 1,
                "content_type": content_type,
                "dark_ratio": round(dark_ratio, 4),
                "bright_ratio": round(bright_ratio, 4),
                "near_white_ratio": round(near_white_ratio, 4),
                "near_black_ratio": round(near_black_ratio, 4),
                "colorful_ratio": round(colorful_ratio, 4),
                "edge_density": round(edge_density, 4),
                "central_dark_ratio": round(central_dark_ratio, 4),
                "header_dark_ratio": round(header_dark_ratio, 4),
                "right_axis_contrast": round(right_axis_contrast, 4),
                "bottom_axis_contrast": round(bottom_axis_contrast, 4),
                "central_contrast": round(central_contrast, 4),
                "chart_score": round(chart_score, 4),
                "whiteboard_score": round(whiteboard_score, 4),
                "desktop_noise_score": round(desktop_noise_score, 4),
                "occlusion_score": round(occlusion_score, 4),
                "chart_readability_score": round(chart_readability_score, 4),
                "visual_quality_score": round(visual_quality_score, 4),
                "classifier": "pillow_stats",
            }
    except Exception:
        return None


def _build_frame_analysis_metadata(image_path: Path, existing_vision_json: dict[str, Any]) -> dict[str, Any]:
    vision_json = dict(existing_vision_json)
    mode = str(vision_json.get("mode") or "")
    if mode.startswith("placeholder"):
        vision_json.setdefault("content_type", "placeholder")
        vision_json.setdefault("chart_score", 0.0)
        vision_json.setdefault("whiteboard_score", 0.0)
        vision_json.setdefault("desktop_noise_score", 0.0)
        vision_json.setdefault("occlusion_score", 0.0)
        vision_json.setdefault("chart_readability_score", 0.0)
        vision_json.setdefault("visual_quality_score", 0.12)
        return vision_json

    analysis = _analyze_frame_image(image_path)
    if analysis:
        vision_json.update(analysis)
    else:
        vision_json.setdefault("content_type", "unknown")
        vision_json.setdefault("visual_quality_score", 0.45)
        vision_json.setdefault("chart_readability_score", 0.0)
        vision_json.setdefault("whiteboard_score", 0.0)
        vision_json.setdefault("desktop_noise_score", 0.0)
        vision_json.setdefault("occlusion_score", 0.0)
    return vision_json


def _write_placeholder_frame(
    *,
    segment: dict[str, Any],
    segment_dir: Path,
    frame_index: int,
    fallback_reason: Optional[str] = None,
) -> dict[str, Any]:
    subtitle = (
        f"{segment['start_seconds']:.1f}s - {segment['end_seconds']:.1f}s | "
        f"segment {segment['seq_no']}"
    )
    transcript_snippet = _summarize_text(segment.get("transcript_text") or "", "Transcript")
    svg_content = _build_placeholder_svg(
        segment.get("title") or f"Segment {segment['seq_no']}",
        subtitle,
        transcript_snippet,
    )
    frame_file = segment_dir / f"frame_{frame_index:02d}.svg"
    frame_file.write_text(svg_content, encoding="utf-8")

    vision_json: dict[str, Any] = {
        "generated_by": "system",
        "mode": "placeholder_svg",
        "chart_region": {"x": 120, "y": 160, "w": 1040, "h": 320},
    }
    short_reason = _short_reason(fallback_reason)
    if short_reason:
        vision_json["fallback_reason"] = short_reason

    return {
        "image_path": str(frame_file.relative_to(DATA_DIR)),
        "width": 1280,
        "height": 720,
        "vision_json": vision_json,
        "mode": "placeholder_svg",
    }


def _extract_real_frame(
    *,
    source_path: Path,
    segment_dir: Path,
    frame_index: int,
    frame_time_seconds: float,
) -> dict[str, Any]:
    pyav_error = None
    try:
        return _extract_real_frame_with_pyav(
            source_path=source_path,
            segment_dir=segment_dir,
            frame_index=frame_index,
            frame_time_seconds=frame_time_seconds,
        )
    except Exception as exc:
        pyav_error = exc

    try:
        return _extract_real_frame_with_ffmpeg(
            source_path=source_path,
            segment_dir=segment_dir,
            frame_index=frame_index,
            frame_time_seconds=frame_time_seconds,
        )
    except Exception as exc:
        if pyav_error is not None:
            raise RuntimeError(
                f"pyav failed: {_short_reason(str(pyav_error))}; ffmpeg failed: {_short_reason(str(exc))}"
            ) from exc
        raise


def _extract_real_frame_with_pyav(
    *,
    source_path: Path,
    segment_dir: Path,
    frame_index: int,
    frame_time_seconds: float,
) -> dict[str, Any]:
    try:
        import av
    except Exception as exc:  # pragma: no cover - optional dependency path
        raise RuntimeError("PyAV is not installed") from exc

    if not source_path.exists():
        raise RuntimeError(f"Video source file is missing: {source_path}")

    frame_file = segment_dir / f"frame_{frame_index:02d}.jpg"
    with av.open(str(source_path)) as container:
        video_stream = next(
            (stream for stream in container.streams if stream.type == "video"),
            None,
        )
        if video_stream is None:
            raise RuntimeError("No video stream found")

        if video_stream.time_base is not None:
            try:
                seek_target = max(int(frame_time_seconds / float(video_stream.time_base)), 0)
                container.seek(seek_target, stream=video_stream, backward=True)
            except Exception:
                pass

        selected_frame = None
        best_delta: Optional[float] = None
        for frame in container.decode(video=video_stream.index):
            current_time = frame.time
            if current_time is None and frame.pts is not None and video_stream.time_base is not None:
                current_time = float(frame.pts * video_stream.time_base)

            if current_time is None:
                if selected_frame is None:
                    selected_frame = frame
                continue

            delta = abs(float(current_time) - frame_time_seconds)
            if best_delta is None or delta <= best_delta:
                selected_frame = frame
                best_delta = delta

            if float(current_time) >= frame_time_seconds:
                break

        if selected_frame is None:
            raise RuntimeError("Unable to decode a video frame near the requested timestamp")

        image = selected_frame.to_image().convert("RGB")
        image.save(frame_file, format="JPEG", quality=90)

    width, height = _load_image_size(frame_file)
    return {
        "image_path": str(frame_file.relative_to(DATA_DIR)),
        "width": width,
        "height": height,
        "vision_json": {
            "generated_by": "system",
            "mode": "pyav_frame",
            "extractor": "pyav",
            "frame_time_seconds": round(frame_time_seconds, 3),
        },
        "mode": "pyav",
    }


def _extract_real_frame_with_ffmpeg(
    *,
    source_path: Path,
    segment_dir: Path,
    frame_index: int,
    frame_time_seconds: float,
) -> dict[str, Any]:
    ffmpeg_path = resolve_ffmpeg_path()
    if not ffmpeg_path:
        raise RuntimeError("No ffmpeg executable is available")
    if not source_path.exists():
        raise RuntimeError(f"Video source file is missing: {source_path}")

    frame_file = segment_dir / f"frame_{frame_index:02d}.jpg"
    completed = subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-loglevel",
            "error",
            "-ss",
            f"{max(frame_time_seconds, 0.0):.3f}",
            "-i",
            str(source_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(frame_file),
        ],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0 or not frame_file.exists():
        reason = completed.stderr.strip() or completed.stdout.strip() or "ffmpeg extraction failed"
        raise RuntimeError(reason)

    width, height = _load_image_size(frame_file)
    return {
        "image_path": str(frame_file.relative_to(DATA_DIR)),
        "width": width,
        "height": height,
        "vision_json": {
            "generated_by": "system",
            "mode": "ffmpeg_frame",
            "extractor": Path(ffmpeg_path).name,
            "frame_time_seconds": round(frame_time_seconds, 3),
        },
        "mode": "ffmpeg",
    }


async def _write_transcript_artifacts(
    video_id: int,
    transcript_payload: dict[str, Any],
) -> dict[str, str]:
    folder = TRANSCRIPT_DIR / f"video_{video_id}"
    folder.mkdir(parents=True, exist_ok=True)

    transcript_path = folder / "transcript.json"
    transcript_text_path = folder / "transcript.txt"

    transcript_path.write_text(_json_dumps(transcript_payload), encoding="utf-8")
    transcript_text_path.write_text(transcript_payload.get("text", ""), encoding="utf-8")

    return {
        "transcript_path": str(transcript_path.relative_to(DATA_DIR)),
        "transcript_text_path": str(transcript_text_path.relative_to(DATA_DIR)),
    }


async def _create_job(
    video_id: int,
    job_type: str,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
) -> int:
    cur = await db.execute(
        """
        INSERT INTO processing_jobs (video_id, job_type, status, progress, input_json)
        VALUES (?, ?, 'queued', 0, ?)
        """,
        (video_id, job_type, _json_dumps(options or {})),
    )
    await db.commit()
    return int(cur.lastrowid)


async def _update_job_status(
    video_id: int,
    job_id: int,
    job_type: str,
    db: aiosqlite.Connection,
    *,
    status: str,
    progress: Optional[float] = None,
    status_message: Optional[str] = None,
    output_json: Any = None,
    error_message: Optional[str] = None,
    mark_started: bool = False,
    mark_finished: bool = False,
):
    clauses = ["status=?"]
    params: list[Any] = [status]
    if progress is not None:
        clauses.append("progress=?")
        params.append(progress)
    if status_message is not None:
        clauses.append("status_message=?")
        params.append(status_message)
    if output_json is not None:
        clauses.append("output_json=?")
        params.append(_json_dumps(output_json))
    if error_message is not None:
        clauses.append("error_message=?")
        params.append(error_message)
    if mark_started:
        clauses.append("started_at=datetime('now')")
    if mark_finished:
        clauses.append("finished_at=datetime('now')")

    params.extend([job_id, video_id])
    await db.execute(
        f"UPDATE processing_jobs SET {', '.join(clauses)}, updated_at=datetime('now') WHERE id=? AND video_id=?",
        params,
    )

    status_field = STATUS_FIELD_BY_JOB_TYPE.get(job_type)
    if status_field:
        video_status = "ready" if status == "succeeded" else status
        await db.execute(
            f"UPDATE videos SET {status_field}=?, updated_at=datetime('now') WHERE id=?",
            (video_status, video_id),
        )
    else:
        await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))

    await db.commit()


async def _update_job_progress(
    video_id: int,
    job_id: int,
    job_type: str,
    db: aiosqlite.Connection,
    progress: float,
    *,
    status_message: Optional[str] = None,
):
    await _raise_if_job_cancel_requested(job_id, db)
    normalized_progress = max(0.0, min(progress, 0.99))
    await _update_job_status(
        video_id,
        job_id,
        job_type,
        db,
        status="running",
        progress=normalized_progress,
        status_message=status_message,
    )


async def run_transcription(
    video_id: int,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
    *,
    job_id: Optional[int] = None,
    job_type: str = "transcribe",
) -> dict[str, Any]:
    options = options or {}
    video = dict(await _get_video_row(video_id, db))
    duration_seconds = video.get("duration_seconds")
    warnings: list[str] = []
    explicit_language_override = "language" in options
    selected_language = _normalize_language_option(options.get("language"))
    if not explicit_language_override:
        selected_language = _normalize_language_option(video.get("language"))

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.2,
            status_message="Loading video metadata",
        )

    if options.get("transcript_json") is not None:
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.32,
                status_message="Normalizing provided transcript JSON",
            )
        transcript_payload = _normalize_transcript_json(
            options.get("transcript_json"),
            duration_seconds,
        )
    elif options.get("transcript_text"):
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.32,
                status_message="Normalizing provided transcript text",
            )
        transcript_payload = _normalize_transcript_text(
            str(options.get("transcript_text")),
            duration_seconds,
            "provided_text",
        )
    else:
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.45,
                status_message="Running transcription model",
            )
        transcript_payload = None
        source_path = DATA_DIR / video["source_path"] if video.get("source_path") else None
        if source_path and source_path.exists():
            model_name = str(options.get("model") or options.get("model_name") or "tiny")
            beam_size = int(options.get("beam_size", 1))
            vad_filter = bool(options.get("vad_filter", True))

            try:
                if job_id is not None:
                    await _raise_if_job_cancel_requested(job_id, db)
                transcript_payload = await _run_cancelable_thread_call(
                    transcribe_video,
                    source_path,
                    job_id=job_id,
                    db=db,
                    language=selected_language,
                    model_name=model_name,
                    beam_size=beam_size,
                    vad_filter=vad_filter,
                )
            except Exception as exc:
                warnings.append(f"Real transcription fallback: {_short_reason(str(exc))}")

        if transcript_payload is None:
            if job_id is not None:
                await _update_job_progress(
                    video_id,
                    job_id,
                    job_type,
                    db,
                    0.68,
                    status_message="Building fallback transcript",
                )
            transcript_payload = _build_fallback_transcript(
                video,
                warnings[0] if warnings else None,
            )

    if job_id is not None:
        await _raise_if_job_cancel_requested(job_id, db)
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.82,
            status_message="Writing transcript artifacts",
        )
    artifact_paths = await _write_transcript_artifacts(video_id, transcript_payload)
    detected_language = _normalize_language_option(transcript_payload.get("language"))
    language_to_store = detected_language if detected_language is not None else selected_language
    await db.execute(
        "UPDATE videos SET language=?, updated_at=datetime('now') WHERE id=?",
        (language_to_store, video_id),
    )
    await db.commit()
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.94,
            status_message="Finalizing transcript",
        )
    result = {
        "mode": transcript_payload["mode"],
        "segment_count": len(transcript_payload["segments"]),
        "text_preview": _summarize_text(transcript_payload.get("text", ""), "Transcript"),
        "transcript_path": artifact_paths["transcript_path"],
        "transcript_text_path": artifact_paths["transcript_text_path"],
        "transcript": transcript_payload,
    }
    if warnings:
        result["warnings"] = warnings
    return result


async def run_segmentation(
    video_id: int,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
    *,
    job_id: Optional[int] = None,
    job_type: str = "segment",
) -> dict[str, Any]:
    options = options or {}
    overwrite_existing = bool(options.get("overwrite_existing", False))

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.18,
            status_message="Checking existing segments",
        )

    async with db.execute(
        "SELECT COUNT(*) AS count FROM video_segments WHERE video_id=?",
        (video_id,),
    ) as cur:
        existing_row = await cur.fetchone()
    existing_count = int(existing_row["count"])
    if existing_count > 0 and not overwrite_existing:
        raise ValueError("Video already has segments. Pass overwrite_existing=true to replace them.")

    if job_id is not None:
        await _raise_if_job_cancel_requested(job_id, db)
    if existing_count > 0 and overwrite_existing:
        await _cleanup_frame_files_for_video(video_id, db)
        await db.execute("DELETE FROM video_segments WHERE video_id=?", (video_id,))
        await db.commit()

    transcript = await _load_latest_transcript(video_id, db)
    transcript_segments = transcript.get("segments") or []
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.3,
            status_message="Loading transcript",
        )

    max_segment_seconds = float(options.get("max_segment_seconds", 120.0))
    min_segment_seconds = float(options.get("min_segment_seconds", 30.0))
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.4,
            status_message="Grouping transcript into segments",
        )
    grouped_segments = _group_transcript_segments(
        transcript_segments,
        max_segment_seconds=max_segment_seconds,
        min_segment_seconds=min_segment_seconds,
    )
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.45,
            status_message="Preparing segments",
        )
    if not grouped_segments:
        fallback_text = transcript.get("text") or ""
        grouped_segments = [
            {
                "seq_no": 1,
                "start_seconds": 0.0,
                "end_seconds": max(_estimate_duration_from_text(fallback_text), 60.0),
                "segment_type": "chapter",
                "title": _make_segment_title(fallback_text, 1),
                "transcript_text": fallback_text,
                "transcript_json": {
                    "source": "transcript",
                    "chapter_focus": _make_segment_title(fallback_text, 1),
                    "items": [
                        {
                            "text": fallback_text,
                            "start_seconds": 0.0,
                            "end_seconds": max(_estimate_duration_from_text(fallback_text), 60.0),
                            "visual_score": _score_visual_frame_text(fallback_text),
                            "chapter_cue": False,
                        }
                    ],
                    "frame_hints": [],
                },
                "speaker_notes": "Auto-generated fallback chapter",
                "key_topic": _make_segment_title(fallback_text, 1),
            }
        ]

    created_ids: list[int] = []
    total_segments = max(len(grouped_segments), 1)
    for index, segment in enumerate(grouped_segments, start=1):
        if job_id is not None:
            await _raise_if_job_cancel_requested(job_id, db)
        cur = await db.execute(
            """
            INSERT INTO video_segments (
                video_id, seq_no, start_seconds, end_seconds, segment_type,
                title, transcript_text, transcript_json, speaker_notes, key_topic, importance_score
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                video_id,
                segment["seq_no"],
                segment["start_seconds"],
                segment["end_seconds"],
                segment.get("segment_type") or "chapter",
                segment["title"],
                segment["transcript_text"],
                _json_dumps(segment.get("transcript_json") or {"source": "transcript"}),
                segment["speaker_notes"],
                segment["key_topic"],
                0.6,
            ),
        )
        created_ids.append(int(cur.lastrowid))
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.55 + 0.4 * (index / total_segments),
                status_message=f"Saving segment {index}/{total_segments}",
            )

    await db.commit()
    return {
        "segment_count": len(created_ids),
        "segment_ids": created_ids,
    }


async def run_frame_extraction(
    video_id: int,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
    *,
    job_id: Optional[int] = None,
    job_type: str = "extract_frames",
) -> dict[str, Any]:
    options = options or {}
    overwrite_existing = bool(options.get("overwrite_existing", False))
    frames_per_segment = max(1, min(int(options.get("frames_per_segment", 3)), 5))
    video = dict(await _get_video_row(video_id, db))
    source_path = DATA_DIR / video["source_path"] if video.get("source_path") else None
    ffmpeg_path = resolve_ffmpeg_path()

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.15,
            status_message="Checking video source and frame settings",
        )

    async with db.execute(
        """
        SELECT COUNT(*) AS count
        FROM segment_frames sf
        JOIN video_segments vs ON vs.id = sf.segment_id
        WHERE vs.video_id=?
        """,
        (video_id,),
    ) as cur:
        existing_row = await cur.fetchone()
    existing_count = int(existing_row["count"])
    if existing_count > 0 and not overwrite_existing:
        raise ValueError("Frames already exist. Pass overwrite_existing=true to replace them.")

    if job_id is not None:
        await _raise_if_job_cancel_requested(job_id, db)
    if existing_count > 0 and overwrite_existing:
        await _cleanup_frame_files_for_video(video_id, db)
        await db.execute(
            "DELETE FROM segment_frames WHERE segment_id IN (SELECT id FROM video_segments WHERE video_id=?)",
            (video_id,),
        )
        await db.commit()

    async with db.execute(
        "SELECT * FROM video_segments WHERE video_id=? ORDER BY seq_no, id",
        (video_id,),
    ) as cur:
        segment_rows = await cur.fetchall()

    if not segment_rows:
        raise ValueError("No segments found. Run /process/segment first.")

    created_ids: list[int] = []
    real_frame_count = 0
    placeholder_frame_count = 0
    total_frames = max(len(segment_rows) * frames_per_segment, 1)
    processed_frames = 0
    fallback_reason = None
    if source_path is None or not source_path.exists():
        fallback_reason = "Video source file is missing"
    elif not ffmpeg_path:
        fallback_reason = "No ffmpeg executable is available"

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.28,
            status_message="Loading segments",
        )

    for segment_row in segment_rows:
        if job_id is not None:
            await _raise_if_job_cancel_requested(job_id, db)
        segment = dict(segment_row)
        segment["transcript_json"] = _decode_json_field(segment.get("transcript_json"))
        segment_dir = FRAME_DIR / f"video_{video_id}" / f"segment_{segment['seq_no']:03d}"
        segment_dir.mkdir(parents=True, exist_ok=True)

        frame_plans = _select_frame_capture_plan(segment, frames_per_segment)
        for index, frame_plan in enumerate(frame_plans):
            if job_id is not None:
                await _raise_if_job_cancel_requested(job_id, db)
            frame_time_seconds = float(frame_plan["time"])
            artifact: dict[str, Any]
            if fallback_reason is None and source_path is not None:
                try:
                    artifact = await asyncio.to_thread(
                        _extract_real_frame,
                        source_path=source_path,
                        segment_dir=segment_dir,
                        frame_index=index + 1,
                        frame_time_seconds=frame_time_seconds,
                    )
                    real_frame_count += 1
                except Exception as exc:
                    artifact = _write_placeholder_frame(
                        segment=segment,
                        segment_dir=segment_dir,
                        frame_index=index + 1,
                        fallback_reason=str(exc),
                    )
                    placeholder_frame_count += 1
            else:
                artifact = _write_placeholder_frame(
                        segment=segment,
                        segment_dir=segment_dir,
                        frame_index=index + 1,
                        fallback_reason=fallback_reason,
                    )
                placeholder_frame_count += 1

            artifact_vision_json = artifact.get("vision_json")
            if isinstance(artifact_vision_json, dict):
                artifact_vision_json = {
                    **artifact_vision_json,
                    "selection_source": frame_plan.get("source"),
                    "selection_reason": frame_plan.get("reason"),
                    "selection_score": frame_plan.get("score"),
                    "target_time_seconds": round(frame_time_seconds, 3),
                }
            else:
                artifact_vision_json = {
                    "selection_source": frame_plan.get("source"),
                    "selection_reason": frame_plan.get("reason"),
                    "selection_score": frame_plan.get("score"),
                    "target_time_seconds": round(frame_time_seconds, 3),
                }
            artifact_vision_json = _build_frame_analysis_metadata(
                DATA_DIR / artifact["image_path"],
                artifact_vision_json,
            )

            cur = await db.execute(
                """
                INSERT INTO segment_frames (
                    segment_id, seq_no, frame_time_seconds, image_path,
                    chart_crop_path, width, height, ocr_text, ocr_json, vision_json, is_primary
                )
                VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)
                """,
                (
                    segment["id"],
                    index + 1,
                    round(frame_time_seconds, 3),
                    artifact["image_path"],
                    artifact["width"],
                    artifact["height"],
                    None,
                    None,
                    _json_dumps(artifact_vision_json),
                    1 if frame_plan.get("is_primary") else 0,
                ),
            )
            created_ids.append(int(cur.lastrowid))
            processed_frames += 1
            if job_id is not None:
                frame_action = (
                    "Generating placeholder frame"
                    if artifact.get("mode") == "placeholder_svg"
                    else "Extracting frame"
                )
                await _update_job_progress(
                    video_id,
                    job_id,
                    job_type,
                    db,
                    0.32 + 0.63 * (processed_frames / total_frames),
                    status_message=f"{frame_action} {processed_frames}/{total_frames}",
                )

    await db.commit()
    if real_frame_count and placeholder_frame_count:
        mode = "mixed"
    elif real_frame_count:
        mode = "ffmpeg"
    else:
        mode = "placeholder_svg"
    return {
        "frame_count": len(created_ids),
        "frame_ids": created_ids,
        "real_frame_count": real_frame_count,
        "placeholder_frame_count": placeholder_frame_count,
        "mode": mode,
    }


async def run_summary_generation(
    video_id: int,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
    *,
    job_id: Optional[int] = None,
    job_type: str = "summarize",
) -> dict[str, Any]:
    options = options or {}
    overwrite_existing = bool(options.get("overwrite_existing", False))
    summary_options = _normalize_summary_options(options)
    video = dict(await _get_video_row(video_id, db))

    if summary_options.get("provider_resolution_error"):
        raise ValueError(str(summary_options["provider_resolution_error"]))
    if summary_options["provider"] == SUMMARY_PROVIDER_ZHIPU and not summary_options["api_key"]:
        raise ValueError(
            "Summarize step is configured to use Zhipu, but no API key was found. "
            "Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY in the backend environment."
        )
    if summary_options["provider"] == SUMMARY_PROVIDER_DEEPSEEK and not summary_options["api_key"]:
        raise ValueError(
            "Summarize step is configured to use DeepSeek, but no API key was found. "
            "Set DEEPSEEK_API_KEY in the backend environment."
        )

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.12,
            status_message="Checking existing notebook",
        )

    async with db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM notes WHERE video_id=?) AS note_count,
            (SELECT COUNT(*) FROM video_chapters WHERE video_id=?) AS legacy_chapter_count,
            (SELECT COUNT(*) FROM note_chapters WHERE video_id=?) AS notebook_chapter_count
        """,
        (video_id, video_id, video_id),
    ) as cur:
        existing_row = await cur.fetchone()
    existing_count = (
        int(existing_row["note_count"])
        + int(existing_row["legacy_chapter_count"])
        + int(existing_row["notebook_chapter_count"])
    )
    if existing_count > 0 and not overwrite_existing:
        raise ValueError("Notebook already exists. Pass overwrite_existing=true to replace it.")

    if job_id is not None:
        await _raise_if_job_cancel_requested(job_id, db)
    if existing_count > 0 and overwrite_existing:
        await _cleanup_zero_based_notebook(video_id, db)
        await db.execute(
            "DELETE FROM note_chart_links WHERE note_id IN (SELECT id FROM notes WHERE video_id=?)",
            (video_id,),
        )
        await db.execute("DELETE FROM notes WHERE video_id=?", (video_id,))
        await db.execute("DELETE FROM video_chapter_assets WHERE chapter_id IN (SELECT id FROM video_chapters WHERE video_id=?)", (video_id,))
        await db.execute("DELETE FROM video_chapter_points WHERE chapter_id IN (SELECT id FROM video_chapters WHERE video_id=?)", (video_id,))
        await db.execute("DELETE FROM video_chapter_segments WHERE chapter_id IN (SELECT id FROM video_chapters WHERE video_id=?)", (video_id,))
        await db.execute("DELETE FROM video_chapters WHERE video_id=?", (video_id,))
        await db.execute("UPDATE videos SET summary_blueprint_json=NULL, updated_at=datetime('now') WHERE id=?", (video_id,))
        await db.commit()

    transcript_payload = await _load_latest_transcript(video_id, db)
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.22,
            status_message="Ingesting sentence evidence",
        )

    sentence_rows = _build_sentence_timeline(
        transcript_payload,
        language=_normalize_language_option(video.get("language")),
        duration_seconds=video.get("duration_seconds"),
    )
    if not sentence_rows:
        raise ValueError("Unable to build sentence evidence from transcript.")

    await db.execute("DELETE FROM video_sentences WHERE video_id=?", (video_id,))
    for sentence in sentence_rows:
        cur = await db.execute(
            """
            INSERT INTO video_sentences (
                video_id, seq_no, start_seconds, end_seconds, text, speaker, language,
                tokens_json, semantic_tags_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                video_id,
                int(sentence["seq_no"]),
                float(sentence["start_seconds"]),
                float(sentence["end_seconds"]),
                sentence["text"],
                sentence.get("speaker"),
                sentence.get("language"),
                _json_dumps(sentence.get("tokens_json") or []),
                _json_dumps(sentence.get("semantic_tags_json") or {}),
            ),
        )
        sentence["id"] = int(cur.lastrowid)

    video_duration_seconds = float(
        video.get("duration_seconds")
        or (sentence_rows[-1]["end_seconds"] if sentence_rows else 0.0)
        or _estimate_duration_from_text(transcript_payload.get("text", ""))
    )
    packet_rows = _group_sentence_rows_into_story_packets(
        sentence_rows,
        duration_seconds=video_duration_seconds,
    )
    if not packet_rows:
        raise ValueError("Unable to build story packets from sentence evidence.")

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.36,
            status_message="Building visual timeline",
        )

    source_path = DATA_DIR / video["source_path"] if video.get("source_path") else None
    ffmpeg_path = resolve_ffmpeg_path()
    await db.execute("DELETE FROM video_visual_spans WHERE video_id=?", (video_id,))
    visual_spans: list[dict[str, Any]] = []
    frames_by_packet: dict[int, list[dict[str, Any]]] = {}
    total_packets = max(len(packet_rows), 1)
    loop = asyncio.get_running_loop()
    for index, packet in enumerate(packet_rows, start=1):
        if job_id is not None:
            await _raise_if_job_cancel_requested(job_id, db)
        visual_span = await _await_cancelable_task(
            asyncio.create_task(
                _capture_visual_span_for_packet(
                    video_id=video_id,
                    packet=packet,
                    source_path=source_path,
                    ffmpeg_path=ffmpeg_path,
                )
            ),
            job_id=job_id,
            db=db,
        )
        cur = await db.execute(
            """
            INSERT INTO video_visual_spans (
                video_id, seq_no, start_seconds, end_seconds, frame_time_seconds,
                image_path, width, height, ocr_text, ocr_json, vision_json,
                content_type, chart_score, whiteboard_score, noise_score,
                readability_score, bar_refs_json, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                video_id,
                int(visual_span["seq_no"]),
                float(visual_span["start_seconds"]),
                float(visual_span["end_seconds"]),
                float(visual_span["frame_time_seconds"]),
                visual_span.get("image_path"),
                visual_span.get("width"),
                visual_span.get("height"),
                visual_span.get("ocr_text"),
                _json_dumps(visual_span.get("ocr_json")),
                _json_dumps(visual_span.get("vision_json") or {}),
                visual_span.get("content_type"),
                float(visual_span.get("chart_score") or 0.0),
                float(visual_span.get("whiteboard_score") or 0.0),
                float(visual_span.get("noise_score") or 0.0),
                float(visual_span.get("readability_score") or 0.0),
                _json_dumps(visual_span.get("bar_refs_json") or []),
                _json_dumps(visual_span.get("payload_json") or {}),
            ),
        )
        visual_span["id"] = int(cur.lastrowid)
        frame_proxy = {
            "id": int(cur.lastrowid),
            "segment_id": int(packet["id"]),
            "seq_no": 1,
            "frame_time_seconds": float(visual_span["frame_time_seconds"]),
            "image_path": visual_span.get("image_path"),
            "width": visual_span.get("width"),
            "height": visual_span.get("height"),
            "ocr_text": visual_span.get("ocr_text"),
            "ocr_json": visual_span.get("ocr_json"),
            "vision_json": visual_span.get("vision_json"),
            "is_primary": 1,
        }
        visual_span["frame_proxy"] = frame_proxy
        visual_spans.append(visual_span)
        frames_by_packet.setdefault(int(packet["id"]), []).append(frame_proxy)
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.36 + 0.14 * (index / total_packets),
                status_message=f"Capturing visual span {index}/{total_packets}",
            )

    planner_usage_totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    writer_usage_totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    critic_usage_totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    warnings: list[str] = []
    planner_llm_count = 0
    writer_llm_count = 0
    critic_llm_count = 0
    llm_fallback_count = 0
    llm_retry_count = 0
    total_point_count = 0
    total_asset_count = 0
    created_chapter_ids: list[int] = []

    segment_inventory = _build_visual_inventory_for_planner(packet_rows, visual_spans)
    target_chapter_count = _target_chapter_count(video_duration_seconds, len(packet_rows))
    transcript_text_full = "\n\n".join(
        _clean_sentence(str(sentence.get("text") or ""))
        for sentence in sentence_rows
        if _clean_sentence(str(sentence.get("text") or ""))
    )
    video_blueprint = _build_video_blueprint_heuristic(
        segment_rows=packet_rows,
        duration_seconds=video_duration_seconds,
    )

    if summary_options["provider"] == SUMMARY_PROVIDER_ZHIPU:
        try:
            retry_stats = {"count": 0}
            if job_id is not None:
                await _update_job_progress(
                    video_id,
                    job_id,
                    job_type,
                    db,
                    0.5,
                    status_message="Planning notebook chapters",
                )
            video_blueprint = await _run_cancelable_thread_call(
                generate_video_blueprint_with_zhipu,
                job_id=job_id,
                db=db,
                video_title=video.get("title") or f"Video {video_id}",
                transcript_text=transcript_text_full,
                segment_inventory=segment_inventory,
                segment_count=len(packet_rows),
                target_chapter_count=target_chapter_count,
                model=summary_options["summary_model"],
                output_language=summary_options["output_language"],
                api_key=summary_options["api_key"],
                on_retry=_make_llm_retry_notifier(
                    loop=loop,
                    video_id=video_id,
                    job_id=job_id,
                    job_type=job_type,
                    db=db,
                    progress=0.5,
                    label="Planning notebook chapters",
                    retry_stats=retry_stats,
                ),
            )
            llm_retry_count += retry_stats["count"]
            planner_llm_count += 1
            usage = video_blueprint.get("usage") or {}
            for source_key, target_key in (
                ("prompt_tokens", "input_tokens"),
                ("completion_tokens", "output_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                value = usage.get(source_key)
                if isinstance(value, (int, float)):
                    planner_usage_totals[target_key] += int(value)
        except LLMAPIError as exc:
            _raise_llm_step_error("Video blueprint generation failed", exc)
    elif summary_options["provider"] == SUMMARY_PROVIDER_DEEPSEEK:
        try:
            retry_stats = {"count": 0}
            if job_id is not None:
                await _update_job_progress(
                    video_id,
                    job_id,
                    job_type,
                    db,
                    0.5,
                    status_message="Planning notebook chapters",
                )
            video_blueprint = await _run_cancelable_thread_call(
                generate_video_blueprint_with_deepseek,
                job_id=job_id,
                db=db,
                video_title=video.get("title") or f"Video {video_id}",
                transcript_text=transcript_text_full,
                segment_inventory=segment_inventory,
                segment_count=len(packet_rows),
                target_chapter_count=target_chapter_count,
                model=summary_options["summary_model"],
                output_language=summary_options["output_language"],
                api_key=summary_options["api_key"],
                on_retry=_make_llm_retry_notifier(
                    loop=loop,
                    video_id=video_id,
                    job_id=job_id,
                    job_type=job_type,
                    db=db,
                    progress=0.5,
                    label="Planning notebook chapters",
                    retry_stats=retry_stats,
                ),
            )
            llm_retry_count += retry_stats["count"]
            planner_llm_count += 1
            usage = video_blueprint.get("usage") or {}
            for source_key, target_key in (
                ("prompt_tokens", "input_tokens"),
                ("completion_tokens", "output_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                value = usage.get(source_key)
                if isinstance(value, (int, float)):
                    planner_usage_totals[target_key] += int(value)
        except LLMAPIError as exc:
            _raise_llm_step_error("Video blueprint generation failed", exc)

    blueprint_chapters = _prepare_blueprint_chapters(
        video_blueprint,
        segment_rows=packet_rows,
    )
    if not blueprint_chapters:
        if summary_options["provider"] in {SUMMARY_PROVIDER_ZHIPU, SUMMARY_PROVIDER_DEEPSEEK}:
            raise ValueError("Notebook planner did not return any usable chapters.")
        video_blueprint = _build_video_blueprint_heuristic(
            segment_rows=packet_rows,
            duration_seconds=video_duration_seconds,
        )
        blueprint_chapters = _prepare_blueprint_chapters(
            video_blueprint,
            segment_rows=packet_rows,
        )
    if not blueprint_chapters:
        raise ValueError("Unable to produce a valid notebook blueprint from the available evidence.")

    video_blueprint_json = {
        "video_thesis": video_blueprint.get("video_thesis"),
        "teaching_arc": video_blueprint.get("teaching_arc") or [],
        "chapters": [
            {
                **chapter,
                "start_sentence_seq_no": int(
                    _select_segments_for_blueprint_chapter(packet_rows, chapter)[0]["start_sentence_seq_no"]
                ),
                "end_sentence_seq_no": int(
                    _select_segments_for_blueprint_chapter(packet_rows, chapter)[-1]["end_sentence_seq_no"]
                ),
            }
            for chapter in blueprint_chapters
            if _select_segments_for_blueprint_chapter(packet_rows, chapter)
        ],
        "provider": summary_options["provider"],
        "summary_model": summary_options["summary_model"],
        "planner_model": video_blueprint.get("model"),
    }
    await db.execute(
        "UPDATE videos SET summary_blueprint_json=?, updated_at=datetime('now') WHERE id=?",
        (_json_dumps(video_blueprint_json), video_id),
    )
    await db.execute("DELETE FROM video_story_maps WHERE video_id=?", (video_id,))
    await db.execute(
        """
        INSERT INTO video_story_maps (
            video_id, video_thesis, teaching_arc_json, planner_payload_json
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            video_id,
            video_blueprint.get("video_thesis"),
            _json_dumps(video_blueprint.get("teaching_arc") or []),
            _json_dumps(video_blueprint_json),
        ),
    )
    await db.commit()

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.54,
            status_message=f"Planned {len(blueprint_chapters)} notebook chapters",
        )

    total_chapters = max(len(blueprint_chapters), 1)
    sentence_row_by_id = {int(sentence["id"]): sentence for sentence in sentence_rows}
    visual_span_by_id = {int(span["id"]): span for span in visual_spans}

    for index, chapter_plan in enumerate(blueprint_chapters, start=1):
        if job_id is not None:
            await _raise_if_job_cancel_requested(job_id, db)
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.58 + 0.34 * ((index - 1) / total_chapters),
                status_message=f"Grounding chapter {index}/{total_chapters}",
            )

        chapter_packets = _select_segments_for_blueprint_chapter(packet_rows, chapter_plan)
        if not chapter_packets:
            warnings.append(f"Skipped empty blueprint chapter {index}")
            continue

        chapter_sentence_rows = [
            sentence
            for packet in chapter_packets
            for sentence in packet.get("sentence_rows") or []
        ]
        transcript_text = "\n\n".join(
            _clean_sentence(str(sentence.get("text") or ""))
            for sentence in chapter_sentence_rows
            if _clean_sentence(str(sentence.get("text") or ""))
        )
        chapter_evidence = _build_chapter_evidence_packet(chapter_packets, frames_by_packet)
        chapter_visual_span_ids = [
            int(span["id"])
            for span in visual_spans
            if int(span.get("packet_id") or 0) in {int(packet["id"]) for packet in chapter_packets}
        ]
        chapter_evidence["supporting_quotes"] = _build_sentence_support_quotes(
            chapter_sentence_rows,
            limit=3,
            cue_words=TITLE_CUES + SUMMARY_CUES,
        )
        chapter_evidence["sentence_span"] = {
            "start_sentence_seq_no": int(chapter_sentence_rows[0]["seq_no"]),
            "end_sentence_seq_no": int(chapter_sentence_rows[-1]["seq_no"]),
        }
        chapter_evidence["visual_spans"] = [
            {
                "visual_span_id": int(span["id"]),
                "packet_seq_no": int(span["packet_seq_no"]),
                "content_type": span.get("content_type"),
                "chart_score": round(float(span.get("chart_score") or 0.0), 4),
                "readability_score": round(float(span.get("readability_score") or 0.0), 4),
                "bar_numbers": list(span.get("bar_refs_json") or []),
            }
            for span in visual_spans
            if int(span.get("packet_id") or 0) in {int(packet["id"]) for packet in chapter_packets}
        ]
        chapter_note = _build_heuristic_chapter_note(
            chapter_plan=chapter_plan,
            transcript_text=transcript_text,
            chapter_segments=chapter_packets,
        )
        chapter_used_writer_llm = False
        chapter_used_critic_llm = False

        if summary_options["provider"] == SUMMARY_PROVIDER_ZHIPU:
            try:
                retry_stats = {"count": 0}
                if job_id is not None:
                    await _update_job_progress(
                        video_id,
                        job_id,
                        job_type,
                        db,
                        0.58 + 0.34 * ((index - 1) / total_chapters),
                        status_message=f"Writing chapter {index}/{total_chapters}",
                    )
                chapter_note = await _run_cancelable_thread_call(
                    generate_chapter_note_with_zhipu,
                    job_id=job_id,
                    db=db,
                    video_title=video.get("title") or f"Video {video_id}",
                    video_thesis=str(video_blueprint.get("video_thesis") or ""),
                    teaching_arc=list(video_blueprint.get("teaching_arc") or []),
                    chapter_blueprint=chapter_plan,
                    transcript_text=transcript_text,
                    chapter_evidence=chapter_evidence,
                    segment_count=len(packet_rows),
                    model=summary_options["summary_model"],
                    output_language=summary_options["output_language"],
                    api_key=summary_options["api_key"],
                    on_retry=_make_llm_retry_notifier(
                        loop=loop,
                        video_id=video_id,
                        job_id=job_id,
                        job_type=job_type,
                        db=db,
                        progress=0.58 + 0.34 * ((index - 1) / total_chapters),
                        label=f"Writing chapter {index}/{total_chapters}",
                        retry_stats=retry_stats,
                    ),
                )
                llm_retry_count += retry_stats["count"]
                writer_llm_count += 1
                chapter_used_writer_llm = True
                usage = chapter_note.get("usage") or {}
                for source_key, target_key in (
                    ("prompt_tokens", "input_tokens"),
                    ("completion_tokens", "output_tokens"),
                    ("total_tokens", "total_tokens"),
                ):
                    value = usage.get(source_key)
                    if isinstance(value, (int, float)):
                        writer_usage_totals[target_key] += int(value)
            except LLMAPIError as exc:
                _raise_llm_step_error(f"Chapter {index} writer failed", exc)
        elif summary_options["provider"] == SUMMARY_PROVIDER_DEEPSEEK:
            try:
                retry_stats = {"count": 0}
                if job_id is not None:
                    await _update_job_progress(
                        video_id,
                        job_id,
                        job_type,
                        db,
                        0.58 + 0.34 * ((index - 1) / total_chapters),
                        status_message=f"Writing chapter {index}/{total_chapters}",
                    )
                chapter_note = await _run_cancelable_thread_call(
                    generate_chapter_note_with_deepseek,
                    job_id=job_id,
                    db=db,
                    video_title=video.get("title") or f"Video {video_id}",
                    video_thesis=str(video_blueprint.get("video_thesis") or ""),
                    teaching_arc=list(video_blueprint.get("teaching_arc") or []),
                    chapter_blueprint=chapter_plan,
                    transcript_text=transcript_text,
                    chapter_evidence=chapter_evidence,
                    segment_count=len(packet_rows),
                    model=summary_options["summary_model"],
                    output_language=summary_options["output_language"],
                    api_key=summary_options["api_key"],
                    on_retry=_make_llm_retry_notifier(
                        loop=loop,
                        video_id=video_id,
                        job_id=job_id,
                        job_type=job_type,
                        db=db,
                        progress=0.58 + 0.34 * ((index - 1) / total_chapters),
                        label=f"Writing chapter {index}/{total_chapters}",
                        retry_stats=retry_stats,
                    ),
                )
                llm_retry_count += retry_stats["count"]
                writer_llm_count += 1
                chapter_used_writer_llm = True
                usage = chapter_note.get("usage") or {}
                for source_key, target_key in (
                    ("prompt_tokens", "input_tokens"),
                    ("completion_tokens", "output_tokens"),
                    ("total_tokens", "total_tokens"),
                ):
                    value = usage.get(source_key)
                    if isinstance(value, (int, float)):
                        writer_usage_totals[target_key] += int(value)
            except LLMAPIError as exc:
                _raise_llm_step_error(f"Chapter {index} writer failed", exc)

        if summary_options["provider"] == SUMMARY_PROVIDER_ZHIPU:
            try:
                retry_stats = {"count": 0}
                if job_id is not None:
                    await _update_job_progress(
                        video_id,
                        job_id,
                        job_type,
                        db,
                        min(0.92, 0.58 + 0.34 * ((index - 0.35) / total_chapters)),
                        status_message=f"Reviewing chapter {index}/{total_chapters}",
                    )
                critic_note = await _run_cancelable_thread_call(
                    critique_chapter_note_with_zhipu,
                    job_id=job_id,
                    db=db,
                    video_title=video.get("title") or f"Video {video_id}",
                    video_thesis=str(video_blueprint.get("video_thesis") or ""),
                    chapter_blueprint=chapter_plan,
                    chapter_draft=chapter_note,
                    transcript_text=transcript_text,
                    segment_count=len(packet_rows),
                    model=summary_options["summary_model"],
                    output_language=summary_options["output_language"],
                    api_key=summary_options["api_key"],
                    on_retry=_make_llm_retry_notifier(
                        loop=loop,
                        video_id=video_id,
                        job_id=job_id,
                        job_type=job_type,
                        db=db,
                        progress=min(0.92, 0.58 + 0.34 * ((index - 0.35) / total_chapters)),
                        label=f"Reviewing chapter {index}/{total_chapters}",
                        retry_stats=retry_stats,
                    ),
                )
                llm_retry_count += retry_stats["count"]
                chapter_note = _merge_chapter_critic_result(chapter_note, critic_note)
                critic_llm_count += 1
                chapter_used_critic_llm = True
                usage = critic_note.get("usage") or {}
                for source_key, target_key in (
                    ("prompt_tokens", "input_tokens"),
                    ("completion_tokens", "output_tokens"),
                    ("total_tokens", "total_tokens"),
                ):
                    value = usage.get(source_key)
                    if isinstance(value, (int, float)):
                        critic_usage_totals[target_key] += int(value)
            except LLMAPIError as exc:
                _raise_llm_step_error(f"Chapter {index} critic failed", exc)
        elif summary_options["provider"] == SUMMARY_PROVIDER_DEEPSEEK:
            try:
                retry_stats = {"count": 0}
                if job_id is not None:
                    await _update_job_progress(
                        video_id,
                        job_id,
                        job_type,
                        db,
                        min(0.92, 0.58 + 0.34 * ((index - 0.35) / total_chapters)),
                        status_message=f"Reviewing chapter {index}/{total_chapters}",
                    )
                critic_note = await _run_cancelable_thread_call(
                    critique_chapter_note_with_deepseek,
                    job_id=job_id,
                    db=db,
                    video_title=video.get("title") or f"Video {video_id}",
                    video_thesis=str(video_blueprint.get("video_thesis") or ""),
                    chapter_blueprint=chapter_plan,
                    chapter_draft=chapter_note,
                    transcript_text=transcript_text,
                    segment_count=len(packet_rows),
                    model=summary_options["summary_model"],
                    output_language=summary_options["output_language"],
                    api_key=summary_options["api_key"],
                    on_retry=_make_llm_retry_notifier(
                        loop=loop,
                        video_id=video_id,
                        job_id=job_id,
                        job_type=job_type,
                        db=db,
                        progress=min(0.92, 0.58 + 0.34 * ((index - 0.35) / total_chapters)),
                        label=f"Reviewing chapter {index}/{total_chapters}",
                        retry_stats=retry_stats,
                    ),
                )
                llm_retry_count += retry_stats["count"]
                chapter_note = _merge_chapter_critic_result(chapter_note, critic_note)
                critic_llm_count += 1
                chapter_used_critic_llm = True
                usage = critic_note.get("usage") or {}
                for source_key, target_key in (
                    ("prompt_tokens", "input_tokens"),
                    ("completion_tokens", "output_tokens"),
                    ("total_tokens", "total_tokens"),
                ):
                    value = usage.get(source_key)
                    if isinstance(value, (int, float)):
                        critic_usage_totals[target_key] += int(value)
            except LLMAPIError as exc:
                _raise_llm_step_error(f"Chapter {index} critic failed", exc)

        if chapter_note.get("drop_chapter") and len(blueprint_chapters) > 1:
            warnings.append(f"Chapter {index} dropped by critic")
            continue

        title = _trim_text(
            _clean_sentence(str(chapter_note.get("title") or chapter_plan.get("title") or "")),
            88,
        ) or _make_segment_title(transcript_text, index)
        theme = _trim_text(
            _clean_sentence(str(chapter_note.get("theme") or chapter_plan.get("theme") or title)),
            220,
        ) or title
        role_in_video = _trim_text(
            _clean_sentence(str(chapter_note.get("role_in_video") or chapter_plan.get("role_in_video") or "")),
            220,
        ) or "推进整节课主线的关键章节。"
        why_it_matters = _trim_text(
            _clean_sentence(str(chapter_note.get("why_it_matters") or chapter_plan.get("why_it_matters") or "")),
            220,
        ) or _build_teacher_intent(title, transcript_text)
        summary = _trim_text(
            _clean_sentence(str(chapter_note.get("summary") or "")),
            420,
        ) or _summarize_text(transcript_text, title)
        chapter_claims = _build_grounded_claims_from_chapter_note(
            chapter_note=chapter_note,
            transcript_text=transcript_text,
            chapter_packets=chapter_packets,
            allow_fallback=summary_options["provider"] == SUMMARY_PROVIDER_HEURISTIC,
        )
        core_takeaway = _trim_text(
            _clean_sentence(str(chapter_note.get("core_takeaway") or "")),
            220,
        )
        if not core_takeaway:
            core_takeaway = chapter_claims[0]["point_body"] if chapter_claims else theme

        bar_numbers = _merge_bar_numbers(transcript_text, chapter_note.get("bar_numbers") or [])
        trading_rule = _derive_trading_rule_from_chapter_note(chapter_note, transcript_text)
        risk_warning = _derive_risk_warning_from_chapter_note(chapter_note, transcript_text)
        teacher_intent = _trim_text(f"{role_in_video} 主题：{theme}", 220)
        evidence_summary = _build_chapter_evidence_summary(
            sentence_rows=chapter_sentence_rows,
            visual_span_ids=chapter_visual_span_ids,
            bar_numbers=bar_numbers,
        )

        chapter_outline_json = {
            "video_thesis": video_blueprint.get("video_thesis"),
            "teaching_arc": list(video_blueprint.get("teaching_arc") or []),
            "source_packet_seq_nos": [int(packet["seq_no"]) for packet in chapter_packets],
            "source_sentence_ids": [int(sentence["id"]) for sentence in chapter_sentence_rows],
            "source_sentence_seq_nos": [int(sentence["seq_no"]) for sentence in chapter_sentence_rows],
            "source_visual_span_ids": chapter_visual_span_ids,
            "role_in_video": role_in_video,
            "why_it_matters": why_it_matters,
            "planner_novelty": chapter_plan.get("novelty"),
            "planner_importance_score": chapter_plan.get("importance_score"),
            "trading_rule": trading_rule,
            "risk_warning": risk_warning,
            "teacher_intent": teacher_intent,
            "bar_numbers": bar_numbers,
            "evidence_summary": evidence_summary,
            "supporting_quotes": chapter_evidence.get("supporting_quotes") or [],
            "provider": summary_options["provider"],
            "planner_model": video_blueprint.get("model"),
            "summary_model": chapter_note.get("model"),
            "critic_issues": chapter_note.get("critic_issues") or [],
            "critic_approved": chapter_note.get("critic_approved"),
        }

        output_seq_no = len(created_chapter_ids) + 1
        cur = await db.execute(
            """
            INSERT INTO note_chapters (
                video_id, seq_no, title, theme, role_in_video, why_it_matters,
                summary, core_takeaway, start_seconds, end_seconds,
                chapter_type, confidence, critic_status, evidence_summary, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                video_id,
                output_seq_no,
                title,
                theme,
                role_in_video,
                why_it_matters,
                summary,
                core_takeaway,
                float(chapter_sentence_rows[0].get("start_seconds") or 0.0),
                float(chapter_sentence_rows[-1].get("end_seconds") or 0.0),
                _classify_chapter_type(transcript_text),
                0.92
                if chapter_used_critic_llm and chapter_note.get("critic_approved")
                else 0.82
                if chapter_used_writer_llm
                else 0.62,
                "approved" if chapter_note.get("critic_approved") else "draft",
                evidence_summary,
                _json_dumps(chapter_outline_json),
            ),
        )
        chapter_id = int(cur.lastrowid)
        created_chapter_ids.append(chapter_id)

        for quote in chapter_evidence.get("supporting_quotes") or []:
            await db.execute(
                """
                INSERT INTO chapter_evidence_links (
                    chapter_id, claim_id, sentence_id, visual_span_id,
                    evidence_role, quote_text, score, payload_json
                )
                VALUES (?, NULL, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    int(quote["sentence_id"]),
                    "chapter_quote",
                    quote["text"],
                    0.78,
                    _json_dumps(
                        {
                            "sentence_seq_no": int(quote["sentence_seq_no"]),
                            "bar_numbers": list(quote.get("bar_numbers") or []),
                        }
                    ),
                ),
            )

        point_ids_by_seq: dict[int, int] = {}
        claim_rows_for_assets: list[dict[str, Any]] = []
        for claim in chapter_claims:
            point_cur = await db.execute(
                """
                INSERT INTO chapter_claims (
                    chapter_id, seq_no, title, body, point_kind,
                    importance_score, payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    claim["seq_no"],
                    claim["point_title"],
                    claim["point_body"],
                    claim["point_type"],
                    claim["importance_score"],
                    _json_dumps(
                        {
                            "evidence": {
                                "sentence_ids": claim["sentence_ids"],
                                "sentence_seq_nos": claim["sentence_seq_nos"],
                                "packet_seq_nos": claim["packet_seq_nos"],
                                "supporting_quotes": claim["supporting_quotes"],
                            },
                            "bar_numbers": claim["bar_numbers_json"],
                            "needs_visual_support": claim["needs_visual_support"],
                        }
                    ),
                ),
            )
            point_id = int(point_cur.lastrowid)
            point_ids_by_seq[claim["seq_no"]] = point_id
            claim_rows_for_assets.append(
                {
                    "seq_no": claim["seq_no"],
                    "point_type": claim["point_type"],
                    "point_body": claim["point_body"],
                }
            )
            for sentence_id in claim["sentence_ids"]:
                sentence_row = sentence_row_by_id.get(int(sentence_id))
                if sentence_row is None:
                    continue
                await db.execute(
                    """
                    INSERT INTO chapter_evidence_links (
                        chapter_id, claim_id, sentence_id, visual_span_id,
                        evidence_role, quote_text, score, payload_json
                    )
                    VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
                    """,
                    (
                        chapter_id,
                        point_id,
                        int(sentence_id),
                        "claim_sentence",
                        _trim_text(_clean_sentence(str(sentence_row.get("text") or "")), 220),
                        0.82,
                        _json_dumps(
                            {
                                "sentence_seq_no": int(sentence_row["seq_no"]),
                                "bar_numbers": list(
                                    (sentence_row.get("semantic_tags_json") or {}).get("bar_numbers") or []
                                ),
                            }
                        ),
                    ),
                )
            total_point_count += 1

        chapter_asset_plan = _build_chapter_asset_plan(
            chapter_packets,
            frames_by_packet,
            referenced_bars=bar_numbers,
        )
        if not chapter_asset_plan and chapter_visual_span_ids:
            fallback_span = visual_span_by_id.get(chapter_visual_span_ids[0])
            fallback_frame = fallback_span.get("frame_proxy") if fallback_span else None
            chapter_asset_plan = [
                {
                    "asset_role": "cover_chart",
                    "candidate": {
                        "frame": fallback_frame,
                        "segment_id": int(fallback_span["packet_id"]) if fallback_span else 0,
                        "segment_seq_no": 0,
                        "frame_seq_no": 1,
                        "segment_score": 0.0,
                        "frame_score": 0.0,
                        "score": 0.0,
                        "vision_json": fallback_span.get("vision_json") if fallback_span else {},
                        "content_type": "unknown",
                        "is_chart_like": False,
                        "is_whiteboard_like": False,
                        "reason": "fallback visual span",
                    },
                }
            ]

        for asset_spec in chapter_asset_plan:
            candidate = asset_spec["candidate"]
            frame_row = candidate["frame"]
            if not isinstance(frame_row, dict):
                continue
            asset_role = str(asset_spec["asset_role"] or "cover_chart")
            point_id = _pick_point_id_for_chapter_asset(asset_role, claim_rows_for_assets, point_ids_by_seq)
            visual_span = visual_span_by_id.get(int(frame_row["id"]))
            region = (
                _visual_span_region_for_bars(
                    visual_span,
                    target_bars=bar_numbers,
                    asset_role=asset_role,
                )
                if visual_span is not None
                else dict(FALLBACK_LINK_REGION)
            )
            caption = _build_chapter_asset_caption(
                title,
                asset_role,
                candidate,
                referenced_bars=bar_numbers,
            )
            await db.execute(
                """
                INSERT INTO chapter_visuals (
                    chapter_id, claim_id, visual_span_id, asset_role, caption,
                    image_path, image_x, image_y, image_w, image_h, score, payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    point_id,
                    int(frame_row["id"]),
                    asset_role,
                    caption,
                    visual_span.get("image_path") if visual_span else None,
                    region["x"],
                    region["y"],
                    region["w"],
                    region["h"],
                    float(candidate["score"]),
                    _json_dumps(
                        {
                            "source_packet_seq_nos": [int(packet["seq_no"]) for packet in chapter_packets],
                            "source_segment_id": int(candidate["segment_id"]),
                            "source_segment_seq_no": int(candidate["segment_seq_no"]),
                            "frame_seq_no": int(candidate["frame_seq_no"]),
                            "referenced_bars": bar_numbers,
                            "content_type": candidate["content_type"],
                            "selection": {
                                "score": float(candidate["score"]),
                                "segment_score": float(candidate["segment_score"]),
                                "frame_score": float(candidate["frame_score"]),
                                "reason": candidate["reason"],
                            },
                            "vision_json": candidate["vision_json"],
                        }
                    ),
                ),
            )
            await db.execute(
                """
                INSERT INTO chapter_evidence_links (
                    chapter_id, claim_id, sentence_id, visual_span_id,
                    evidence_role, quote_text, score, payload_json
                )
                VALUES (?, ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    point_id,
                    int(frame_row["id"]),
                    "claim_visual" if point_id is not None else "chapter_visual",
                    caption,
                    float(candidate["score"]),
                    _json_dumps(
                        {
                            "asset_role": asset_role,
                            "content_type": candidate["content_type"],
                            "referenced_bars": bar_numbers,
                        }
                    ),
                ),
            )
            total_asset_count += 1

        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.58 + 0.34 * (index / total_chapters),
                status_message=f"Saved chapter {index}/{total_chapters}",
            )

    await db.commit()
    result = {
        "chapter_count": len(created_chapter_ids),
        "chapter_ids": created_chapter_ids,
        "point_count": total_point_count,
        "asset_count": total_asset_count,
        "sentence_count": len(sentence_rows),
        "visual_span_count": len(visual_spans),
        "video_thesis": video_blueprint.get("video_thesis"),
        "teaching_arc": list(video_blueprint.get("teaching_arc") or []),
        "mode": (
            "goal_first_notebook"
            if summary_options["provider"] in {SUMMARY_PROVIDER_ZHIPU, SUMMARY_PROVIDER_DEEPSEEK}
            and (planner_llm_count or writer_llm_count or critic_llm_count)
            else "goal_first_heuristic"
        ),
        "provider": summary_options["provider"],
        "summary_model": (
            summary_options["summary_model"]
            if summary_options["provider"] in {SUMMARY_PROVIDER_ZHIPU, SUMMARY_PROVIDER_DEEPSEEK}
            else None
        ),
        "llm_retry_count": llm_retry_count,
        "planner_model": video_blueprint.get("model"),
        "llm_note_count": writer_llm_count,
        "llm_fallback_count": llm_fallback_count,
        "planner_llm_count": planner_llm_count,
        "writer_llm_count": writer_llm_count,
        "critic_llm_count": critic_llm_count,
    }
    usage_totals = {
        "planner": planner_usage_totals,
        "writer": writer_usage_totals,
        "critic": critic_usage_totals,
    }
    if any(any(bucket.values()) for bucket in usage_totals.values()):
        result["usage"] = usage_totals
    if warnings:
        result["warnings"] = warnings[:20]
    return result


async def run_chart_alignment(
    video_id: int,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
    *,
    job_id: Optional[int] = None,
    job_type: str = "align_chart",
) -> dict[str, Any]:
    options = options or {}
    overwrite_existing = bool(options.get("overwrite_existing", False))

    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.18,
            status_message="Checking existing chart links",
        )

    async with db.execute(
        """
        SELECT COUNT(*) AS count
        FROM note_chart_links
        WHERE note_id IN (SELECT id FROM notes WHERE video_id=?)
        """,
        (video_id,),
    ) as cur:
        existing_row = await cur.fetchone()
    existing_count = int(existing_row["count"])
    if existing_count > 0 and not overwrite_existing:
        raise ValueError("Chart links already exist. Pass overwrite_existing=true to replace them.")

    if job_id is not None:
        await _raise_if_job_cancel_requested(job_id, db)
    if existing_count > 0 and overwrite_existing:
        await db.execute(
            "DELETE FROM note_chart_links WHERE note_id IN (SELECT id FROM notes WHERE video_id=?)",
            (video_id,),
        )
        await db.commit()

    video = dict(await _get_video_row(video_id, db))
    async with db.execute(
        """
        SELECT n.*, vs.transcript_text AS segment_transcript_text
        FROM notes n
        JOIN video_segments vs ON vs.id = n.segment_id
        WHERE n.video_id=?
        ORDER BY n.segment_id, n.id
        """,
        (video_id,),
    ) as cur:
        note_rows = await cur.fetchall()
    if not note_rows:
        async with db.execute(
            "SELECT COUNT(*) AS count FROM note_chapters WHERE video_id=?",
            (video_id,),
        ) as cur:
            chapter_row = await cur.fetchone()
        if int(chapter_row["count"]) > 0:
            return {
                "chart_link_count": 0,
                "chart_link_ids": [],
                "mode": "chapter_assets_only",
                "auto_aligned_count": 0,
                "warnings": [
                    "Chapter-first summaries already include chapter assets; legacy note chart links were skipped."
                ],
            }
        raise ValueError("No notes found. Run /process/summarize first.")

    frames_by_segment: dict[int, list[dict[str, Any]]] = {}
    async with db.execute(
        """
        SELECT sf.*
        FROM segment_frames sf
        JOIN video_segments vs ON vs.id = sf.segment_id
        WHERE vs.video_id=?
        ORDER BY sf.segment_id, sf.seq_no, sf.id
        """,
        (video_id,),
    ) as cur:
        frame_rows = await cur.fetchall()
    for frame_row in frame_rows:
        frame = dict(frame_row)
        frames_by_segment.setdefault(int(frame["segment_id"]), []).append(frame)
    if job_id is not None:
        await _update_job_progress(
            video_id,
            job_id,
            job_type,
            db,
            0.28,
            status_message="Loading notes and frames",
        )

    created_ids: list[int] = []
    auto_aligned_count = 0
    total_notes = max(len(note_rows), 1)
    for index, note_row in enumerate(note_rows, start=1):
        if job_id is not None:
            await _raise_if_job_cancel_requested(job_id, db)
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.34 + 0.61 * ((index - 1) / total_notes),
                status_message=f"Aligning note {index}/{total_notes}",
            )
        note = dict(note_row)
        transcript_text = note.get("segment_transcript_text") or ""
        target_bars = _extract_bar_references(transcript_text)
        detail_markdown = _inject_bar_reference_into_detail(note.get("detail_markdown") or "", transcript_text)
        if detail_markdown != (note.get("detail_markdown") or ""):
            await db.execute(
                "UPDATE notes SET detail_markdown=?, updated_at=datetime('now') WHERE id=?",
                (detail_markdown, note["id"]),
            )
            note["detail_markdown"] = detail_markdown

        frame_candidates: list[dict[str, Any]] = []
        if target_bars:
            for frame in frames_by_segment.get(int(note["segment_id"]), []):
                ocr_payload = await _get_or_create_frame_ocr(frame, db)
                candidates = _extract_visible_bar_candidates(
                    ocr_payload,
                    frame_width=float(frame.get("width") or 0),
                    frame_height=float(frame.get("height") or 0),
                )
                alignment = _infer_bar_region_from_candidates(
                    target_bars,
                    candidates,
                    frame_width=float(frame.get("width") or 0),
                )
                if alignment is None:
                    continue
                frame_candidates.append(
                    {
                        "frame": frame,
                        "alignment": alignment,
                    }
                )

        best_alignment = _pick_best_frame_alignment(frame_candidates)
        selected_frame_id = note.get("primary_frame_id")
        image_x = FALLBACK_LINK_REGION["x"]
        image_y = FALLBACK_LINK_REGION["y"]
        image_w = FALLBACK_LINK_REGION["w"]
        image_h = FALLBACK_LINK_REGION["h"]
        payload_json: dict[str, Any] = {
            "generated_by": "system",
            "mode": "fallback_alignment",
            "reason": "No OCR bar match was found in the available frames",
        }

        if best_alignment is not None:
            selected_frame_id = best_alignment["frame"]["id"]
            image_x = best_alignment["alignment"]["image_x"]
            image_y = best_alignment["alignment"]["image_y"]
            image_w = best_alignment["alignment"]["image_w"]
            image_h = best_alignment["alignment"]["image_h"]
            payload_json = {
                "generated_by": "system",
                "mode": "ocr_bar_alignment",
                "ocr_engine": "rapidocr",
                "referenced_bars": target_bars,
                "matched_bars": best_alignment["alignment"]["matched_bars"],
                "visible_bars": best_alignment["alignment"]["visible_bars"],
                "direct_hits": best_alignment["alignment"]["direct_hits"],
                "extrapolation_bars": best_alignment["alignment"]["extrapolation_bars"],
                "px_per_bar": best_alignment["alignment"]["px_per_bar"],
                "fit_error_px": best_alignment["alignment"]["fit_error_px"],
            }
            auto_aligned_count += 1
            if selected_frame_id and selected_frame_id != note.get("primary_frame_id"):
                await db.execute(
                    "UPDATE notes SET primary_frame_id=?, updated_at=datetime('now') WHERE id=?",
                    (selected_frame_id, note["id"]),
                )
        elif target_bars:
            payload_json["referenced_bars"] = target_bars

        cur = await db.execute(
            """
            INSERT INTO note_chart_links (
                note_id, frame_id, link_mode, symbol_id, timeframe,
                bar_start_time, bar_end_time, price_low, price_high,
                image_x, image_y, image_w, image_h, payload_json
            )
            VALUES (?, ?, 'image-backed', ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?, ?)
            """,
            (
                note["id"],
                selected_frame_id,
                video.get("symbol_id"),
                video.get("timeframe"),
                image_x,
                image_y,
                image_w,
                image_h,
                _json_dumps(payload_json),
            ),
        )
        created_ids.append(int(cur.lastrowid))
        if job_id is not None:
            await _update_job_progress(
                video_id,
                job_id,
                job_type,
                db,
                0.34 + 0.61 * (index / total_notes),
                status_message=f"Saved chart link {index}/{total_notes}",
            )

    await db.commit()
    return {
        "chart_link_count": len(created_ids),
        "chart_link_ids": created_ids,
        "mode": "ocr_bar_alignment" if auto_aligned_count else "fallback_alignment",
        "auto_aligned_count": auto_aligned_count,
    }


async def execute_processing_job(
    video_id: int,
    job_type: str,
    options: Optional[Dict[str, Any]],
    db: aiosqlite.Connection,
) -> dict[str, Any]:
    await _get_video_row(video_id, db)
    job_id = await _create_job(video_id, job_type, options, db)
    await _update_job_status(
        video_id,
        job_id,
        job_type,
        db,
        status="running",
        progress=0.1,
        status_message=JOB_PREPARING_MESSAGES.get(job_type, "Preparing job"),
        mark_started=True,
    )

    try:
        await _raise_if_job_cancel_requested(job_id, db)
        if job_type == "transcribe":
            output = await run_transcription(video_id, options, db, job_id=job_id, job_type=job_type)
        elif job_type == "segment":
            output = await run_segmentation(video_id, options, db, job_id=job_id, job_type=job_type)
        elif job_type == "extract_frames":
            output = await run_frame_extraction(video_id, options, db, job_id=job_id, job_type=job_type)
        elif job_type == "summarize":
            output = await run_summary_generation(video_id, options, db, job_id=job_id, job_type=job_type)
        elif job_type == "align_chart":
            output = await run_chart_alignment(video_id, options, db, job_id=job_id, job_type=job_type)
        else:
            raise ValueError(f"Unsupported job type: {job_type}")

        success_message = JOB_SUCCESS_MESSAGES.get(job_type, "Done")
        retry_count = int(output.get("llm_retry_count") or 0) if isinstance(output, dict) else 0
        if retry_count > 0:
            suffix = "retry" if retry_count == 1 else "retries"
            success_message = f"{success_message} · {retry_count} {suffix}"
        await _update_job_status(
            video_id,
            job_id,
            job_type,
            db,
            status="succeeded",
            progress=1.0,
            status_message=success_message,
            output_json=output,
            mark_finished=True,
        )
    except JobCancelledError as exc:
        await _update_job_status(
            video_id,
            job_id,
            job_type,
            db,
            status="cancelled",
            status_message=_short_reason(str(exc), 180) or "Cancelled",
            mark_finished=True,
        )
    except Exception as exc:
        await _update_job_status(
            video_id,
            job_id,
            job_type,
            db,
            status="failed",
            progress=1.0,
            status_message=_short_reason(str(exc), 180) or "Failed",
            error_message=str(exc),
            mark_finished=True,
        )

    job_row = await _get_job_row(job_id, db)
    if not job_row:
        raise ValueError("Processing job not found after execution")
    return dict(job_row)
