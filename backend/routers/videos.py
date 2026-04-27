from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import aiosqlite
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..database import DATA_DIR, get_db
from ..models import (
    NotebookCommentAskIn,
    NotebookCommentThreadOut,
    NotebookHighlightOut,
    NotebookHighlightSaveIn,
    NoteChartLinkOut,
    NoteOut,
    ProcessingJobOut,
    VideoOut,
    VideoChapterOut,
    VideoSegmentOut,
    VideoWorkspaceOut,
)
from ..services.llm_note_service import (
    DEFAULT_DEEPSEEK_REASONER_MODEL,
    DeepSeekAPIError,
    answer_notebook_comment_with_deepseek,
)
from ..services.video_metadata import detect_video_duration
from ..services.video_storage import TS_VIDEO_SUFFIXES, resolve_data_path, save_uploaded_video
from .video_summary_utils import (
    row_to_chart_link,
    row_to_chapter,
    row_to_chapter_asset,
    row_to_chapter_point,
    row_to_frame,
    row_to_job,
    row_to_notebook_comment_message,
    row_to_notebook_highlight,
    row_to_notebook_comment_thread,
    row_to_note,
    row_to_segment,
    row_to_video,
)

router = APIRouter(prefix="/videos", tags=["videos"])


async def _get_video_row(video_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT * FROM videos WHERE id=?", (video_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Video not found")
    return row


def _is_retryable_delete_error(error: Exception) -> bool:
    if isinstance(error, aiosqlite.OperationalError):
        message = str(error).lower()
        return "locked" in message or "busy" in message
    return False


def _safe_unlink(path: Path):
    if path.exists() and path.is_file():
        path.unlink()


