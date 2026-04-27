# Video Summary 重构方案 08

更新时间：2026-04-21

## 0. 先把结论说清楚

前一版 `06 / 07` 仍然保留了旧时代的主骨架：

- 转文字
- 切成 `segment`
- 抽帧
- 再基于 `segment` 规划 chapter 和写笔记

这不符合“不要管历史包袱”的要求。

这一版从目标反推，明确规定：

- `segment` 不再是主数据结构
- `run_segmentation` 不再属于最终笔记主链路
- 最终笔记的章节边界不允许由时间切片决定

换句话说，这一版不是“优化生成器”，而是直接重画整条生产线。

---

## 1. 最终成品到底长什么样

用户最终要读到的不是一堆处理结果，而是一份课程笔记。

成品必须满足：

1. 顶部一句话看懂这节课主线。
2. 全文只有 `4-8` 个真正有意义的章节。
3. 每个章节都必须有：
   - 清晰主题
   - 章节在整节课中的作用
   - 为什么值得保留
   - 自然语言摘要
   - 一句核心结论
   - 3-5 条有价值的要点
   - 1 张主图，必要时 1-2 张辅图
4. 要点必须能追溯到原始证据。
5. 无意义章节必须被合并或丢弃。

这意味着系统的核心任务不是“摘要”，而是：

- 先理解课程结构
- 再筛出值得写的章节
- 再为章节生成成品级笔记

---

## 2. 旧链路里哪些东西应该被删除

### 2.1 从主链路删除 `run_segmentation`

旧链路里 `segment` 的作用太大，导致：

- 章节边界被时间切片绑架
- 模型总是在局部片段里打转
- 最终笔记天然碎

因此：

- `run_segmentation` 不能再作为 `summarize` 的前置阶段
- `video_segments` 不能再作为 chapter 的主坐标系
- `start_segment_seq_no / end_segment_seq_no` 这种 planner 输出应被废弃

如果保留 `segment`，也只能作为调试缓存层，而不是产品层主索引。

### 2.2 从主链路删除“每段抽几帧”的思路

旧逻辑里 frame 是从 `segment` 派生出来的。

这会导致：

- 图片跟着切片走
- 章节没有真正的“主图选择”

新方案里，图像必须围绕“章节证据”选择，而不是围绕“某段时间”选择。

### 2.3 从产品层删除“固定六标签要点模板”

这套：

- 定义
- 为什么重要
- 如何识别
- 如何交易
- 图上例子
- 风险/失效

只能做 prompt 模板，不能当最终产品约束。

原因：

- 不是每章都应该有六类内容
- 强行凑标签会制造废 point
- 用户要的是高价值要点，不是表格填空

---

## 3. 真正的零基主链路

新的主链路必须变成：

1. `Sentence Timeline`
2. `Visual Timeline`
3. `Story Planner`
4. `Chapter Grounding`
5. `Chapter Writer`
6. `Visual Matcher`
7. `Chapter Critic`
8. `Notebook Assembler`

这 8 步分别解决不同问题。

---

## 4. 新的证据模型

### 4.1 Transcript 的最小单位是 sentence，不是 segment

ASR 输出后，系统保存的是：

- `video_sentences`

字段建议：

- `id`
- `video_id`
- `seq_no`
- `start_seconds`
- `end_seconds`
- `text`
- `speaker`
- `language`
- `tokens_json`
- `semantic_tags_json`

这里的 `semantic_tags_json` 用于记录：

- 形态词
- 交易动作词
- 风险词
- bar 引用
- 章节转场词

也就是说，句子级时间线才是文本证据主轴。

### 4.2 视觉的最小单位是 visual span，不是 frame-on-segment

系统不再先把图挂到某个 `segment` 上，而是直接建立：

- `video_visual_spans`

字段建议：

- `id`
- `video_id`
- `start_seconds`
- `end_seconds`
- `keyframe_ids_json`
- `content_type`
- `chart_score`
- `whiteboard_score`
- `noise_score`
- `readability_score`
- `ocr_json`
- `bar_refs_json`

视觉层要表达的是：

