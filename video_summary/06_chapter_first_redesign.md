# Video Summary 重构方案：Chapter-First 结构化笔记

更新时间：2026-04-11

## 1. 这次重构要解决的核心问题

目标不再是“把视频切成很多段，然后每段做一条摘要”，而是输出真正可用的课程笔记：

- 一段视频产出 6-12 个逻辑章节，而不是 80-120 个零碎 segments
- 每个章节都有明确标题、教学目标、核心结论、若干要点
- 每个章节至少有 1 张对应的视频 K 线图
- 章节之间有明确逻辑关系，能看出“定义 -> 识别 -> 例子 -> 交易含义 -> 风险”的推进
- 原始时间切片保留，但退到“证据层 / 调试层”，不再直接等于最终笔记结构

一句话概括：

当前产品把“原始时间切片”误当成了“知识章节”；这正是结果碎、浅、乱的根因。

## 2. 当前方案为什么天然会产出无用结果

结合当前实现，问题不是单个 prompt 或某个字段，而是整条链路的建模方向就偏了。

### 2.1 现在是 segment-first，而不是 chapter-first

当前链路：

1. 转写
2. transcript 自动切成 `video_segments`
3. 每个 `segment` 独立生成一条 `note`
4. 每条 `note` 绑定一张主关键帧

对应代码位置：

- `/Users/ray/repo/bar-plot/backend/services/video_pipeline.py`
- `/Users/ray/repo/bar-plot/backend/services/llm_note_service.py`

现状后果：

- 一个 8732 秒视频被切成了 116 个 `segments`
- `summarize` 会尝试生成 116 条 note
- 模型只在当前片段内写“一个小节”，没有全局大纲，没有章节合并

这会直接导致：

- 章节数量失控
- 每条 note 的边界由时间切片决定，而不是由知识结构决定
- 相邻片段经常属于同一个教学主题，却被迫拆开
- 每条 note 都太短，天然没有深度

### 2.2 note 的生成单位太小，模型无法写出“有层次的解释”

当前 prompt 虽然已经要求：

- title
- summary
- detail_points
- trading_rule
- risk_warning
- teacher_intent

但输入仍然是“单个 segment + 前后少量上下文”。

这意味着模型能做的更像：

- 对 30-90 秒音频做局部提炼

而用户真正要的是：

- 对一个完整教学章节做结构化整理

也就是说，现在的问题不是“字段不够多”，而是“上下文窗口被建模得太碎”。

### 2.3 当前数据模型不支持“一个章节对应多个证据片段和多张图”

现在的 `notes` 表本质上是：

- 一条 note 必须属于一个 `segment`
- 一条 note 只有一个 `primary_frame_id`

对应文件：

- `/Users/ray/repo/bar-plot/backend/database.py`
- `/Users/ray/repo/bar-plot/backend/models.py`

这会限制最终结果只能是：

- 单段摘要
- 单图配单段

但真实可用的课程笔记往往是：

- 一个章节覆盖多个连续片段
- 一个章节里有 1 张主图 + 1-2 张辅助图
- 一张白板图解释概念，另一张 K 线图对应实际案例

### 2.4 当前抽帧策略是“片段内取若干帧”，不是“为章节挑代表图”

当前 `extract_frames` 的目标是：

- 每个 segment 抽 3-5 帧

这并不等于：

- 为最终章节选出最能说明该章节的图

实际抽查可以看到：

- 有些帧是完整 K 线图，适合做章节主图
- 有些帧是白板
- 有些帧会出现菜单、黑窗、桌面遮挡

因此问题不是“帧不够多”，而是缺少：

- 图像类型识别
- 代表帧筛选
- 章节级别的主图选择

### 2.5 前端把“原始分段”直接暴露成主要阅读结构

当前前端主结构仍然是：

- 左侧 segment list
- 右侧 note list

对应文件：

- `/Users/ray/repo/bar-plot/frontend/src/components/VideoSummaryPage/index.tsx`

这会把用户注意力引向：

- 很多碎片时间块

而不是：

- 一份从头到尾可以顺着看的课程笔记大纲

## 3. 新方案的核心原则

