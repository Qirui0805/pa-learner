export interface SymbolMeta {
  id: number;
  symbol: string;
  name: string | null;
  exchange: string;
  asset_type: string;
  interval: string;
  row_count: number;
  start_date: string | null;
  end_date: string | null;
  file_path: string;
  created_at: string;
}

export interface OHLCVBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ChartDateRange {
  startDate: string | null;
  endDate: string | null;
}

export interface TimeWindowFilter {
  enabled: boolean;
  startTime: string;
  endTime: string;
}

export interface ChartReplayState {
  enabled: boolean;
  isPlaying: boolean;
  selectedDate: string | null;
  speed: number;
  startIndex: number | null;
  currentIndex: number | null;
  totalBars: number;
}

export type ChartViewRangePreset = "1d" | "3d" | "1w" | "1m" | "all";

export interface FibLevelSetting {
  value: number;
  enabled: boolean;
}

export interface AnnotationPayload {
  [key: string]: unknown;
}

export interface Annotation {
  id: number;
  symbol: string;
  exchange: string;
  type: AnnotationType;
  payload: AnnotationPayload;
  created_at: string;
  updated_at: string;
}

export type AnnotationType = "hline" | "trendline" | "fibonacci" | "rectangle" | "text";

export type DrawingTool = "cursor" | AnnotationType;

export interface IndicatorParams {
  period?: number;
  fast?: number;
  slow?: number;
  signal?: number;
  std_dev?: number;
}

export interface IndicatorDef {
  id: string;
  label: string;
  defaultParams: IndicatorParams;
  paramFields: { key: keyof IndicatorParams; label: string; default: number }[];
}

export interface VideoItem {
  id: number;
  title: string;
  instructor: string | null;
  course_name: string | null;
  source_type: string;
  source_path: string;
  duration_seconds: number | null;
  language: string | null;
  market: string | null;
  symbol_name: string | null;
  timeframe: string | null;
  symbol_id: number | null;
  summary_blueprint_json: Record<string, unknown> | null;
  transcript_status: string;
  segment_status: string;
  summary_status: string;
  align_status: string;
  created_at: string;
  updated_at: string;
  stream_url: string | null;
}

export interface SegmentFrame {
  id: number;
  segment_id: number;
  seq_no: number;
  frame_time_seconds: number;
  image_path: string;
  image_url: string | null;
  chart_crop_path: string | null;
  chart_crop_url: string | null;
  width: number | null;
  height: number | null;
  ocr_text: string | null;
  ocr_json: unknown;
  vision_json: unknown;
  is_primary: boolean;
  created_at: string;
}

export interface SegmentNotePreview {
  id: number;
  title: string;
  summary: string;
  review_status: string;
  primary_frame_id: number | null;
}

export interface VideoSegment {
  id: number;
  video_id: number;
  seq_no: number;
  start_seconds: number;
  end_seconds: number;
  segment_type: string;
  title: string | null;
  transcript_text: string | null;
  transcript_json: unknown;
  speaker_notes: string | null;
  key_topic: string | null;
  importance_score: number;
  created_at: string;
  updated_at: string;
  frames: SegmentFrame[];
  notes: SegmentNotePreview[];
}

export interface VideoSegmentUpdatePayload {
  seq_no?: number;
  start_seconds?: number;
  end_seconds?: number;
  segment_type?: string;
  title?: string | null;
  transcript_text?: string | null;
  transcript_json?: unknown;
  speaker_notes?: string | null;
  key_topic?: string | null;
  importance_score?: number;
}