def _normalize_language(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None

    normalized = value.strip().lower()
    if not normalized or normalized in {"auto", "detect", "default", "null"}:
        return None
    return normalized


def _fallback_upload_filename(file: UploadFile) -> str:
    if file.filename:
        return file.filename
    if (file.content_type or "").lower() == "video/mp2t":
        return "video.ts"
    return "video.mp4"


async def _get_chapter_row(
    *,
    video_id: int,
    chapter_id: int,
    db: aiosqlite.Connection,
):
    async with db.execute(
        "SELECT * FROM note_chapters WHERE id=? AND video_id=?",
        (chapter_id, video_id),
    ) as cur:
        chapter_row = await cur.fetchone()
    if not chapter_row:
        raise HTTPException(404, "Chapter not found")
    return chapter_row


async def _get_claim_row(
    *,
    chapter_id: int,
    claim_id: int,
    db: aiosqlite.Connection,
):
    async with db.execute(
        "SELECT * FROM chapter_claims WHERE id=? AND chapter_id=?",
        (claim_id, chapter_id),
    ) as cur:
        claim_row = await cur.fetchone()
    if not claim_row:
        raise HTTPException(404, "Selected point not found")
    return claim_row


def _build_notebook_anchor_id(*, chapter_id: int, claim_id: int | None, block_key: str) -> str:
    return f"{chapter_id}:{claim_id if claim_id is not None else 'chapter'}:{block_key}"


def _default_notebook_block_title(
    *,
    chapter: dict[str, object],
    claim: dict[str, object] | None,
    block_key: str,
) -> str:
    chapter_title = str(chapter.get("title") or f"Chapter {chapter.get('seq_no') or 1}")
    if claim is not None and block_key == "claim":
        return str(claim.get("point_title") or f"Point {claim.get('seq_no') or 1}")

    suffix = {
        "chapter_summary": "章节总结",
        "core_takeaway": "核心结论",
        "trading_rule": "执行提示",
        "risk_warning": "风险提示",
    }.get(block_key, "内容块")
    return f"{chapter_title} · {suffix}"


async def _upsert_notebook_highlight(
    *,
    video_row,
    chapter_row,
    claim_row,
    block_key: str,
    block_title: str,
    anchor_text: str,
    save_source: str,
    has_comment_thread: bool = False,
    last_comment_thread_id: int | None = None,
    db: aiosqlite.Connection,
):
    chapter = row_to_chapter(chapter_row)
    claim = row_to_chapter_point(claim_row) if claim_row is not None else None
    claim_id = int(claim_row["id"]) if claim_row is not None else None
    anchor_id = _build_notebook_anchor_id(
        chapter_id=int(chapter_row["id"]),
        claim_id=claim_id,
        block_key=block_key,
    )
    await db.execute(
        """
        INSERT INTO notebook_highlights (
            video_id,
            chapter_id,
            claim_id,
            anchor_id,
            block_key,
            block_title,
            anchor_text,
            video_title,
            chapter_seq_no,
            chapter_title,
            chapter_theme,
            claim_seq_no,
            save_source,
            has_comment_thread,
            last_comment_thread_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(anchor_id) DO UPDATE SET
            video_id=excluded.video_id,
            chapter_id=excluded.chapter_id,
            claim_id=excluded.claim_id,
            block_key=excluded.block_key,
            block_title=excluded.block_title,
            anchor_text=excluded.anchor_text,
            video_title=excluded.video_title,
            chapter_seq_no=excluded.chapter_seq_no,
            chapter_title=excluded.chapter_title,
            chapter_theme=excluded.chapter_theme,
            claim_seq_no=excluded.claim_seq_no,
            save_source=CASE
                WHEN excluded.save_source='comment' THEN 'comment'
                ELSE notebook_highlights.save_source
            END,
            has_comment_thread=CASE
                WHEN notebook_highlights.has_comment_thread=1 OR excluded.has_comment_thread=1 THEN 1
                ELSE 0
            END,
            last_comment_thread_id=COALESCE(excluded.last_comment_thread_id, notebook_highlights.last_comment_thread_id),
            updated_at=datetime('now')
        """,
        (
            int(video_row["id"]),
            int(chapter_row["id"]),
            claim_id,
            anchor_id,
            block_key,
            block_title,
            anchor_text,
            str(video_row["title"] or f"Video {video_row['id']}"),
            chapter.get("seq_no"),
            str(chapter.get("title") or f"Chapter {chapter.get('seq_no') or 1}"),
            chapter.get("theme"),
            claim.get("seq_no") if claim is not None else None,
            save_source,
            1 if has_comment_thread else 0,
            last_comment_thread_id,
        ),
    )
    async with db.execute(
        "SELECT * FROM notebook_highlights WHERE anchor_id=?",
        (anchor_id,),
    ) as cur:
        highlight_row = await cur.fetchone()
    return row_to_notebook_highlight(highlight_row)


@router.post("/upload", response_model=VideoOut)
async def upload_video(
    file: UploadFile = File(...),
    title: str = Form(...),
    instructor: Optional[str] = Form(None),
    course_name: Optional[str] = Form(None),
    language: Optional[str] = Form(None),
    market: Optional[str] = Form(None),
    symbol_name: Optional[str] = Form(None),
    timeframe: Optional[str] = Form(None),
    duration_seconds: Optional[float] = Form(None),
    symbol_id: Optional[int] = Form(None),
    db: aiosqlite.Connection = Depends(get_db),
):
    if symbol_id is not None:
        async with db.execute("SELECT id FROM symbols WHERE id=?", (symbol_id,)) as cur:
            symbol_row = await cur.fetchone()
        if not symbol_row:
            raise HTTPException(404, "Symbol not found")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(400, "Uploaded file is empty")

    relative_path = save_uploaded_video(file_bytes, _fallback_upload_filename(file))
    detected_duration = duration_seconds
    if detected_duration is None:
        detected_duration = detect_video_duration(resolve_data_path(relative_path))
    normalized_language = _normalize_language(language)

    try:
        cur = await db.execute(
            """
            INSERT INTO videos (
                title, instructor, course_name, source_type, source_path,
                duration_seconds, language, market, symbol_name, timeframe, symbol_id
            )
            VALUES (?, ?, ?, 'upload', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                instructor,
                course_name,
                relative_path,
                detected_duration,
                normalized_language,
                market,
                symbol_name,
                timeframe,
                symbol_id,
            ),
        )
        await db.commit()
        video_id = cur.lastrowid
        row = await _get_video_row(video_id, db)
    except Exception:
        _safe_unlink(resolve_data_path(relative_path))
        raise

    return row_to_video(row)


@router.get("", response_model=list[VideoOut])
async def list_videos(
    status: Optional[str] = None,
    symbol_id: Optional[int] = None,
    keyword: Optional[str] = None,
    db: aiosqlite.Connection = Depends(get_db),
):
    clauses: list[str] = []
    params: list[object] = []

    if status:
        clauses.append(
            "(transcript_status=? OR segment_status=? OR summary_status=? OR align_status=?)"
        )
        params.extend([status, status, status, status])

    if symbol_id is not None:
        clauses.append("symbol_id=?")
        params.append(symbol_id)

    if keyword:
        clauses.append("(title LIKE ? OR instructor LIKE ? OR course_name LIKE ?)")
        like_value = f"%{keyword}%"
        params.extend([like_value, like_value, like_value])

    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM videos {where_clause} ORDER BY created_at DESC"

    async with db.execute(query, params) as cur:
        rows = await cur.fetchall()

    return [row_to_video(row) for row in rows]


@router.get("/{video_id}/file")
async def get_video_file(video_id: int, db: aiosqlite.Connection = Depends(get_db)):
    row = await _get_video_row(video_id, db)
    video_path = resolve_data_path(row["source_path"])
    if not video_path.exists():
        raise HTTPException(404, "Video file not found")
    media_type = "video/mp2t" if video_path.suffix.lower() in TS_VIDEO_SUFFIXES else None
    return FileResponse(video_path, media_type=media_type)


@router.get("/{video_id}/workspace", response_model=VideoWorkspaceOut)
async def get_video_workspace(video_id: int, db: aiosqlite.Connection = Depends(get_db)):
    video_row = await _get_video_row(video_id, db)
    video = row_to_video(video_row)

    async with db.execute(
        "SELECT * FROM video_segments WHERE video_id=? ORDER BY seq_no, id",
        (video_id,),
    ) as cur:
        segment_rows = await cur.fetchall()

    segments = [row_to_segment(row) for row in segment_rows]
    segment_ids = [segment["id"] for segment in segments]
    frames_by_segment: dict[int, list[dict]] = {segment_id: [] for segment_id in segment_ids}

    if segment_ids:
        placeholders = ",".join("?" for _ in segment_ids)
        async with db.execute(
            f"""
            SELECT * FROM segment_frames
            WHERE segment_id IN ({placeholders})
            ORDER BY segment_id, seq_no, id
            """,
            segment_ids,
        ) as cur:
            frame_rows = await cur.fetchall()
        for row in frame_rows:
            frame = row_to_frame(row)
            frames_by_segment.setdefault(frame["segment_id"], []).append(frame)

    for segment in segments:
        segment["frames"] = frames_by_segment.get(segment["id"], [])

    async with db.execute(
        "SELECT * FROM note_chapters WHERE video_id=? ORDER BY seq_no, id",
        (video_id,),
    ) as cur:
        chapter_rows = await cur.fetchall()
    chapters = [row_to_chapter(row) for row in chapter_rows]

    chapter_ids = [chapter["id"] for chapter in chapters]
    chapter_segment_ids: dict[int, list[int]] = {chapter_id: [] for chapter_id in chapter_ids}
    chapter_sentence_ids: dict[int, list[int]] = {chapter_id: [] for chapter_id in chapter_ids}
    chapter_visual_span_ids: dict[int, list[int]] = {chapter_id: [] for chapter_id in chapter_ids}
    chapter_points: dict[int, list[dict]] = {chapter_id: [] for chapter_id in chapter_ids}
    chapter_assets: dict[int, list[dict]] = {chapter_id: [] for chapter_id in chapter_ids}
    chapter_comment_threads: dict[int, list[dict]] = {chapter_id: [] for chapter_id in chapter_ids}

    if chapter_ids:
        placeholders = ",".join("?" for _ in chapter_ids)
        async with db.execute(
            f"""
            SELECT chapter_id, sentence_id, visual_span_id
            FROM chapter_evidence_links
            WHERE chapter_id IN ({placeholders})
            ORDER BY chapter_id, id
            """,
            chapter_ids,
        ) as cur:
            chapter_segment_rows = await cur.fetchall()
        for row in chapter_segment_rows:
            if row["sentence_id"] is not None:
                chapter_sentence_ids.setdefault(int(row["chapter_id"]), []).append(int(row["sentence_id"]))
            if row["visual_span_id"] is not None:
                chapter_visual_span_ids.setdefault(int(row["chapter_id"]), []).append(int(row["visual_span_id"]))

        async with db.execute(
            f"""
            SELECT *
            FROM chapter_claims
            WHERE chapter_id IN ({placeholders})
            ORDER BY chapter_id, seq_no, id
            """,
            chapter_ids,
        ) as cur:
            chapter_point_rows = await cur.fetchall()
        for row in chapter_point_rows:
            point = row_to_chapter_point(row)
            chapter_points.setdefault(point["chapter_id"], []).append(point)

        async with db.execute(
            f"""
            SELECT *
            FROM chapter_visuals
            WHERE chapter_id IN ({placeholders})
            ORDER BY chapter_id,
                     CASE asset_role
                       WHEN 'cover_chart' THEN 0
                       WHEN 'hero_chart' THEN 0
                       WHEN 'support_chart' THEN 1
                       WHEN 'whiteboard' THEN 2
                       ELSE 3
                     END,
                     score DESC,
                     id
            """,
            chapter_ids,
        ) as cur:
            chapter_asset_rows = await cur.fetchall()
        for row in chapter_asset_rows:
            asset = row_to_chapter_asset(row)
            chapter_assets.setdefault(asset["chapter_id"], []).append(asset)

        async with db.execute(
            f"""
            SELECT *
            FROM notebook_comment_threads
            WHERE chapter_id IN ({placeholders})
            ORDER BY chapter_id, created_at, id
            """,
            chapter_ids,
        ) as cur:
            thread_rows = await cur.fetchall()
        threads = [row_to_notebook_comment_thread(row) for row in thread_rows]
        thread_ids = [thread["id"] for thread in threads]
        messages_by_thread: dict[int, list[dict]] = {thread_id: [] for thread_id in thread_ids}

        if thread_ids:
            thread_placeholders = ",".join("?" for _ in thread_ids)
            async with db.execute(
                f"""
                SELECT *
                FROM notebook_comment_messages
                WHERE thread_id IN ({thread_placeholders})
                ORDER BY thread_id, created_at, id
                """,
                thread_ids,
            ) as cur:
                message_rows = await cur.fetchall()
            for row in message_rows:
                message = row_to_notebook_comment_message(row)
                messages_by_thread.setdefault(message["thread_id"], []).append(message)

        for thread in threads:
            thread["messages"] = messages_by_thread.get(thread["id"], [])
            chapter_comment_threads.setdefault(thread["chapter_id"], []).append(thread)

    for chapter in chapters:
        chapter["segment_ids"] = chapter_segment_ids.get(chapter["id"], [])
        chapter["sentence_ids"] = sorted(set(chapter_sentence_ids.get(chapter["id"], [])))
        chapter["visual_span_ids"] = sorted(set(chapter_visual_span_ids.get(chapter["id"], [])))
        chapter["points"] = chapter_points.get(chapter["id"], [])
        chapter["assets"] = chapter_assets.get(chapter["id"], [])
        chapter["comment_threads"] = chapter_comment_threads.get(chapter["id"], [])
        chapter["critic_status"] = chapter.get("critic_status") or chapter.get("review_status")
        chapter["evidence_summary"] = chapter.get("evidence_summary") or (
            chapter.get("outline_json", {}).get("evidence_summary")
            if isinstance(chapter.get("outline_json"), dict)
            else None
        )

    async with db.execute(
        "SELECT * FROM notes WHERE video_id=? ORDER BY segment_id, created_at, id",
        (video_id,),
    ) as cur:
        note_rows = await cur.fetchall()
    notes = [row_to_note(row) for row in note_rows]

    async with db.execute(
        """
        SELECT ncl.* FROM note_chart_links ncl
        JOIN notes n ON n.id = ncl.note_id
        WHERE n.video_id=?
        ORDER BY ncl.created_at, ncl.id
        """,
        (video_id,),
    ) as cur:
        chart_link_rows = await cur.fetchall()
    chart_links = [row_to_chart_link(row) for row in chart_link_rows]

    async with db.execute(
        "SELECT * FROM processing_jobs WHERE video_id=? ORDER BY created_at DESC, id DESC",
        (video_id,),
    ) as cur:
        job_rows = await cur.fetchall()
    jobs = [row_to_job(row) for row in job_rows]

    return VideoWorkspaceOut(
        video=VideoOut(**video),
        segments=[VideoSegmentOut(**segment) for segment in segments],
        chapters=[VideoChapterOut(**chapter) for chapter in chapters],
        notes=[NoteOut(**note) for note in notes],
        chart_links=[NoteChartLinkOut(**chart_link) for chart_link in chart_links],
        jobs=[ProcessingJobOut(**job) for job in jobs],
    )


@router.get("/notebook-highlights", response_model=list[NotebookHighlightOut])
async def list_notebook_highlights(db: aiosqlite.Connection = Depends(get_db)):
    async with db.execute(
        """
        SELECT *
        FROM notebook_highlights
        ORDER BY updated_at DESC, id DESC
        """
    ) as cur:
        rows = await cur.fetchall()
    return [NotebookHighlightOut(**row_to_notebook_highlight(row)) for row in rows]


@router.post("/{video_id}/notebook-highlights", response_model=NotebookHighlightOut)
async def save_notebook_highlight(
    video_id: int,
    body: NotebookHighlightSaveIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    video_row = await _get_video_row(video_id, db)
    chapter_row = await _get_chapter_row(video_id=video_id, chapter_id=body.chapter_id, db=db)
    claim_row = None
    if body.claim_id is not None:
        claim_row = await _get_claim_row(chapter_id=body.chapter_id, claim_id=body.claim_id, db=db)

    block_key = body.block_key.strip()
    anchor_text = body.anchor_text.strip()
    if not block_key:
        raise HTTPException(400, "Selected block key cannot be empty")
    if not anchor_text:
        raise HTTPException(400, "Selected content cannot be empty")

    chapter = row_to_chapter(chapter_row)
    claim = row_to_chapter_point(claim_row) if claim_row is not None else None
    block_title = (body.block_title or "").strip() or _default_notebook_block_title(
        chapter=chapter,
        claim=claim,
        block_key=block_key,
    )
    highlight = await _upsert_notebook_highlight(
        video_row=video_row,
        chapter_row=chapter_row,
        claim_row=claim_row,
        block_key=block_key,
        block_title=block_title,
        anchor_text=anchor_text,
        save_source="manual",
        db=db,
    )
    await db.commit()
    return NotebookHighlightOut(**highlight)


@router.delete("/notebook-highlights/{highlight_id}")
async def delete_notebook_highlight(
    highlight_id: int,
    db: aiosqlite.Connection = Depends(get_db),
):
    async with db.execute("SELECT id FROM notebook_highlights WHERE id=?", (highlight_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Highlight not found")
    await db.execute("DELETE FROM notebook_highlights WHERE id=?", (highlight_id,))
    await db.commit()
    return {"deleted": True, "id": highlight_id}


@router.post("/{video_id}/notebook-comments", response_model=NotebookCommentThreadOut)
async def ask_notebook_comment(
    video_id: int,
    body: NotebookCommentAskIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    video_row = await _get_video_row(video_id, db)
    chapter_row = await _get_chapter_row(video_id=video_id, chapter_id=body.chapter_id, db=db)

    claim_row = None
    if body.claim_id is not None:
        claim_row = await _get_claim_row(chapter_id=body.chapter_id, claim_id=body.claim_id, db=db)

    anchor_text = body.anchor_text.strip()
    question = body.question.strip()
    block_key = body.block_key.strip()
    if not anchor_text:
        raise HTTPException(400, "Selected content cannot be empty")
    if not question:
        raise HTTPException(400, "Question cannot be empty")
    if not block_key:
        raise HTTPException(400, "Selected block key cannot be empty")

    chapter = row_to_chapter(chapter_row)
    claim = row_to_chapter_point(claim_row) if claim_row is not None else None
    block_title = (body.block_title or "").strip() or _default_notebook_block_title(
        chapter=chapter,
        claim=claim,
        block_key=block_key,
    )

    try:
        answer_payload = await asyncio.to_thread(
            answer_notebook_comment_with_deepseek,
            video_title=str(video_row["title"] or f"Video {video_id}"),
            chapter_title=str(chapter.get("title") or f"Chapter {chapter.get('seq_no') or 1}"),
            chapter_summary=str(chapter.get("summary") or ""),
            block_title=block_title,
            anchor_text=anchor_text,
            question=question,
            model=(body.model or "").strip() or DEFAULT_DEEPSEEK_REASONER_MODEL,
            output_language="zh",
        )
    except DeepSeekAPIError as exc:
        status_code = 400 if exc.status_code in {400, 401, 403, 404} else 502
        raise HTTPException(status_code, str(exc)) from exc

    thread_payload = {
        "chapter_seq_no": chapter.get("seq_no"),
        "chapter_title": chapter.get("title"),
        "claim_title": claim.get("point_title") if claim is not None else None,
    }
    cur = await db.execute(
        """
        INSERT INTO notebook_comment_threads (
            video_id, chapter_id, claim_id, block_key, block_title, anchor_text, status, payload_json
        )
        VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
        """,
        (
            video_id,
            body.chapter_id,
            body.claim_id,
            block_key,
            block_title,
            anchor_text,
            json.dumps(thread_payload, ensure_ascii=False),
        ),
    )
    thread_id = int(cur.lastrowid)

    await db.execute(
        """
        INSERT INTO notebook_comment_messages (
            thread_id, role, body, provider, model, payload_json
        )
        VALUES (?, 'user', ?, NULL, NULL, NULL)
        """,
        (thread_id, question),
    )
    await db.execute(
        """
        INSERT INTO notebook_comment_messages (
            thread_id, role, body, provider, model, payload_json
        )
        VALUES (?, 'assistant', ?, ?, ?, ?)
        """,
        (
            thread_id,
            answer_payload["answer"],
            "deepseek",
            answer_payload.get("model"),
            json.dumps({"usage": answer_payload.get("usage")}, ensure_ascii=False),
        ),
    )

    await _upsert_notebook_highlight(
        video_row=video_row,
        chapter_row=chapter_row,
        claim_row=claim_row,
        block_key=block_key,
        block_title=block_title,
        anchor_text=anchor_text,
        save_source="comment",
        has_comment_thread=True,
        last_comment_thread_id=thread_id,
        db=db,
    )

    await db.commit()

    async with db.execute("SELECT * FROM notebook_comment_threads WHERE id=?", (thread_id,)) as cur:
        thread_row = await cur.fetchone()
    async with db.execute(
        "SELECT * FROM notebook_comment_messages WHERE thread_id=? ORDER BY created_at, id",
        (thread_id,),
    ) as cur:
        message_rows = await cur.fetchall()

    thread = row_to_notebook_comment_thread(thread_row)
    thread["messages"] = [row_to_notebook_comment_message(row) for row in message_rows]
    return NotebookCommentThreadOut(**thread)


@router.get("/{video_id}", response_model=VideoOut)
async def get_video(video_id: int, db: aiosqlite.Connection = Depends(get_db)):
    row = await _get_video_row(video_id, db)
    return row_to_video(row)


@router.delete("/{video_id}")
async def delete_video(video_id: int, db: aiosqlite.Connection = Depends(get_db)):
    video_row = await _get_video_row(video_id, db)

    max_attempts = 3
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            async with db.execute(
                """
                SELECT image_path, chart_crop_path
                FROM segment_frames
                WHERE segment_id IN (
                    SELECT id FROM video_segments WHERE video_id=?
                )
                """,
                (video_id,),
            ) as cur:
                frame_rows = await cur.fetchall()

            async with db.execute(
                """
                SELECT image_path FROM video_visual_spans WHERE video_id=?
                UNION
                SELECT image_path
                FROM chapter_visuals
                WHERE chapter_id IN (SELECT id FROM note_chapters WHERE video_id=?)
                """,
                (video_id, video_id),
            ) as cur:
                notebook_image_rows = await cur.fetchall()

            for frame_row in frame_rows:
                if frame_row["image_path"]:
                    _safe_unlink(DATA_DIR / frame_row["image_path"])
                if frame_row["chart_crop_path"]:
                    _safe_unlink(DATA_DIR / frame_row["chart_crop_path"])
            for image_row in notebook_image_rows:
                if image_row["image_path"]:
                    _safe_unlink(DATA_DIR / image_row["image_path"])

            _safe_unlink(resolve_data_path(video_row["source_path"]))

            await db.execute("DELETE FROM videos WHERE id=?", (video_id,))
            await db.commit()
            return {"ok": True, "attempts": attempt}
        except Exception as exc:
            last_error = exc
            await db.rollback()
            if attempt >= max_attempts or not _is_retryable_delete_error(exc):
                raise
            await asyncio.sleep(0.25 * attempt)

    if last_error is not None:
        raise last_error
    return {"ok": True, "attempts": max_attempts}
