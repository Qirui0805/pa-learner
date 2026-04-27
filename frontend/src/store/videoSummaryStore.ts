import { create } from "zustand";
import { updateNote } from "../api/noteApi";
import { updateSegment } from "../api/segmentApi";
import {
  askNotebookComment,
  cancelProcessingJob,
  deleteNotebookHighlight,
  deleteVideo,
  getVideoWorkspace,
  listNotebookHighlights,
  listVideoJobs,
  listVideos,
  runVideoProcess,
  saveNotebookHighlight,
  uploadVideo,
} from "../api/videoApi";
import type {
  LessonNote,
  NotebookHighlight,
  NotebookCommentThread,
  NoteUpdatePayload,
  ProcessingJob,
  VideoChapter,
  VideoItem,
  VideoProcessStep,
  VideoSegment,
  VideoSegmentUpdatePayload,
  VideoWorkspace,
} from "../types";

function selectDefaultChapterId(workspace: VideoWorkspace | null, preferredChapterId: number | null) {
  if (!workspace || workspace.chapters.length === 0) return null;
  if (preferredChapterId && workspace.chapters.some((chapter) => chapter.id === preferredChapterId)) {
    return preferredChapterId;
  }
  return workspace.chapters[0].id;
}

function findChapterBySegmentId(workspace: VideoWorkspace | null, segmentId: number | null): VideoChapter | null {
  if (!workspace || segmentId == null) return null;
  return workspace.chapters.find((chapter) => chapter.segment_ids.includes(segmentId)) ?? null;
}

function selectSegmentIdForChapter(
  workspace: VideoWorkspace | null,
  chapterId: number | null,
  preferredSegmentId: number | null
) {
  if (!workspace || workspace.segments.length === 0) return null;
  const activeChapter = workspace.chapters.find((chapter) => chapter.id === chapterId) ?? null;
  if (!activeChapter) {
    return selectDefaultSegmentId(workspace, preferredSegmentId);
  }
  if (preferredSegmentId && activeChapter.segment_ids.includes(preferredSegmentId)) {
    return preferredSegmentId;
  }
  return activeChapter.segment_ids[0] ?? selectDefaultSegmentId(workspace, preferredSegmentId);
}

function selectDefaultSegmentId(workspace: VideoWorkspace | null, preferredSegmentId: number | null) {
  if (!workspace || workspace.segments.length === 0) return null;
  if (preferredSegmentId && workspace.segments.some((segment) => segment.id === preferredSegmentId)) {
    return preferredSegmentId;
  }
  return workspace.segments[0].id;
}

function selectDefaultNoteId(
  workspace: VideoWorkspace | null,
  segmentId: number | null,
  preferredNoteId: number | null
) {
  if (!workspace || workspace.notes.length === 0) return null;
  if (preferredNoteId && workspace.notes.some((note) => note.id === preferredNoteId)) {
    return preferredNoteId;
  }
  const matchingNote = workspace.notes.find((note) => note.segment_id === segmentId);
  return matchingNote?.id ?? workspace.notes[0].id;
}

const JOB_TYPES_BY_STEP: Record<VideoProcessStep, string[]> = {
  transcribe: ["transcribe"],
  segment: [],
  frames: [],
  summarize: ["summarize"],
  align: [],
};
const TRACKED_JOB_STATUSES = new Set(["queued", "running", "cancelling", "succeeded", "failed", "cancelled"]);
const ACTIVE_JOB_STATUSES = new Set(["queued", "running", "cancelling"]);
const TERMINAL_JOB_STATUSES = new Set(["succeeded", "failed", "cancelled"]);

const delay = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

function isJobForStep(job: ProcessingJob, step: VideoProcessStep) {
  return JOB_TYPES_BY_STEP[step].includes(job.job_type);
}

function isActiveJobStatus(status: string) {
  return ACTIVE_JOB_STATUSES.has(status);
}

function findTrackedJob(
  jobs: ProcessingJob[],
  step: VideoProcessStep,
  baselineJobId: number
) {
  const stepJobs = jobs.filter((job) => isJobForStep(job, step));
  const currentRunJobs = stepJobs.filter((job) => job.id > baselineJobId);
  const candidates = currentRunJobs.length > 0 ? currentRunJobs : stepJobs;
  return candidates
    .slice()
    .sort((left, right) => right.id - left.id)
    .find((job) => TRACKED_JOB_STATUSES.has(job.status)) ?? null;
}

function getStepStatus(workspace: VideoWorkspace | null, step: VideoProcessStep) {
  const video = workspace?.video;
  if (!video) return "pending";

  if (step === "transcribe") return video.transcript_status;
  if (step === "summarize") return video.summary_status;
  return "pending";
}