- 某个连续时间窗口里，画面主要是 chart 还是 whiteboard
- 这段画面能不能当章节证据

### 4.3 删除 `video_segments` 的主地位

如果保留 `video_segments`，只能用于：

- 人工调试
- 回放
- 粗粒度缓存

但以下功能都不能再依赖它：

- chapter planning
- point evidence linking
- chapter image selection

---

## 5. Story Planner：先理解整节课

这是新链路最关键的一步。

planner 直接读取：

- 全量 sentence timeline
- visual timeline 摘要
- 视频元信息

planner 的输出不是章节正文，而是：

- `video_thesis`
- `teaching_arc`
- `candidate_chapters`
- `drop_ranges`
- `merge_ranges`

每个 `candidate_chapter` 必须定义：

- `working_title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `novelty`
- `priority`
- `sentence_span_start`
- `sentence_span_end`
- `expected_visual_need`

重点：

- 章节边界由“教学逻辑变化”决定
- 不是由时间长度决定
- 也不是由句子数量决定

planner 的职责是回答：

- 这一节课到底分几章才合理
- 哪几段只是例子扩展，应该并回前文
- 哪些内容其实不值得进成品笔记

---

## 6. Chapter Grounding：把章节落到证据上

planner 给出章节草图后，必须再做一次 grounding。

每个章节要绑定：

- sentence spans
- visual spans
- bar refs
- 关键词证据

形成一个独立的：

- `chapter_evidence_bundle`

字段建议：

- `chapter_id`
- `theme`
- `sentence_ids_json`
- `visual_span_ids_json`
- `bar_refs_json`
- `supporting_quotes_json`
- `supporting_patterns_json`

这一步的目标是：

- 把“章节是个想法”变成“章节有证据可写”

如果某个 candidate chapter 无法被充分 grounding：

- merge
- rewrite
- drop

---

## 7. Chapter Writer：只写已被 grounding 的章节

writer 不再读整章长 transcript 原文直接自由发挥。

writer 的输入必须严格限制为：

- 视频主线
- 本章主题
- 本章作用
- 本章为什么重要
- 本章 evidence bundle

writer 的输出是最终产品字段：

- `title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `summary`
- `core_takeaway`
- `key_points`

这里的 `key_points` 应改成对象数组：

- `title`
- `body`
- `point_kind`
- `evidence_sentence_ids`
- `bar_refs`
- `needs_visual_support`

### 7.1 key_points 的生成原则

不要预设固定六类。

应动态选择真正存在的高价值点，例如：

- 判断前提
- 核心定义
- 识别条件
- 成立条件
- 过滤条件
- 失败案例
- 反例
- 执行结论
- 图上证据

一章只保留最值钱的 3-5 条。

### 7.2 summary / takeaway 的生成原则

- `summary` 要写成本章逻辑说明
- `core_takeaway` 要写成一句能记住的判断

都不能从 transcript 直接拼句。

---

## 8. Visual Matcher：图像要围绕章节意义来选

visual matcher 的输入应是：

- chapter theme
- chapter key points
- chapter bar refs
- visual spans

输出：

- `hero_visual`
- `support_visuals`

角色：

- `hero_chart`
- `support_chart`
- `whiteboard_support`

选图顺序：

1. 先找最能支撑本章中心判断的 chart
2. 如果老师先讲白板，再找一张对应 chart 补证据
3. 如果只有噪声图或无意义图，则宁可不展示，不要硬塞

也就是说：

- 图像是“为章节论点服务”
- 不是“从某段时间截一帧”

---

## 9. Chapter Critic：专门干掉无意义章节和废 point

critic 不是可选项，而是主流程一部分。

critic 检查：

1. 章节标题是否能直接表达主题
2. summary 是否是自然语言，不是 transcript 碎片
3. core_takeaway 是否真的是结论
4. key_points 是否围绕主题，而不是杂句
5. 本章是否和相邻章节高度重复
6. 这章有没有独立价值
7. 配图是否真的支撑了要点

critic 的动作：

- `approve`
- `rewrite`
- `merge_with_prev`
- `drop`

这一步是阻止“看起来像笔记，其实是垃圾文本”进入前端的关键。

---

