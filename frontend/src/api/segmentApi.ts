import client from "./client";
import type { VideoSegment, VideoSegmentUpdatePayload } from "../types";

export const updateSegment = (
  videoId: number,
  segmentId: number,
  payload: VideoSegmentUpdatePayload
): Promise<VideoSegment> =>
  client.put(`/videos/${videoId}/segments/${segmentId}`, payload).then((r) => r.data);
