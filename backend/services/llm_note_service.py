from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import socket
import ssl
import time
import uuid
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..env_loader import load_project_env

ZHIPU_CHAT_COMPLETIONS_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
DEEPSEEK_CHAT_COMPLETIONS_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_ZHIPU_TEXT_MODEL = "glm-4.7-flash"
DEFAULT_ZHIPU_VISION_MODEL = "glm-4.6v-flash"
DEFAULT_DEEPSEEK_TEXT_MODEL = "deepseek-v4-flash"
DEFAULT_DEEPSEEK_REASONER_MODEL = "deepseek-v4-flash"
DEFAULT_DEEPSEEK_PRO_MODEL = "deepseek-v4-pro"
DEFAULT_ZHIPU_TEXT_TIMEOUT_SECONDS = 90
DEFAULT_ZHIPU_VISION_TIMEOUT_SECONDS = 90
DEFAULT_ZHIPU_MAX_ATTEMPTS = 3
DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS = 90
DEFAULT_DEEPSEEK_MAX_ATTEMPTS = 3
DEFAULT_STRUCTURED_OUTPUT_MAX_ATTEMPTS = 3


class LLMAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class ZhipuAPIError(LLMAPIError):
    pass


class DeepSeekAPIError(LLMAPIError):
    pass


def resolve_zhipu_api_key() -> Optional[str]:
    load_project_env()
    for env_name in ("ZAI_API_KEY", "ZHIPU_API_KEY", "BIGMODEL_API_KEY"):
        value = os.getenv(env_name)
        if value and value.strip():
            return value.strip()
    return None


def resolve_deepseek_api_key() -> Optional[str]:
    load_project_env()
    value = os.getenv("DEEPSEEK_API_KEY")
    if value and value.strip():
        return value.strip()
    return None


def _clip_text(text: str, limit: int = 1800) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit].rstrip()}..."


def _extract_message_text(
    response_payload: dict[str, Any],
    *,
    provider_label: str = "LLM",
    error_cls: type[LLMAPIError] = LLMAPIError,
) -> str:
    def _collect_text(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            parts: list[str] = []
            for item in value:
                if not isinstance(item, dict):
                    continue
                if item.get("type") not in {"text", "output_text", "reasoning", "reasoning_content"}:
                    continue
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            return parts
        return []

    choices = response_payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise error_cls(f"{provider_label} response does not contain choices")

    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise error_cls(f"{provider_label} response does not contain a valid message")

    primary_parts = [part.strip() for part in _collect_text(message.get("content")) if part.strip()]
    if primary_parts:
        return "\n".join(primary_parts)

    secondary_candidates: list[tuple[str, str]] = []
    for field_name in ("reasoning_content", "reasoning", "output_text", "text"):
        parts = [
            part.strip()
            for part in _collect_text(message.get(field_name))
            if part.strip()
        ]
        if not parts:
            continue
        candidate = "\n".join(parts)
        if _looks_like_json_text(candidate):
            return candidate
        secondary_candidates.append((field_name, candidate))

    if secondary_candidates:
        field_names = ", ".join(field_name for field_name, _ in secondary_candidates)
        raise error_cls(
            f"{provider_label} response only contained non-JSON reasoning text in {field_names}"
        )

    raise error_cls(f"{provider_label} response does not contain usable text content")


def _resolve_deepseek_request_config(model: str) -> tuple[str, Optional[dict[str, str]]]:
    normalized = (model or "").strip().lower()
    if normalized in {"deepseek-chat", "deepseek-v3", "deepseek-v3.2"}:
        return DEFAULT_DEEPSEEK_TEXT_MODEL, {"type": "disabled"}
    if normalized in {"deepseek-reasoner", "deepseek-r1"}:
        return DEFAULT_DEEPSEEK_REASONER_MODEL, {"type": "enabled"}
    if normalized == "deepseek-v4-flash":
        return "deepseek-v4-flash", {"type": "enabled"}
    if normalized == "deepseek-v4-pro":
        return "deepseek-v4-pro", {"type": "enabled"}

    resolved_model = (model or "").strip() or DEFAULT_DEEPSEEK_REASONER_MODEL
    return resolved_model, {"type": "enabled"}


def _extract_error_message(payload_text: str) -> str:
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return payload_text.strip() or "Unknown API error"

    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("code")
        if message:
            return str(message)
    if isinstance(error, str) and error.strip():
        return error.strip()
    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        return message.strip()
    return payload_text.strip() or "Unknown API error"


def _resolve_timeout_seconds(env_name: str, default: int) -> int:
    raw_value = os.getenv(env_name)
    if not raw_value:
        return default
    try:
        parsed = int(raw_value)
    except ValueError:
        return default
    return max(30, parsed)


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, URLError):
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return True
        if "timed out" in str(reason).lower():
            return True
    return "timed out" in str(exc).lower()


def _is_retryable_connection_error(exc: BaseException) -> bool:
    if isinstance(
        exc,
        (
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            EOFError,
            RemoteDisconnected,
            IncompleteRead,
            ssl.SSLError,
        ),
    ):
        return True
    if isinstance(exc, URLError):
        reason = exc.reason
        if isinstance(
            reason,
            (
                ConnectionResetError,
                ConnectionAbortedError,
                BrokenPipeError,
                EOFError,
                RemoteDisconnected,
                IncompleteRead,
                ssl.SSLError,
            ),
        ):
            return True
    lowered = str(exc).lower()
    return any(
        token in lowered
        for token in (
            "remote end closed connection without response",
            "connection reset by peer",
            "connection aborted",
            "broken pipe",
            "unexpected eof",
            "eof occurred",
        )
    )