function withOverwriteIfNeeded(
  step: VideoProcessStep,
  payload: Record<string, unknown> | null | undefined
) {
  if (step === "transcribe") {
    return payload ?? null;
  }

  return {
    ...(payload ?? {}),
    overwrite_existing: true,
  };
}

interface VideoSummaryState {
  videos: VideoItem[];
  notebookHighlights: NotebookHighlight[];
  activeVideoId: number | null;
  workspace: VideoWorkspace | null;
  activeChapterId: number | null;
  activeSegmentId: number | null;
  activeNoteId: number | null;
  playerTime: number;
  loadingVideos: boolean;
  highlightsLoading: boolean;
  workspaceLoading: boolean;
  uploadInFlight: boolean;
  runningStep: string | null;
  runningProgress: number | null;
  runningJobId: number | null;
  error: string | null;

  loadVideos: () => Promise<void>;
  refreshNotebookHighlights: () => Promise<void>;
  selectVideo: (videoId: number | null) => Promise<void>;
  refreshWorkspace: () => Promise<void>;
  uploadVideoFile: (formData: FormData) => Promise<void>;
  deleteActiveVideo: () => Promise<void>;
  runProcess: (
    step: VideoProcessStep,
    payload?: Record<string, unknown> | null
  ) => Promise<ProcessingJob | null>;
  runAll: (
    transcribePayload?: Record<string, unknown> | null,
    summarizePayload?: Record<string, unknown> | null
  ) => Promise<void>;
  cancelRunningProcess: () => Promise<ProcessingJob | null>;
  saveNote: (noteId: number, payload: NoteUpdatePayload) => Promise<LessonNote | null>;
  saveSegment: (
    segmentId: number,
    payload: VideoSegmentUpdatePayload
  ) => Promise<VideoSegment | null>;
  askNotebookQuestion: (payload: Record<string, unknown>) => Promise<NotebookCommentThread | null>;
  saveHighlight: (payload: Record<string, unknown>) => Promise<NotebookHighlight | null>;
  removeHighlight: (highlightId: number) => Promise<void>;
  setActiveChapterId: (chapterId: number | null) => void;
  setActiveSegmentId: (segmentId: number | null) => void;
  setActiveNoteId: (noteId: number | null) => void;
  setPlayerTime: (time: number) => void;
  clearError: () => void;
}

