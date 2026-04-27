import client from "./client";
import type {
  NotebookHighlight,
  NotebookCommentThread,
  ProcessingJob,
  VideoItem,
  VideoProcessStep,
  VideoWorkspace,
} from "../types";

const UPLOAD_TIMEOUT_MS = 15 * 60 * 1000;
const PROCESS_TIMEOUT_MS = 0;
const VIDEO_REQUEST_TIMEOUT_MS = 0;

export const listVideos = (): Promise<VideoItem[]> =>
  client.get("/videos", {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const getVideoWorkspace = (videoId: number): Promise<VideoWorkspace> =>
  client.get(`/videos/${videoId}/workspace`, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const listVideoJobs = (videoId: number): Promise<ProcessingJob[]> =>
  client.get(`/videos/${videoId}/jobs`, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const cancelProcessingJob = (jobId: number): Promise<ProcessingJob> =>
  client.post(`/jobs/${jobId}/cancel`, null, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const uploadVideo = (formData: FormData): Promise<VideoItem> =>
  client.post("/videos/upload", formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: UPLOAD_TIMEOUT_MS,
  }).then((r) => r.data);

export const deleteVideo = (videoId: number): Promise<void> =>
  client.delete(`/videos/${videoId}`, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then(() => undefined);

export const runVideoProcess = (
  videoId: number,
  step: VideoProcessStep,
  payload?: Record<string, unknown> | null
): Promise<ProcessingJob> =>
  client.post(`/videos/${videoId}/process/${step}`, payload ?? null, {
    timeout: PROCESS_TIMEOUT_MS,
  }).then((r) => r.data);

export const askNotebookComment = (
  videoId: number,
  payload: Record<string, unknown>
): Promise<NotebookCommentThread> =>
  client.post(`/videos/${videoId}/notebook-comments`, payload, {
    timeout: PROCESS_TIMEOUT_MS,
  }).then((r) => r.data);

export const listNotebookHighlights = (): Promise<NotebookHighlight[]> =>
  client.get("/videos/notebook-highlights", {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const saveNotebookHighlight = (
  videoId: number,
  payload: Record<string, unknown>
): Promise<NotebookHighlight> =>
  client.post(`/videos/${videoId}/notebook-highlights`, payload, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then((r) => r.data);

export const deleteNotebookHighlight = (highlightId: number): Promise<void> =>
  client.delete(`/videos/notebook-highlights/${highlightId}`, {
    timeout: VIDEO_REQUEST_TIMEOUT_MS,
  }).then(() => undefined);
