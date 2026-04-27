# Video Summary MVP - Database Schema

## 目标

本方案基于现有项目的 `symbols`、`annotations` 表扩展，不推翻当前设计。

MVP 阶段要解决的问题只有三个：

1. 管理课程视频与处理状态
2. 保存视频切段、关键帧与结构化笔记
3. 保存笔记与图像/K 线的对应关系

## 与现有工程的衔接

现有表：

- `symbols`: 行情数据元信息
- `annotations`: 图表标注

建议保留不动，只新增 6 张表：

- `videos`
- `video_segments`
- `segment_frames`
- `notes`
- `note_chart_links`
- `processing_jobs`

## ER 关系

- 一个 `video` 有多个 `video_segments`
- 一个 `video_segment` 有多个 `segment_frames`
- 一个 `video_segment` 可生成一条或多条 `notes`
- 一条 `note` 可关联一个主要图表锚点，必要时也可扩展为多个 `note_chart_links`
- 一个 `video` 可对应一个 `symbol_id`，也可以暂时为空
- `processing_jobs` 用于记录上传、转写、抽帧、摘要、对齐等任务状态

## 表设计

### 1. videos

```sql
CREATE TABLE IF NOT EXISTS videos (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    instructor          TEXT,
    course_name         TEXT,
    source_type         TEXT NOT NULL DEFAULT 'upload',
    source_path         TEXT NOT NULL,
    duration_seconds    REAL,
    language            TEXT DEFAULT 'zh',
    market              TEXT,
    symbol_name         TEXT,
    timeframe           TEXT,
    symbol_id           INTEGER,
    transcript_status   TEXT NOT NULL DEFAULT 'pending',
    segment_status      TEXT NOT NULL DEFAULT 'pending',
    summary_status      TEXT NOT NULL DEFAULT 'pending',
    align_status        TEXT NOT NULL DEFAULT 'pending',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(symbol_id) REFERENCES symbols(id)
);
```

字段说明：

- `source_path`: 视频文件相对路径，例如 `videos/2026-03/lesson-01.mp4`
- `symbol_id`: 如果用户提前导入了 OHLCV 数据，可直接绑定现有 `symbols`
- 四个状态字段分别控制处理流水线进度，便于前端显示

### 2. video_segments

```sql
CREATE TABLE IF NOT EXISTS video_segments (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id            INTEGER NOT NULL,
    seq_no              INTEGER NOT NULL,
    start_seconds       REAL NOT NULL,
    end_seconds         REAL NOT NULL,
    segment_type        TEXT NOT NULL DEFAULT 'lecture',
    title               TEXT,
    transcript_text     TEXT,
    transcript_json     TEXT,
    speaker_notes       TEXT,
    key_topic           TEXT,
    importance_score    REAL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
    UNIQUE(video_id, seq_no)
);
```

字段说明：

- `transcript_text`: 该片段的纯文本转写
- `transcript_json`: 带词级或句级时间戳的原始转写 JSON
- `speaker_notes`: 供模型或人工记录“老师在这一段主要在讲什么”

### 3. segment_frames

```sql
CREATE TABLE IF NOT EXISTS segment_frames (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id          INTEGER NOT NULL,
    seq_no              INTEGER NOT NULL,
    frame_time_seconds  REAL NOT NULL,
    image_path          TEXT NOT NULL,
    chart_crop_path     TEXT,
    width               INTEGER,
    height              INTEGER,
    ocr_text            TEXT,
    ocr_json            TEXT,
    vision_json         TEXT,
    is_primary          INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(segment_id) REFERENCES video_segments(id) ON DELETE CASCADE,
    UNIQUE(segment_id, seq_no)
);
```

字段说明：

- `image_path`: 原始关键帧
- `chart_crop_path`: 裁切后的 K 线图区域
- `vision_json`: 视觉模型返回的结构化信息，如图表区域框、标注文字、屏幕布局

### 4. notes

