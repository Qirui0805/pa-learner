# Video Summary MVP - Frontend Spec

## 目标

在现有图表系统基础上扩展出一个“视频课程图文笔记工作台”，而不是单独做一个新站。

当前可直接复用：

- `ChartContainer.tsx`
- `Toolbar.tsx`
- `useDrawingTools.ts`
- `annotationApi.ts`
- `chartStore.ts`

建议把当前单图表页面升级为两种工作模式：

- `Chart Mode`: 现有纯图表分析模式
- `Video Summary Mode`: 新的视频笔记模式

## 页面结构

MVP 采用三栏布局。

### 左栏：视频与章节列表

宽度建议：`320px`

内容：

- 视频列表
- 上传按钮
- 当前视频基本信息
- 处理任务状态
- 片段列表

每个片段项显示：

- 片段序号
- 标题
- 起止时间
- 是否已有笔记
- 是否已有主关键帧

### 中栏：视频播放器 + K 线联动区

上半区：

- HTML5 视频播放器
- 当前片段高亮时间范围
- 截图参考层

下半区：

- 现有 `ChartContainer`
- 可继续使用现有绘图工具
- 支持高亮笔记绑定区间

### 右栏：结构化笔记面板

宽度建议：`420px`

内容：

- 当前片段主笔记
- AI 生成摘要
- 详细讲解
- 交易规则
- 风险提示
- 图文锚点编辑区

## 组件拆分建议

建议新增组件：

- `frontend/src/components/VideoSummaryPage/index.tsx`
- `frontend/src/components/VideoSummaryPage/VideoLibraryPanel.tsx`
- `frontend/src/components/VideoSummaryPage/VideoWorkspace.tsx`
- `frontend/src/components/VideoSummaryPage/VideoPlayerPanel.tsx`
- `frontend/src/components/VideoSummaryPage/SegmentList.tsx`
- `frontend/src/components/VideoSummaryPage/NotesPanel.tsx`
- `frontend/src/components/VideoSummaryPage/NoteEditor.tsx`
- `frontend/src/components/VideoSummaryPage/FramePreview.tsx`
- `frontend/src/components/VideoSummaryPage/JobStatusBadge.tsx`

建议新增 API 层：

- `frontend/src/api/videoApi.ts`
- `frontend/src/api/segmentApi.ts`
- `frontend/src/api/noteApi.ts`
- `frontend/src/api/jobApi.ts`

建议新增 store：

- `frontend/src/store/videoSummaryStore.ts`

## Store 结构建议

```ts
interface VideoSummaryState {
  videos: VideoItem[];
  activeVideo: VideoItem | null;
  segments: VideoSegment[];
  notes: Note[];
  activeSegmentId: number | null;
  activeNoteId: number | null;
  activeFrameId: number | null;
  jobs: ProcessingJob[];
  playerTime: number;
  workspaceLoading: boolean;

  setActiveVideo: (video: VideoItem | null) => void;
  setActiveSegmentId: (segmentId: number | null) => void;
  setActiveNoteId: (noteId: number | null) => void;
  setPlayerTime: (time: number) => void;
  loadWorkspace: (videoId: number) => Promise<void>;
}
```

## 关键交互

### 1. 点击片段

动作：

- 视频跳转到 `segment.start_seconds`
- 右栏定位到该片段的主笔记
- 中栏加载主关键帧和图表锚点

### 2. 点击笔记

动作：

- 视频跳转到该笔记所属片段
- K 线图跳到 `bar_start_time ~ bar_end_time`
- 图上显示高亮框或已有 annotation

### 3. 点击图上标注

动作：

- 右栏滚动到对应笔记
- 视频定位到该笔记片段

### 4. 点击关键帧

动作：

- 右栏切换当前图文锚点
- 支持手工框选截图区域

### 5. 手工校正锚点

动作：

- 在截图上框选区域，生成 `image-backed`
- 在 K 线图上框选时间价格区间，生成 `data-backed`

## 首屏推荐流程

1. 用户上传视频
2. 前端显示任务状态卡片
3. 任务完成后进入工作台
4. 左栏出现片段列表
5. 点击片段后展示主关键帧与笔记
6. 用户修正文案或锚点
7. 导出 Markdown/HTML

## 页面原型草图

```text
+----------------------+--------------------------------------+---------------------------+
| Video Library        | Video Player                         | Structured Notes          |
|----------------------|--------------------------------------|---------------------------|
| Upload               | [ video ]                            | Segment Title             |
| Lesson 01            | 00:10 / 12:30                        | Summary                   |
| Lesson 02            |--------------------------------------| Detail Markdown           |
|----------------------| Chart Highlight + Candles            | Trading Rule              |
| Segments             | [ existing ChartContainer ]          | Risk Warning              |
| 01 Break Retest      |                                      | Frame / Anchor Editor     |
| 02 Failed Breakout   |                                      | Save / Approve            |
| 03 Range Reversal    |                                      |                           |
+----------------------+--------------------------------------+---------------------------+
```

## 复用现有图表能力的方式

### 当前已有能力

- OHLCV 加载
- 图表绘制
- 线段、矩形、文字、Fibonacci 标注
- annotations 持久化

### 新增最少能力

- 根据 `note_chart_links` 高亮时间价格区间
- 根据 `activeNoteId` 自动定位图表可见区间
- 为“笔记创建标注”增加入口按钮

## UI 状态建议

需要明确这几个状态：

- `empty`: 没有视频
- `uploading`: 视频上传中
- `processing`: 正在转写/切段/抽帧/摘要
- `ready`: 可以编辑笔记
- `error`: 某个任务失败

## MVP 不做的前端复杂项

- 不做多人实时协作
- 不做拖拽排序整个课程目录
- 不做多视频同时对照
- 不做复杂权限与登录

## 推荐实现顺序

### 第一批

- 视频列表
- 上传视频弹窗
- 工作台骨架页
- 片段列表
- 笔记面板

### 第二批

- 视频播放器
- 任务状态轮询
- 工作台聚合加载

### 第三批

- 关键帧预览
- 截图锚点编辑
- K 线联动与高亮

## 和现有 App 结构的融合建议

当前 `App.tsx` 只有：

- `SymbolPanel`
- `ChartPage`

建议扩展为顶层模式切换：

- `Analyze`
- `Video Summary`

这样不会破坏原有图表分析工作流，也方便逐步迁移。
