from __future__ import annotations

import json
from typing import Any


def decode_json_field(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return value


def row_to_video(row) -> dict[str, Any]:
    data = dict(row)
    data["summary_blueprint_json"] = decode_json_field(data.get("summary_blueprint_json"))
    data["stream_url"] = f"/api/videos/{data['id']}/file"
    return data


def row_to_segment(row) -> dict[str, Any]:
    data = dict(row)
    data["transcript_json"] = decode_json_field(data.get("transcript_json"))
    data.setdefault("frames", [])
    return data


def row_to_frame(row) -> dict[str, Any]:
    data = dict(row)
    data["ocr_json"] = decode_json_field(data.get("ocr_json"))
    data["vision_json"] = decode_json_field(data.get("vision_json"))
    data["is_primary"] = bool(data.get("is_primary"))
    data["image_url"] = f"/api/assets/{data['image_path']}" if data.get("image_path") else None
    data["chart_crop_url"] = (
        f"/api/assets/{data['chart_crop_path']}" if data.get("chart_crop_path") else None
    )
    return data


def row_to_note(row) -> dict[str, Any]:
    return dict(row)


def row_to_chapter(row) -> dict[str, Any]:
    data = dict(row)
    outline_json = data.get("outline_json")
    if outline_json in (None, "") and "payload_json" in data:
        outline_json = data.get("payload_json")
    data["outline_json"] = decode_json_field(outline_json)
    if data.get("review_status") in (None, ""):
        data["review_status"] = data.get("critic_status") or "draft"
    data.setdefault("segment_ids", [])
    data.setdefault("sentence_ids", [])
    data.setdefault("visual_span_ids", [])
    data.setdefault("points", [])
    data.setdefault("assets", [])
    data.setdefault("comment_threads", [])
    return data


def row_to_chapter_point(row) -> dict[str, Any]:
    data = dict(row)
    if "point_title" not in data and "title" in data:
        data["point_title"] = data.get("title")
    if "point_body" not in data and "body" in data:
        data["point_body"] = data.get("body")
    if "point_type" not in data and "point_kind" in data:
        data["point_type"] = data.get("point_kind")
    payload_json = decode_json_field(data.get("payload_json"))
    data["evidence_json"] = decode_json_field(data.get("evidence_json")) or (
        payload_json.get("evidence")
        if isinstance(payload_json, dict)
        else None
    )
    data["bar_numbers_json"] = decode_json_field(data.get("bar_numbers_json")) or (
        payload_json.get("bar_numbers")
        if isinstance(payload_json, dict)
        else None
    )
    return data


def row_to_chapter_asset(row) -> dict[str, Any]:
    data = dict(row)
    data["payload_json"] = decode_json_field(data.get("payload_json"))
    data["image_url"] = f"/api/assets/{data['image_path']}" if data.get("image_path") else None
    return data


def row_to_notebook_comment_thread(row) -> dict[str, Any]:
    data = dict(row)
    data["payload_json"] = decode_json_field(data.get("payload_json"))
    data.setdefault("messages", [])
    return data


def row_to_notebook_comment_message(row) -> dict[str, Any]:
    data = dict(row)
    data["payload_json"] = decode_json_field(data.get("payload_json"))
    return data


def row_to_notebook_highlight(row) -> dict[str, Any]:
    data = dict(row)
    data["has_comment_thread"] = bool(data.get("has_comment_thread"))
    return data


def row_to_chart_link(row) -> dict[str, Any]:
    data = dict(row)
    data["payload_json"] = decode_json_field(data.get("payload_json"))
    return data


def row_to_job(row) -> dict[str, Any]:
    data = dict(row)
    data["input_json"] = decode_json_field(data.get("input_json"))
    data["output_json"] = decode_json_field(data.get("output_json"))
    return data
