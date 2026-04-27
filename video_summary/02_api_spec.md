# Video Summary MVP - API Spec

## 设计原则

继续沿用现有 FastAPI 风格：

- 路由前缀保持 `/api`
- 按资源拆分 router
- 先同步返回结果，后台处理任务使用 `processing_jobs` 轮询

建议新增 5 个 router：

- `videos.py`
- `segments.py`
- `notes.py`
- `jobs.py`
- `exports.py`

## 1. Videos Router

前缀：`/api/videos`

### POST /api/videos/upload

作用：

- 上传视频文件
- 创建 `videos` 记录
- 可选绑定 `symbol_id`

请求：

`multipart/form-data`

字段：

- `file`
- `title`
- `instructor`
- `course_name`
- `language`
- `market`
- `symbol_name`
- `timeframe`
- `symbol_id`

响应：

```json
{
  "id": 12,
  "title": "Price Action Lesson 01",
  "source_path": "videos/2026-03/lesson-01.mp4",
  "duration_seconds": 3672.4,
  "symbol_id": 5,
  "transcript_status": "pending",
  "segment_status": "pending",
  "summary_status": "pending",
  "align_status": "pending"
}
```

### GET /api/videos

作用：

- 获取视频列表
- 支持按状态过滤

查询参数：

- `status`
- `symbol_id`
- `keyword`

### GET /api/videos/{video_id}

作用：

- 获取视频详情
- 返回处理状态摘要

### DELETE /api/videos/{video_id}

作用：

- 删除视频及级联数据

## 2. Processing Router

前缀：`/api/videos/{video_id}/process`

### POST /api/videos/{video_id}/process/transcribe

作用：

- 创建转写任务

响应：

```json
{
  "job_id": 101,
  "job_type": "transcribe",
  "status": "queued"
}
```

### POST /api/videos/{video_id}/process/segment

作用：

- 根据转写结果生成片段

### POST /api/videos/{video_id}/process/frames

作用：

- 为片段抽取关键帧

请求体：

```json
{
  "frames_per_segment": 2,
  "prefer_chart_scene": true
}
```

### POST /api/videos/{video_id}/process/summarize

作用：

- 为每个片段生成结构化笔记

请求体：

```json
{
  "mode": "segment-by-segment",
  "overwrite_draft": false
}
```

### POST /api/videos/{video_id}/process/align

作用：

- 尝试生成图文锚点
- 若有 `symbol_id` 则优先生成 `data-backed`
- 否则生成 `image-backed`

## 3. Segments Router

前缀：`/api/videos/{video_id}/segments`

### GET /api/videos/{video_id}/segments

作用：

- 获取视频片段列表
- 可选择包含关键帧和笔记摘要

查询参数：

- `include_frames=true|false`
- `include_notes=true|false`

响应示例：

```json
[
  {
    "id": 301,
    "seq_no": 1,
    "start_seconds": 15.2,
    "end_seconds": 82.7,
    "title": "趋势破位后的第一次回踩",
    "transcript_text": "这里老师开始讲第一次回踩的意义",
    "key_topic": "break-and-retest",
    "frames": [
      {
        "id": 801,
        "frame_time_seconds": 33.5,
        "image_path": "frames/video_12/segment_01/frame_01.jpg",
        "chart_crop_path": "frames/video_12/segment_01/chart_01.jpg",
        "is_primary": 1
      }
    ],
    "notes": [
      {
        "id": 901,
        "title": "第一次回踩不是立刻进场",
        "summary": "老师强调先看测试力度，再看确认K。"
      }
    ]
  }
]
```

### PUT /api/videos/{video_id}/segments/{segment_id}

作用：

- 手工修改片段标题
- 手工修正时间范围
- 手工修正主题标签

### POST /api/videos/{video_id}/segments/{segment_id}/frames

作用：

- 对单个片段重新抽帧

## 4. Notes Router

前缀：`/api/videos/{video_id}/notes`

### GET /api/videos/{video_id}/notes

作用：