### 3.1 把“证据层”和“成品层”彻底分开

新的分层应该是：

- 原始层：transcript item / raw segment / frame
- 理解层：teaching atom / chapter candidate
- 成品层：chapter note / chapter points / chapter assets

原始切片可以很多，但最终章节必须少而清晰。

### 3.2 先做全局大纲，再写章节内容

不能再让模型直接“看到一个 segment 就写一条 note”。

新的顺序应该是：

1. 先让模型理解整节课在讲什么
2. 先产出全局章节大纲
3. 再按章节写深度笔记

这样章节边界才能来自“知识结构”，不是来自“时间长度”。

### 3.3 每个章节都要有“主图”，而不是“碰巧有一帧”

章节配图必须从“内容表达效果”出发筛选：

- 首选：能直接支撑章节核心观点的 K 线图
- 次选：白板图或示意图
- 如白板是主证据，也应尽量补一张对应 K 线图作为辅助图

### 3.4 笔记结构要围绕“教学价值”组织，而不是围绕 transcript 复述

每章应重点回答：

- 这一章到底在教什么
- 为什么重要
- 图上如何识别
- 老师拿什么例子来讲
- 对交易决策意味着什么
- 有哪些边界、风险、失败情形

## 4. 新的整体架构

## 4.1 新的三层模型

### A. Evidence Layer

保留现在已有资产，但角色降级为“原始证据”：

- transcript items
- raw segments
- frames
- OCR / bar references

这一层可以很多，主要给算法和调试使用。

### B. Chapter Planning Layer

新增“章节规划”层，把原始证据组织成有限个章节：

- chapter candidates
- chapter outline
- chapter-to-segment links
- chapter-to-frame candidates

这一层负责回答：

- 哪些相邻片段本质上在讲同一件事
- 哪些内容是铺垫，哪些是例子，哪些是 Q&A
- 哪些段落应该合并，哪些应该压缩，哪些应该略过

### C. Final Notes Layer

最终对用户展示的成品层：

- chapter note
- chapter points
- chapter assets
- chapter chart links

这才是用户真正要读的东西。

## 5. 新的数据模型建议

这次不要再让 `notes` 承担所有职责。建议显式引入“章节”资源。

### 5.1 建议新增的核心表

#### `video_chapters`

用途：存最终章节的骨架。

建议字段：

- `id`
- `video_id`
- `seq_no`
- `title`
- `teaching_goal`
- `summary`
- `start_seconds`
- `end_seconds`
- `chapter_type`
- `confidence`
- `outline_json`
- `review_status`
- `created_at`
- `updated_at`

#### `video_chapter_segments`

用途：把章节和原始 segments 显式关联起来。

建议字段：

- `id`
- `chapter_id`
- `segment_id`
- `seq_no`
- `role`
- `score`

这样一个章节就可以覆盖多个 segment。

#### `video_chapter_points`

用途：存章节中的结构化要点，而不是把所有内容塞进 `detail_markdown`。

建议字段：

- `id`
- `chapter_id`
- `seq_no`
- `point_title`
- `point_body`
- `point_type`
- `evidence_json`
- `bar_numbers_json`
- `importance_score`

`point_type` 可先支持：

- `definition`
- `importance`
- `recognition`
- `example`
- `execution`
- `risk`
- `qa`

#### `video_chapter_assets`

用途：为章节保存主图和辅助图。

建议字段：

- `id`
- `chapter_id`
- `point_id` 可空
- `frame_id`
- `asset_role`
- `caption`
- `image_x`
- `image_y`
- `image_w`
- `image_h`
- `score`
- `payload_json`

`asset_role` 可先支持：

- `cover_chart`
- `support_chart`
- `whiteboard`
- `annotated_crop`

### 5.2 现有表的角色调整

#### `video_segments`

保留，但改为“raw evidence layer”，不再直接等于最终阅读章节。

#### `notes`

短期可以继续保留，用于兼容旧接口。

中期建议：

- 不再作为最终主展示资源
- 逐步让 `video_chapters` 取代 `notes`

## 6. 新的处理流程

## 6.1 Stage 1: 原始证据提取

输入：

- 视频
- transcript
- frame candidates

