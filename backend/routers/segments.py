from __future__ import annotations

import json

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from ..database import get_db
from ..models import VideoSegmentIn, VideoSegmentOut, VideoSegmentUpdate
from .video_summary_utils import row_to_frame, row_to_segment

router = APIRouter(prefix="/videos/{video_id}/segments", tags=["segments"])


async def _ensure_video_exists(video_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT id FROM videos WHERE id=?", (video_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Video not found")


async def _get_segment_row(video_id: int, segment_id: int, db: aiosqlite.Connection):
    async with db.execute(
        "SELECT * FROM video_segments WHERE id=? AND video_id=?",
        (segment_id, video_id),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Segment not found")
    return row


async def _load_segment_notes(
    segment_ids: list[int], db: aiosqlite.Connection
) -> dict[int, list[dict]]:
    if not segment_ids:
        return {}

    placeholders = ",".join("?" for _ in segment_ids)
    async with db.execute(
        f"""
        SELECT id, segment_id, title, summary, review_status, primary_frame_id
        FROM notes
        WHERE segment_id IN ({placeholders})
        ORDER BY segment_id, created_at, id
        """,
        segment_ids,
    ) as cur:
        rows = await cur.fetchall()

    grouped: dict[int, list[dict]] = {segment_id: [] for segment_id in segment_ids}
    for row in rows:
        grouped.setdefault(row["segment_id"], []).append(
            {
                "id": row["id"],
                "title": row["title"],
                "summary": row["summary"],
                "review_status": row["review_status"],
                "primary_frame_id": row["primary_frame_id"],
            }
        )
    return grouped


@router.get("", response_model=list[VideoSegmentOut])
async def list_segments(
    video_id: int,
    include_frames: bool = False,
    include_notes: bool = False,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)

    async with db.execute(
        "SELECT * FROM video_segments WHERE video_id=? ORDER BY seq_no, id",
        (video_id,),
    ) as cur:
        segment_rows = await cur.fetchall()

    segments = [row_to_segment(row) for row in segment_rows]
    segment_ids = [segment["id"] for segment in segments]

    if include_frames and segment_ids:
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

        frame_map: dict[int, list[dict]] = {segment_id: [] for segment_id in segment_ids}
        for row in frame_rows:
            frame = row_to_frame(row)
            frame_map.setdefault(frame["segment_id"], []).append(frame)

        for segment in segments:
            segment["frames"] = frame_map.get(segment["id"], [])

    if include_notes:
        note_map = await _load_segment_notes(segment_ids, db)
        for segment in segments:
            segment["notes"] = note_map.get(segment["id"], [])

    return [VideoSegmentOut(**segment) for segment in segments]


@router.post("", response_model=VideoSegmentOut)
async def create_segment(
    video_id: int,
    body: VideoSegmentIn,
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)

    if body.end_seconds <= body.start_seconds:
        raise HTTPException(400, "end_seconds must be greater than start_seconds")

    seq_no = body.seq_no
    if seq_no is None:
        async with db.execute(
            "SELECT COALESCE(MAX(seq_no), 0) AS max_seq FROM video_segments WHERE video_id=?",
            (video_id,),
        ) as cur:
            row = await cur.fetchone()
        seq_no = int(row["max_seq"]) + 1

    transcript_json = (
        json.dumps(body.transcript_json, ensure_ascii=False)
        if body.transcript_json is not None
        else None
    )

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
            seq_no,
            body.start_seconds,
            body.end_seconds,
            body.segment_type,
            body.title,
            body.transcript_text,
            transcript_json,
            body.speaker_notes,
            body.key_topic,
            body.importance_score,
        ),
    )

    await db.execute(
        "UPDATE videos SET segment_status='ready', updated_at=datetime('now') WHERE id=?",
        (video_id,),
    )
    await db.commit()

    segment_row = await _get_segment_row(video_id, cur.lastrowid, db)
    return VideoSegmentOut(**row_to_segment(segment_row))


@router.put("/{segment_id}", response_model=VideoSegmentOut)
async def update_segment(
    video_id: int,
    segment_id: int,
    body: VideoSegmentUpdate,
    db: aiosqlite.Connection = Depends(get_db),
):
    existing = await _get_segment_row(video_id, segment_id, db)
    current = dict(existing)

    start_seconds = body.start_seconds if body.start_seconds is not None else current["start_seconds"]
    end_seconds = body.end_seconds if body.end_seconds is not None else current["end_seconds"]
    if end_seconds <= start_seconds:
        raise HTTPException(400, "end_seconds must be greater than start_seconds")

    transcript_json = (
        json.dumps(body.transcript_json, ensure_ascii=False)
        if body.transcript_json is not None
        else current["transcript_json"]
    )

    await db.execute(
        """
        UPDATE video_segments
        SET seq_no=?,
            start_seconds=?,
            end_seconds=?,
            segment_type=?,
            title=?,
            transcript_text=?,
            transcript_json=?,
            speaker_notes=?,
            key_topic=?,
            importance_score=?,
            updated_at=datetime('now')
        WHERE id=? AND video_id=?
        """,
        (
            body.seq_no if body.seq_no is not None else current["seq_no"],
            start_seconds,
            end_seconds,
            body.segment_type if body.segment_type is not None else current["segment_type"],
            body.title if body.title is not None else current["title"],
            body.transcript_text
            if body.transcript_text is not None
            else current["transcript_text"],
            transcript_json,
            body.speaker_notes if body.speaker_notes is not None else current["speaker_notes"],
            body.key_topic if body.key_topic is not None else current["key_topic"],
            body.importance_score
            if body.importance_score is not None
            else current["importance_score"],
            segment_id,
            video_id,
        ),
    )
    await db.execute("UPDATE videos SET updated_at=datetime('now') WHERE id=?", (video_id,))
    await db.commit()

    segment_row = await _get_segment_row(video_id, segment_id, db)
    return VideoSegmentOut(**row_to_segment(segment_row))
