from __future__ import annotations

from typing import Any, Dict, Optional

import aiosqlite
from fastapi import APIRouter, Body, Depends, HTTPException

from ..database import get_db
from ..models import ProcessingJobOut
from ..services.video_pipeline import cancel_processing_job, execute_processing_job
from .video_summary_utils import row_to_job

router = APIRouter(tags=["jobs"])


async def _ensure_video_exists(video_id: int, db: aiosqlite.Connection):
    async with db.execute("SELECT id FROM videos WHERE id=?", (video_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Video not found")


@router.get("/jobs/{job_id}", response_model=ProcessingJobOut)
async def get_job(job_id: int, db: aiosqlite.Connection = Depends(get_db)):
    async with db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    return ProcessingJobOut(**row_to_job(row))


@router.get("/videos/{video_id}/jobs", response_model=list[ProcessingJobOut])
async def list_video_jobs(video_id: int, db: aiosqlite.Connection = Depends(get_db)):
    await _ensure_video_exists(video_id, db)
    async with db.execute(
        "SELECT * FROM processing_jobs WHERE video_id=? ORDER BY created_at DESC, id DESC",
        (video_id,),
    ) as cur:
        rows = await cur.fetchall()
    return [ProcessingJobOut(**row_to_job(row)) for row in rows]


@router.post("/jobs/{job_id}/cancel", response_model=ProcessingJobOut)
async def cancel_job(job_id: int, db: aiosqlite.Connection = Depends(get_db)):
    try:
        row = await cancel_processing_job(job_id, db)
    except ValueError as exc:
        message = str(exc)
        raise HTTPException(404 if message == "Job not found" else 400, message) from exc
    return ProcessingJobOut(**row_to_job(row))


@router.post("/videos/{video_id}/process/transcribe", response_model=ProcessingJobOut)
async def queue_transcribe_job(
    video_id: int,
    body: Optional[Dict[str, Any]] = Body(default=None),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    return ProcessingJobOut(**row_to_job(await execute_processing_job(video_id, "transcribe", body, db)))


@router.post("/videos/{video_id}/process/segment", response_model=ProcessingJobOut)
async def queue_segment_job(
    video_id: int,
    body: Optional[Dict[str, Any]] = Body(default=None),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    return ProcessingJobOut(**row_to_job(await execute_processing_job(video_id, "segment", body, db)))


@router.post("/videos/{video_id}/process/frames", response_model=ProcessingJobOut)
async def queue_frame_job(
    video_id: int,
    body: Optional[Dict[str, Any]] = Body(default=None),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    return ProcessingJobOut(**row_to_job(await execute_processing_job(video_id, "extract_frames", body, db)))


@router.post("/videos/{video_id}/process/summarize", response_model=ProcessingJobOut)
async def queue_summarize_job(
    video_id: int,
    body: Optional[Dict[str, Any]] = Body(default=None),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    return ProcessingJobOut(**row_to_job(await execute_processing_job(video_id, "summarize", body, db)))


@router.post("/videos/{video_id}/process/align", response_model=ProcessingJobOut)
async def queue_align_job(
    video_id: int,
    body: Optional[Dict[str, Any]] = Body(default=None),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _ensure_video_exists(video_id, db)
    return ProcessingJobOut(**row_to_job(await execute_processing_job(video_id, "align_chart", body, db)))