输出：

- transcript items
- raw segments
- 原始 frame + OCR + bar candidates

这一阶段可以沿用现有能力，但要调整两个方向：

### 6.1.1 raw segment 允许更细，但只做证据，不直接展示

raw segment 可以继续保持 30-90 秒量级，甚至更细。

因为它的职责不再是：

- 给用户当章节看

而是：

- 作为后续章节聚合的基础材料

### 6.1.2 frame extraction 要加“图像类型识别”

对每张 frame 增加分类结果：

- `chart`
- `whiteboard`
- `desktop_noise`
- `other`

同时增加可排序质量分：

- `chart_readability_score`
- `bar_visibility_score`
- `occlusion_score`

目的不是追求复杂 CV，而是先把明显不能做章节图的帧排掉。

## 6.2 Stage 2: Teaching Atom 抽取

这一层是本次重构的关键。

不要直接从 segment 写 note，而是先从连续 transcript 中抽“教学原子”。

每个 atom 可以理解为老师在完成一个小动作，例如：

- 提出核心概念
- 解释定义
- 对比两种情况
- 指向某组 bars
- 给出交易含义
- 回答问题
- 做章节转场

每个 atom 需要结构化：

- `start_seconds`
- `end_seconds`
- `atom_type`
- `topic`
- `summary`
- `bar_refs`
- `needs_chart`
- `candidate_frame_ids`
- `importance_score`

推荐的 `atom_type`：

- `housekeeping`
- `chapter_transition`
- `definition`
- `classification`
- `visual_example`
- `rule`
- `trade_implication`
- `risk_or_failure`
- `qa`
- `recap`

这一层会比现在的 raw segment 更接近“教学语义”。

## 6.3 Stage 3: 全局章节规划

在写任何正文之前，先做 chapter planning。

### 6.3.1 输入

- 全量 teaching atoms
- 视频标题
- transcript 全局摘要
- 章节预算，例如：
  - 60 分钟以内：4-8 章
  - 60-150 分钟：6-12 章
  - 超长视频：8-14 章

### 6.3.2 输出

一个全局 outline：

- chapter 1: 开场与本节聚焦
- chapter 2: breakout 为什么是价格行为的核心
- chapter 3: 用具体 bars 解释 breakout / failed breakout / inside bar
- chapter 4: breakout indicator 与颜色过滤
- chapter 5: trend bar vs trading range bar 的 lower timeframe 解释
- chapter 6: inside bar 的再分类与交易意义
- chapter 7: range expansion / volatility 的关系
- ...

注意：

- 章节数要受控
- housekeeping、寒暄、低价值 Q&A 要压缩进前后章节或直接弱化
- 不再让“每 60 秒就是一个章节”

### 6.3.3 章节规划规则

建议规则：

- 同一概念的连续讲解要合并
- 同一图上连续讲同一组 bars 要合并
- 同一逻辑链条要尽量保持在同章：
  - 定义 -> 图上识别 -> 示例 -> 交易含义
- 只有在明显转场时才切章：
  - 新概念
  - 新图
  - 从理论转案例
  - 从讲解转答疑

## 6.4 Stage 4: 章节写作

现在才开始写最终笔记。

每章不再输出一个扁平 note，而是输出结构化章节对象。

### 6.4.1 章节输出建议

每章建议输出：

- `title`
- `teaching_goal`
- `summary`
- `core_takeaway`
- `points[]`
- `risks_or_caveats`
- `bar_refs`
- `preferred_asset_roles`

其中 `points[]` 每条应至少有：

- `heading`
- `body`
- `point_type`
- `evidence`
- `bar_refs`
- `trade_relevance`

### 6.4.2 正文深度要求

每章不是写 1 段 summary，而是至少产出 3-6 条有解释力的要点。

每条要点都应该满足：

- 不是复述原话
- 说清楚它在课程里的作用
- 尽量落到图上的 bars / 走势现象
- 尽量说明“为什么这件事重要”

### 6.4.3 推荐的章节 JSON 结构