## 10. Notebook Assembler：最后才拼成用户看到的笔记

前面都通过后，assembler 输出最终 notebook：

- `video_thesis`
- `teaching_arc`
- `chapters[]`

每个 chapter：

- `title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `summary`
- `core_takeaway`
- `key_points[]`
- `visuals[]`
- `evidence_summary`

到这一步才进入前端。

前端不应该看到：

- sentence timeline
- raw visual spans
- debug-only segment

这些都应该属于内部证据层。

---

## 11. 新的数据模型

建议新增以下表，而不是继续把所有东西塞进 `video_segments / video_chapters`：

### 11.1 `video_sentences`

句子级文本证据。

### 11.2 `video_visual_spans`

连续视觉证据窗口。

### 11.3 `video_story_maps`

视频级规划结果：

- thesis
- teaching arc
- raw planner output

### 11.4 `note_chapters`

最终章节成品表。

字段建议：

- `id`
- `video_id`
- `seq_no`
- `title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `summary`
- `core_takeaway`
- `confidence`
- `critic_status`
- `payload_json`

### 11.5 `chapter_claims`

每条 key point 是一条 claim，不再只是字符串。

### 11.6 `chapter_evidence_links`

把章节或 point 直接链接到：

- sentence_id
- visual_span_id

### 11.7 `chapter_visuals`

章节最终展示图。

---

## 12. 新的 API 设计

### 12.1 删除旧的线性阶段心智

旧心智：

- transcribe
- segment
- frames
- summarize

新心智：

- ingest evidence
- plan story
- ground chapters
- write notebook
- review notebook

### 12.2 面向产品的 job 类型

建议新的 job type：

- `ingest_transcript`
- `ingest_visuals`
- `plan_notebook`
- `ground_chapters`
- `write_notebook`
- `review_notebook`

如果内部仍要有额外缓存阶段，也不应暴露为用户认知主阶段。

---

## 13. 新的前端结构

UI 也要跟着目标变。

### 左侧

不再是：

- Chapter Outline
- Evidence Segments

应该变成：

- Video Thesis
- Teaching Arc
- Chapters

### 右侧

每章展示顺序建议：

1. 标题
2. Theme
3. Why It Matters
4. Summary
5. Core Takeaway
6. Hero Chart
7. Key Points
8. Support Visuals

### 调试信息

如果要保留：

- sentence evidence
- raw spans
- dropped chapters

应进入单独的 debug panel，不应该污染主阅读流。

---

## 14. 质量门槛

系统生成的章节，必须全部满足：

1. 标题单独拿出来也知道这章在讲什么。
2. Theme 和 Summary 不是一回事。
3. Why It Matters 解释了保留理由。
4. Core Takeaway 是一句判断，不是摘要缩写。
5. Key Points 任意一条都不该像 transcript 碎句。
6. 每个 point 都有证据。
7. 每章至少一张能支撑内容的图，否则该章标记为“视觉不足”。
8. 邻近章节不能只是换个说法重复。

---

## 15. 落地顺序

如果真按零基方案执行，落地顺序应该是：

### Phase A

先建新的证据模型：

- `video_sentences`
- `video_visual_spans`

### Phase B

实现 `story planner`

目标：

- 不依赖 `video_segments`
- 直接产出 chapter candidates

### Phase C

实现 `chapter grounding`

目标：

- 章节直接绑定 sentence spans 和 visual spans

### Phase D

实现 `writer + critic`

目标：

- 只消费 grounding 结果

### Phase E

实现 `visual matcher + notebook assembler`

### Phase F

最后再决定：

- 旧的 `video_segments`
- 旧的 `segment_frames`
- 旧的 `run_segmentation`

哪些保留为调试缓存，哪些彻底退场

---

## 16. 这版方案和前一版的根本区别

前一版：

- 本质上还是 `segment-first`
- 只是把 chapter 写作器换掉

这一版：

- 直接取消 `segment` 的主导地位
- 以 `sentence timeline + visual timeline` 为原始证据
- 先规划课程，再落证据，再写章节，再做质检

这是我认为真正符合“不要管历史包袱，围绕最终目标重新设计”的版本。