export interface LessonNote {
  id: number;
  video_id: number;
  segment_id: number;
  note_type: string;
  title: string;
  summary: string;
  detail_markdown: string | null;
  trading_rule: string | null;
  risk_warning: string | null;
  teacher_intent: string | null;
  review_status: string;
  primary_frame_id: number | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface NoteUpdatePayload {
  note_type?: string;
  title?: string;
  summary?: string;
  detail_markdown?: string | null;
  trading_rule?: string | null;
  risk_warning?: string | null;
  teacher_intent?: string | null;
  review_status?: string;
  primary_frame_id?: number | null;
}

export interface NoteChartLink {
  id: number;
  note_id: number;
  frame_id: number | null;
  link_mode: string;
  symbol_id: number | null;
  timeframe: string | null;
  bar_start_time: number | null;
  bar_end_time: number | null;
  price_low: number | null;
  price_high: number | null;
  image_x: number | null;
  image_y: number | null;
  image_w: number | null;
  image_h: number | null;
  payload_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface ChapterPoint {
  id: number;
  chapter_id: number;
  seq_no: number;
  point_title: string;
  point_body: string;
  point_type: string;
  evidence_json: Record<string, unknown> | null;
  bar_numbers_json: number[] | null;
  importance_score: number;
  created_at: string;
  updated_at: string;
}

export interface ChapterAsset {
  id: number;
  chapter_id: number;
  point_id: number | null;
  frame_id: number | null;
  visual_span_id: number | null;
  asset_role: string;
  caption: string | null;
  image_path: string | null;
  image_url: string | null;
  frame_time_seconds: number | null;
  start_seconds: number | null;
  end_seconds: number | null;
  image_x: number | null;
  image_y: number | null;
  image_w: number | null;
  image_h: number | null;
  score: number;
  payload_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface NotebookCommentMessage {
  id: number;
  thread_id: number;
  role: string;
  body: string;
  provider: string | null;
  model: string | null;
  payload_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface NotebookCommentThread {
  id: number;
  video_id: number;
  chapter_id: number;
  claim_id: number | null;
  block_key: string;
  block_title: string | null;
  anchor_text: string;
  status: string;
  payload_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  messages: NotebookCommentMessage[];
}

export interface NotebookHighlight {
  id: number;
  video_id: number;
  chapter_id: number;
  claim_id: number | null;
  anchor_id: string;
  block_key: string;
  block_title: string;
  anchor_text: string;
  video_title: string;
  chapter_seq_no: number | null;
  chapter_title: string;
  chapter_theme: string | null;
  claim_seq_no: number | null;
  save_source: string;
  has_comment_thread: boolean;
  last_comment_thread_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface VideoChapter {
  id: number;
  video_id: number;
  seq_no: number;
  title: string;
  theme: string | null;
  role_in_video: string | null;
  why_it_matters: string | null;
  teaching_goal: string | null;
  summary: string;
  core_takeaway: string | null;
  start_seconds: number;
  end_seconds: number;
  chapter_type: string;
  confidence: number;
  outline_json: Record<string, unknown> | null;
  review_status: string;
  critic_status: string | null;
  evidence_summary: string | null;
  created_at: string;
  updated_at: string;
  segment_ids: number[];
  sentence_ids: number[];
  visual_span_ids: number[];
  points: ChapterPoint[];
  assets: ChapterAsset[];
  comment_threads: NotebookCommentThread[];
}

export interface ProcessingJob {
  id: number;
  video_id: number;
  job_type: string;
  status: string;
  progress: number;
  status_message: string | null;
  input_json: Record<string, unknown> | null;
  output_json: Record<string, unknown> | null;
  error_message: string | null;
  cancel_requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface VideoWorkspace {
  video: VideoItem;
  segments: VideoSegment[];
  chapters: VideoChapter[];
  notes: LessonNote[];
  chart_links: NoteChartLink[];
  jobs: ProcessingJob[];
}

export type VideoProcessStep = "transcribe" | "segment" | "frames" | "summarize" | "align";

export const INDICATOR_DEFS: IndicatorDef[] = [
  {
    id: "ma",
    label: "MA",
    defaultParams: { period: 20 },
    paramFields: [{ key: "period", label: "Period", default: 20 }],
  },
  {
    id: "ema",
    label: "EMA",
    defaultParams: { period: 20 },
    paramFields: [{ key: "period", label: "Period", default: 20 }],
  },
  {
    id: "boll",
    label: "BOLL",
    defaultParams: { period: 20, std_dev: 2 },
    paramFields: [
      { key: "period", label: "Period", default: 20 },
      { key: "std_dev", label: "Std Dev", default: 2 },
    ],
  },
  {
    id: "macd",
    label: "MACD",
    defaultParams: { fast: 12, slow: 26, signal: 9 },
    paramFields: [
      { key: "fast", label: "Fast", default: 12 },
      { key: "slow", label: "Slow", default: 26 },
      { key: "signal", label: "Signal", default: 9 },
    ],
  },
  {
    id: "rsi",
    label: "RSI",
    defaultParams: { period: 14 },
    paramFields: [{ key: "period", label: "Period", default: 14 }],
  },
  {
    id: "kdj",
    label: "KDJ",
    defaultParams: { period: 9, signal: 3 },
    paramFields: [
      { key: "period", label: "Period", default: 9 },
      { key: "signal", label: "Signal", default: 3 },
    ],
  },
  {
    id: "atr",
    label: "ATR",
    defaultParams: { period: 14 },
    paramFields: [{ key: "period", label: "Period", default: 14 }],
  },
  {
    id: "vwap",
    label: "VWAP",
    defaultParams: {},
    paramFields: [],
  },
  {
    id: "obv",
    label: "OBV",
    defaultParams: {},
    paramFields: [],
  },
];
