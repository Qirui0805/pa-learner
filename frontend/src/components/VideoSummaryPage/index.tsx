import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ChartContainer } from "../ChartPage/ChartContainer";
import { listSymbols } from "../../api/dataApi";
import { resolveApiUrl } from "../../api/client";
import { useVideoSummaryStore } from "../../store/videoSummaryStore";
import type {
  ChapterAsset,
  NotebookHighlight,
  NotebookCommentThread,
  ProcessingJob,
  SymbolMeta,
  TimeWindowFilter,
  VideoChapter,
  VideoProcessStep,
} from "../../types";

const DEFAULT_TIME_WINDOW_FILTER: TimeWindowFilter = {
  enabled: false,
  startTime: "09:30",
  endTime: "16:00",
};

const TRANSCRIPTION_LANGUAGE_OPTIONS = [
  { value: "auto", label: "Auto Detect" },
  { value: "en", label: "English" },
  { value: "zh", label: "Chinese" },
];
const SUMMARY_MODE_OPTIONS = [
  {
    value: "glm-text",
    label: "GLM-4.7-Flash",
    description: "文本理解主链路，生成中文结构化笔记。",
  },
  {
    value: "glm-vision",
    label: "GLM-4.7 + 4.6V",
    description: "先跑文本理解，再用多模态模型补疑难片段。",
  },
  {
    value: "deepseek-v4-flash",
    label: "DeepSeek-V4-Flash",
    description: "使用 DeepSeek V4 Flash 生成结构化笔记。",
  },
  {
    value: "deepseek-v4-pro",
    label: "DeepSeek-V4-Pro",
    description: "使用 DeepSeek V4 Pro 生成更强推理版本的结构化笔记。",
  },
  {
    value: "heuristic",
    label: "Heuristic",
    description: "不调用大模型，回退到本地启发式生成。",
  },
] as const;
const PROCESS_FLOW_STEPS: Array<{
  step: VideoProcessStep;
  label: string;
  description: string;
}> = [
  { step: "transcribe", label: "Transcript", description: "生成带时间戳的句子证据" },
  { step: "summarize", label: "Notebook", description: "摄取视觉证据、规划章节、写作并评审成稿" },
];
const JOB_TYPES_BY_STEP: Record<VideoProcessStep, string[]> = {
  transcribe: ["transcribe"],
  segment: [],
  frames: [],
  summarize: ["summarize"],
  align: [],
};