- 获取视频全部结构化笔记
- 用于右侧笔记面板展示

查询参数：

- `segment_id`
- `review_status`

### POST /api/videos/{video_id}/notes

作用：

- 手工新增笔记

请求体：

```json
{
  "segment_id": 301,
  "title": "二次测试的确认逻辑",
  "summary": "这一段主要讲二次测试后的确认信号。",
  "detail_markdown": "1. 先看测试深度\n2. 再看反向K线\n3. 最后确认失败方离场",
  "trading_rule": "不要在第一次刺破时直接追单。",
  "risk_warning": "盘整区假突破容易误判。"
}
```

### PUT /api/videos/{video_id}/notes/{note_id}

作用：

- 修改 AI 生成内容
- 调整 review 状态

### DELETE /api/videos/{video_id}/notes/{note_id}

作用：

- 删除笔记

## 5. Note Chart Links Router

前缀：`/api/videos/{video_id}/notes/{note_id}/chart-links`

### GET /api/videos/{video_id}/notes/{note_id}/chart-links

作用：

- 获取当前笔记的图表锚点信息

### POST /api/videos/{video_id}/notes/{note_id}/chart-links

作用：

- 新增锚点
- 支持截图框选和真实 K 线区间两种模式

请求体示例 1：

```json
{
  "frame_id": 801,
  "link_mode": "image-backed",
  "image_x": 0.35,
  "image_y": 0.18,
  "image_w": 0.22,
  "image_h": 0.28,
  "payload_json": {
    "label": "突破失败区",
    "confidence": 0.78
  }
}
```

请求体示例 2：

```json
{
  "link_mode": "data-backed",
  "symbol_id": 5,
  "timeframe": "5m",
  "bar_start_time": 1712666100,
  "bar_end_time": 1712667900,
  "price_low": 5211.5,
  "price_high": 5224.0,
  "payload_json": {
    "label": "二次测试区"
  }
}
```

### PUT /api/videos/{video_id}/notes/{note_id}/chart-links/{link_id}

作用：

- 调整框选区域
- 调整时间价格锚点

### DELETE /api/videos/{video_id}/notes/{note_id}/chart-links/{link_id}

作用：

- 删除锚点

## 6. Jobs Router

前缀：`/api/jobs`

### GET /api/jobs/{job_id}

作用：

- 轮询任务状态

响应：

```json
{
  "id": 101,
  "video_id": 12,
  "job_type": "summarize",
  "status": "running",
  "progress": 0.45,
  "error_message": null,
  "output_json": null
}
```

### GET /api/videos/{video_id}/jobs

作用：

- 获取该视频全部任务状态

## 7. Exports Router

前缀：`/api/videos/{video_id}/export`

### POST /api/videos/{video_id}/export/markdown

作用：

- 导出 Markdown 笔记

### POST /api/videos/{video_id}/export/html

作用：

- 导出 HTML 图文笔记

### POST /api/videos/{video_id}/export/pdf

作用：

- 后期再加 PDF

## 后端服务层建议

建议新增 service：

- `video_storage.py`
- `transcription_service.py`
- `segmentation_service.py`
- `frame_extraction_service.py`
- `summary_service.py`
- `chart_alignment_service.py`
- `export_service.py`

## 建议的处理顺序

### 路线 A：MVP 串行

1. 上传视频
2. 转写
3. 切段
4. 抽帧
5. 生成结构化笔记
6. 手工修正图文锚点

### 路线 B：增强版

1. 上传视频
2. 如果已绑定 `symbol_id`，同时加载 OHLCV
3. 生成 `image-backed` 锚点
4. 再尝试提升为 `data-backed`

## MVP 返回结构建议

为减少前端请求次数，建议增加一个聚合接口：

### GET /api/videos/{video_id}/workspace

响应返回：

- 视频详情
- 片段列表
- 每段主关键帧
- 该视频全部笔记
- 每条笔记的主锚点
- 处理状态

这样前端进入工作台时一次请求即可完成首屏渲染。
