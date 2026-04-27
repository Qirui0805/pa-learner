from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Any, Optional


class SymbolMeta(BaseModel):
    id: int
    symbol: str
    name: Optional[str]
    exchange: str
    asset_type: str
    interval: str
    row_count: int
    start_date: Optional[str]
    end_date: Optional[str]
    file_path: str
    created_at: str


class OHLCVBar(BaseModel):
    time: int  # Unix timestamp seconds
    open: float
    high: float
    low: float
    close: float
    volume: float


class AnnotationIn(BaseModel):
    type: str
    payload: dict[str, Any]


class AnnotationOut(BaseModel):
    id: int
    symbol: str
    exchange: str
    type: str
    payload: dict[str, Any]
    created_at: str
    updated_at: str


class ImportCSVRequest(BaseModel):
    symbol: str
    exchange: str = "CUSTOM"
    asset_type: str = "custom"
    interval: str = "1d"
    name: Optional[str] = None


class ImportAKShareRequest(BaseModel):
    symbol: str
    name: Optional[str] = None
    start: str
    end: str
    interval: str = "daily"


class ImportBinanceRequest(BaseModel):
    symbol: str
    interval: str = "1d"
    start: str
    end: str


class ImportYahooRequest(BaseModel):
    symbol: str
    interval: str = "1d"
    start: str
    end: str
    name: Optional[str] = None


class VideoOut(BaseModel):
    id: int
    title: str
    instructor: Optional[str] = None
    course_name: Optional[str] = None
    source_type: str
    source_path: str
    duration_seconds: Optional[float] = None
    language: Optional[str] = None
    market: Optional[str] = None
    symbol_name: Optional[str] = None
    timeframe: Optional[str] = None
    symbol_id: Optional[int] = None
    summary_blueprint_json: Optional[Any] = None
    transcript_status: str
    segment_status: str
    summary_status: str
    align_status: str
    created_at: str
    updated_at: str
    stream_url: Optional[str] = None


class VideoSegmentIn(BaseModel):
    seq_no: Optional[int] = None
    start_seconds: float
    end_seconds: float
    segment_type: str = "lecture"
    title: Optional[str] = None
    transcript_text: Optional[str] = None
    transcript_json: Optional[Any] = None
    speaker_notes: Optional[str] = None
    key_topic: Optional[str] = None
    importance_score: float = 0


class VideoSegmentUpdate(BaseModel):
    seq_no: Optional[int] = None
    start_seconds: Optional[float] = None
    end_seconds: Optional[float] = None
    segment_type: Optional[str] = None
    title: Optional[str] = None
    transcript_text: Optional[str] = None
    transcript_json: Optional[Any] = None
    speaker_notes: Optional[str] = None
    key_topic: Optional[str] = None
    importance_score: Optional[float] = None


class SegmentFrameOut(BaseModel):
    id: int
    segment_id: int
    seq_no: int
    frame_time_seconds: float
    image_path: str
    image_url: Optional[str] = None
    chart_crop_path: Optional[str] = None
    chart_crop_url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    ocr_text: Optional[str] = None
    ocr_json: Optional[Any] = None
    vision_json: Optional[Any] = None
    is_primary: bool
    created_at: str


class SegmentNotePreview(BaseModel):
    id: int
    title: str
    summary: str
    review_status: str
    primary_frame_id: Optional[int] = None


class VideoSegmentOut(BaseModel):
    id: int
    video_id: int
    seq_no: int
    start_seconds: float
    end_seconds: float
    segment_type: str
    title: Optional[str] = None
    transcript_text: Optional[str] = None
    transcript_json: Optional[Any] = None
    speaker_notes: Optional[str] = None
    key_topic: Optional[str] = None
    importance_score: float
    created_at: str
    updated_at: str
    frames: list[SegmentFrameOut] = Field(default_factory=list)
    notes: list[SegmentNotePreview] = Field(default_factory=list)


class NoteIn(BaseModel):
    segment_id: int
    note_type: str = "lesson_note"
    title: str
    summary: str
    detail_markdown: Optional[str] = None
    trading_rule: Optional[str] = None
    risk_warning: Optional[str] = None
    teacher_intent: Optional[str] = None
    review_status: str = "draft"
    primary_frame_id: Optional[int] = None
    created_by: Optional[str] = None


class NoteUpdate(BaseModel):
    note_type: Optional[str] = None
    title: Optional[str] = None
    summary: Optional[str] = None
    detail_markdown: Optional[str] = None
    trading_rule: Optional[str] = None
    risk_warning: Optional[str] = None
    teacher_intent: Optional[str] = None
    review_status: Optional[str] = None
    primary_frame_id: Optional[int] = None


class NoteOut(BaseModel):
    id: int
    video_id: int
    segment_id: int
    note_type: str
    title: str
    summary: str
    detail_markdown: Optional[str] = None
    trading_rule: Optional[str] = None
    risk_warning: Optional[str] = None
    teacher_intent: Optional[str] = None
    review_status: str
    primary_frame_id: Optional[int] = None
    created_by: str
    created_at: str
    updated_at: str