```json
{
  "title": "Breakout 是价格移动的最小起点",
  "teaching_goal": "解释为什么 breakout 是价格行为分析里最基础的构件。",
  "summary": "这一章先给 breakout 下定义，再说明价格之所以移动，本质上是因为市场不断产生 breakout 或 failed breakout。",
  "core_takeaway": "如果不先理解 breakout，就无法解释趋势、inside bar、range expansion 这些后续概念。",
  "points": [
    {
      "heading": "定义：breakout 从越过前一根 bar 的高低点开始",
      "point_type": "definition",
      "body": "老师强调 breakout 不必等到整根大阳线走完才成立，只要价格第一次越过前一根 bar 的高点或低点，breakout 就已经开始。",
      "evidence": "讲解了 one tick above prior high 的定义。",
      "bar_refs": [1, 2, 3, 4],
      "trade_relevance": "这会影响你对动量启动时点的判断。"
    },
    {
      "heading": "例子：同样是越界，结果可能是成功 breakout，也可能是 failed breakout",
      "point_type": "example",
      "body": "老师把 breakout 和 failed breakout 放在同一套框架里解释，强调关键不是是否越界，而是越界后能否维持和扩展。",
      "evidence": "对比了突破后继续扩展与重新收回的 bar 形态。",
      "bar_refs": [5, 6, 7],
      "trade_relevance": "这决定了你是追随还是反向看待这根 bar。"
    }
  ],
  "risks_or_caveats": [
    "如果只看 bar 的收盘形态，而忽略 breakout 启动过程，会错过老师强调的核心定义。"
  ],
  "preferred_asset_roles": ["cover_chart", "support_chart"]
}
```

## 6.5 Stage 5: 章节配图选择

现在的主图选择逻辑要从“primary frame”升级为“chapter asset selection”。

### 6.5.1 每章至少选 1 张主图

优先级建议：

1. 能看到核心 bars、编号、走势结构的 K 线图
2. 如果当前章主要在白板推导，则白板图作为辅助图
3. 白板章也尽量补一张相邻图表帧作为落地图

### 6.5.2 选图规则

对于章节内所有候选 frame，按以下维度打分：

- 是否是图表帧
- 是否能看到老师正在讲的 bars
- 是否没有菜单、弹窗、黑窗遮挡
- OCR 是否能识别 bar numbers
- 图像是否足够稳定、清晰
- 是否与章节 `bar_refs` 匹配

### 6.5.3 一章允许多图，但要有主次

建议：

- `cover_chart`: 章节封面主图，列表页直接展示
- `support_chart`: 解释另一个例子或局部放大
- `whiteboard`: 如果本章核心是图解推导
- `annotated_crop`: 如果 OCR / bar 对齐可信，生成裁剪图

## 6.6 Stage 6: 图表对齐

当前 `align_chart` 只是在 note 上做单图 OCR 对齐。

新方案里应改成：

- 先为章节资产做对齐
- 再按 point 继承或覆写 asset 引用

这样一个章节里的多个要点可以共用同一主图，也可以给某一条 point 单独挂辅助图。

短期不用一步到位映射真实行情数据，先保证：

- 章节主图可信
- bar_refs 合理
- 用户能从笔记直接看到老师讲的那段 K 线

## 7. 前端重构建议

## 7.1 主界面从“Segments”改为“Chapters”

左侧主导航应改为：

- Chapter Outline

默认展示：

- 章节序号
- 章节标题
- 时间范围
- 1 行章节摘要

而不是展示 100 多个 raw segments。

raw segments 可以放到：

- 调试模式
- 证据抽屉
- 高级面板

## 7.2 右侧不再是 Note Editor 为中心，而是 Chapter Reader 为中心

章节详情页建议结构：

1. 章节标题 + 时间范围
2. 本章在教什么
3. 主图
4. 3-6 条结构化要点
5. 交易含义 / 风险提醒
6. 辅助图（可选）
7. 证据引用（bars / 时间点 / 原始片段）

编辑态可以保留，但不应成为默认阅读态。

## 7.3 视频联动以“章节”和“要点”触发

点击章节：

- 播放器跳到章节开始时间
- 主图切到章节封面图

点击某条要点：

- 视频跳到对应证据时间
- 高亮该要点关联的图或 crop

