# Video Summary - Pending Tasks For Next Session

更新时间：2026-04-02

## 0. 当前状态一句话总结

当前已经有“可运行的端到端骨架”，下一 session 不要重做架构，直接在现有实现上继续补真实能力和可编辑能力。

## 1. 推荐优先级

### P0

- 接入真实视频抽帧
- 接入真实转写
- 保留当前 fallback 逻辑作为兜底

### P1

- 前端支持笔记编辑与保存
- 前端支持 segment 编辑
- 前端支持图文锚点编辑

### P2

- 图表高亮联动
- Markdown/HTML 导出
- 任务进度细化

## 2. 建议下一 session 的执行顺序

1. 补真实多媒体依赖
2. 替换 `frames` 处理逻辑
3. 替换 `transcribe` 处理逻辑
4. 做前端编辑能力
5. 做图表联动
6. 做导出

## 3. P0 任务清单

### 3.1 接入 ffmpeg / ffprobe

目标：

- 能从真实视频中抽关键帧
- 能读取视频时长、分辨率等元数据

建议改动位置：

- `/Users/ray/repo/bar-plot/backend/services/video_metadata.py`
- `/Users/ray/repo/bar-plot/backend/services/video_pipeline.py`

建议做法：

- 保留当前纯 Python MP4 duration 探测
- 如果检测到 `ffprobe`，优先使用 `ffprobe`
- `frames` 任务优先走真实抽帧
- 如果系统没有 `ffmpeg`，回退到当前 SVG 占位帧逻辑

验收标准：

- 上传真实 mp4 后能得到真实 JPG/PNG 关键帧
- `workspace.segments[].frames[].image_url` 可直接在前端显示真实截图
- 没有 ffmpeg 时不会报错，仍能 fallback

### 3.2 接入真实 ASR

目标：

- 让 `transcribe` 任务生成真实 transcript

建议改动位置：

- `/Users/ray/repo/bar-plot/backend/services/video_pipeline.py`
- 可新增：
  - `/Users/ray/repo/bar-plot/backend/services/transcription_service.py`

建议策略：

- 优先接 `faster-whisper`
- 若环境没有模型或依赖，则 fallback 到：
  - 用户传入 `transcript_text`
  - 用户传入 `transcript_json`
  - 当前 fallback transcript

建议输出格式：

```json
{
  "mode": "faster_whisper",
  "text": "...",
  "segments": [
    {
      "seq_no": 1,
      "start_seconds": 0.0,
      "end_seconds": 12.4,
      "text": "..."
    }
  ]
}
```

验收标准：

- 能处理真实音频
- 输出的 transcript 仍兼容当前 `segment` 逻辑
- 没有 ASR 依赖时不崩

### 3.3 真实抽帧替换占位 SVG

目标：

- 当前 `frames` 任务返回真实截图，而不是占位图

建议做法：

- 按 segment 起止时间，在中间点抽 1-3 帧
- 保存为 `jpg` 或 `png`
- 可选额外生成：
  - `chart_crop_path`

如果时间足够，可补一个简单版本：

- 先抽全帧
- 先不裁图

验收标准：

- `segment_frames.image_path` 指向真实图像
- `/api/assets/...` 可打开真实图
- 前端 Frame 面板显示真实课堂截图

## 4. P1 任务清单

### 4.1 笔记编辑保存

目标：

- 用户能修改 AI 生成的笔记

建议改动位置：

- 前端：
  - `/Users/ray/repo/bar-plot/frontend/src/components/VideoSummaryPage/index.tsx`
  - 可拆出 `NoteEditor.tsx`
- 后端：
  - 已有 `PUT /api/videos/{video_id}/notes/{note_id}`

建议实现：

- 右栏切换为可编辑 form
- 支持保存：
  - title
  - summary
  - detail_markdown
  - trading_rule
  - risk_warning
  - teacher_intent
  - review_status

验收标准：

- 前端修改后刷新页面仍保留

### 4.2 Segment 编辑

目标：

- 用户能调整片段标题和时间范围

后端已具备：

- `PUT /api/videos/{video_id}/segments/{segment_id}`

前端待做：

- segment 编辑入口
- 起止时间表单
- 保存后刷新 workspace

### 4.3 手工锚点编辑

目标：

- 用户可手工纠正图文锚点

建议先做最小版：

- 在关键帧上手工输入或拖选一个框
- 保存到 `note_chart_links`

后续再做增强版：

- 在 K 线图上框选时间价格区间，生成 `data-backed`

## 5. P2 任务清单

### 5.1 K 线图联动增强

当前状态：

- 中栏已能显示绑定 symbol 的 K 线
- 还没有把 note anchor 真正映射成图表高亮

下一步建议：

- 先根据 `bar_start_time / bar_end_time` 自动跳转 visible range
- 若还是 `image-backed`，先用固定提示条展示“当前仅截图锚点”

### 5.2 导出

建议优先顺序：

1. Markdown
2. HTML
3. PDF

后端可新增：

- `export_service.py`
- `/api/videos/{video_id}/export/markdown`
- `/api/videos/{video_id}/export/html`

### 5.3 任务进度细化

当前状态：

- 任务状态是同步执行
- `progress` 只有粗粒度

下一步可做：

- 在服务层中途更新 progress
- 让前端显示更细的任务进度

## 6. 明确不要在下一 session 重做的东西

这些已经定了，不建议重新设计：

- 数据表结构方向
- FastAPI router 组织方式
- 前端三栏布局方向
- workspace 聚合接口思路
- fallback 策略

除非出现强约束，否则不要：

- 推翻 `videos / segments / notes / chart_links / jobs` 这套资源结构
- 把 `Video Summary` 又拆成完全独立的新应用

## 7. 建议补充的依赖

Python：

- `faster-whisper`
- `openai` 或其他模型 SDK
- 可选：`opencv-python`
- 可选：`pillow`

系统：

- `ffmpeg`
- `ffprobe`

注意：

- 当前环境是 Python 3.9
- 新代码要尽量保持 3.9 兼容
- 避免使用只在新版本 Python 可用的类型注解写法

## 8. 新 session 的第一批建议命令

如果要继续做后端多媒体链路，建议先检查：

```bash
cd /Users/ray/repo/bar-plot
.venv/bin/python -c "import importlib.util as u; print(bool(u.find_spec('faster_whisper')))"
command -v ffmpeg
command -v ffprobe
```

如果要继续做前端，建议先确认当前页面正常：

```bash
cd /Users/ray/repo/bar-plot/frontend
npm run build
```

## 9. 一个最推荐的下一 session Prompt

如果在新 session 里直接继续，推荐用类似下面这段话开场：

```text
请先阅读 /Users/ray/repo/bar-plot/video_summary/04_design_handoff.md 和 /Users/ray/repo/bar-plot/video_summary/05_pending_tasks.md。
当前项目已经完成 Video Summary 的前后端 MVP 骨架和 fallback 自动处理链路。
请不要重做架构，直接继续实现 P0：接入真实视频抽帧和真实语音转写，同时保留 fallback 逻辑。
实现后请完成最小验证，并说明哪些能力是真实实现，哪些仍是 fallback。
```

## 10. 下一 session 的首选任务

最推荐从这里开始：

- 在后端接入真实 `ffmpeg` 抽帧
- 然后接真实 ASR

因为这两步一旦完成，当前整套前后端骨架就会立刻从“结构可演示”升级到“内容可用”。