function formatSeconds(value: number | null | undefined) {
  if (value == null || Number.isNaN(value)) return "--:--";
  const total = Math.max(0, Math.floor(value));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function formatProgress(value: number | null | undefined) {
  if (value == null || Number.isNaN(value)) return "--";
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

function formatReferencedBars(value: unknown) {
  if (!Array.isArray(value)) return null;

  const bars = value
    .map((item) => Number(item))
    .filter((item) => Number.isInteger(item) && item > 0)
    .sort((left, right) => left - right);

  if (bars.length === 0) return null;

  const chunks: string[] = [];
  let start = bars[0];
  let prev = bars[0];
  for (const bar of bars.slice(1)) {
    if (bar === prev + 1) {
      prev = bar;
      continue;
    }
    chunks.push(start === prev ? String(start) : `${start}-${prev}`);
    start = bar;
    prev = bar;
  }
  chunks.push(start === prev ? String(start) : `${start}-${prev}`);
  return chunks.join(", ");
}

function formatPointType(pointType: string) {
  switch (pointType) {
    case "definition":
      return "定义";
    case "importance":
      return "重要性";
    case "recognition":
      return "识别";
    case "example":
      return "例子";
    case "execution":
      return "交易含义";
    case "risk":
      return "风险";
    default:
      return "要点";
  }
}

function formatNotebookBlockLabel(blockKey: string) {
  switch (blockKey) {
    case "chapter_summary":
      return "章节总结";
    case "claim":
      return "要点";
    case "core_takeaway":
      return "核心结论";
    case "trading_rule":
      return "执行提示";
    case "risk_warning":
      return "风险提示";
    default:
      return "内容块";
  }
}

function compactText(value: string | null | undefined) {
  if (!value) return null;
  const cleaned = value.replace(/\s+/g, " ").trim();
  return cleaned.length > 0 ? cleaned : null;
}

function truncateText(value: string | null | undefined, limit = 120) {
  const cleaned = compactText(value);
  if (!cleaned) return null;
  if (cleaned.length <= limit) return cleaned;
  return `${cleaned.slice(0, limit).trimEnd()}...`;
}

function buildChapterPreview(chapter: VideoChapter) {
  return (
    truncateText(chapter.core_takeaway, 110) ??
    truncateText(chapter.theme, 110) ??
    truncateText(chapter.summary, 110) ??
    "本章摘要将在生成后显示。"
  );
}

type NotebookCommentAnchor = {
  chapterId: number;
  claimId: number | null;
  blockKey: string;
  blockTitle: string;
  anchorText: string;
};

function buildCommentAnchorId(anchor: NotebookCommentAnchor) {
  return `${anchor.chapterId}:${anchor.claimId ?? "chapter"}:${anchor.blockKey}`;
}

function isThreadForAnchor(thread: NotebookCommentThread, anchor: NotebookCommentAnchor) {
  return (
    thread.chapter_id === anchor.chapterId &&
    (thread.claim_id ?? null) === (anchor.claimId ?? null) &&
    thread.block_key === anchor.blockKey
  );
}

function countThreadsForAnchor(threads: NotebookCommentThread[], anchor: NotebookCommentAnchor) {
  return threads.filter((thread) => isThreadForAnchor(thread, anchor)).length;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatAssetRole(assetRole: string) {
  switch (assetRole) {
    case "hero_chart":
      return "章节主图";
    case "cover_chart":
      return "章节主图";
    case "support_chart":
      return "补充图";
    case "whiteboard":
      return "讲解白板";
    default:
      return "图像证据";
  }
}

function formatContentType(contentType: string | null | undefined) {
  switch (contentType) {
    case "chart":
      return "K线图";
    case "mixed":
      return "混合画面";
    case "whiteboard":
      return "白板";
    case "desktop_noise":
      return "噪声画面";
    case "placeholder":
      return "占位图";
    case "unknown":
      return "未识别";
    default:
      return null;
  }
}

function statusTone(status: string) {
  switch (status) {
    case "ready":
    case "succeeded":
      return "border-emerald-500/30 bg-emerald-500/10 text-emerald-200";
    case "cancelling":
      return "border-orange-500/30 bg-orange-500/10 text-orange-200";
    case "running":
      return "border-amber-500/30 bg-amber-500/10 text-amber-200";
    case "cancelled":
      return "border-slate-600 bg-slate-800/80 text-slate-300";
    case "failed":
      return "border-red-500/30 bg-red-500/10 text-red-200";
    case "queued":
      return "border-sky-500/30 bg-sky-500/10 text-sky-200";
    default:
      return "border-slate-700 bg-slate-800/70 text-slate-300";
  }
}

function progressTone(status: string) {
  switch (status) {
    case "ready":
    case "succeeded":
      return "bg-emerald-400";
    case "cancelling":
      return "bg-orange-400";
    case "running":
    case "queued":
      return "bg-amber-400";
    case "cancelled":
      return "bg-slate-500";
    case "failed":
      return "bg-red-400";
    default:
      return "bg-slate-700";
  }
}

function formatStepStatus(status: string) {
  switch (status) {
    case "ready":
      return "Ready";
    case "cancelling":
      return "Stopping";
    case "running":
      return "Running";
    case "cancelled":
      return "Cancelled";
    case "queued":
      return "Queued";
    case "failed":
      return "Failed";
    case "succeeded":
      return "Succeeded";
    default:
      return "Pending";
  }
}

function findLatestJobForStep(jobs: ProcessingJob[], step: VideoProcessStep) {
  return jobs
    .filter((job) => JOB_TYPES_BY_STEP[step].includes(job.job_type))
    .slice()
    .sort((left, right) => right.id - left.id)[0] ?? null;
}

function StatusBadge({ label, status }: { label: string; status: string }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[11px] ${statusTone(status)}`}>
      <span className="uppercase tracking-[0.18em] text-[9px] text-slate-400">{label}</span>
      <span>{status}</span>
    </span>
  );
}

function SectionTitle({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <div className="text-sm font-semibold text-slate-100">{title}</div>
        {subtitle ? <div className="mt-1 text-xs text-slate-400">{subtitle}</div> : null}
      </div>
      {action}
    </div>
  );
}

function NotebookSection({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-3">
      <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">{label}</div>
      {children}
    </section>
  );
}

function NotebookCallout({
  label,
  value,
  tone = "slate",
}: {
  label: string;
  value: string;
  tone?: "slate" | "amber" | "red";
}) {
  const toneClasses =
    tone === "amber"
      ? "border-amber-500/30 bg-amber-500/10 text-amber-50"
      : tone === "red"
      ? "border-red-500/30 bg-red-500/10 text-red-100"
      : "border-slate-800 bg-slate-950/70 text-slate-100";

  return (
    <div className={`rounded-2xl border px-4 py-4 pr-32 ${toneClasses}`}>
      <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">{label}</div>
      <div className="mt-2 text-sm leading-7 text-inherit">{value}</div>
    </div>
  );
}

function NotebookSelectableBlock({
  anchor,
  selected,
  commentCount,
  onSelect,
  extraActions,
  children,
}: {
  anchor: NotebookCommentAnchor;
  selected: boolean;
  commentCount: number;
  onSelect: (anchor: NotebookCommentAnchor) => void;
  extraActions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(anchor)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect(anchor);
        }
      }}
      className={`group relative cursor-pointer rounded-3xl transition ${
        selected ? "ring-1 ring-sky-500/50 ring-offset-2 ring-offset-slate-950/80" : ""
      }`}
    >
      <div className="absolute right-3 top-3 z-10 flex items-center gap-2">
        {extraActions}
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onSelect(anchor);
          }}
          className={`rounded-full border px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] transition ${
            selected
              ? "border-sky-400/40 bg-sky-500/15 text-sky-100"
              : "border-slate-700 bg-slate-950/85 text-slate-400 group-hover:border-slate-600 group-hover:text-slate-200"
          }`}
        >
          提问{commentCount > 0 ? ` · ${commentCount}` : ""}
        </button>
      </div>
      {children}
    </div>
  );
}

function NotebookHighlightToggleButton({
  highlight,
  onToggle,
}: {
  highlight: NotebookHighlight | null;
  onToggle: () => void | Promise<void>;
}) {
  return (
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation();
        void onToggle();
      }}
      className={`rounded-full border px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] transition ${
        highlight
          ? "border-amber-400/40 bg-amber-500/15 text-amber-100"
          : "border-slate-700 bg-slate-950/85 text-slate-400 hover:border-slate-600 hover:text-slate-200"
      }`}
      title={highlight ? "从回顾集中移除" : "加入回顾集"}
    >
      {highlight ? "已收录" : "收录"}
    </button>
  );
}

function ProcessingFlowCard({
  steps,
}: {
  steps: Array<{
    step: VideoProcessStep;
    label: string;
    description: string;
    status: string;
    progress: number;
    error: string | null;
    meta: string | null;
  }>;
}) {
  const failedStep = steps.find((step) => step.status === "failed");

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-3">
      <SectionTitle
        title="Processing Flow"
        subtitle="横向查看处理链当前状态、进度和失败点。"
      />
      <div className="mt-3 overflow-x-auto pb-1">
        <div className="flex min-w-max items-stretch gap-2.5">
          {steps.map((item, index) => (
            <div key={item.step} className="flex items-stretch gap-2.5">
              {index > 0 ? (
                <div className="flex items-center gap-1.5 px-1">
                  <div
                    className={`h-px w-6 ${
                      item.status === "ready" || item.status === "running" || item.status === "queued"
                        ? "bg-slate-500"
                        : "bg-slate-800"
                    }`}
                  />
                  <div
                    className={`h-2 w-2 rotate-45 border-r border-t ${
                      item.status === "ready" || item.status === "running" || item.status === "queued"
                        ? "border-slate-500"
                        : "border-slate-800"
                    }`}
                  />
                </div>
              ) : null}
              <div className={`w-[172px] rounded-2xl border px-3 py-3 ${statusTone(item.status)}`}>
                <div className="flex items-start gap-2.5">
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-current/40 bg-slate-950/60 text-xs font-semibold text-slate-100">
                    {index + 1}
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] uppercase tracking-[0.18em] text-slate-400">{item.label}</div>
                    <div className="mt-0.5 text-[13px] font-medium leading-5 text-slate-100">{item.description}</div>
                    <div className="mt-0.5 text-[11px] text-slate-300">
                      {formatStepStatus(item.status)}
                      {item.status === "running" || item.status === "queued"
                        ? ` · ${formatProgress(item.progress)}`
                        : null}
                    </div>
                  </div>
                </div>
                <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-900/70">
                  <div
                    className={`h-full rounded-full transition-[width] duration-300 ${progressTone(item.status)}`}
                    style={{ width: `${Math.max(item.status === "queued" ? 6 : 0, Math.round(item.progress * 100))}%` }}
                  />
                </div>
                <div className="mt-2 min-h-[32px] text-[11px] leading-5 text-slate-300">
                  {item.error ?? item.meta ?? item.description}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
      {failedStep?.error ? (
        <div className="mt-3 rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-200">
          {failedStep.label} failed: {failedStep.error}
        </div>
      ) : null}
    </div>
  );
}

export function VideoSummaryPage() {
  const {
    videos,
    notebookHighlights,
    activeVideoId,
    workspace,
    activeChapterId,
    loadingVideos,
    highlightsLoading,
    workspaceLoading,
    uploadInFlight,
    runningStep,
    runningProgress,
    runningJobId,
    error,
    loadVideos,
    selectVideo,
    uploadVideoFile,
    deleteActiveVideo,
    runProcess,
    runAll,
    cancelRunningProcess,
    askNotebookQuestion,
    saveHighlight,
    removeHighlight,
    refreshNotebookHighlights,
    setActiveChapterId,
    setPlayerTime,
    clearError,
  } = useVideoSummaryStore();

  const [symbols, setSymbols] = useState<SymbolMeta[]>([]);
  const [transcriptionLanguage, setTranscriptionLanguage] = useState("auto");
  const [summaryMode, setSummaryMode] = useState<(typeof SUMMARY_MODE_OPTIONS)[number]["value"]>("deepseek-v4-flash");
  const [uploadForm, setUploadForm] = useState({
    title: "",
    instructor: "",
    courseName: "",
    language: "auto",
    market: "",
    symbolName: "",
    timeframe: "",
    durationSeconds: "",
    symbolId: "",
    file: null as File | null,
  });
  const [commentDrawerOpen, setCommentDrawerOpen] = useState(false);
  const [activeCommentAnchor, setActiveCommentAnchor] = useState<NotebookCommentAnchor | null>(null);
  const [focusedAnchorId, setFocusedAnchorId] = useState<string | null>(null);
  const [reviewCollectionOpen, setReviewCollectionOpen] = useState(false);
  const [selectedReviewHighlightId, setSelectedReviewHighlightId] = useState<number | null>(null);
  const [commentQuestion, setCommentQuestion] = useState("");
  const [commentSubmitting, setCommentSubmitting] = useState(false);
  const [commentError, setCommentError] = useState<string | null>(null);

  const videoRef = useRef<HTMLVideoElement>(null);
  const chapterListRef = useRef<HTMLDivElement>(null);
  const chapterButtonRefs = useRef<Record<number, HTMLButtonElement | null>>({});

  useEffect(() => {
    void Promise.all([loadVideos(), refreshNotebookHighlights()]);
    listSymbols().then(setSymbols).catch(console.error);
  }, [loadVideos, refreshNotebookHighlights]);

  const activeVideo = workspace?.video ?? videos.find((video) => video.id === activeVideoId) ?? null;
  const videoBlueprint = isRecord(activeVideo?.summary_blueprint_json) ? activeVideo.summary_blueprint_json : null;
  const videoThesis =
    typeof videoBlueprint?.video_thesis === "string" ? videoBlueprint.video_thesis : null;
  const teachingArc = Array.isArray(videoBlueprint?.teaching_arc)
    ? videoBlueprint.teaching_arc.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
  const activeChapter =
    workspace?.chapters.find((chapter) => chapter.id === activeChapterId) ??
    workspace?.chapters[0] ??
    null;
  const activeChapterAssets = activeChapter?.assets ?? [];
  const coverAsset =
    activeChapterAssets.find((asset) => asset.asset_role === "hero_chart") ??
    activeChapterAssets.find((asset) => asset.asset_role === "cover_chart") ??
    activeChapterAssets[0] ??
    null;
  const selectedSymbol = symbols.find((symbol) => symbol.id === activeVideo?.symbol_id) ?? null;
  const chapters = workspace?.chapters ?? [];
  const activeChapterThreads = activeChapter?.comment_threads ?? [];
  const highlightByAnchorId = useMemo(
    () => new Map(notebookHighlights.map((highlight) => [highlight.anchor_id, highlight])),
    [notebookHighlights]
  );
  const runningJob =
    (runningJobId ? workspace?.jobs.find((job) => job.id === runningJobId) : null) ?? null;
  const isStopping = runningJob?.status === "cancelling";
  const stopButtonLabel = !runningStep
    ? "Stop"
    : !runningJobId
    ? `Waiting for ${runningStep}...`
    : isStopping
    ? `Stopping ${runningStep}...`
    : `Stop ${runningStep}`;
  const flowSteps = useMemo(() => {
    const jobs = workspace?.jobs ?? [];

    return PROCESS_FLOW_STEPS.map((item) => {
      const latestJob = findLatestJobForStep(jobs, item.step);
      let status = "pending";
      let progress = 0;

      if (item.step === "transcribe") {
        status = activeVideo?.transcript_status ?? "pending";
      } else if (item.step === "summarize") {
        status = activeVideo?.summary_status ?? "pending";
      }

      if (latestJob?.status === "failed") {
        status = "failed";
      } else if (latestJob?.status === "cancelled") {
        status = "cancelled";
      } else if (
        latestJob?.status === "cancelling" ||
        latestJob?.status === "running" ||
        latestJob?.status === "queued"
      ) {
        status = latestJob.status;
      } else if (latestJob?.status === "succeeded" && !["failed", "cancelled"].includes(status)) {
        status = "ready";
      }

      if (status === "ready" || status === "succeeded") {
        progress = 1;
      } else if (latestJob?.progress != null) {
        progress = Math.max(0, Math.min(1, latestJob.progress));
      }

      if (runningStep === item.step && runningProgress != null) {
        status = runningJob?.status === "cancelling" ? "cancelling" : "running";
        progress = Math.max(0, Math.min(1, runningProgress));
      }

      return {
        ...item,
        status,
        progress,
        error: latestJob?.error_message ?? null,
        meta:
          latestJob && latestJob.status !== "failed"
            ? latestJob.status_message ?? `${latestJob.job_type} · ${formatProgress(latestJob.progress)}`
            : null,
      };
    });
  }, [activeVideo, runningJob?.status, runningProgress, runningStep, workspace?.jobs]);

  const selectedAnchorThreads =
    activeCommentAnchor && activeChapter
      ? activeChapterThreads.filter((thread) => isThreadForAnchor(thread, activeCommentAnchor))
      : [];

  useEffect(() => {
    if (!activeChapter) {
      setActiveCommentAnchor(null);
      setFocusedAnchorId(null);
      setCommentDrawerOpen(false);
      setCommentQuestion("");
      setCommentError(null);
      return;
    }
    if (activeCommentAnchor && activeCommentAnchor.chapterId !== activeChapter.id) {
      setActiveCommentAnchor(null);
      setCommentDrawerOpen(false);
      setCommentQuestion("");
      setCommentError(null);
    }
    if (focusedAnchorId && !focusedAnchorId.startsWith(`${activeChapter.id}:`)) {
      setFocusedAnchorId(null);
    }
  }, [activeChapter?.id, activeCommentAnchor, focusedAnchorId]);

  useEffect(() => {
    if (notebookHighlights.length === 0) {
      setSelectedReviewHighlightId(null);
      return;
    }

    if (selectedReviewHighlightId == null) {
      setSelectedReviewHighlightId(notebookHighlights[0].id);
      return;
    }

    if (!notebookHighlights.some((highlight) => highlight.id === selectedReviewHighlightId)) {
      setSelectedReviewHighlightId(notebookHighlights[0].id);
    }
  }, [notebookHighlights, selectedReviewHighlightId]);

  const activeHighlightAnchorId =
    activeVideoId && activeChapter ? focusedAnchorId : null;

  useEffect(() => {
    if (!reviewCollectionOpen || !activeHighlightAnchorId) return;
    const matchedHighlight = notebookHighlights.find((highlight) => highlight.anchor_id === activeHighlightAnchorId);
    if (matchedHighlight) {
      setSelectedReviewHighlightId(matchedHighlight.id);
    }
  }, [activeHighlightAnchorId, notebookHighlights, reviewCollectionOpen]);

  const handleSelectCommentAnchor = (anchor: NotebookCommentAnchor) => {
    setActiveCommentAnchor(anchor);
    setFocusedAnchorId(buildCommentAnchorId(anchor));
    setCommentDrawerOpen(true);
    setCommentError(null);
  };

  const handleToggleAnchorHighlight = async (anchor: NotebookCommentAnchor) => {
    const anchorId = buildCommentAnchorId(anchor);
    const existingHighlight = highlightByAnchorId.get(anchorId) ?? null;
    if (existingHighlight) {
      await removeHighlight(existingHighlight.id);
      return;
    }
    await saveHighlight({
      chapter_id: anchor.chapterId,
      claim_id: anchor.claimId,
      block_key: anchor.blockKey,
      block_title: anchor.blockTitle,
      anchor_text: anchor.anchorText,
    });
  };

  const handleOpenHighlight = async (highlight: NotebookHighlight) => {
    const anchor: NotebookCommentAnchor = {
      chapterId: highlight.chapter_id,
      claimId: highlight.claim_id,
      blockKey: highlight.block_key,
      blockTitle: highlight.block_title,
      anchorText: highlight.anchor_text,
    };
    setCommentDrawerOpen(false);
    setCommentQuestion("");
    setCommentError(null);
    if (activeVideoId !== highlight.video_id) {
      await selectVideo(highlight.video_id);
    }
    setActiveChapterId(highlight.chapter_id);
    setActiveCommentAnchor(anchor);
    setFocusedAnchorId(highlight.anchor_id);
  };

  const handleSubmitNotebookQuestion = async () => {
    if (!activeCommentAnchor) {
      setCommentError("先选择一块内容，再提问。");
      return;
    }
    const trimmedQuestion = commentQuestion.trim();
    if (!trimmedQuestion) {
      setCommentError("请输入问题。");
      return;
    }

    setCommentSubmitting(true);
    setCommentError(null);
    try {
      const thread = await askNotebookQuestion({
        chapter_id: activeCommentAnchor.chapterId,
        claim_id: activeCommentAnchor.claimId,
        block_key: activeCommentAnchor.blockKey,
        block_title: activeCommentAnchor.blockTitle,
        anchor_text: activeCommentAnchor.anchorText,
        question: trimmedQuestion,
        model: "deepseek-v4-flash",
      });
      if (thread) {
        setCommentQuestion("");
      } else {
        setCommentError("提问失败，请稍后重试。");
      }
    } catch (error) {
      setCommentError(error instanceof Error ? error.message : "提问失败，请稍后重试。");
    } finally {
      setCommentSubmitting(false);
    }
  };

  useEffect(() => {
    if (!activeChapter || !videoRef.current) return;
    const currentTime = videoRef.current.currentTime;
    if (Math.abs(currentTime - activeChapter.start_seconds) > 0.75) {
      videoRef.current.currentTime = activeChapter.start_seconds;
    }
  }, [activeChapter?.id, activeChapter?.start_seconds]);

  useEffect(() => {
    setTranscriptionLanguage(activeVideo?.language ?? "auto");
  }, [activeVideo?.id]);

  useEffect(() => {
    if (!chapters.length) return;

    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tagName = target?.tagName ?? "";
      const isEditable =
        !!target &&
        (target.isContentEditable ||
          tagName === "INPUT" ||
          tagName === "TEXTAREA" ||
          tagName === "SELECT" ||
          !!target.closest("[contenteditable='true']"));

      if (isEditable || event.metaKey || event.ctrlKey || event.altKey) return;

      const key = event.key.toLowerCase();
      if (!["arrowup", "arrowdown", "j", "k"].includes(key)) return;

      event.preventDefault();

      const collection = chapters;
      const activeId = activeChapterId;
      const currentIndex = Math.max(0, collection.findIndex((item) => item.id === activeId));
      const nextIndex =
        key === "arrowdown" || key === "j"
          ? Math.min(collection.length - 1, currentIndex + 1)
          : Math.max(0, currentIndex - 1);

      if (activeId == null || nextIndex !== currentIndex) {
        setActiveChapterId(collection[nextIndex].id);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [activeChapterId, chapters, setActiveChapterId]);

  useEffect(() => {
    if (!activeChapterId) return;
    const activeButton = chapterButtonRefs.current[activeChapterId];
    if (!activeButton) return;
    activeButton.scrollIntoView({ block: "nearest" });
  }, [activeChapterId]);

  const buildTranscribePayload = () => {
    const payload: Record<string, unknown> = {};
    const currentVideoLanguage = activeVideo?.language ?? null;

    if (transcriptionLanguage === "auto") {
      if (currentVideoLanguage) {
        payload.language = null;
      }
    } else if (transcriptionLanguage !== currentVideoLanguage) {
      payload.language = transcriptionLanguage;
    }

    return Object.keys(payload).length > 0 ? payload : null;
  };

  const buildSummarizePayload = () => {
    switch (summaryMode) {
      case "heuristic":
        return {
          summary_provider: "heuristic",
        };
      case "glm-vision":
        return {
          summary_provider: "zhipu",
          summary_model: "glm-4.7-flash",
          summary_output_language: "zh",
          enable_vision_refinement: true,
          summary_vision_model: "glm-4.6v-flash",
        };
      case "deepseek-v4-flash":
        return {
          summary_provider: "deepseek",
          summary_model: "deepseek-v4-flash",
          summary_output_language: "zh",
        };
      case "deepseek-v4-pro":
        return {
          summary_provider: "deepseek",
          summary_model: "deepseek-v4-pro",
          summary_output_language: "zh",
        };
      case "glm-text":
      default:
        return {
          summary_provider: "zhipu",
          summary_model: "glm-4.7-flash",
          summary_output_language: "zh",
          enable_vision_refinement: false,
        };
    }
  };

  const handleUploadSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!uploadForm.file) return;

    const formData = new FormData();
    formData.append("file", uploadForm.file);
    formData.append("title", uploadForm.title || uploadForm.file.name);
    if (uploadForm.instructor.trim()) formData.append("instructor", uploadForm.instructor.trim());
    if (uploadForm.courseName.trim()) formData.append("course_name", uploadForm.courseName.trim());
    if (uploadForm.language !== "auto") formData.append("language", uploadForm.language);
    if (uploadForm.market.trim()) formData.append("market", uploadForm.market.trim());
    if (uploadForm.symbolName.trim()) formData.append("symbol_name", uploadForm.symbolName.trim());
    if (uploadForm.timeframe.trim()) formData.append("timeframe", uploadForm.timeframe.trim());
    if (uploadForm.durationSeconds.trim()) formData.append("duration_seconds", uploadForm.durationSeconds.trim());
    if (uploadForm.symbolId) formData.append("symbol_id", uploadForm.symbolId);

    await uploadVideoFile(formData);
    setUploadForm({
      title: "",
      instructor: "",
      courseName: "",
      language: uploadForm.language,
      market: "",
      symbolName: "",
      timeframe: "",
      durationSeconds: "",
      symbolId: uploadForm.symbolId,
      file: null,
    });
  };

  const handleRunStep = async (step: VideoProcessStep) => {
    if (step === "transcribe") {
      await runProcess(step, buildTranscribePayload());
      return;
    }
    if (step === "summarize") {
      await runProcess(step, buildSummarizePayload());
      return;
    }
    await runProcess(step, null);
  };

  const frameUrl = resolveApiUrl(coverAsset?.image_url);
  const videoUrl = resolveApiUrl(activeVideo?.stream_url);

  return (
    <div className="relative flex min-h-full bg-slate-950">
      <aside className="flex w-[330px] shrink-0 flex-col border-r border-slate-800 bg-slate-950/80">
        <div className="border-b border-slate-800 bg-gradient-to-b from-slate-900 to-slate-950 px-4 py-4">
          <SectionTitle
            title="Video Workspace"
            subtitle="上传课程视频，跑处理链，然后按章节阅读结构化课程笔记。"
          />
        </div>

        <div className="px-4 py-4 space-y-4">
          <form onSubmit={handleUploadSubmit} className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <SectionTitle title="Upload Video" subtitle="先上传视频，再按需绑定行情品种。支持 mp4 / mov / ts / mts / m2ts。" />
            <div className="space-y-2">
              <label className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Title</label>
              <input
                value={uploadForm.title}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, title: event.target.value }))}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Price Action Lesson 01"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input
                value={uploadForm.instructor}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, instructor: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Instructor"
              />
              <input
                value={uploadForm.courseName}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, courseName: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Course"
              />
            </div>
            <select
              value={uploadForm.language}
              onChange={(event) => setUploadForm((prev) => ({ ...prev, language: event.target.value }))}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
            >
              {TRANSCRIPTION_LANGUAGE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  Upload language: {option.label}
                </option>
              ))}
            </select>
            <div className="grid grid-cols-2 gap-2">
              <input
                value={uploadForm.symbolName}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, symbolName: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Symbol label"
              />
              <input
                value={uploadForm.timeframe}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, timeframe: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="5m / 1h / daily"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input
                value={uploadForm.market}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, market: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Market"
              />
              <input
                value={uploadForm.durationSeconds}
                onChange={(event) => setUploadForm((prev) => ({ ...prev, durationSeconds: event.target.value }))}
                className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                placeholder="Duration (sec)"
              />
            </div>
            <select
              value={uploadForm.symbolId}
              onChange={(event) => setUploadForm((prev) => ({ ...prev, symbolId: event.target.value }))}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
            >
              <option value="">Bind symbol later</option>
              {symbols.map((symbol) => (
                <option key={symbol.id} value={String(symbol.id)}>
                  {symbol.symbol} · {symbol.interval} · {symbol.exchange}
                </option>
              ))}
            </select>
            <label className="flex cursor-pointer flex-col gap-2 rounded-xl border border-dashed border-slate-700 bg-slate-950/80 px-3 py-3 text-sm text-slate-300 transition hover:border-amber-500/60">
              <span>{uploadForm.file ? uploadForm.file.name : "Choose video file"}</span>
              <input
                type="file"
                accept="video/*,.ts,.mts,.m2ts,video/mp2t"
                className="hidden"
                onChange={(event) =>
                  setUploadForm((prev) => ({ ...prev, file: event.target.files?.[0] ?? null }))
                }
              />
            </label>
            <button
              type="submit"
              disabled={!uploadForm.file || uploadInFlight}
              className="w-full rounded-xl bg-amber-500 px-3 py-2 text-sm font-medium text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
            >
              {uploadInFlight ? "Uploading..." : "Upload Video"}
            </button>
          </form>

          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <SectionTitle
              title="Video Library"
              subtitle={loadingVideos ? "Refreshing..." : `${videos.length} videos in workspace`}
            />
            <div className="mt-3 max-h-[28vh] space-y-2 overflow-y-auto pr-1">
              {videos.length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-4 text-sm text-slate-500">
                  No videos yet.
                </div>
              ) : (
                videos.map((video) => (
                  <button
                    key={video.id}
                    onClick={() => void selectVideo(video.id)}
                    className={`w-full rounded-xl border px-3 py-3 text-left transition ${
                      activeVideoId === video.id
                        ? "border-amber-500/40 bg-amber-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium text-slate-100">{video.title}</div>
                        <div className="mt-1 text-xs text-slate-400">
                          {video.instructor || "Unknown instructor"} · {formatSeconds(video.duration_seconds)}
                        </div>
                      </div>
                      <span className={`rounded-full border px-2 py-1 text-[10px] ${statusTone(video.summary_status)}`}>
                        {video.summary_status}
                      </span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <SectionTitle
              title="Chapter Outline"
              subtitle={activeVideo ? "目录层只负责快速扫读，右侧按文档形式阅读章节。" : "先选择一个视频。"}
              action={
                <span className="rounded-full border border-slate-700 bg-slate-950/80 px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] text-slate-400">
                  J/K or ↑/↓
                </span>
              }
            />
            <div ref={chapterListRef} className="mt-3 max-h-[32vh] space-y-2 overflow-y-auto pr-1">
              {chapters.length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-4 text-sm text-slate-500">
                  Chapter outline will appear after summary generation.
                </div>
              ) : (
                chapters.map((chapter) => (
                  <button
                    key={chapter.id}
                    ref={(element) => {
                      chapterButtonRefs.current[chapter.id] = element;
                    }}
                    onClick={() => setActiveChapterId(chapter.id)}
                    className={`w-full rounded-xl border px-3 py-3 text-left transition ${
                      activeChapter?.id === chapter.id
                        ? "border-sky-500/40 bg-sky-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium text-slate-100">
                        {chapter.seq_no}. {chapter.title}
                      </span>
                      <span className="text-[11px] text-slate-500">{chapter.points.length} ideas</span>
                    </div>
                    <div className="mt-2 text-sm leading-6 text-slate-300">{buildChapterPreview(chapter)}</div>
                    <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                      <span>
                        {formatSeconds(chapter.start_seconds)} - {formatSeconds(chapter.end_seconds)}
                      </span>
                      <span>·</span>
                      <span>{chapter.assets.length} visuals</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <SectionTitle
              title="Notebook Quality"
              subtitle={activeVideo ? "这里关注最终阅读层的覆盖情况，不再暴露旧 segment 卡片。" : "先选择一个视频。"}
            />
            <div className="mt-3 space-y-2">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-3 text-sm text-slate-300">
                当前已生成 <span className="font-medium text-slate-100">{chapters.length}</span> 个章节，
                每章按“标题 + 导语 + 要点 + 图证 + 结论”的阅读顺序呈现。
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-3 text-sm text-slate-300">
                {activeChapter?.evidence_summary ?? "运行 summarize 后，这里会显示当前章节覆盖了哪些句子证据和视觉证据。"}
              </div>
            </div>
          </div>
        </div>
      </aside>

      <div className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_380px] items-start">
        <section className="relative min-w-0">
          <div className="border-b border-slate-800 bg-slate-900/70 px-6 py-5">
            <div className="mx-auto flex w-full max-w-5xl flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="text-[11px] uppercase tracking-[0.2em] text-slate-500">Notebook Reading</div>
                <div className="mt-2 text-2xl font-semibold text-slate-100">
                  {activeVideo?.title ?? "Video Summary"}
                </div>
                <div className="mt-2 text-sm text-slate-400">
                  {activeVideo
                    ? `${activeVideo.course_name || "No course"} · ${activeVideo.market || "Market not set"}`
                    : "选择一个视频后，笔记会在这里作为主阅读内容展示。"}
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  {activeVideo ? (
                    <>
                      <StatusBadge label="Transcript" status={activeVideo.transcript_status} />
                      <StatusBadge label="Notebook" status={activeVideo.summary_status} />
                    </>
                  ) : null}
                  {activeChapter ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-950/80 px-2 py-1 text-[11px] text-slate-300">
                      Chapter {activeChapter.seq_no} of {chapters.length}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setReviewCollectionOpen((prev) => !prev)}
                    className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-[11px] transition ${
                      reviewCollectionOpen
                        ? "border-amber-400/40 bg-amber-500/15 text-amber-100"
                        : "border-slate-700 bg-slate-950/80 text-slate-300 hover:border-slate-600"
                    }`}
                  >
                    <span className="uppercase tracking-[0.16em] text-slate-500">Review Collection</span>
                    <span>{reviewCollectionOpen ? "收起" : "展开"}</span>
                    <span className="rounded-full border border-current/20 px-2 py-0.5 text-[10px]">
                      {highlightsLoading ? "..." : notebookHighlights.length}
                    </span>
                  </button>
                </div>
              </div>
              {activeChapter ? (
                <div className="rounded-2xl border border-slate-800 bg-slate-950/80 px-4 py-3 text-sm leading-6 text-slate-300 md:max-w-[360px]">
                  <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Current Focus</div>
                  <div className="mt-2 font-medium text-slate-100">{activeChapter.title}</div>
                  <div className="mt-1">{buildChapterPreview(activeChapter)}</div>
                </div>
              ) : null}
            </div>

            {error ? (
              <div className="mx-auto mt-4 flex w-full max-w-5xl items-start justify-between gap-3 rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
                <span>{error}</span>
                <button className="text-xs text-red-100 underline" onClick={clearError}>
                  Dismiss
                </button>
              </div>
            ) : null}
          </div>

          <div className="px-6 py-6">
            <div className="mx-auto w-full max-w-5xl">
              {activeChapter ? (
                <ChapterDetailCard
                  chapter={activeChapter}
                  activeAnchor={activeCommentAnchor}
                  focusedAnchorId={focusedAnchorId}
                  highlightByAnchorId={highlightByAnchorId}
                  onToggleHighlight={handleToggleAnchorHighlight}
                  onSelectAnchor={handleSelectCommentAnchor}
                />
              ) : (
                <div className="rounded-3xl border border-slate-800 bg-slate-900/70 px-6 py-8 text-center text-sm text-slate-500">
                  Run the summarize step to generate chapter-first notes.
                </div>
              )}
            </div>
          </div>

          <NotebookHighlightWorkspace
            open={reviewCollectionOpen}
            onToggle={() => setReviewCollectionOpen((prev) => !prev)}
            highlights={notebookHighlights}
            loading={highlightsLoading}
            activeAnchorId={activeHighlightAnchorId}
            selectedHighlightId={selectedReviewHighlightId}
            onSelectHighlight={(highlightId) => setSelectedReviewHighlightId(highlightId)}
            onOpenHighlight={async (highlight) => {
              setReviewCollectionOpen(false);
              await handleOpenHighlight(highlight);
            }}
            onRemoveHighlight={(highlightId) => {
              void removeHighlight(highlightId);
            }}
          />
        </section>

        <aside className="border-l border-slate-800 bg-slate-950/60">
          <div className="sticky top-0 max-h-screen space-y-4 overflow-y-auto px-4 py-4">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              <SectionTitle
                title="Workspace Controls"
                subtitle="把运行控制和设置收进侧栏，主阅读区只留给笔记。"
              />
              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  onClick={() => void runAll(buildTranscribePayload(), buildSummarizePayload())}
                  disabled={!activeVideo || !!runningStep}
                  className="rounded-xl bg-amber-500 px-3 py-2 text-sm font-medium text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500"
                >
                  {runningStep
                    ? `${isStopping ? "Stopping" : "Running"} ${runningStep} ${formatProgress(runningProgress)}...`
                    : "Run All"}
                </button>
                {(["transcribe", "summarize"] as VideoProcessStep[]).map((step) => (
                  <button
                    key={step}
                    onClick={() => void handleRunStep(step)}
                    disabled={!activeVideo || !!runningStep}
                    className="rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 transition hover:border-slate-500 hover:bg-slate-800 disabled:cursor-not-allowed disabled:border-slate-800 disabled:text-slate-500"
                  >
                    {step}
                  </button>
                ))}
                <button
                  onClick={() => void cancelRunningProcess()}
                  disabled={!activeVideo || !runningStep || isStopping}
                  className="rounded-xl border border-orange-500/30 bg-orange-500/10 px-3 py-2 text-sm text-orange-200 transition hover:bg-orange-500/20 disabled:cursor-not-allowed disabled:border-slate-800 disabled:bg-slate-900 disabled:text-slate-500"
                >
                  {stopButtonLabel}
                </button>
                <button
                  onClick={() => {
                    if (!activeVideo) return;
                    if (window.confirm(`Delete video "${activeVideo.title}"?`)) {
                      void deleteActiveVideo();
                    }
                  }}
                  disabled={!activeVideo}
                  className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-200 transition hover:bg-red-500/20 disabled:cursor-not-allowed disabled:border-slate-800 disabled:bg-slate-900 disabled:text-slate-500"
                >
                  Delete
                </button>
              </div>

              <div className="mt-4 grid gap-3">
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-3">
                  <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Transcribe Settings</div>
                  <select
                    value={transcriptionLanguage}
                    onChange={(event) => setTranscriptionLanguage(event.target.value)}
                    className="mt-3 w-full rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                  >
                    {TRANSCRIPTION_LANGUAGE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        Transcribe with: {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-3">
                  <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Summarize Settings</div>
                  <select
                    value={summaryMode}
                    onChange={(event) =>
                      setSummaryMode(event.target.value as (typeof SUMMARY_MODE_OPTIONS)[number]["value"])
                    }
                    className="mt-3 w-full rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2 text-sm text-slate-100 outline-none transition focus:border-amber-500"
                  >
                    {SUMMARY_MODE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                  <div className="mt-3 rounded-xl border border-slate-800 bg-slate-950/80 px-3 py-2 text-xs leading-5 text-slate-400">
                    {SUMMARY_MODE_OPTIONS.find((option) => option.value === summaryMode)?.description}
                  </div>
                </div>
              </div>
            </div>

            <ProcessingFlowCard steps={flowSteps} />

            {activeVideo ? (
              <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                <SectionTitle
                  title="Notebook Overview"
                  subtitle="视频级主线和阅读路径放在侧栏，避免占住主笔记区。"
                />
                <div className="mt-3 space-y-3">
                  <div className="rounded-xl border border-slate-800 bg-slate-950/80 px-4 py-4 text-sm leading-7 text-slate-200">
                    {videoThesis ?? "运行 summarize 后，这里会显示整节课的主线。"}
                  </div>
                  {teachingArc.length > 0 ? (
                    <div className="rounded-xl border border-slate-800 bg-slate-950/80 px-4 py-4">
                      <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Reading Path</div>
                      <div className="mt-3 space-y-2.5">
                        {teachingArc.map((item, index) => (
                          <div key={`${index}-${item}`} className="flex gap-3 text-sm leading-6 text-slate-300">
                            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-700 bg-slate-900 text-[11px] text-slate-200">
                              {index + 1}
                            </span>
                            <span>{item}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              </div>
            ) : null}

            <div className="flex h-[320px] flex-col overflow-hidden rounded-3xl border border-slate-800 bg-slate-900/70">
              <div className="border-b border-slate-800 px-4 py-3">
                <SectionTitle
                  title="Video Player"
                  subtitle={
                    activeChapter
                      ? `Chapter window: ${formatSeconds(activeChapter.start_seconds)} - ${formatSeconds(activeChapter.end_seconds)}`
                      : "选择一个章节后，播放器会自动跳转到对应时间。"
                  }
                />
              </div>
              <div className="min-h-0 flex-1 bg-slate-950">
                {videoUrl ? (
                  <video
                    ref={videoRef}
                    className="h-full w-full bg-black object-contain"
                    controls
                    src={videoUrl}
                    onTimeUpdate={(event) => setPlayerTime(event.currentTarget.currentTime)}
                  />
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-slate-500">
                    Select or upload a video to start.
                  </div>
                )}
              </div>
            </div>

            <div className="flex h-[320px] flex-col overflow-hidden rounded-3xl border border-slate-800 bg-slate-900/70">
              <div className="border-b border-slate-800 px-4 py-3">
                <SectionTitle
                  title="Hero Chart"
                  subtitle={
                    coverAsset?.frame_time_seconds != null
                      ? `${formatSeconds(coverAsset.frame_time_seconds)} · 章节主图`
                      : "章节主图会在 notebook 生成时自动选出。"
                  }
                />
              </div>
              <div className="min-h-0 flex-1 bg-slate-950 p-4">
                {frameUrl ? (
                  <div className="h-full overflow-auto rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
                    <img
                      src={frameUrl}
                      alt={coverAsset?.caption ?? "chapter visual"}
                      className="block max-h-full w-full rounded-2xl object-contain"
                    />
                    {coverAsset?.caption ? (
                      <div className="mt-3 text-sm leading-6 text-slate-300">{coverAsset.caption}</div>
                    ) : null}
                  </div>
                ) : (
                  <div className="text-sm text-slate-500">Run the notebook step to generate chapter visuals.</div>
                )}
              </div>
            </div>

            <div className="flex h-[260px] flex-col overflow-hidden rounded-3xl border border-slate-800 bg-slate-900/70">
              <div className="border-b border-slate-800 px-4 py-3">
                <SectionTitle
                  title="Linked Chart"
                  subtitle={
                    selectedSymbol
                      ? `${selectedSymbol.symbol} · ${selectedSymbol.interval} · ${selectedSymbol.exchange}`
                      : "如果上传时绑定了行情品种，这里会展示对应K线。"
                  }
                />
              </div>
              <div className="min-h-0 flex-1 bg-slate-950">
                {selectedSymbol ? (
                  <ChartContainer
                    symbolId={selectedSymbol.id}
                    baseInterval={selectedSymbol.interval}
                    timeframe={activeVideo?.timeframe ?? selectedSymbol.interval}
                    startDate={selectedSymbol.start_date}
                    endDate={selectedSymbol.end_date}
                    viewRangePreset="all"
                    timeWindowFilter={DEFAULT_TIME_WINDOW_FILTER}
                  />
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-slate-500">
                    Bind a symbol during upload to enable chart replay.
                  </div>
                )}
              </div>
            </div>
          </div>
        </aside>
      </div>

      <NotebookCommentDrawer
        open={commentDrawerOpen}
        onToggle={() => setCommentDrawerOpen((value) => !value)}
        anchor={activeCommentAnchor}
        threads={selectedAnchorThreads}
        question={commentQuestion}
        onQuestionChange={setCommentQuestion}
        onSubmit={handleSubmitNotebookQuestion}
        submitting={commentSubmitting}
        error={commentError}
        totalThreadCount={activeChapterThreads.length}
      />

      {workspaceLoading ? (
        <div className="pointer-events-none absolute inset-x-[330px] top-[73px] z-10 flex justify-center">
          <div className="rounded-full border border-slate-700 bg-slate-900/90 px-4 py-2 text-xs text-slate-300 shadow-lg">
            Refreshing workspace...
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ChapterDetailCard({
  chapter,
  activeAnchor,
  focusedAnchorId,
  highlightByAnchorId,
  onToggleHighlight,
  onSelectAnchor,
}: {
  chapter: VideoChapter;
  activeAnchor: NotebookCommentAnchor | null;
  focusedAnchorId: string | null;
  highlightByAnchorId: Map<string, NotebookHighlight>;
  onToggleHighlight: (anchor: NotebookCommentAnchor) => void | Promise<void>;
  onSelectAnchor: (anchor: NotebookCommentAnchor) => void;
}) {
  const outline = chapter.outline_json ?? {};
  const summary = compactText(chapter.summary) ?? "本章摘要尚未生成。";
  const theme = compactText(chapter.theme);
  const roleInVideo = compactText(chapter.role_in_video);
  const whyItMatters = compactText(chapter.why_it_matters);
  const coreTakeaway = compactText(chapter.core_takeaway);
  const tradingRule =
    typeof outline.trading_rule === "string" ? compactText(outline.trading_rule) : null;
  const riskWarning =
    typeof outline.risk_warning === "string" ? compactText(outline.risk_warning) : null;
  const chapterBars = formatReferencedBars(outline.bar_numbers);
  const heroAsset =
    chapter.assets.find((asset) => asset.asset_role === "hero_chart") ??
    chapter.assets.find((asset) => asset.asset_role === "cover_chart") ??
    chapter.assets[0] ??
    null;
  const commentThreads = chapter.comment_threads ?? [];
  const blockRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const assetsByPointId = new Map<number, ChapterAsset[]>();
  const looseAssets: ChapterAsset[] = [];

  for (const asset of chapter.assets) {
    if (asset.id === heroAsset?.id) continue;
    if (asset.point_id != null) {
      const bucket = assetsByPointId.get(asset.point_id) ?? [];
      bucket.push(asset);
      assetsByPointId.set(asset.point_id, bucket);
    } else {
      looseAssets.push(asset);
    }
  }

  const chapterMeta = [
    `${formatSeconds(chapter.start_seconds)} - ${formatSeconds(chapter.end_seconds)}`,
    `${chapter.points.length} ideas`,
    `${chapter.assets.length} visuals`,
  ];
  const evidenceMeta = [
    chapterBars ? `Bars ${chapterBars}` : null,
    chapter.sentence_ids.length > 0 ? `${chapter.sentence_ids.length} 句文本证据` : null,
    chapter.visual_span_ids.length > 0 ? `${chapter.visual_span_ids.length} 个视觉证据` : null,
  ].filter((item): item is string => Boolean(item));
  const summaryAnchor: NotebookCommentAnchor = {
    chapterId: chapter.id,
    claimId: null,
    blockKey: "chapter_summary",
    blockTitle: `${chapter.title} · 章节总结`,
    anchorText: [summary, roleInVideo, whyItMatters].filter(Boolean).join("\n"),
  };
  const coreTakeawayAnchor =
    coreTakeaway
      ? {
          chapterId: chapter.id,
          claimId: null,
          blockKey: "core_takeaway",
          blockTitle: `${chapter.title} · 核心结论`,
          anchorText: coreTakeaway,
        }
      : null;
  const tradingRuleAnchor =
    tradingRule
      ? {
          chapterId: chapter.id,
          claimId: null,
          blockKey: "trading_rule",
          blockTitle: `${chapter.title} · 执行提示`,
          anchorText: tradingRule,
        }
      : null;
  const riskWarningAnchor =
    riskWarning
      ? {
          chapterId: chapter.id,
          claimId: null,
          blockKey: "risk_warning",
          blockTitle: `${chapter.title} · 风险提示`,
          anchorText: riskWarning,
        }
      : null;
  const summaryHighlight = highlightByAnchorId.get(buildCommentAnchorId(summaryAnchor)) ?? null;
  const coreTakeawayHighlight =
    coreTakeawayAnchor ? highlightByAnchorId.get(buildCommentAnchorId(coreTakeawayAnchor)) ?? null : null;
  const tradingRuleHighlight =
    tradingRuleAnchor ? highlightByAnchorId.get(buildCommentAnchorId(tradingRuleAnchor)) ?? null : null;
  const riskWarningHighlight =
    riskWarningAnchor ? highlightByAnchorId.get(buildCommentAnchorId(riskWarningAnchor)) ?? null : null;

  useEffect(() => {
    if (focusedAnchorId == null) return;
    const target = blockRefs.current[focusedAnchorId];
    if (!target) return;
    target.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focusedAnchorId]);

  return (
    <article className="space-y-5 rounded-3xl border border-slate-800 bg-slate-900/70 p-4">
      <header className="rounded-3xl border border-slate-800 bg-gradient-to-br from-slate-950 via-slate-900 to-slate-950 px-4 py-5">
        <div className="text-[11px] uppercase tracking-[0.2em] text-slate-500">Chapter {chapter.seq_no}</div>
        <h2 className="mt-2 text-xl font-semibold leading-8 text-slate-50">{chapter.title}</h2>
        <div className="mt-3 text-sm leading-7 text-slate-300">{theme ?? buildChapterPreview(chapter)}</div>
        <div className="mt-4 flex flex-wrap gap-2 text-[11px] text-slate-400">
          {chapterMeta.map((item) => (
            <span key={item} className="rounded-full border border-slate-700 bg-slate-950/80 px-2.5 py-1">
              {item}
            </span>
          ))}
        </div>
      </header>

      <NotebookSection label="Chapter Summary">
        <div
          ref={(element) => {
            blockRefs.current[buildCommentAnchorId(summaryAnchor)] = element;
          }}
        >
          <NotebookSelectableBlock
            anchor={summaryAnchor}
            selected={
              (activeAnchor ? buildCommentAnchorId(activeAnchor) === buildCommentAnchorId(summaryAnchor) : false) ||
              focusedAnchorId === buildCommentAnchorId(summaryAnchor)
            }
            commentCount={countThreadsForAnchor(commentThreads, summaryAnchor)}
            onSelect={onSelectAnchor}
            extraActions={
              <NotebookHighlightToggleButton
                highlight={summaryHighlight}
                onToggle={() => onToggleHighlight(summaryAnchor)}
              />
            }
          >
            <div className="rounded-3xl border border-slate-800 bg-slate-950/70 px-4 py-4">
              <div className="space-y-3 pr-32 text-sm leading-7 text-slate-200">
                <p>{summary}</p>
                {roleInVideo ? (
                  <p>
                    <span className="font-medium text-slate-100">这一章在整节课里的作用：</span> {roleInVideo}
                  </p>
                ) : null}
                {whyItMatters ? (
                  <p>
                    <span className="font-medium text-slate-100">为什么值得记住：</span> {whyItMatters}
                  </p>
                ) : null}
              </div>
            </div>
          </NotebookSelectableBlock>
        </div>
      </NotebookSection>

      {heroAsset ? (
        <NotebookSection label="Chapter Chart">
          <NotebookAssetFigure asset={heroAsset} />
        </NotebookSection>
      ) : null}

      <NotebookSection label="Key Ideas">
        {chapter.points.length === 0 ? (
          <div className="rounded-3xl border border-dashed border-slate-700 bg-slate-950/70 px-4 py-4 text-sm text-slate-500">
            当前章节还没有稳定的结构化要点。
          </div>
        ) : (
          <div className="space-y-3">
            {chapter.points.map((point, index) => {
              const pointBars = formatReferencedBars(point.bar_numbers_json);
              const pointAssets = assetsByPointId.get(point.id) ?? [];
              const pointAnchor: NotebookCommentAnchor = {
                chapterId: chapter.id,
                claimId: point.id,
                blockKey: "claim",
                blockTitle: point.point_title,
                anchorText: point.point_body,
              };
              const pointAnchorId = buildCommentAnchorId(pointAnchor);
              const savedHighlight = highlightByAnchorId.get(pointAnchorId) ?? null;

              return (
                <div
                  key={point.id}
                  ref={(element) => {
                    blockRefs.current[pointAnchorId] = element;
                  }}
                >
                  <NotebookSelectableBlock
                    anchor={pointAnchor}
                    selected={
                      (activeAnchor ? buildCommentAnchorId(activeAnchor) === pointAnchorId : false) ||
                      focusedAnchorId === pointAnchorId
                    }
                    commentCount={countThreadsForAnchor(commentThreads, pointAnchor)}
                    onSelect={onSelectAnchor}
                    extraActions={
                      <NotebookHighlightToggleButton
                        highlight={savedHighlight}
                        onToggle={() => onToggleHighlight(pointAnchor)}
                      />
                    }
                  >
                    <div className="rounded-3xl border border-slate-800 bg-slate-950/70 px-4 py-4">
                      <div className="flex items-start gap-3">
                        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-slate-700 bg-slate-900 text-xs font-medium text-slate-200">
                          {index + 1}
                        </div>
                        <div className="min-w-0 flex-1 pr-32">
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="text-sm font-semibold text-slate-100">{point.point_title}</h3>
                            <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] uppercase tracking-[0.16em] text-slate-400">
                              {formatPointType(point.point_type)}
                            </span>
                            {pointBars ? (
                              <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-200">
                                Bars {pointBars}
                              </span>
                            ) : null}
                            {savedHighlight?.has_comment_thread ? (
                              <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] text-sky-200">
                                有提问
                              </span>
                            ) : null}
                          </div>
                          <p className="mt-2 text-sm leading-7 text-slate-300">{point.point_body}</p>
                          {pointAssets.length > 0 ? (
                            <div className="mt-4 space-y-3">
                              {pointAssets.map((asset) => (
                                <NotebookAssetFigure key={asset.id} asset={asset} compact />
                              ))}
                            </div>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  </NotebookSelectableBlock>
                </div>
              );
            })}
          </div>
        )}
      </NotebookSection>

      {looseAssets.length > 0 ? (
        <NotebookSection label="Related Visuals">
          <div className="space-y-3">
            {looseAssets.map((asset) => (
              <NotebookAssetFigure key={asset.id} asset={asset} compact />
            ))}
          </div>
        </NotebookSection>
      ) : null}

      <div className="grid gap-3">
        {coreTakeaway && coreTakeawayAnchor ? (
          <div
            ref={(element) => {
              blockRefs.current[buildCommentAnchorId(coreTakeawayAnchor)] = element;
            }}
          >
            <NotebookSelectableBlock
              anchor={coreTakeawayAnchor}
              selected={
                (activeAnchor ? buildCommentAnchorId(activeAnchor) === buildCommentAnchorId(coreTakeawayAnchor) : false) ||
                focusedAnchorId === buildCommentAnchorId(coreTakeawayAnchor)
              }
              commentCount={countThreadsForAnchor(commentThreads, coreTakeawayAnchor)}
              onSelect={onSelectAnchor}
              extraActions={
                <NotebookHighlightToggleButton
                  highlight={coreTakeawayHighlight}
                  onToggle={() => onToggleHighlight(coreTakeawayAnchor)}
                />
              }
            >
              <NotebookCallout label="Core Takeaway" value={coreTakeaway} tone="amber" />
            </NotebookSelectableBlock>
          </div>
        ) : null}
        {tradingRule && tradingRuleAnchor ? (
          <div
            ref={(element) => {
              blockRefs.current[buildCommentAnchorId(tradingRuleAnchor)] = element;
            }}
          >
            <NotebookSelectableBlock
              anchor={tradingRuleAnchor}
              selected={
                (activeAnchor ? buildCommentAnchorId(activeAnchor) === buildCommentAnchorId(tradingRuleAnchor) : false) ||
                focusedAnchorId === buildCommentAnchorId(tradingRuleAnchor)
              }
              commentCount={countThreadsForAnchor(commentThreads, tradingRuleAnchor)}
              onSelect={onSelectAnchor}
              extraActions={
                <NotebookHighlightToggleButton
                  highlight={tradingRuleHighlight}
                  onToggle={() => onToggleHighlight(tradingRuleAnchor)}
                />
              }
            >
              <NotebookCallout label="Execution Note" value={tradingRule} />
            </NotebookSelectableBlock>
          </div>
        ) : null}
        {riskWarning && riskWarningAnchor ? (
          <div
            ref={(element) => {
              blockRefs.current[buildCommentAnchorId(riskWarningAnchor)] = element;
            }}
          >
            <NotebookSelectableBlock
              anchor={riskWarningAnchor}
              selected={
                (activeAnchor ? buildCommentAnchorId(activeAnchor) === buildCommentAnchorId(riskWarningAnchor) : false) ||
                focusedAnchorId === buildCommentAnchorId(riskWarningAnchor)
              }
              commentCount={countThreadsForAnchor(commentThreads, riskWarningAnchor)}
              onSelect={onSelectAnchor}
              extraActions={
                <NotebookHighlightToggleButton
                  highlight={riskWarningHighlight}
                  onToggle={() => onToggleHighlight(riskWarningAnchor)}
                />
              }
            >
              <NotebookCallout label="Risk Note" value={riskWarning} tone="red" />
            </NotebookSelectableBlock>
          </div>
        ) : null}
      </div>

      <details className="rounded-3xl border border-slate-800 bg-slate-950/70 px-4 py-4">
        <summary className="cursor-pointer text-sm font-medium text-slate-200">
          Evidence & Provenance
        </summary>
        <div className="mt-4 space-y-3 text-sm leading-7 text-slate-300">
          {chapter.evidence_summary ? <p>{chapter.evidence_summary}</p> : null}
          {evidenceMeta.length > 0 ? (
            <div className="flex flex-wrap gap-2 text-[11px]">
              {evidenceMeta.map((item) => (
                <span key={item} className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 text-slate-300">
                  {item}
                </span>
              ))}
            </div>
          ) : (
            <div className="text-slate-500">当前章节还没有聚合好的来源摘要。</div>
          )}
        </div>
      </details>
    </article>
  );
}

function NotebookAssetFigure({
  asset,
  compact = false,
}: {
  asset: ChapterAsset;
  compact?: boolean;
}) {
  const payload = isRecord(asset.payload_json) ? asset.payload_json : null;
  const selection = isRecord(payload?.selection) ? payload.selection : null;
  const vision = isRecord(payload?.vision_json) ? payload.vision_json : null;
  const contentType =
    formatContentType(
      typeof payload?.content_type === "string"
        ? payload.content_type
        : typeof vision?.content_type === "string"
        ? vision.content_type
        : null
    ) ?? "Visual";
  const sourceSegmentSeqNo =
    typeof payload?.source_segment_seq_no === "number" ? payload.source_segment_seq_no : null;
  const referencedBars = formatReferencedBars(payload?.referenced_bars);
  const selectionReason = typeof selection?.reason === "string" ? selection.reason : null;
  const imageUrl = resolveApiUrl(asset.image_url);
  const showRegion =
    typeof asset.image_x === "number" &&
    typeof asset.image_y === "number" &&
    typeof asset.image_w === "number" &&
    typeof asset.image_h === "number" &&
    asset.asset_role !== "whiteboard";
  const region = showRegion
    ? {
        x: asset.image_x as number,
        y: asset.image_y as number,
        w: asset.image_w as number,
        h: asset.image_h as number,
      }
    : null;

  return (
    <figure className="rounded-3xl border border-slate-800 bg-slate-950/70 px-4 py-4">
      <div className="flex flex-wrap items-center gap-2 text-[11px]">
        <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-sky-200">
          {formatAssetRole(asset.asset_role)}
        </span>
        <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 text-slate-300">
          {contentType}
        </span>
        {sourceSegmentSeqNo ? (
          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 text-slate-400">
            Segment {sourceSegmentSeqNo}
          </span>
        ) : null}
        {referencedBars ? (
          <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-amber-200">
            Bars {referencedBars}
          </span>
        ) : null}
        {typeof asset.frame_time_seconds === "number" ? (
          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 text-slate-300">
            {formatSeconds(asset.frame_time_seconds)}
          </span>
        ) : null}
      </div>

      {imageUrl ? (
        <div className="relative mt-3 overflow-hidden rounded-2xl border border-slate-800 bg-slate-950">
          <img
            src={imageUrl}
            alt={asset.caption ?? formatAssetRole(asset.asset_role)}
            className={`block w-full object-contain ${compact ? "max-h-56" : "max-h-72"}`}
          />
          {region ? (
            <div
              className="pointer-events-none absolute rounded-xl border border-amber-300/80 bg-amber-400/10 shadow-[0_0_0_1px_rgba(15,23,42,0.35)]"
              style={{
                left: `${region.x * 100}%`,
                top: `${region.y * 100}%`,
                width: `${region.w * 100}%`,
                height: `${region.h * 100}%`,
              }}
            />
          ) : null}
        </div>
      ) : (
        <div className="mt-3 rounded-2xl border border-dashed border-slate-700 bg-slate-950/70 px-3 py-4 text-sm text-slate-500">
          Frame preview unavailable.
        </div>
      )}

      {asset.caption ? <figcaption className="mt-3 text-sm leading-6 text-slate-300">{asset.caption}</figcaption> : null}

      {selectionReason ? (
        <div className="mt-2 text-xs leading-5 text-slate-500">{selectionReason}</div>
      ) : null}
    </figure>
  );
}

function NotebookHighlightWorkspace({
  open,
  onToggle,
  highlights,
  loading,
  activeAnchorId,
  selectedHighlightId,
  onSelectHighlight,
  onOpenHighlight,
  onRemoveHighlight,
}: {
  open: boolean;
  onToggle: () => void;
  highlights: NotebookHighlight[];
  loading: boolean;
  activeAnchorId: string | null;
  selectedHighlightId: number | null;
  onSelectHighlight: (highlightId: number) => void;
  onOpenHighlight: (highlight: NotebookHighlight) => void | Promise<void>;
  onRemoveHighlight: (highlightId: number) => void;
}) {
  const selectedHighlight =
    highlights.find((highlight) => highlight.id === selectedHighlightId) ?? highlights[0] ?? null;
  const highlightedCount = highlights.filter((highlight) => highlight.has_comment_thread).length;
  const videoCount = new Set(highlights.map((highlight) => highlight.video_id)).size;

  return (
    <div className="pointer-events-none absolute inset-y-0 left-0 z-20 flex items-start">
      <div className="pointer-events-auto flex h-full items-start pt-20">
        <button
          type="button"
          onClick={onToggle}
          className="ml-4 rounded-2xl border border-slate-700 bg-slate-950/95 px-3 py-3 text-left shadow-xl transition hover:border-slate-600"
        >
          <div className="text-[10px] uppercase tracking-[0.2em] text-slate-500">Review</div>
          <div className="mt-1 text-sm font-medium text-slate-100">{open ? "收起" : "展开"}</div>
          <div className="mt-2 text-xs text-slate-400">
            {loading ? "刷新中..." : `${highlights.length} 条`}
          </div>
        </button>

        {open ? (
          <aside className="ml-3 h-[calc(100vh-6rem)] w-[720px] max-w-[calc(100vw-34rem)] min-w-[560px] overflow-hidden rounded-r-3xl border border-l-0 border-slate-800 bg-slate-950/98 shadow-2xl backdrop-blur">
            <div className="border-b border-slate-800 px-5 py-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Review Collection</div>
                  <div className="mt-2 text-lg font-semibold text-slate-100">跨视频重点回顾工作台</div>
                  <div className="mt-2 text-sm leading-6 text-slate-400">
                    平时收起；需要复盘时再展开。所有可提问块都会汇总在这里，并可回到原视频笔记。
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onToggle}
                  className="rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-300 transition hover:border-slate-600 hover:text-slate-100"
                >
                  收起
                </button>
              </div>

              <div className="mt-4 flex flex-wrap gap-2 text-[11px] text-slate-400">
                <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                  {loading ? "正在刷新..." : `${highlights.length} 个回顾条目`}
                </span>
                <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                  {videoCount} 个视频
                </span>
                <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                  {highlightedCount} 个带提问记录
                </span>
              </div>
            </div>

            <div className="grid h-[calc(100%-165px)] grid-cols-[300px_minmax(0,1fr)]">
              <div className="border-r border-slate-800 px-4 py-4">
                <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Saved Blocks</div>
                <div className="mt-3 max-h-full space-y-2 overflow-y-auto pr-1">
                  {highlights.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/50 px-4 py-4 text-sm leading-6 text-slate-500">
                      章节总结、要点、核心结论、执行提示、风险提示都可以收录；只要对其中任一块提问，也会自动进入这里。
                    </div>
                  ) : (
                    highlights.map((highlight) => (
                      <button
                        key={highlight.id}
                        type="button"
                        onClick={() => onSelectHighlight(highlight.id)}
                        className={`w-full rounded-2xl border px-3 py-3 text-left transition ${
                          selectedHighlight?.id === highlight.id
                            ? "border-amber-500/40 bg-amber-500/10"
                            : activeAnchorId === highlight.anchor_id
                            ? "border-sky-500/30 bg-sky-500/10"
                            : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                        }`}
                      >
                        <div className="truncate text-sm font-medium text-slate-100">{highlight.block_title}</div>
                        <div className="mt-1 text-xs leading-5 text-slate-400">
                          {truncateText(highlight.chapter_theme, 42) ?? highlight.chapter_title}
                        </div>
                        <div className="mt-2 text-xs leading-5 text-slate-500">{highlight.video_title}</div>
                        <div className="mt-2 text-sm leading-6 text-slate-300">
                          {truncateText(highlight.anchor_text, 88)}
                        </div>
                        <div className="mt-3 flex flex-wrap gap-2 text-[10px]">
                          <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-slate-300">
                            {formatNotebookBlockLabel(highlight.block_key)}
                          </span>
                          {highlight.has_comment_thread ? (
                            <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-sky-200">
                              提问过
                            </span>
                          ) : null}
                        </div>
                      </button>
                    ))
                  )}
                </div>
              </div>

              <div className="min-w-0 px-5 py-4">
                {selectedHighlight ? (
                  <div className="flex h-full min-h-0 flex-col">
                    <div className="flex items-start justify-between gap-4">
                      <div className="min-w-0">
                        <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">
                          {formatNotebookBlockLabel(selectedHighlight.block_key)}
                        </div>
                        <div className="mt-2 text-xl font-semibold leading-8 text-slate-100">
                          {selectedHighlight.block_title}
                        </div>
                        <div className="mt-3 flex flex-wrap gap-2 text-[11px] text-slate-400">
                          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                            {selectedHighlight.video_title}
                          </span>
                          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                            Chapter {selectedHighlight.chapter_seq_no ?? "-"}
                          </span>
                          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1">
                            {truncateText(selectedHighlight.chapter_theme, 48) ?? selectedHighlight.chapter_title}
                          </span>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <button
                          type="button"
                          onClick={() => void onOpenHighlight(selectedHighlight)}
                          className="rounded-xl bg-amber-500 px-3 py-2 text-sm font-medium text-slate-950 transition hover:bg-amber-400"
                        >
                          回到原笔记
                        </button>
                        <button
                          type="button"
                          onClick={() => onRemoveHighlight(selectedHighlight.id)}
                          className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-200 transition hover:bg-red-500/20"
                        >
                          移除
                        </button>
                      </div>
                    </div>

                    <div className="mt-5 grid min-h-0 flex-1 gap-4">
                      <div className="rounded-3xl border border-slate-800 bg-slate-900/70 px-4 py-4">
                        <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Saved Content</div>
                        <div className="mt-3 text-sm leading-7 text-slate-200">
                          {selectedHighlight.anchor_text}
                        </div>
                      </div>

                      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_220px]">
                        <div className="rounded-3xl border border-slate-800 bg-slate-900/70 px-4 py-4">
                          <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Context</div>
                          <div className="mt-3 space-y-2 text-sm leading-6 text-slate-300">
                            <div>
                              <span className="text-slate-500">章节主题：</span>{" "}
                              {selectedHighlight.chapter_theme ?? selectedHighlight.chapter_title}
                            </div>
                            <div>
                              <span className="text-slate-500">章节标题：</span> {selectedHighlight.chapter_title}
                            </div>
                            <div>
                              <span className="text-slate-500">保存来源：</span>{" "}
                              {selectedHighlight.save_source === "comment" ? "提问后自动收录" : "手动收录"}
                            </div>
                          </div>
                        </div>

                        <div className="rounded-3xl border border-slate-800 bg-slate-900/70 px-4 py-4">
                          <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Status</div>
                          <div className="mt-3 space-y-2 text-sm text-slate-300">
                            <div className="rounded-2xl border border-slate-800 bg-slate-950/70 px-3 py-2">
                              {selectedHighlight.has_comment_thread ? "已有提问记录" : "尚未提问"}
                            </div>
                            <div className="rounded-2xl border border-slate-800 bg-slate-950/70 px-3 py-2">
                              锚点：{selectedHighlight.anchor_id}
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="flex h-full items-center justify-center rounded-3xl border border-dashed border-slate-700 bg-slate-900/50 px-5 text-center text-sm leading-7 text-slate-500">
                    这里会显示当前选中的回顾条目详情。先从左侧列表里选一条，或先在笔记中收录内容。
                  </div>
                )}
              </div>
            </div>
          </aside>
        ) : null}
      </div>
    </div>
  );
}

function NotebookCommentDrawer({
  open,
  onToggle,
  anchor,
  threads,
  question,
  onQuestionChange,
  onSubmit,
  submitting,
  error,
  totalThreadCount,
}: {
  open: boolean;
  onToggle: () => void;
  anchor: NotebookCommentAnchor | null;
  threads: NotebookCommentThread[];
  question: string;
  onQuestionChange: (value: string) => void;
  onSubmit: () => void;
  submitting: boolean;
  error: string | null;
  totalThreadCount: number;
}) {
  return (
    <div className="pointer-events-none absolute inset-y-0 right-0 z-30 flex items-start justify-end">
      <div className="pointer-events-auto flex h-full items-start pt-20">
        <button
          type="button"
          onClick={onToggle}
          className="mr-3 rounded-2xl border border-slate-700 bg-slate-950/95 px-3 py-3 text-left shadow-xl transition hover:border-slate-600"
        >
          <div className="text-[10px] uppercase tracking-[0.2em] text-slate-500">Comments</div>
          <div className="mt-1 text-sm font-medium text-slate-100">{open ? "收起" : "展开"}</div>
          <div className="mt-2 text-xs text-slate-400">
            {anchor ? `${threads.length} / ${totalThreadCount}` : `${totalThreadCount} threads`}
          </div>
        </button>

        {open ? (
          <aside className="h-[calc(100vh-6rem)] w-[360px] overflow-hidden rounded-l-3xl border border-r-0 border-slate-800 bg-slate-950/98 shadow-2xl backdrop-blur">
            <div className="border-b border-slate-800 px-4 py-4">
              <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Notebook Comments</div>
              {anchor ? (
                <>
                  <div className="mt-2 text-sm font-medium text-slate-100">{anchor.blockTitle}</div>
                  <div className="mt-2 rounded-2xl border border-slate-800 bg-slate-900/70 px-3 py-3 text-sm leading-6 text-slate-300">
                    {anchor.anchorText}
                  </div>
                </>
              ) : (
                <div className="mt-2 text-sm leading-6 text-slate-400">
                  先在笔记正文里点选某一块内容，再向大模型提问。
                </div>
              )}
            </div>

            <div className="flex h-[calc(100%-150px)] flex-col">
              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4">
                {!anchor ? (
                  <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/50 px-4 py-4 text-sm text-slate-500">
                    选中章节总结、某条要点、结论或风险提示后，这里会像文档评论一样显示对应讨论。
                  </div>
                ) : threads.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/50 px-4 py-4 text-sm text-slate-500">
                    这块内容还没有评论，输入问题后会在这里生成一条先讲清楚、再尽量简洁的回复。
                  </div>
                ) : (
                  threads.map((thread) => (
                    <div key={thread.id} className="rounded-3xl border border-slate-800 bg-slate-900/70 px-4 py-4">
                      <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">
                        {thread.block_title ?? "Selected block"}
                      </div>
                      <div className="mt-3 space-y-3">
                        {thread.messages.map((message) => (
                          <div
                            key={message.id}
                            className={`rounded-2xl px-3 py-3 text-sm leading-6 ${
                              message.role === "user"
                                ? "border border-slate-700 bg-slate-950 text-slate-200"
                                : "border border-sky-500/20 bg-sky-500/10 text-slate-100"
                            }`}
                          >
                            <div className="mb-1 text-[10px] uppercase tracking-[0.16em] text-slate-500">
                              {message.role === "user" ? "你" : "AI"}
                            </div>
                            <div>{message.body}</div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="border-t border-slate-800 px-4 py-4">
                <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Ask AI</div>
                <textarea
                  value={question}
                  onChange={(event) => onQuestionChange(event.target.value)}
                  disabled={!anchor || submitting}
                  rows={4}
                  placeholder={anchor ? "针对当前选中内容提问，AI 会先讲清楚，再尽量简洁地回复。" : "先选择一块内容"}
                  className="mt-3 w-full resize-none rounded-2xl border border-slate-800 bg-slate-900/70 px-3 py-3 text-sm leading-6 text-slate-100 outline-none transition placeholder:text-slate-500 focus:border-sky-500 disabled:cursor-not-allowed disabled:text-slate-500"
                />
                {error ? <div className="mt-2 text-xs leading-5 text-red-300">{error}</div> : null}
                <div className="mt-3 flex items-center justify-between gap-3">
                  <div className="text-xs text-slate-500">回复会先讲清楚，再尽量压缩成侧边评论并保存。</div>
                  <button
                    type="button"
                    onClick={onSubmit}
                    disabled={!anchor || submitting}
                    className="rounded-xl bg-sky-500 px-3 py-2 text-sm font-medium text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500"
                  >
                    {submitting ? "提问中..." : "提问"}
                  </button>
                </div>
              </div>
            </div>
          </aside>
        ) : null}
      </div>
    </div>
  );
}