## 7.4 推荐的页面信息架构

### 左栏

- 章节目录
- 原始处理状态
- 调试入口

### 中栏

- 视频播放器
- 当前章节主图 / 图表资产

### 右栏

- 章节笔记正文
- 要点列表
- 风险 / 交易含义
- 证据引用

## 8. 推荐的后端模块拆分

当前很多逻辑都堆在 `video_pipeline.py`，本次重构建议把 summarize 拆成几个明确服务。

建议新增：

- `backend/services/chapter_planner.py`
- `backend/services/chapter_writer.py`
- `backend/services/chapter_asset_selector.py`
- `backend/services/frame_classifier.py`

建议保留：

- `backend/services/video_pipeline.py`

但它只负责 orchestration，不再承载所有细节。

## 9. API 重构建议

建议新增章节接口，而不是继续把章节塞回旧 notes 接口。

### 新接口建议

- `GET /api/videos/{video_id}/chapters`
- `GET /api/videos/{video_id}/chapters/{chapter_id}`
- `GET /api/videos/{video_id}/chapters/{chapter_id}/assets`
- `PUT /api/videos/{video_id}/chapters/{chapter_id}`
- `PUT /api/videos/{video_id}/chapters/{chapter_id}/points/{point_id}`

处理任务建议新增：

- `POST /api/videos/{video_id}/process/plan-chapters`
- `POST /api/videos/{video_id}/process/generate-chapters`
- `POST /api/videos/{video_id}/process/select-chapter-assets`

中期可以把旧的 `summarize` 变成组合任务：

- `summarize = plan_chapters + generate_chapters + select_chapter_assets`

## 10. 分阶段落地方案

为了避免一次性推翻全部东西，建议分三期做。

## Phase 1：先把“最终结构”改对

目标：

- 用户先看到章节化笔记，而不是 segment note

本期做法：

- 保留现有转写、raw segment、抽帧
- 新增 `video_chapters` / `video_chapter_points` / `video_chapter_assets`
- summarize 改成两步：
  - 全局章节规划
  - 章节写作
- 前端改为 chapter outline + chapter reader

本期不强求：

- 完美图像分类
- 完美 bar OCR 对齐

验收标准：

- 2 小时视频最终章节数控制在 6-12
- 每章有标题、摘要、3-6 条要点
- 每章至少 1 张图
- 用户默认不再看到大量碎片 notes

## Phase 2：把“配图质量”拉起来

目标：

- 每章图真正能看，能说明问题

本期做法：

- 做 frame 分类
- 做章节级代表图打分
- 排除白板外的噪声帧、桌面帧、弹窗帧
- 尝试做 crop 生成

验收标准：

- 主图命中率明显提升
- 菜单/黑窗/遮挡图不再频繁成为章节封面

## Phase 3：把“证据联动”做强

目标：

- 让笔记、视频、图表三者真正互相跳转

本期做法：

- point 级时间锚点
- chapter asset 级图表联动
- 可选真实 K 线 visible range 对齐

验收标准：

- 点章节能跳视频
- 点要点能定位图
- 点图能反向知道对应哪条要点

## 11. 这次重构里明确不要再做的事

- 不要再让最终笔记一对一绑定 raw segment
- 不要再把“segment list”当成主阅读结构
- 不要再把单段 summary 当成章节笔记
- 不要再假设“每段配一张 frame”就等于“有章节插图”

## 12. 推荐的实施顺序

建议按下面顺序推进：

1. 新增 chapter 数据模型与 API
2. 实现全局章节规划
3. 实现章节写作
4. 前端改成 chapter reader
5. 再做章节级配图筛选
6. 最后补强图表联动与编辑

## 13. 最终判断

这次不是“优化一下当前 summary prompt”能解决的问题。

真正要改的是产品和数据建模：

- 从 `segment-first` 改成 `chapter-first`
- 从“摘要条目”改成“结构化课程笔记”
- 从“片段抽帧”改成“章节选图”
- 从“原始切片直接展示”改成“章节成品展示 + 证据下钻”

只有这样，最后产出的东西才会像一份真正可读、可复习、可回看视频的交易课程笔记。
