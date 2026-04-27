import client from "./client";
import type { LessonNote, NoteUpdatePayload } from "../types";

export interface NoteChartLinkPayload {
  frame_id?: number | null;
  link_mode: string;
  symbol_id?: number | null;
  timeframe?: string | null;
  bar_start_time?: number | null;
  bar_end_time?: number | null;
  price_low?: number | null;
  price_high?: number | null;
  image_x?: number | null;
  image_y?: number | null;
  image_w?: number | null;
  image_h?: number | null;
  payload_json?: Record<string, unknown> | null;
}

export const updateNote = (
  videoId: number,
  noteId: number,
  payload: NoteUpdatePayload
): Promise<LessonNote> =>
  client.put(`/videos/${videoId}/notes/${noteId}`, payload).then((r) => r.data);

export const createNoteChartLink = (
  videoId: number,
  noteId: number,
  payload: NoteChartLinkPayload
) => client.post(`/videos/${videoId}/notes/${noteId}/chart-links`, payload).then((r) => r.data);

export const updateNoteChartLink = (
  videoId: number,
  noteId: number,
  linkId: number,
  payload: NoteChartLinkPayload
) => client.put(`/videos/${videoId}/notes/${noteId}/chart-links/${linkId}`, payload).then((r) => r.data);

export const deleteNoteChartLink = (videoId: number, noteId: number, linkId: number): Promise<void> =>
  client.delete(`/videos/${videoId}/notes/${noteId}/chart-links/${linkId}`).then(() => undefined);
