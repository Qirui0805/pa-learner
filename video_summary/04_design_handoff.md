# Video Summary - Design Handoff

更新时间：2026-04-02

## 1. 项目目标

这个工具的目标不是普通的视频摘要，而是一个“价格行为课程图文笔记工作台”：

- 输入课程视频
- 输出结构化课堂笔记
- 每条笔记要绑定视频时间段
- 每条笔记尽可能绑定 K 线图区域或真实行情区间
- 用户可以在播放器、关键帧、K 线图、笔记面板之间来回联动

当前实现已经覆盖：

- 视频上传
- 视频工作台
- 自动处理链路入口
- 自动生成分段、关键帧、笔记、图文锚点
- 前端三栏查看与操作

## 2. 当前总体架构

### 后端

技术栈：

- FastAPI
- SQLite
- aiosqlite
- pandas

当前设计为单体应用，按 router + service 拆分。

主要模块：

- `backend/main.py`
- `backend/database.py`
- `backend/models.py`
- `backend/routers/videos.py`
- `backend/routers/segments.py`
- `backend/routers/notes.py`
- `backend/routers/jobs.py`
- `backend/routers/assets.py`
- `backend/services/video_storage.py`
- `backend/services/video_metadata.py`
- `backend/services/video_pipeline.py`

### 前端

技术栈：

- React
- TypeScript
- Zustand
- Tailwind
- lightweight-charts

当前前端已有两个工作模式：

- `Analyze`
- `Video Summary`

主要模块：

- `frontend/src/App.tsx`
- `frontend/src/components/VideoSummaryPage/index.tsx`
- `frontend/src/store/videoSummaryStore.ts`
- `frontend/src/api/videoApi.ts`
- `frontend/src/api/client.ts`

## 3. 当前数据模型

在现有 `symbols`、`annotations` 基础上，新增了以下表：

- `videos`
- `video_segments`
- `segment_frames`
- `notes`
- `note_chart_links`
- `processing_jobs`

数据流关系：

1. 一个 `video` 有多个 `video_segments`
2. 一个 `video_segment` 有多个 `segment_frames`
3. 一个 `video_segment` 可生成一个或多个 `notes`
4. 一个 `note` 可对应一个或多个 `note_chart_links`
5. `processing_jobs` 记录每一步处理状态

数据库初始化位置：

- `/Users/ray/repo/bar-plot/backend/database.py`

## 4. 后端已实现能力

### 4.1 视频资源

已实现：

- 上传视频
- 列出视频
- 获取视频详情
- 获取视频文件流地址
- 删除视频及级联数据
- 获取视频工作台聚合数据

关键接口：

- `POST /api/videos/upload`
- `GET /api/videos`
- `GET /api/videos/{video_id}`
- `GET /api/videos/{video_id}/file`
- `GET /api/videos/{video_id}/workspace`
- `DELETE /api/videos/{video_id}`

### 4.2 分段

已实现：

- 获取视频分段列表
- 手工创建分段
- 手工更新分段

关键接口：

- `GET /api/videos/{video_id}/segments`
- `POST /api/videos/{video_id}/segments`
- `PUT /api/videos/{video_id}/segments/{segment_id}`

### 4.3 笔记与锚点

已实现：

- 获取笔记列表
- 创建笔记
- 更新笔记
- 删除笔记
- 获取图文锚点
- 创建图文锚点
- 更新图文锚点
- 删除图文锚点

关键接口：

- `GET /api/videos/{video_id}/notes`
- `POST /api/videos/{video_id}/notes`
- `PUT /api/videos/{video_id}/notes/{note_id}`
- `DELETE /api/videos/{video_id}/notes/{note_id}`
- `GET /api/videos/{video_id}/notes/{note_id}/chart-links`
- `POST /api/videos/{video_id}/notes/{note_id}/chart-links`
- `PUT /api/videos/{video_id}/notes/{note_id}/chart-links/{link_id}`
- `DELETE /api/videos/{video_id}/notes/{note_id}/chart-links/{link_id}`

### 4.4 处理任务

已实现：

- 查询单个任务
- 查询视频全部任务
- 真实执行处理任务

关键接口：

- `GET /api/jobs/{job_id}`
- `GET /api/videos/{video_id}/jobs`
- `POST /api/videos/{video_id}/process/transcribe`
- `POST /api/videos/{video_id}/process/segment`
- `POST /api/videos/{video_id}/process/frames`
- `POST /api/videos/{video_id}/process/summarize`
- `POST /api/videos/{video_id}/process/align`

## 5. 当前自动处理链路

当前任务执行逻辑在：

- `/Users/ray/repo/bar-plot/backend/services/video_pipeline.py`

### 5.1 transcribe

当前支持：

- 传入 `transcript_text`
- 传入 `transcript_json`
- 若都没有，则生成 fallback transcript

产物：

- `data/transcripts/video_{id}/transcript.json`
- `data/transcripts/video_{id}/transcript.txt`

注意：

- 当前没有接入真实 ASR 引擎
- 这是为了先保证链路完整

### 5.2 segment

当前逻辑：

- 基于 transcript 内容自动切段
- 支持 `max_segment_seconds`
- 支持 `min_segment_seconds`
- 生成标题、主题、时间段

### 5.3 frames

当前逻辑：

- 为每个 segment 生成 1-3 个占位关键帧
- 当前占位帧是 SVG
- 文件存放在 `data/frames/video_{id}/segment_{seq}/frame_XX.svg`

注意：

- 当前没有接入真实视频抽帧
- 但前端已能正常显示关键帧

