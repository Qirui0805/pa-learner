from __future__ import annotations

import json
from typing import Optional

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from ..database import get_db
from ..models import NoteChartLinkIn, NoteChartLinkOut, NoteIn, NoteOut, NoteUpdate
from .video_summary_utils import row_to_chart_link, row_to_note

router = APIRouter(prefix="/videos/{video_id}/notes", tags=["notes"])


async def _ensure_video_exists(video_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT id FROM videos WHERE id=?", (video_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Video not found")


async def _ensure_segment_belongs_to_video(
    video_id: int, segment_id: int, db: aiosqlite.Connection
):
    async with db.execute(
        "SELECT id FROM video_segments WHERE id=? AND video_id=?",
        (segment_id, video_id),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Segment not found")


async def _ensure_note_belongs_to_video(video_id: int, note_id: int, db: aiosqlite.Connection):
    async with db.execute(
        "SELECT * FROM notes WHERE id=? AND video_id=?",
        (note_id, video_id),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Note not found")
    return row


async def _ensure_frame_exists(frame_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT id FROM segment_frames WHERE id=?", (frame_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Frame not found")


async def _ensure_symbol_exists(symbol_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT id FROM symbols WHERE id=?", (symbol_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Symbol not found")


async def _get_chart_link(note_id: int, link_id: int, db: aiosqlite.Connection):
    async with db.execute(
        "SELECT * FROM note_chart_links WHERE id=? AND note_id=?",
        (link_id, note_id),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Chart link not found")
    return row


@router.get("", response_model=list[NoteOut])
async def list_notes(
    video_id: int,
    segment_id: Optional[int] = None,
    review_status: Optional[str] = None,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)

    clauses = ["video_id=?"]
    params: list[object] = [video_id]
    if segment_id is not None:
        clauses.append("segment_id=?")
        params.append(segment_id)
    if review_status is not None:
        clauses.append("review_status=?")
        params.append(review_status)

    query = f"SELECT * FROM notes WHERE {' AND '.join(clauses)} ORDER BY segment_id, created_at, id"
    async with db.execute(query, params) as cur:
        rows = await cur.fetchall()

    return [NoteOut(**row_to_note(row)) for row in rows]


@router.post("", response_model=NoteOut)
async def create_note(
    video_id: int,
    body: NoteIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    await _ensure_segment_belongs_to_video(video_id, body.segment_id, db)
    if body.primary_frame_id is not None:
        await _ensure_frame_exists(body.primary_frame_id, db)

    cur = await db.execute(
        """
        INSERT INTO notes (
            video_id, segment_id, note_type, title, summary, detail_markdown,
            trading_rule, risk_warning, teacher_intent, review_status,
            primary_frame_id, created_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            video_id,
            body.segment_id,
            body.note_type,
            body.title,
            body.summary,
            body.detail_markdown,
            body.trading_rule,
            body.risk_warning,
            body.teacher_intent,
            body.review_status,
            body.primary_frame_id,
            body.created_by or "user",
        ),
    )
    await db.execute(
        "UPDATE videos SET summary_status='ready', updated_at=datetime('now') WHERE id=?",
        (video_id,),
    )
    await db.commit()

    note_row = await _ensure_note_belongs_to_video(video_id, cur.lastrowid, db)
    return NoteOut(**row_to_note(note_row))


@router.put("/{note_id}", response_model=NoteOut)
async def update_note(
    video_id: int,
    note_id: int,
    body: NoteUpdate,
    db: aiosqlite.Connection = Depends(get_db),
):
    existing = await _ensure_note_belongs_to_video(video_id, note_id, db)
    current = dict(existing)

    if body.primary_frame_id is not None:
        await _ensure_frame_exists(body.primary_frame_id, db)

    await db.execute(
        """
        UPDATE notes
        SET note_type=?,
            title=?,
            summary=?,
            detail_markdown=?,
            trading_rule=?,
            risk_warning=?,
            teacher_intent=?,
            review_status=?,
            primary_frame_id=?,
            updated_at=datetime('now')
        WHERE id=? AND video_id=?
        """,
        (
            body.note_type if body.note_type is not None else current["note_type"],
            body.title if body.title is not None else current["title"],
            body.summary if body.summary is not None else current["summary"],
            body.detail_markdown
            if body.detail_markdown is not None
            else current["detail_markdown"],
            body.trading_rule if body.trading_rule is not None else current["trading_rule"],
            body.risk_warning if body.risk_warning is not None else current["risk_warning"],
            body.teacher_intent
            if body.teacher_intent is not None
            else current["teacher_intent"],
            body.review_status
            if body.review_status is not None
            else current["review_status"],
            body.primary_frame_id
            if body.primary_frame_id is not None
            else current["primary_frame_id"],
            note_id,
            video_id,
        ),
    )
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()

    note_row = await _ensure_note_belongs_to_video(video_id, note_id, db)
    return NoteOut(**row_to_note(note_row))


@router.delete("/{note_id}")
async def delete_note(video_id: int, note_id: int, db: aiosqlite.Connection = Depends(get_db)):
    await _ensure_note_belongs_to_video(video_id, note_id, db)
    await db.execute("DELETE FROM notes WHERE id=? AND video_id=?", (note_id, video_id))
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()
    return {"ok": True}


@router.get("/{note_id}/chart-links", response_model=list[NoteChartLinkOut])
async def list_chart_links(
    video_id: int,
    note_id: int,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_note_belongs_to_video(video_id, note_id, db)
    async with db.execute(
        "SELECT * FROM note_chart_links WHERE note_id=? ORDER BY created_at, id",
        (note_id,),
    ) as cur:
        rows = await cur.fetchall()
    return [NoteChartLinkOut(**row_to_chart_link(row)) for row in rows]


@router.post("/{note_id}/chart-links", response_model=NoteChartLinkOut)
async def create_chart_link(
    video_id: int,
    note_id: int,
    body: NoteChartLinkIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_note_belongs_to_video(video_id, note_id, db)

    if body.frame_id is not None:
        await _ensure_frame_exists(body.frame_id, db)
    if body.symbol_id is not None:
        await _ensure_symbol_exists(body.symbol_id, db)

    payload_json = (
        json.dumps(body.payload_json, ensure_ascii=False)
        if body.payload_json is not None
        else None
    )

    cur = await db.execute(
        """
        INSERT INTO note_chart_links (
            note_id, frame_id, link_mode, symbol_id, timeframe,
            bar_start_time, bar_end_time, price_low, price_high,
            image_x, image_y, image_w, image_h, payload_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            note_id,
            body.frame_id,
            body.link_mode,
            body.symbol_id,
            body.timeframe,
            body.bar_start_time,
            body.bar_end_time,
            body.price_low,
            body.price_high,
            body.image_x,
            body.image_y,
            body.image_w,
            body.image_h,
            payload_json,
        ),
    )
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()

    link_row = await _get_chart_link(note_id, cur.lastrowid, db)
    return NoteChartLinkOut(**row_to_chart_link(link_row))


@router.put("/{note_id}/chart-links/{link_id}", response_model=NoteChartLinkOut)
async def update_chart_link(
    video_id: int,
    note_id: int,
    link_id: int,
    body: NoteChartLinkIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_note_belongs_to_video(video_id, note_id, db)
    existing = await _get_chart_link(note_id, link_id, db)
    current = dict(existing)

    if body.frame_id is not None:
        await _ensure_frame_exists(body.frame_id, db)
    if body.symbol_id is not None:
        await _ensure_symbol_exists(body.symbol_id, db)

    payload_json = (
        json.dumps(body.payload_json, ensure_ascii=False)
        if body.payload_json is not None
        else current["payload_json"]
    )

    await db.execute(
        """
        UPDATE note_chart_links
        SET frame_id=?,
            link_mode=?,
            symbol_id=?,
            timeframe=?,
            bar_start_time=?,
            bar_end_time=?,
            price_low=?,
            price_high=?,
            image_x=?,
            image_y=?,
            image_w=?,
            image_h=?,
            payload_json=?,
            updated_at=datetime('now')
        WHERE id=? AND note_id=?
        """,
        (
            body.frame_id if body.frame_id is not None else current["frame_id"],
            body.link_mode,
            body.symbol_id if body.symbol_id is not None else current["symbol_id"],
            body.timeframe if body.timeframe is not None else current["timeframe"],
            body.bar_start_time
            if body.bar_start_time is not None
            else current["bar_start_time"],
            body.bar_end_time if body.bar_end_time is not None else current["bar_end_time"],
            body.price_low if body.price_low is not None else current["price_low"],
            body.price_high if body.price_high is not None else current["price_high"],
            body.image_x if body.image_x is not None else current["image_x"],
            body.image_y if body.image_y is not None else current["image_y"],
            body.image_w if body.image_w is not None else current["image_w"],
            body.image_h if body.image_h is not None else current["image_h"],
            payload_json,
            link_id,
            note_id,
        ),
    )
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()

    link_row = await _get_chart_link(note_id, link_id, db)
    return NoteChartLinkOut(**row_to_chart_link(link_row))


@router.delete("/{note_id}/chart-links/{link_id}")
async def delete_chart_link(
    video_id: int,
    note_id: int,
    link_id: int,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_note_belongs_to_video(video_id, note_id, db)
    await _get_chart_link(note_id, link_id, db)
    await db.execute("DELETE FROM note_chart_links WHERE id=? AND note_id=?", (link_id, note_id))
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()
    return {"ok": True}