```sql
CREATE TABLE IF NOT EXISTS notes (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id                INTEGER NOT NULL,
    segment_id              INTEGER NOT NULL,
    note_type               TEXT NOT NULL DEFAULT 'lesson_note',
    title                   TEXT NOT NULL,
    summary                 TEXT NOT NULL,
    detail_markdown         TEXT,
    trading_rule            TEXT,
    risk_warning            TEXT,
    teacher_intent          TEXT,
    review_status           TEXT NOT NULL DEFAULT 'draft',
    primary_frame_id        INTEGER,
    created_by              TEXT NOT NULL DEFAULT 'ai',
    created_at              TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
    FOREIGN KEY(segment_id) REFERENCES video_segments(id) ON DELETE CASCADE,
    FOREIGN KEY(primary_frame_id) REFERENCES segment_frames(id)
);
```

字段说明：

- `detail_markdown`: 右侧笔记区的正文
- `trading_rule`: 从讲解里抽出的规则
- `risk_warning`: 易错点、前提条件、失败场景
- `review_status`: `draft`, `reviewed`, `approved`

### 5. note_chart_links

```sql
CREATE TABLE IF NOT EXISTS note_chart_links (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id             INTEGER NOT NULL,
    frame_id            INTEGER,
    link_mode           TEXT NOT NULL,
    symbol_id           INTEGER,
    timeframe           TEXT,
    bar_start_time      INTEGER,
    bar_end_time        INTEGER,
    price_low           REAL,
    price_high          REAL,
    image_x             REAL,
    image_y             REAL,
    image_w             REAL,
    image_h             REAL,
    payload_json        TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE CASCADE,
    FOREIGN KEY(frame_id) REFERENCES segment_frames(id),
    FOREIGN KEY(symbol_id) REFERENCES symbols(id)
);
```

字段说明：

- `link_mode`: `image-backed` 或 `data-backed`
- `image_x/y/w/h`: 笔记在截图中的对应区域
- `bar_start_time/bar_end_time`: 笔记在真实 OHLCV 中对应的 bar 区间
- `payload_json`: 额外信息，比如颜色、识别置信度、可视化建议

### 6. processing_jobs

```sql
CREATE TABLE IF NOT EXISTS processing_jobs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id            INTEGER NOT NULL,
    job_type            TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'queued',
    progress            REAL NOT NULL DEFAULT 0,
    input_json          TEXT,
    output_json         TEXT,
    error_message       TEXT,
    started_at          TEXT,
    finished_at         TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE
);
```

字段说明：

- `job_type`: `extract_audio`, `transcribe`, `segment`, `extract_frames`, `summarize`, `align_chart`
- `status`: `queued`, `running`, `succeeded`, `failed`

## 建议索引

```sql
CREATE INDEX IF NOT EXISTS idx_videos_symbol_id
    ON videos(symbol_id);

CREATE INDEX IF NOT EXISTS idx_segments_video_seq
    ON video_segments(video_id, seq_no);

CREATE INDEX IF NOT EXISTS idx_frames_segment_seq
    ON segment_frames(segment_id, seq_no);

CREATE INDEX IF NOT EXISTS idx_notes_segment
    ON notes(segment_id);

CREATE INDEX IF NOT EXISTS idx_note_chart_links_note
    ON note_chart_links(note_id);

CREATE INDEX IF NOT EXISTS idx_jobs_video_type
    ON processing_jobs(video_id, job_type);
```

## 推荐的 Pydantic 模型

建议新增这些模型文件：

- `VideoOut`
- `VideoSegmentOut`
- `SegmentFrameOut`
- `NoteIn`
- `NoteOut`
- `NoteChartLinkIn`
- `NoteChartLinkOut`
- `ProcessingJobOut`

## 存储路径约定

建议在现有 `data/` 下新增目录：

- `data/videos/`
- `data/frames/`
- `data/transcripts/`
- `data/exports/`

示例：

- `data/videos/2026-03/price-action-lesson-01.mp4`
- `data/frames/video_12/segment_03/frame_02.jpg`
- `data/transcripts/video_12/transcript.json`

## MVP 边界

MVP 不做的事情：

- 不做复杂的多讲师、多音轨
- 不做多用户协作权限
- 不做自动推断所有真实行情源
- 不做向量检索和知识库

MVP 只保证：

- 一条视频能被切段
- 每段能抽帧
- 每段能产出结构化笔记
- 每条笔记能绑定截图或 K 线范围