### 5.4 summarize

当前逻辑：

- 规则式从 transcript 生成：
  - `title`
  - `summary`
  - `detail_markdown`
  - `trading_rule`
  - `risk_warning`
  - `teacher_intent`

### 5.5 align

当前逻辑：

- 生成默认 `image-backed` 锚点
- 绑定到主关键帧
- 生成默认截图区域框

注意：

- 当前没有做真实图表定位
- 只是先让图文联动结构完整

## 6. 上传与视频元数据

上传逻辑位置：

- `/Users/ray/repo/bar-plot/backend/routers/videos.py`
- `/Users/ray/repo/bar-plot/backend/services/video_storage.py`

当前支持：

- 上传时可手工填 `duration_seconds`
- 如果没填，后端会尝试解析 MP4/MOV 容器中的 duration

元数据解析位置：

- `/Users/ray/repo/bar-plot/backend/services/video_metadata.py`

## 7. 前端当前设计

### 7.1 顶层模式

在 `App.tsx` 中新增了两个模式：

- `Analyze`
- `Video Summary`

默认仍保留原有图表分析模式，避免破坏旧功能。

### 7.2 Video Summary 工作台

页面位置：

- `/Users/ray/repo/bar-plot/frontend/src/components/VideoSummaryPage/index.tsx`

当前为三栏结构：

#### 左栏

- 上传视频
- 选择绑定 symbol
- 视频列表
- 分段列表

#### 中栏

- 视频播放器
- 关键帧预览
- 可选 K 线图

#### 右栏

- 笔记列表
- 当前笔记详情
- 锚点信息

### 7.3 状态管理

状态存储：

- `/Users/ray/repo/bar-plot/frontend/src/store/videoSummaryStore.ts`

已实现：

- 视频列表加载
- workspace 加载
- 上传视频
- 删除视频
- 单步处理
- Run All 串行处理
- 当前 segment / note 选择

### 7.4 API 层

位置：

- `/Users/ray/repo/bar-plot/frontend/src/api/videoApi.ts`

当前对接：

- videos
- workspace
- upload
- delete
- process step

资源 URL 解析：

- `/Users/ray/repo/bar-plot/frontend/src/api/client.ts`

## 8. 当前真实验证情况

### 后端

已验证：

- Python 编译通过
- FastAPI app 可导入
- 自动处理链路冒烟测试通过

已通过的链路：

1. 上传视频
2. transcribe
3. segment
4. frames
5. summarize
6. align
7. workspace 聚合读取
8. 删除清理

### 前端

已验证：

- `npm run build` 通过

## 9. 当前环境边界

这是下一 session 最重要的上下文之一。

当前虚拟环境里：

- 有：`fastapi`、`aiosqlite`、`pandas`
- 没有：`ffmpeg`、`ffprobe`、`opencv`、`whisper`、`faster_whisper`、`openai`

因此当前实现采用了“可运行 fallback”策略：

- transcript 可用文本输入或 fallback 生成
- 抽帧使用 SVG 占位帧
- 总结使用规则式生成
- 图文锚点使用默认 `image-backed`

这让系统结构、接口、页面都已经通了，但“真实视频理解能力”还没有接入。

## 10. 当前最值得优先补的能力

从产品价值看，优先级如下：

1. 接真实视频抽帧
2. 接真实语音转写
3. 优化笔记生成质量
4. 增加手工校正锚点
5. 实现 K 线区间高亮联动

## 11. 推荐的下一阶段方向

### 路线 A：先做“真实多媒体处理”

适合目标：

- 快速让产品从 demo 进入真实可用阶段

应做：

- 安装并接入 `ffmpeg`
- 接入 `faster-whisper` 或外部 ASR
- 用真实帧替换 SVG 占位帧

### 路线 B：先做“编辑与复核能力”

适合目标：

- 先把用户工作流做扎实

应做：

- 笔记编辑保存
- 手工修改 segment
- 手工调整图文锚点
- 图上点选联动右侧笔记

### 建议

建议下一 session 优先走路线 A，然后马上补路线 B 的最小版本。

## 12. 新 session 启动时建议先看的文件

如果新 session 要快速进入状态，建议先读这些：

1. `/Users/ray/repo/bar-plot/video_summary/04_design_handoff.md`
2. `/Users/ray/repo/bar-plot/video_summary/05_pending_tasks.md`
3. `/Users/ray/repo/bar-plot/backend/services/video_pipeline.py`
4. `/Users/ray/repo/bar-plot/backend/routers/videos.py`
5. `/Users/ray/repo/bar-plot/frontend/src/components/VideoSummaryPage/index.tsx`
6. `/Users/ray/repo/bar-plot/frontend/src/store/videoSummaryStore.ts`

## 13. 新 session 推荐的启动命令

后端建议命令：

```bash
cd /Users/ray/repo/bar-plot
.venv/bin/python -m uvicorn backend.main:app --reload
```

前端建议命令：

```bash
cd /Users/ray/repo/bar-plot/frontend
npm run dev
```

前端构建验证：

```bash
cd /Users/ray/repo/bar-plot/frontend
npm run build
```

## 14. 交接结论

当前项目已经从“方案设计”进入“可跑通的 MVP 骨架”阶段。

现状不是空架子，而是：

- 数据结构已落地
- 接口已落地
- 任务链路已落地
- 前端工作台已落地
- 自动流程已打通

下一步不需要重新设计，只需要沿着已定结构继续补“真实多媒体能力”和“编辑能力”。