export const useVideoSummaryStore = create<VideoSummaryState>((set, get) => ({
  videos: [],
  notebookHighlights: [],
  activeVideoId: null,
  workspace: null,
  activeChapterId: null,
  activeSegmentId: null,
  activeNoteId: null,
  playerTime: 0,
  loadingVideos: false,
  highlightsLoading: false,
  workspaceLoading: false,
  uploadInFlight: false,
  runningStep: null,
  runningProgress: null,
  runningJobId: null,
  error: null,

  loadVideos: async () => {
    set({ loadingVideos: true, error: null });
    try {
      const videos = await listVideos();
      const activeVideoId = get().activeVideoId;
      const nextActiveVideoId =
        activeVideoId && videos.some((video) => video.id === activeVideoId)
          ? activeVideoId
          : (videos[0]?.id ?? null);

      set({ videos, activeVideoId: nextActiveVideoId, loadingVideos: false });

      if (nextActiveVideoId && nextActiveVideoId !== activeVideoId) {
        await get().selectVideo(nextActiveVideoId);
      } else if (!nextActiveVideoId) {
        set({
          workspace: null,
          activeChapterId: null,
          activeSegmentId: null,
          activeNoteId: null,
        });
      }
    } catch (error) {
      set({
        loadingVideos: false,
        error: error instanceof Error ? error.message : "Failed to load videos",
      });
    }
  },

  refreshNotebookHighlights: async () => {
    set({ highlightsLoading: true, error: null });
    try {
      const notebookHighlights = await listNotebookHighlights();
      set({
        notebookHighlights,
        highlightsLoading: false,
      });
    } catch (error) {
      set({
        highlightsLoading: false,
        error: error instanceof Error ? error.message : "Failed to load highlights",
      });
    }
  },

  selectVideo: async (videoId) => {
    if (videoId === null) {
      set({
        activeVideoId: null,
        workspace: null,
        activeChapterId: null,
        activeSegmentId: null,
        activeNoteId: null,
      });
      return;
    }

    set({ activeVideoId: videoId, workspaceLoading: true, error: null });
    try {
      const workspace = await getVideoWorkspace(videoId);
      const activeChapterId = selectDefaultChapterId(workspace, get().activeChapterId);
      const activeSegmentId = selectSegmentIdForChapter(workspace, activeChapterId, get().activeSegmentId);
      const activeNoteId = selectDefaultNoteId(workspace, activeSegmentId, get().activeNoteId);
      set({
        workspace,
        activeChapterId,
        activeSegmentId,
        activeNoteId,
        workspaceLoading: false,
      });
    } catch (error) {
      set({
        workspaceLoading: false,
        error: error instanceof Error ? error.message : "Failed to load workspace",
      });
    }
  },

  refreshWorkspace: async () => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return;

    set({ workspaceLoading: true, error: null });
    try {
      const workspace = await getVideoWorkspace(activeVideoId);
      const activeChapterId = selectDefaultChapterId(workspace, get().activeChapterId);
      const activeSegmentId = selectSegmentIdForChapter(workspace, activeChapterId, get().activeSegmentId);
      const activeNoteId = selectDefaultNoteId(workspace, activeSegmentId, get().activeNoteId);
      set({
        workspace,
        activeChapterId,
        activeSegmentId,
        activeNoteId,
        workspaceLoading: false,
      });
    } catch (error) {
      set({
        workspaceLoading: false,
        error: error instanceof Error ? error.message : "Failed to refresh workspace",
      });
    }
  },

  uploadVideoFile: async (formData) => {
    set({ uploadInFlight: true, error: null });
    try {
      const video = await uploadVideo(formData);
      const videos = await listVideos();
      set({
        videos,
        activeVideoId: video.id,
        uploadInFlight: false,
      });
      await get().selectVideo(video.id);
    } catch (error) {
      set({
        uploadInFlight: false,
        error: error instanceof Error ? error.message : "Failed to upload video",
      });
    }
  },

  deleteActiveVideo: async () => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return;

    set({ error: null });
    try {
      let deleted = false;
      let lastError: unknown = null;
      const maxAttempts = 3;
      for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
        try {
          await deleteVideo(activeVideoId);
          deleted = true;
          break;
        } catch (error) {
          lastError = error;
          if (attempt < maxAttempts) {
            await delay(350 * attempt);
          }
        }
      }
      if (!deleted) {
        throw lastError instanceof Error ? lastError : new Error("Failed to delete video");
      }
      await get().loadVideos();
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to delete video",
      });
    }
  },

  runProcess: async (step, payload) => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return null;
    const workspace = get().workspace;
    const effectivePayload = withOverwriteIfNeeded(step, payload);

    const baselineJobId = Math.max(
      0,
      ...(workspace?.jobs.filter((job) => isJobForStep(job, step)).map((job) => job.id) ?? [0])
    );

    let shouldPoll = true;
    const pollJobs = async () => {
      while (shouldPoll) {
        try {
          const jobs = await listVideoJobs(activeVideoId);
          const trackedJob = findTrackedJob(jobs, step, baselineJobId);
          set((state) => ({
            workspace: state.workspace
              ? {
                  ...state.workspace,
                  jobs,
                }
              : state.workspace,
            runningJobId: trackedJob ? trackedJob.id : state.runningJobId,
            runningProgress: trackedJob ? trackedJob.progress : state.runningProgress,
          }));

          if (trackedJob && TERMINAL_JOB_STATUSES.has(trackedJob.status)) {
            break;
          }
        } catch (error) {
          console.error("Failed to poll video jobs", error);
        }

        await delay(1000);
      }
    };

    set({ runningStep: step, runningProgress: 0, runningJobId: null, error: null });
    const pollPromise = pollJobs();
    try {
      const job = await runVideoProcess(activeVideoId, step, effectivePayload);
      await get().loadVideos();
      await get().refreshWorkspace();
      set({ runningStep: null, runningProgress: null, runningJobId: null });
      return job;
    } catch (error) {
      set({
        runningStep: null,
        runningProgress: null,
        runningJobId: null,
        error: error instanceof Error ? error.message : `Failed to run ${step}`,
      });
      return null;
    } finally {
      shouldPoll = false;
      await pollPromise;
    }
  },

  runAll: async (transcribePayload, summarizePayload) => {
    const steps: Array<{ step: VideoProcessStep; payload?: Record<string, unknown> | null }> = [
      {
        step: "transcribe",
        payload: transcribePayload ?? null,
      },
      { step: "summarize", payload: summarizePayload ?? null },
    ];

    const workspace = get().workspace;
    const forceRestartFromTranscribe = !!transcribePayload;
    const startIndex = forceRestartFromTranscribe
      ? 0
      : steps.findIndex((item) => getStepStatus(workspace, item.step) !== "ready");
    if (startIndex < 0) {
      set({ error: null });
      await get().refreshWorkspace();
      return;
    }

    for (const item of steps.slice(startIndex)) {
      const result = await get().runProcess(
        item.step,
        withOverwriteIfNeeded(item.step, item.payload ?? null)
      );
      if (!result || result.status !== "succeeded") {
        break;
      }
    }
  },

  cancelRunningProcess: async () => {
    const activeVideoId = get().activeVideoId;
    const runningStep = get().runningStep as VideoProcessStep | null;
    const runningJobId = get().runningJobId;
    if (!activeVideoId || !runningStep) return null;

    let jobs = get().workspace?.jobs ?? [];
    let targetJobId = runningJobId;
    if (!targetJobId) {
      try {
        jobs = await listVideoJobs(activeVideoId);
        const targetJob =
          jobs
            .filter((job) => isJobForStep(job, runningStep) && isActiveJobStatus(job.status))
            .slice()
            .sort((left, right) => right.id - left.id)[0] ?? null;

        set((state) => ({
          workspace: state.workspace
            ? {
                ...state.workspace,
                jobs,
              }
            : state.workspace,
          runningJobId: targetJob?.id ?? state.runningJobId,
        }));
        targetJobId = targetJob?.id ?? null;
      } catch (error) {
        set({
          error: error instanceof Error ? error.message : "Failed to load running job",
        });
        return null;
      }
    }

    if (!targetJobId) {
      set({ error: "No running job is available to stop." });
      return null;
    }

    try {
      const job = await cancelProcessingJob(targetJobId);
      await get().refreshWorkspace();
      set({ runningJobId: job.id, error: null });
      return job;
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to stop running job",
      });
      return null;
    }
  },

  saveNote: async (noteId, payload) => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return null;

    set({ error: null });
    try {
      const note = await updateNote(activeVideoId, noteId, payload);
      await get().refreshWorkspace();
      set({
        activeChapterId: findChapterBySegmentId(get().workspace, note.segment_id)?.id ?? get().activeChapterId,
        activeSegmentId: note.segment_id,
        activeNoteId: note.id,
      });
      return note;
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to save note",
      });
      return null;
    }
  },

  saveSegment: async (segmentId, payload) => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return null;

    set({ error: null });
    try {
      const segment = await updateSegment(activeVideoId, segmentId, payload);
      await get().refreshWorkspace();
      set({
        activeChapterId: findChapterBySegmentId(get().workspace, segment.id)?.id ?? get().activeChapterId,
        activeSegmentId: segment.id,
      });
      return segment;
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to save segment",
      });
      return null;
    }
  },

  askNotebookQuestion: async (payload) => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return null;
    set({ error: null });
    try {
      const thread = await askNotebookComment(activeVideoId, payload);
      await get().refreshWorkspace();
      await get().refreshNotebookHighlights();
      return thread;
    } catch (error) {
      const message =
        error instanceof Error ? error.message : "Failed to ask notebook question";
      set({
        error: message,
      });
      throw new Error(message);
    }
  },

  saveHighlight: async (payload) => {
    const activeVideoId = get().activeVideoId;
    if (!activeVideoId) return null;
    set({ error: null });
    try {
      const highlight = await saveNotebookHighlight(activeVideoId, payload);
      await get().refreshNotebookHighlights();
      return highlight;
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to save highlight",
      });
      return null;
    }
  },

  removeHighlight: async (highlightId) => {
    set({ error: null });
    try {
      await deleteNotebookHighlight(highlightId);
      await get().refreshNotebookHighlights();
    } catch (error) {
      set({
        error: error instanceof Error ? error.message : "Failed to remove highlight",
      });
    }
  },

  setActiveChapterId: (chapterId) => {
    const workspace = get().workspace;
    const nextSegmentId = selectSegmentIdForChapter(workspace, chapterId, null);
    const nextNoteId = selectDefaultNoteId(workspace, nextSegmentId, null);
    set({
      activeChapterId: chapterId,
      activeSegmentId: nextSegmentId,
      activeNoteId: nextNoteId,
    });
  },

  setActiveSegmentId: (segmentId) => {
    const workspace = get().workspace;
    const chapter = findChapterBySegmentId(workspace, segmentId);
    const activeNoteId = selectDefaultNoteId(workspace, segmentId, null);
    set({
      activeChapterId: chapter?.id ?? get().activeChapterId,
      activeSegmentId: segmentId,
      activeNoteId,
    });
  },

  setActiveNoteId: (noteId) => {
    const workspace = get().workspace;
    const note = workspace?.notes.find((item) => item.id === noteId) ?? null;
    const chapter = findChapterBySegmentId(workspace, note?.segment_id ?? null);
    set({
      activeChapterId: chapter?.id ?? get().activeChapterId,
      activeNoteId: noteId,
      activeSegmentId: note?.segment_id ?? get().activeSegmentId,
    });
  },

  setPlayerTime: (time) => set({ playerTime: time }),
  clearError: () => set({ error: null }),
}));