def _post_chat_completion(
    payload: dict[str, Any],
    *,
    api_key: str,
    api_url: str,
    provider_label: str,
    error_cls: type[LLMAPIError],
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        api_url,
        data=encoded,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        status_code = getattr(exc, "code", None)
        message = _extract_error_message(body)
        retryable = status_code in {408, 409, 429, 500, 502, 503, 504}
        raise error_cls(
            f"{provider_label} API request failed ({status_code}): {message}",
            status_code=status_code,
            retryable=retryable,
        ) from exc
    except URLError as exc:
        if _is_timeout_error(exc):
            raise error_cls(
                f"{provider_label} API request timed out after {timeout_seconds}s",
                retryable=True,
            ) from exc
        if _is_retryable_connection_error(exc):
            raise error_cls(
                f"{provider_label} API connection was closed unexpectedly; retrying",
                retryable=True,
            ) from exc
        raise error_cls(
            f"Unable to reach {provider_label} API: {exc.reason}",
            retryable=True,
        ) from exc
    except (IncompleteRead, RemoteDisconnected, EOFError, ssl.SSLError) as exc:
        if _is_timeout_error(exc):
            raise error_cls(
                f"{provider_label} API request timed out after {timeout_seconds}s",
                retryable=True,
            ) from exc
        raise error_cls(
            f"{provider_label} API connection was closed unexpectedly; retrying",
            retryable=True,
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise error_cls(
            f"{provider_label} API request timed out after {timeout_seconds}s",
            retryable=True,
        ) from exc
    except OSError as exc:
        if _is_timeout_error(exc):
            raise error_cls(
                f"{provider_label} API request timed out after {timeout_seconds}s",
                retryable=True,
            ) from exc
        if _is_retryable_connection_error(exc):
            raise error_cls(
                f"{provider_label} API connection was closed unexpectedly; retrying",
                retryable=True,
            ) from exc
        raise

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise error_cls(f"{provider_label} API returned invalid JSON") from exc


def _chat_completion_with_retry(
    payload: dict[str, Any],
    *,
    api_key: str,
    api_url: str,
    provider_label: str,
    error_cls: type[LLMAPIError],
    max_attempts: int = DEFAULT_ZHIPU_MAX_ATTEMPTS,
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    last_error: Optional[LLMAPIError] = None
    for attempt in range(max_attempts):
        try:
            return _post_chat_completion(
                payload,
                api_key=api_key,
                api_url=api_url,
                provider_label=provider_label,
                error_cls=error_cls,
                timeout_seconds=timeout_seconds,
            )
        except error_cls as exc:
            last_error = exc
            if not exc.retryable or attempt >= max_attempts - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise error_cls(f"Unknown {provider_label} API failure")


def _strip_think_tags(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _format_json_error(exc: json.JSONDecodeError) -> str:
    return f"{exc.msg} at line {exc.lineno} column {exc.colno}"


def _looks_like_json_text(text: str) -> bool:
    cleaned = _strip_think_tags(text or "").strip()
    if not cleaned:
        return False
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()
    if cleaned.startswith("{"):
        return True
    return _extract_first_json_object(cleaned) is not None


def _extract_first_json_object(text: str) -> Optional[str]:
    start_index = text.find("{")
    while start_index != -1:
        depth = 0
        in_string = False
        escape = False
        for index in range(start_index, len(text)):
            char = text[index]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[start_index:index + 1]
        start_index = text.find("{", start_index + 1)
    return None


def _parse_json_object(
    text: str,
    *,
    provider_label: str = "LLM",
    error_cls: type[LLMAPIError] = LLMAPIError,
) -> dict[str, Any]:
    cleaned = _strip_think_tags(text).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    first_error: Optional[json.JSONDecodeError] = None
    if cleaned.startswith("{"):
        try:
            parsed, _ = json.JSONDecoder().raw_decode(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            first_error = exc
        if first_error is not None:
            raise error_cls(
                f"{provider_label} model returned invalid JSON: {_format_json_error(first_error)}"
            ) from first_error

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError as exc:
        first_error = exc

    candidate = _extract_first_json_object(cleaned)
    if candidate:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise error_cls(
                f"{provider_label} model returned invalid JSON: {_format_json_error(exc)}"
            ) from exc

    if first_error is not None:
        raise error_cls(
            f"{provider_label} model returned invalid JSON: {_format_json_error(first_error)}"
        ) from first_error
    raise error_cls(f"{provider_label} model did not return a valid JSON object")


def _build_retry_payload(
    payload: dict[str, Any],
    *,
    attempt: int,
) -> dict[str, Any]:
    if attempt <= 0:
        return payload
    retry_payload = dict(payload)
    retry_payload["messages"] = list(payload.get("messages") or []) + [
        {
            "role": "user",
            "content": (
                "上一条回复不是合法 JSON。请重新输出一个严格合法的 JSON 对象，"
                "不要输出 Markdown、代码块、解释、注释，也不要遗漏逗号或引号。"
            ),
        }
    ]
    return retry_payload


def _run_structured_completion(
    payload: dict[str, Any],
    *,
    api_key: str,
    api_url: str,
    provider_label: str,
    error_cls: type[LLMAPIError],
    model: str,
    normalize_and_validate: Any,
    timeout_seconds: int,
    api_retry_attempts: int = DEFAULT_ZHIPU_MAX_ATTEMPTS,
    structured_output_attempts: int = DEFAULT_STRUCTURED_OUTPUT_MAX_ATTEMPTS,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    last_error: Optional[LLMAPIError] = None
    for attempt in range(structured_output_attempts):
        response = _chat_completion_with_retry(
            _build_retry_payload(payload, attempt=attempt),
            api_key=api_key,
            api_url=api_url,
            provider_label=provider_label,
            error_cls=error_cls,
            max_attempts=api_retry_attempts,
            timeout_seconds=timeout_seconds,
        )
        try:
            normalized = normalize_and_validate(
                _parse_json_object(
                    _extract_message_text(
                        response,
                        provider_label=provider_label,
                        error_cls=error_cls,
                    ),
                    provider_label=provider_label,
                    error_cls=error_cls,
                )
            )
            normalized["model"] = response.get("model") or model
            normalized["usage"] = response.get("usage")
            return normalized
        except error_cls as exc:
            last_error = exc
            if attempt >= structured_output_attempts - 1:
                raise
            if on_retry is not None:
                on_retry(attempt + 2, structured_output_attempts, str(exc))
            time.sleep(1.5 * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise error_cls(f"Unknown {provider_label} structured output failure")


def _normalize_text_field(value: Any, *, fallback: str = "", limit: int = 280) -> str:
    if value is None:
        return fallback
    if not isinstance(value, str):
        value = str(value)
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned:
        return fallback
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit].rstrip()}..."


def _normalize_detail_points(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    points: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = _normalize_text_field(item, fallback="", limit=220)
        lowered = text.lower()
        if not text or lowered in seen:
            continue
        seen.add(lowered)
        points.append(text)
    return points[:6]


def _normalize_bar_numbers(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    bar_numbers = sorted({
        int(item)
        for item in value
        if isinstance(item, (int, float, str)) and str(item).isdigit() and 1 <= int(item) <= 400
    })
    return bar_numbers


def _normalize_note_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": _normalize_text_field(payload.get("title"), limit=80),
        "summary": _normalize_text_field(payload.get("summary"), limit=320),
        "detail_points": _normalize_detail_points(payload.get("detail_points")),
        "trading_rule": _normalize_text_field(payload.get("trading_rule"), limit=220),
        "risk_warning": _normalize_text_field(payload.get("risk_warning"), limit=220),
        "teacher_intent": _normalize_text_field(payload.get("teacher_intent"), limit=220),
        "bar_numbers": _normalize_bar_numbers(payload.get("bar_numbers")),
        "need_visual_refinement": bool(payload.get("need_visual_refinement")),
        "visual_focus": _normalize_text_field(payload.get("visual_focus"), limit=160),
    }


def _normalize_string_list(value: Any, *, limit: int, item_limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    seen: set[str] = set()
    for raw_item in value:
        item = _normalize_text_field(raw_item, fallback="", limit=item_limit)
        lowered = item.lower()
        if not item or lowered in seen:
            continue
        seen.add(lowered)
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _normalize_float_score(value: Any, *, fallback: float = 0.0) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        score = fallback
    return max(0.0, min(score, 1.0))


def _normalize_segment_seq_no(value: Any, *, fallback: int, maximum: int) -> int:
    try:
        seq_no = int(value)
    except (TypeError, ValueError):
        seq_no = fallback
    return max(1, min(seq_no, max(maximum, 1)))


def _normalize_blueprint_payload(payload: dict[str, Any], *, segment_count: int) -> dict[str, Any]:
    raw_chapters = payload.get("chapters")
    chapters: list[dict[str, Any]] = []
    if isinstance(raw_chapters, list):
        for index, raw_item in enumerate(raw_chapters, start=1):
            if not isinstance(raw_item, dict):
                continue
            title = _normalize_text_field(raw_item.get("title"), limit=96)
            theme = _normalize_text_field(raw_item.get("theme"), limit=220)
            role_in_video = _normalize_text_field(raw_item.get("role_in_video"), limit=220)
            why_it_matters = _normalize_text_field(raw_item.get("why_it_matters"), limit=220)
            novelty = _normalize_text_field(raw_item.get("novelty"), limit=220)
            if not title or not theme:
                continue
            start_seq = _normalize_segment_seq_no(
                raw_item.get("start_segment_seq_no"),
                fallback=index,
                maximum=segment_count,
            )
            end_seq = _normalize_segment_seq_no(
                raw_item.get("end_segment_seq_no"),
                fallback=start_seq,
                maximum=segment_count,
            )
            if end_seq < start_seq:
                start_seq, end_seq = end_seq, start_seq
            importance_score = _normalize_float_score(raw_item.get("importance_score"), fallback=0.65)
            should_keep = bool(raw_item.get("should_keep", importance_score >= 0.42))
            chapters.append(
                {
                    "seq_no": len(chapters) + 1,
                    "title": title,
                    "theme": theme,
                    "role_in_video": role_in_video,
                    "why_it_matters": why_it_matters,
                    "novelty": novelty,
                    "start_segment_seq_no": start_seq,
                    "end_segment_seq_no": end_seq,
                    "importance_score": importance_score,
                    "should_keep": should_keep,
                    "key_evidence": _normalize_string_list(
                        raw_item.get("key_evidence"),
                        limit=3,
                        item_limit=160,
                    ),
                }
            )

    return {
        "video_thesis": _normalize_text_field(payload.get("video_thesis"), limit=320),
        "teaching_arc": _normalize_string_list(payload.get("teaching_arc"), limit=6, item_limit=160),
        "chapters": chapters,
    }


def _normalize_key_point_payload(item: Any, *, segment_count: int) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    title = _normalize_text_field(item.get("title"), limit=80)
    body = _normalize_text_field(item.get("body"), limit=260)
    if not title or not body:
        return None

    point_type = _normalize_text_field(item.get("point_type"), fallback="insight", limit=24).lower()
    if point_type not in {
        "definition",
        "importance",
        "recognition",
        "execution",
        "risk",
        "example",
        "insight",
    }:
        point_type = "insight"

    evidence_segment_seq_nos = []
    if isinstance(item.get("evidence_segment_seq_nos"), list):
        seen: set[int] = set()
        for raw_seq in item["evidence_segment_seq_nos"]:
            seq_no = _normalize_segment_seq_no(raw_seq, fallback=1, maximum=segment_count)
            if seq_no in seen:
                continue
            seen.add(seq_no)
            evidence_segment_seq_nos.append(seq_no)
            if len(evidence_segment_seq_nos) >= 4:
                break

    bar_numbers = _normalize_bar_numbers(item.get("bar_numbers"))
    return {
        "title": title,
        "body": body,
        "point_type": point_type,
        "evidence_segment_seq_nos": evidence_segment_seq_nos,
        "bar_numbers": bar_numbers,
    }


def _normalize_chapter_note_payload(payload: dict[str, Any], *, segment_count: int) -> dict[str, Any]:
    key_points: list[dict[str, Any]] = []
    raw_points = payload.get("key_points")
    if isinstance(raw_points, list):
        for raw_item in raw_points:
            point = _normalize_key_point_payload(raw_item, segment_count=segment_count)
            if point is None:
                continue
            key_points.append(point)
            if len(key_points) >= 5:
                break

    return {
        "title": _normalize_text_field(payload.get("title"), limit=88),
        "theme": _normalize_text_field(payload.get("theme"), limit=220),
        "role_in_video": _normalize_text_field(payload.get("role_in_video"), limit=220),
        "why_it_matters": _normalize_text_field(payload.get("why_it_matters"), limit=220),
        "summary": _normalize_text_field(payload.get("summary"), limit=420),
        "core_takeaway": _normalize_text_field(payload.get("core_takeaway"), limit=220),
        "key_points": key_points,
        "bar_numbers": _normalize_bar_numbers(payload.get("bar_numbers")),
        "visual_focus": _normalize_text_field(payload.get("visual_focus"), limit=180),
    }


def _normalize_chapter_critic_payload(payload: dict[str, Any], *, segment_count: int) -> dict[str, Any]:
    normalized = _normalize_chapter_note_payload(payload, segment_count=segment_count)
    normalized["approved"] = bool(payload.get("approved", False))
    normalized["drop_chapter"] = bool(payload.get("drop_chapter", False))
    normalized["issues"] = _normalize_string_list(payload.get("issues"), limit=5, item_limit=180)
    return normalized


def _validate_required_text_fields(
    payload: dict[str, Any],
    field_names: list[str],
    *,
    provider_label: str,
    error_cls: type[LLMAPIError],
) -> None:
    missing = [
        field_name
        for field_name in field_names
        if not _normalize_text_field(payload.get(field_name), fallback="", limit=1000)
    ]
    if missing:
        raise error_cls(
            f"{provider_label} model returned incomplete JSON: missing {', '.join(missing)}"
        )


def _validate_minimum_items(
    items: list[Any],
    *,
    field_name: str,
    minimum: int,
    provider_label: str,
    error_cls: type[LLMAPIError],
) -> None:
    if len(items) < minimum:
        suffix = "" if minimum == 1 else "s"
        raise error_cls(
            f"{provider_label} model returned incomplete JSON: {field_name} requires at least {minimum} item{suffix}"
        )


def _validate_segment_note_payload(
    payload: dict[str, Any],
    *,
    provider_label: str,
    error_cls: type[LLMAPIError],
) -> None:
    _validate_required_text_fields(
        payload,
        ["title", "summary", "trading_rule", "risk_warning", "teacher_intent"],
        provider_label=provider_label,
        error_cls=error_cls,
    )
    _validate_minimum_items(
        list(payload.get("detail_points") or []),
        field_name="detail_points",
        minimum=2,
        provider_label=provider_label,
        error_cls=error_cls,
    )


def _validate_blueprint_payload(
    payload: dict[str, Any],
    *,
    provider_label: str,
    error_cls: type[LLMAPIError],
) -> None:
    _validate_required_text_fields(
        payload,
        ["video_thesis"],
        provider_label=provider_label,
        error_cls=error_cls,
    )
    chapters = list(payload.get("chapters") or [])
    _validate_minimum_items(
        chapters,
        field_name="chapters",
        minimum=1,
        provider_label=provider_label,
        error_cls=error_cls,
    )
    if not any(chapter.get("should_keep", True) for chapter in chapters):
        raise error_cls(f"{provider_label} model returned incomplete JSON: all chapters were dropped")


def _validate_chapter_note_payload(
    payload: dict[str, Any],
    *,
    provider_label: str,
    error_cls: type[LLMAPIError],
    allow_drop_chapter: bool = False,
) -> None:
    if allow_drop_chapter and bool(payload.get("drop_chapter")):
        return
    _validate_required_text_fields(
        payload,
        ["title", "theme", "role_in_video", "why_it_matters", "summary", "core_takeaway"],
        provider_label=provider_label,
        error_cls=error_cls,
    )
    _validate_minimum_items(
        list(payload.get("key_points") or []),
        field_name="key_points",
        minimum=2,
        provider_label=provider_label,
        error_cls=error_cls,
    )


def _normalize_comment_answer_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "answer": _normalize_text_field(payload.get("answer"), limit=560),
    }


def _validate_comment_answer_payload(
    payload: dict[str, Any],
    *,
    provider_label: str,
    error_cls: type[LLMAPIError],
) -> None:
    _validate_required_text_fields(
        payload,
        ["answer"],
        provider_label=provider_label,
        error_cls=error_cls,
    )


def _build_video_blueprint_prompt(
    *,
    video_title: str,
    transcript_text: str,
    segment_inventory: list[dict[str, Any]],
    output_language: str,
    target_chapter_count: int,
    transcript_clip_limit: int = 4000,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是资深交易课程结构设计助手。你的任务不是直接写摘要，而是先规划一份“最终可读的课程笔记结构”。

必须遵守：
1. 先理解整节视频的教学主线，再决定章节，不要机械按时间切段。
2. 最终章节应聚焦真正有独立价值的知识点；寒暄、重复举例、过渡句不要单独成章。
3. 章节数量目标为 {target_chapter_count} 个左右，通常控制在 4-8 个，绝不要超过 8 个。
4. 每个章节必须能回答：这一章主题是什么、在整节课中起什么作用、为什么值得保留。
5. start_segment_seq_no / end_segment_seq_no 必须引用给定 segment inventory 中的编号。
6. 如果某段内容只是重复前章例子，应合并而不是单独保留。
7. 所有字段都要短而准：video_thesis 只写一句话；teaching_arc 只写 4-6 个短步骤；title 要像目录标题；theme / role_in_video / why_it_matters / novelty 各写一句短句。
8. key_evidence 必须是 1-2 条短证据组成的数组，不要写成长段解释。
9. teaching_arc / chapters / key_evidence 必须是数组；start_segment_seq_no / end_segment_seq_no 必须是整数；importance_score 必须是 0-1 之间的数字。
10. 如果输出过长，优先压缩 why_it_matters / novelty / key_evidence，不要遗漏 video_thesis 或 chapters 必填字段。
11. 输出语言使用 {output_language_name}。

返回 JSON 对象，字段固定为：
video_thesis: string
teaching_arc: string[]
chapters: object[]

其中 chapters 为数组，每项字段固定为：
title, theme, role_in_video, why_it_matters, novelty, start_segment_seq_no, end_segment_seq_no, importance_score, should_keep, key_evidence
""".strip()

    user_payload = {
        "video_title": video_title,
        "target_chapter_count": target_chapter_count,
        "segment_inventory": segment_inventory,
        "transcript_excerpt": _clip_text(transcript_text, transcript_clip_limit),
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "请先规划整节课的结构，再输出 JSON。不要输出 Markdown 或解释。\n"
                f"{json.dumps(user_payload, ensure_ascii=False, indent=2)}"
            ),
        },
    ]


def _build_notebook_comment_prompt(
    *,
    video_title: str,
    chapter_title: str,
    chapter_summary: str,
    block_title: str,
    anchor_text: str,
    question: str,
    output_language: str,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是价格行为学课程的笔记旁批助手。你只回答用户针对“已选中的那一小块内容”的问题。

必须遵守：
1. 先直接回答，不要寒暄。
2. 以“先讲清楚，再尽量简洁”为原则；不要为了短而省略关键因果。
3. 回答通常写成一小段，3-6 句以内为宜；如果两三句就能讲清楚，可以更短，但不要硬压缩。
4. 不要重复整段原文，不要扩写成完整教程，也不要长篇大论。
5. 以给定的视频章节上下文和选中文本为第一依据，先回答“这段视频里在表达什么、为什么这样说”。
6. 当视频内容没有把原因讲透时，可以结合你自己的价格行为学知识补充解释，例如趋势、突破、回踩、波动收缩扩张、K线结构、失败形态、买卖双方行为逻辑等。
7. 你补充的价格行为学知识只能用于解释和澄清，不能违背给定视频内容，也不能编造视频里没讲过的具体事实。
8. 如果答案同时包含“视频里的意思”和“基于价格行为学的补充理解”，优先自然整合成一个短段落，不要拆成冗长教程。
9. 如果视频证据不足，且通用价格行为学知识也只能给出大致判断，就明确说明“视频里没有明确展开，但通常可以理解为……”。
10. 输出语言使用 {output_language_name}。

返回 JSON 对象，字段固定为：
answer
""".strip()

    user_payload = {
        "video_title": video_title,
        "chapter_title": chapter_title,
        "chapter_summary": _clip_text(chapter_summary, 900),
        "selected_block": {
            "title": block_title,
            "text": _clip_text(anchor_text, 600),
        },
        "question": _clip_text(question, 360),
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "请针对用户选中的这块笔记内容，给出一个先讲清楚、再尽量简洁的回答。优先基于视频内容，必要时补充价格行为学解释。直接输出 JSON。\n"
                f"{json.dumps(user_payload, ensure_ascii=False, indent=2)}"
            ),
        },
    ]


def _build_chapter_note_prompt(
    *,
    video_title: str,
    video_thesis: str,
    teaching_arc: list[str],
    chapter_blueprint: dict[str, Any],
    transcript_text: str,
    chapter_evidence: dict[str, Any],
    output_language: str,
    transcript_clip_limit: int = 9000,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是资深交易课程写作助手。你的任务是把一个“已规划好的章节”写成真正能读的课程笔记。

必须遵守：
1. 不要复读 transcript 残句，要写成自然、清楚、面向学习者的笔记语言。
2. title 必须一眼能看出本章主题，不要空泛。
3. theme 要说明这一章真正讲的概念或判断框架。
4. role_in_video 要说明这章在整节课里的位置，例如“建立判断前提”“给出失败案例”“总结执行条件”。
5. why_it_matters 要解释这章为什么值得学，不要和 summary 重复。
6. summary 用 2-4 句，把这章的核心逻辑讲清楚，不要拼接 transcript 原句。
7. core_takeaway 必须是可记忆的一句话结论。
8. key_points 只保留 3-5 条最有价值的点，每条都必须和本章主题强相关。
9. 每条 key_points 必须是对象，字段固定为：
   title, body, point_type, evidence_segment_seq_nos, bar_numbers
10. 如果 transcript 没有足够证据支持某个点，就不要写。
11. 输出语言使用 {output_language_name}。

返回 JSON 对象，字段固定为：
title, theme, role_in_video, why_it_matters, summary, core_takeaway, key_points, bar_numbers, visual_focus
""".strip()

    user_payload = {
        "video_title": video_title,
        "video_thesis": video_thesis,
        "teaching_arc": teaching_arc,
        "chapter_blueprint": chapter_blueprint,
        "chapter_evidence": chapter_evidence,
        "transcript_excerpt": _clip_text(transcript_text, transcript_clip_limit),
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "请根据章节规划和证据写出最终章节笔记，直接输出 JSON。\n"
                f"{json.dumps(user_payload, ensure_ascii=False, indent=2)}"
            ),
        },
    ]


def _build_chapter_critic_prompt(
    *,
    video_title: str,
    video_thesis: str,
    chapter_blueprint: dict[str, Any],
    chapter_draft: dict[str, Any],
    transcript_text: str,
    output_language: str,
    transcript_clip_limit: int = 6000,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是交易课程笔记质检编辑。你的任务是检查一个章节草稿是否真的可用，并在必要时直接修订。

必须逐项检查：
1. title 是否清楚表达本章主题。
2. theme / summary / core_takeaway 是否通顺、自然，且彼此不重复。
3. key_points 是否真的服务于章节主题，而不是 transcript 碎片。
4. 这一章是否有独立价值；如果没有，请 drop_chapter=true。
5. 输出语言使用 {output_language_name}。

返回 JSON 对象，字段固定为：
approved, drop_chapter, issues, title, theme, role_in_video, why_it_matters, summary, core_takeaway, key_points, bar_numbers, visual_focus
""".strip()

    user_payload = {
        "video_title": video_title,
        "video_thesis": video_thesis,
        "chapter_blueprint": chapter_blueprint,
        "chapter_draft": chapter_draft,
        "transcript_excerpt": _clip_text(transcript_text, transcript_clip_limit),
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "请以质检编辑身份检查并修订下面的章节草稿，直接输出 JSON。\n"
                f"{json.dumps(user_payload, ensure_ascii=False, indent=2)}"
            ),
        },
    ]


def _build_text_prompt(
    *,
    video_title: str,
    segment_title: str,
    segment_topic: str,
    segment_seq_no: int,
    segment_start_seconds: float,
    segment_end_seconds: float,
    transcript_text: str,
    previous_context: str,
    next_context: str,
    frame_available: bool,
    output_language: str,
    transcript_clip_limit: int = 2600,
    context_clip_limit: int = 900,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是资深交易课程内容分析助手。你的任务不是套模板，而是理解老师这一小段视频真正讲了什么，再输出程序可直接入库的结构化 JSON。

必须遵守：
1. 只基于给定 transcript 和上下文，不要编造。
2. 输出语言使用 {output_language_name}，必要时可保留英文术语或形态名。
3. 把当前片段当成课程里的一个“章节/知识点”，不要只做复述式摘要。
4. 如果 transcript 有噪声，用保守表述，不要脑补。
5. title 要像课程小节标题，尽量短，不要双语拼接，不要句号。
6. summary 用 1-2 句，强调该章节在教什么、为什么重要，而不是泛泛地概括老师说了什么。
7. detail_points 输出 4-6 条“干货要点”，优先覆盖以下维度中 transcript 明确支持的内容：
   - 定义/本质：这个概念或形态到底是什么
   - 为什么重要：它为什么值得交易者关注
   - 如何识别：图上或走势上怎么判断
   - 如何交易：老师明确提到的执行、过滤、确认、入场方式
   - 图上例子：老师引用了哪些 bars / 图上现象
   - 风险/失效：什么情况下不可靠、容易失败、需要谨慎
8. 每条 detail_points 都要以短标签开头，例如“定义：”“为什么重要：”“如何识别：”“如何交易：”“图上例子：”“风险/失效：”。
9. 如果 transcript 没有覆盖某个维度，就不要硬编，换成 transcript 中真正讲清楚的另一个教学点。
10. trading_rule 只写明确的执行/识别要点；如果原文没有明确规则，写“未给出明确开仓规则”。
11. risk_warning 只写原文明确提到的风险；如果没有明确风险，写“未单独强调风险”。
12. teacher_intent 用一句话说明这段在课程中的教学目的。
13. bar_numbers 只填写 transcript 明确提到的 bar 序号，输出升序整数数组。
14. need_visual_refinement 仅在你认为还需要结合关键帧才能更稳地判断图上细节时写 true。
15. visual_focus 只在 need_visual_refinement=true 时填写一句要确认的画面重点，否则写空字符串。

返回 JSON 对象，字段固定为：
title, summary, detail_points, trading_rule, risk_warning, teacher_intent, bar_numbers, need_visual_refinement, visual_focus
""".strip()

    user_prompt = {
        "video_title": video_title,
        "chapter": {
            "title_hint": segment_title,
            "topic_hint": segment_topic,
        },
        "segment": {
            "seq_no": segment_seq_no,
            "start_seconds": round(segment_start_seconds, 3),
            "end_seconds": round(segment_end_seconds, 3),
            "frame_available": frame_available,
        },
        "previous_context": _clip_text(previous_context, context_clip_limit),
        "current_transcript": _clip_text(transcript_text, transcript_clip_limit),
        "next_context": _clip_text(next_context, context_clip_limit),
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "请阅读下面这段视频内容并输出 JSON，不要输出 Markdown 或解释。\n"
                f"{json.dumps(user_prompt, ensure_ascii=False, indent=2)}"
            ),
        },
    ]


def _build_vision_prompt(
    *,
    transcript_text: str,
    note_draft: dict[str, Any],
    visual_focus: str,
    output_language: str,
    image_base64: str,
) -> list[dict[str, Any]]:
    output_language_name = "简体中文" if output_language.startswith("zh") else "English"
    system_prompt = f"""
你是交易课程多模态分析助手。你会看到一个关键帧、该片段 transcript、以及文本模型的初稿。

任务：
1. 只在图像确实提供额外信息时修正初稿。
2. 不要凭空新增 transcript 和图像都无法支持的内容。
3. bar_numbers 只保留 transcript 或画面上能明确支持的序号。
4. 输出语言使用 {output_language_name}。

返回 JSON 对象，字段固定为：
title, summary, detail_points, trading_rule, risk_warning, teacher_intent, bar_numbers, need_visual_refinement, visual_focus
""".strip()

    text_payload = {
        "transcript": _clip_text(transcript_text, 2400),
        "current_note_draft": note_draft,
        "visual_focus": visual_focus or "如果图像没有提供更多信息，就保持初稿。",
    }

    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": image_base64,
                    },
                },
                {
                    "type": "text",
                    "text": (
                        "请根据这张关键帧校正下面这段内容，直接输出 JSON。\n"
                        f"{json.dumps(text_payload, ensure_ascii=False, indent=2)}"
                    ),
                },
            ],
        },
    ]


def _encode_image_base64(image_path: Path) -> str:
    mime_type, _ = mimetypes.guess_type(str(image_path))
    mime_type = mime_type or "image/jpeg"
    image_bytes = image_path.read_bytes()
    encoded = base64.b64encode(image_bytes).decode("utf-8")
    if mime_type.startswith("image/"):
        return f"data:{mime_type};base64,{encoded}"
    return encoded


def generate_segment_note_with_zhipu(
    *,
    video_title: str,
    segment_title: str = "",
    segment_topic: str = "",
    segment_seq_no: int,
    segment_start_seconds: float,
    segment_end_seconds: float,
    transcript_text: str,
    previous_context: str = "",
    next_context: str = "",
    frame_available: bool = False,
    model: str = DEFAULT_ZHIPU_TEXT_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 2600,
    context_clip_limit: int = 900,
) -> dict[str, Any]:
    api_key = api_key or resolve_zhipu_api_key()
    if not api_key:
        raise ZhipuAPIError("Missing Zhipu API key. Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY.")
    timeout_seconds = _resolve_timeout_seconds(
        "ZHIPU_TEXT_TIMEOUT_SECONDS",
        DEFAULT_ZHIPU_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": model,
        "messages": _build_text_prompt(
            video_title=video_title,
            segment_title=segment_title,
            segment_topic=segment_topic,
            segment_seq_no=segment_seq_no,
            segment_start_seconds=segment_start_seconds,
            segment_end_seconds=segment_end_seconds,
            transcript_text=transcript_text,
            previous_context=previous_context,
            next_context=next_context,
            frame_available=frame_available,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
            context_clip_limit=context_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 1600,
        "request_id": str(uuid.uuid4()),
        "user_id": "bar-plot-video-summary",
    }
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=ZHIPU_CHAT_COMPLETIONS_URL,
        provider_label="Zhipu",
        error_cls=ZhipuAPIError,
        model=model,
        normalize_and_validate=lambda note_payload: (
            lambda normalized: (
                _validate_segment_note_payload(
                    normalized,
                    provider_label="Zhipu",
                    error_cls=ZhipuAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_note_payload(note_payload)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_ZHIPU_MAX_ATTEMPTS,
    )


def refine_segment_note_with_zhipu_vision(
    *,
    image_path: Path,
    transcript_text: str,
    note_draft: dict[str, Any],
    visual_focus: str = "",
    model: str = DEFAULT_ZHIPU_VISION_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_zhipu_api_key()
    if not api_key:
        raise ZhipuAPIError("Missing Zhipu API key. Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY.")
    if not image_path.exists():
        raise ZhipuAPIError(f"Frame image does not exist: {image_path}")
    timeout_seconds = _resolve_timeout_seconds(
        "ZHIPU_VISION_TIMEOUT_SECONDS",
        DEFAULT_ZHIPU_VISION_TIMEOUT_SECONDS,
    )

    payload = {
        "model": model,
        "messages": _build_vision_prompt(
            transcript_text=transcript_text,
            note_draft=note_draft,
            visual_focus=visual_focus,
            output_language=output_language,
            image_base64=_encode_image_base64(image_path),
        ),
        "temperature": 0.2,
        "max_tokens": 1600,
        "request_id": str(uuid.uuid4()),
        "user_id": "bar-plot-video-summary",
    }
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=ZHIPU_CHAT_COMPLETIONS_URL,
        provider_label="Zhipu",
        error_cls=ZhipuAPIError,
        model=model,
        normalize_and_validate=lambda note_payload: (
            lambda normalized: (
                _validate_segment_note_payload(
                    normalized,
                    provider_label="Zhipu",
                    error_cls=ZhipuAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_note_payload(note_payload)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_ZHIPU_MAX_ATTEMPTS,
    )


def generate_segment_note_with_deepseek(
    *,
    video_title: str,
    segment_title: str = "",
    segment_topic: str = "",
    segment_seq_no: int,
    segment_start_seconds: float,
    segment_end_seconds: float,
    transcript_text: str,
    previous_context: str = "",
    next_context: str = "",
    frame_available: bool = False,
    model: str = DEFAULT_DEEPSEEK_REASONER_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 2600,
    context_clip_limit: int = 900,
) -> dict[str, Any]:
    api_key = api_key or resolve_deepseek_api_key()
    if not api_key:
        raise DeepSeekAPIError("Missing DeepSeek API key. Set DEEPSEEK_API_KEY.")
    resolved_model, thinking = _resolve_deepseek_request_config(model)
    timeout_seconds = _resolve_timeout_seconds(
        "DEEPSEEK_TEXT_TIMEOUT_SECONDS",
        DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": resolved_model,
        "messages": _build_text_prompt(
            video_title=video_title,
            segment_title=segment_title,
            segment_topic=segment_topic,
            segment_seq_no=segment_seq_no,
            segment_start_seconds=segment_start_seconds,
            segment_end_seconds=segment_end_seconds,
            transcript_text=transcript_text,
            previous_context=previous_context,
            next_context=next_context,
            frame_available=frame_available,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
            context_clip_limit=context_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 1600,
    }
    if thinking is not None:
        payload["thinking"] = thinking
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=DEEPSEEK_CHAT_COMPLETIONS_URL,
        provider_label="DeepSeek",
        error_cls=DeepSeekAPIError,
        model=resolved_model,
        normalize_and_validate=lambda note_payload: (
            lambda normalized: (
                _validate_segment_note_payload(
                    normalized,
                    provider_label="DeepSeek",
                    error_cls=DeepSeekAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_note_payload(note_payload)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_DEEPSEEK_MAX_ATTEMPTS,
    )


def generate_video_blueprint_with_zhipu(
    *,
    video_title: str,
    transcript_text: str,
    segment_inventory: list[dict[str, Any]],
    segment_count: int,
    target_chapter_count: int,
    model: str = DEFAULT_ZHIPU_TEXT_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 12000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_zhipu_api_key()
    if not api_key:
        raise ZhipuAPIError("Missing Zhipu API key. Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY.")
    timeout_seconds = _resolve_timeout_seconds(
        "ZHIPU_TEXT_TIMEOUT_SECONDS",
        DEFAULT_ZHIPU_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": model,
        "messages": _build_video_blueprint_prompt(
            video_title=video_title,
            transcript_text=transcript_text,
            segment_inventory=segment_inventory,
            output_language=output_language,
            target_chapter_count=target_chapter_count,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.15,
        "max_tokens": 2200,
        "request_id": str(uuid.uuid4()),
        "user_id": "bar-plot-video-blueprint",
    }
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=ZHIPU_CHAT_COMPLETIONS_URL,
        provider_label="Zhipu",
        error_cls=ZhipuAPIError,
        model=model,
        normalize_and_validate=lambda blueprint_payload: (
            lambda normalized: (
                _validate_blueprint_payload(
                    normalized,
                    provider_label="Zhipu",
                    error_cls=ZhipuAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_blueprint_payload(blueprint_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_ZHIPU_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def generate_video_blueprint_with_deepseek(
    *,
    video_title: str,
    transcript_text: str,
    segment_inventory: list[dict[str, Any]],
    segment_count: int,
    target_chapter_count: int,
    model: str = DEFAULT_DEEPSEEK_REASONER_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 4000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_deepseek_api_key()
    if not api_key:
        raise DeepSeekAPIError("Missing DeepSeek API key. Set DEEPSEEK_API_KEY.")
    resolved_model, thinking = _resolve_deepseek_request_config(model)
    timeout_seconds = _resolve_timeout_seconds(
        "DEEPSEEK_TEXT_TIMEOUT_SECONDS",
        DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": resolved_model,
        "messages": _build_video_blueprint_prompt(
            video_title=video_title,
            transcript_text=transcript_text,
            segment_inventory=segment_inventory,
            output_language=output_language,
            target_chapter_count=target_chapter_count,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
        "max_tokens": 3600,
    }
    if thinking is not None:
        payload["thinking"] = thinking
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=DEEPSEEK_CHAT_COMPLETIONS_URL,
        provider_label="DeepSeek",
        error_cls=DeepSeekAPIError,
        model=resolved_model,
        normalize_and_validate=lambda blueprint_payload: (
            lambda normalized: (
                _validate_blueprint_payload(
                    normalized,
                    provider_label="DeepSeek",
                    error_cls=DeepSeekAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_blueprint_payload(blueprint_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_DEEPSEEK_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def generate_chapter_note_with_zhipu(
    *,
    video_title: str,
    video_thesis: str,
    teaching_arc: list[str],
    chapter_blueprint: dict[str, Any],
    transcript_text: str,
    chapter_evidence: dict[str, Any],
    segment_count: int,
    model: str = DEFAULT_ZHIPU_TEXT_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 9000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_zhipu_api_key()
    if not api_key:
        raise ZhipuAPIError("Missing Zhipu API key. Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY.")
    timeout_seconds = _resolve_timeout_seconds(
        "ZHIPU_TEXT_TIMEOUT_SECONDS",
        DEFAULT_ZHIPU_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": model,
        "messages": _build_chapter_note_prompt(
            video_title=video_title,
            video_thesis=video_thesis,
            teaching_arc=teaching_arc,
            chapter_blueprint=chapter_blueprint,
            transcript_text=transcript_text,
            chapter_evidence=chapter_evidence,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 2200,
        "request_id": str(uuid.uuid4()),
        "user_id": "bar-plot-chapter-note",
    }
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=ZHIPU_CHAT_COMPLETIONS_URL,
        provider_label="Zhipu",
        error_cls=ZhipuAPIError,
        model=model,
        normalize_and_validate=lambda note_payload: (
            lambda normalized: (
                _validate_chapter_note_payload(
                    normalized,
                    provider_label="Zhipu",
                    error_cls=ZhipuAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_chapter_note_payload(note_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_ZHIPU_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def generate_chapter_note_with_deepseek(
    *,
    video_title: str,
    video_thesis: str,
    teaching_arc: list[str],
    chapter_blueprint: dict[str, Any],
    transcript_text: str,
    chapter_evidence: dict[str, Any],
    segment_count: int,
    model: str = DEFAULT_DEEPSEEK_REASONER_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 9000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_deepseek_api_key()
    if not api_key:
        raise DeepSeekAPIError("Missing DeepSeek API key. Set DEEPSEEK_API_KEY.")
    resolved_model, thinking = _resolve_deepseek_request_config(model)
    timeout_seconds = _resolve_timeout_seconds(
        "DEEPSEEK_TEXT_TIMEOUT_SECONDS",
        DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": resolved_model,
        "messages": _build_chapter_note_prompt(
            video_title=video_title,
            video_thesis=video_thesis,
            teaching_arc=teaching_arc,
            chapter_blueprint=chapter_blueprint,
            transcript_text=transcript_text,
            chapter_evidence=chapter_evidence,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 3000,
    }
    if thinking is not None:
        payload["thinking"] = thinking
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=DEEPSEEK_CHAT_COMPLETIONS_URL,
        provider_label="DeepSeek",
        error_cls=DeepSeekAPIError,
        model=resolved_model,
        normalize_and_validate=lambda note_payload: (
            lambda normalized: (
                _validate_chapter_note_payload(
                    normalized,
                    provider_label="DeepSeek",
                    error_cls=DeepSeekAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_chapter_note_payload(note_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_DEEPSEEK_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def critique_chapter_note_with_zhipu(
    *,
    video_title: str,
    video_thesis: str,
    chapter_blueprint: dict[str, Any],
    chapter_draft: dict[str, Any],
    transcript_text: str,
    segment_count: int,
    model: str = DEFAULT_ZHIPU_TEXT_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 6000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_zhipu_api_key()
    if not api_key:
        raise ZhipuAPIError("Missing Zhipu API key. Set ZAI_API_KEY, ZHIPU_API_KEY, or BIGMODEL_API_KEY.")
    timeout_seconds = _resolve_timeout_seconds(
        "ZHIPU_TEXT_TIMEOUT_SECONDS",
        DEFAULT_ZHIPU_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": model,
        "messages": _build_chapter_critic_prompt(
            video_title=video_title,
            video_thesis=video_thesis,
            chapter_blueprint=chapter_blueprint,
            chapter_draft=chapter_draft,
            transcript_text=transcript_text,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.15,
        "max_tokens": 2200,
        "request_id": str(uuid.uuid4()),
        "user_id": "bar-plot-chapter-critic",
    }
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=ZHIPU_CHAT_COMPLETIONS_URL,
        provider_label="Zhipu",
        error_cls=ZhipuAPIError,
        model=model,
        normalize_and_validate=lambda critic_payload: (
            lambda normalized: (
                _validate_chapter_note_payload(
                    normalized,
                    provider_label="Zhipu",
                    error_cls=ZhipuAPIError,
                    allow_drop_chapter=True,
                ),
                normalized,
            )[1]
        )(_normalize_chapter_critic_payload(critic_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_ZHIPU_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def critique_chapter_note_with_deepseek(
    *,
    video_title: str,
    video_thesis: str,
    chapter_blueprint: dict[str, Any],
    chapter_draft: dict[str, Any],
    transcript_text: str,
    segment_count: int,
    model: str = DEFAULT_DEEPSEEK_REASONER_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
    transcript_clip_limit: int = 6000,
    on_retry: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_deepseek_api_key()
    if not api_key:
        raise DeepSeekAPIError("Missing DeepSeek API key. Set DEEPSEEK_API_KEY.")
    resolved_model, thinking = _resolve_deepseek_request_config(model)
    timeout_seconds = _resolve_timeout_seconds(
        "DEEPSEEK_TEXT_TIMEOUT_SECONDS",
        DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": resolved_model,
        "messages": _build_chapter_critic_prompt(
            video_title=video_title,
            video_thesis=video_thesis,
            chapter_blueprint=chapter_blueprint,
            chapter_draft=chapter_draft,
            transcript_text=transcript_text,
            output_language=output_language,
            transcript_clip_limit=transcript_clip_limit,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 3000,
    }
    if thinking is not None:
        payload["thinking"] = thinking
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=DEEPSEEK_CHAT_COMPLETIONS_URL,
        provider_label="DeepSeek",
        error_cls=DeepSeekAPIError,
        model=resolved_model,
        normalize_and_validate=lambda critic_payload: (
            lambda normalized: (
                _validate_chapter_note_payload(
                    normalized,
                    provider_label="DeepSeek",
                    error_cls=DeepSeekAPIError,
                    allow_drop_chapter=True,
                ),
                normalized,
            )[1]
        )(_normalize_chapter_critic_payload(critic_payload, segment_count=segment_count)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_DEEPSEEK_MAX_ATTEMPTS,
        on_retry=on_retry,
    )


def answer_notebook_comment_with_deepseek(
    *,
    video_title: str,
    chapter_title: str,
    chapter_summary: str,
    block_title: str,
    anchor_text: str,
    question: str,
    model: str = DEFAULT_DEEPSEEK_REASONER_MODEL,
    output_language: str = "zh",
    api_key: Optional[str] = None,
) -> dict[str, Any]:
    api_key = api_key or resolve_deepseek_api_key()
    if not api_key:
        raise DeepSeekAPIError("Missing DeepSeek API key. Set DEEPSEEK_API_KEY.")
    resolved_model, thinking = _resolve_deepseek_request_config(model)
    timeout_seconds = _resolve_timeout_seconds(
        "DEEPSEEK_TEXT_TIMEOUT_SECONDS",
        DEFAULT_DEEPSEEK_TEXT_TIMEOUT_SECONDS,
    )

    payload = {
        "model": resolved_model,
        "messages": _build_notebook_comment_prompt(
            video_title=video_title,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            block_title=block_title,
            anchor_text=anchor_text,
            question=question,
            output_language=output_language,
        ),
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
        "max_tokens": 600,
    }
    if thinking is not None:
        payload["thinking"] = thinking
    return _run_structured_completion(
        payload,
        api_key=api_key,
        api_url=DEEPSEEK_CHAT_COMPLETIONS_URL,
        provider_label="DeepSeek",
        error_cls=DeepSeekAPIError,
        model=resolved_model,
        normalize_and_validate=lambda answer_payload: (
            lambda normalized: (
                _validate_comment_answer_payload(
                    normalized,
                    provider_label="DeepSeek",
                    error_cls=DeepSeekAPIError,
                ),
                normalized,
            )[1]
        )(_normalize_comment_answer_payload(answer_payload)),
        timeout_seconds=timeout_seconds,
        api_retry_attempts=DEFAULT_DEEPSEEK_MAX_ATTEMPTS,
    )