class NoteChartLinkIn(BaseModel):
    frame_id: Optional[int] = None
    link_mode: str
    symbol_id: Optional[int] = None
    timeframe: Optional[str] = None
    bar_start_time: Optional[int] = None
    bar_end_time: Optional[int] = None
    price_low: Optional[float] = None
    price_high: Optional[float] = None
    image_x: Optional[float] = None
    image_y: Optional[float] = None
    image_w: Optional[float] = None
    image_h: Optional[float] = None
    payload_json: Optional[Any] = None


class NoteChartLinkOut(BaseModel):
    id: int
    note_id: int
    frame_id: Optional[int] = None
    link_mode: str
    symbol_id: Optional[int] = None
    timeframe: Optional[str] = None
    bar_start_time: Optional[int] = None
    bar_end_time: Optional[int] = None
    price_low: Optional[float] = None
    price_high: Optional[float] = None
    image_x: Optional[float] = None
    image_y: Optional[float] = None
    image_w: Optional[float] = None
    image_h: Optional[float] = None
    payload_json: Optional[Any] = None
    created_at: str
    updated_at: str


class VideoChapterPointOut(BaseModel):
    id: int
    chapter_id: int
    seq_no: int
    point_title: str
    point_body: str
    point_type: str
    evidence_json: Optional[Any] = None
    bar_numbers_json: Optional[Any] = None
    importance_score: float
    created_at: str
    updated_at: str


class VideoChapterAssetOut(BaseModel):
    id: int
    chapter_id: int
    point_id: Optional[int] = None
    frame_id: Optional[int] = None
    visual_span_id: Optional[int] = None
    asset_role: str
    caption: Optional[str] = None
    image_path: Optional[str] = None
    image_url: Optional[str] = None
    frame_time_seconds: Optional[float] = None
    start_seconds: Optional[float] = None
    end_seconds: Optional[float] = None
    image_x: Optional[float] = None
    image_y: Optional[float] = None
    image_w: Optional[float] = None
    image_h: Optional[float] = None
    score: float
    payload_json: Optional[Any] = None
    created_at: str
    updated_at: str


class NotebookCommentMessageOut(BaseModel):
    id: int
    thread_id: int
    role: str
    body: str
    provider: Optional[str] = None
    model: Optional[str] = None
    payload_json: Optional[Any] = None
    created_at: str
    updated_at: str


class NotebookCommentThreadOut(BaseModel):
    id: int
    video_id: int
    chapter_id: int
    claim_id: Optional[int] = None
    block_key: str
    block_title: Optional[str] = None
    anchor_text: str
    status: str
    payload_json: Optional[Any] = None
    created_at: str
    updated_at: str
    messages: list[NotebookCommentMessageOut] = Field(default_factory=list)


class NotebookCommentAskIn(BaseModel):
    chapter_id: int
    claim_id: Optional[int] = None
    block_key: str
    block_title: Optional[str] = None
    anchor_text: str
    question: str
    model: Optional[str] = None


class NotebookHighlightOut(BaseModel):
    id: int
    video_id: int
    chapter_id: int
    claim_id: Optional[int] = None
    anchor_id: str
    block_key: str
    block_title: str
    anchor_text: str
    video_title: str
    chapter_seq_no: Optional[int] = None
    chapter_title: str
    chapter_theme: Optional[str] = None
    claim_seq_no: Optional[int] = None
    save_source: str
    has_comment_thread: bool
    last_comment_thread_id: Optional[int] = None
    created_at: str
    updated_at: str


class NotebookHighlightSaveIn(BaseModel):
    chapter_id: int
    claim_id: Optional[int] = None
    block_key: str
    block_title: Optional[str] = None
    anchor_text: str


class VideoChapterOut(BaseModel):
    id: int
    video_id: int
    seq_no: int
    title: str
    theme: Optional[str] = None
    role_in_video: Optional[str] = None
    why_it_matters: Optional[str] = None
    teaching_goal: Optional[str] = None
    summary: str
    core_takeaway: Optional[str] = None
    start_seconds: float
    end_seconds: float
    chapter_type: str
    confidence: float
    outline_json: Optional[Any] = None
    review_status: str
    critic_status: Optional[str] = None
    evidence_summary: Optional[str] = None
    created_at: str
    updated_at: str
    segment_ids: list[int] = Field(default_factory=list)
    sentence_ids: list[int] = Field(default_factory=list)
    visual_span_ids: list[int] = Field(default_factory=list)
    points: list[VideoChapterPointOut] = Field(default_factory=list)
    assets: list[VideoChapterAssetOut] = Field(default_factory=list)
    comment_threads: list[NotebookCommentThreadOut] = Field(default_factory=list)


class ProcessingJobOut(BaseModel):
    id: int
    video_id: int
    job_type: str
    status: str
    progress: float
    status_message: Optional[str] = None
    input_json: Optional[Any] = None
    output_json: Optional[Any] = None
    error_message: Optional[str] = None
    cancel_requested_at: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    created_at: str
    updated_at: str


class VideoWorkspaceOut(BaseModel):
    video: VideoOut
    segments: list[VideoSegmentOut]
    chapters: list[VideoChapterOut]
    notes: list[NoteOut]
    chart_links: list[NoteChartLinkOut]
    jobs: list[ProcessingJobOut]
