import client from "./client";
import type { IndicatorParams } from "../types";

export const getIndicator = (
  symbolId: number,
  indicator: string,
  params: IndicatorParams = {},
  options?: {
    timeframe?: string | null;
    start?: number;
    end?: number;
    timeWindowStart?: string;
    timeWindowEnd?: string;
  }
): Promise<Record<string, { time: number; value: number }[]>> =>
  client.get(`/indicators/${symbolId}/${indicator}`, {
    params: {
      ...params,
      timeframe: options?.timeframe ?? undefined,
      start: options?.start,
      end: options?.end,
      time_window_start: options?.timeWindowStart || undefined,
      time_window_end: options?.timeWindowEnd || undefined,
    },
  }).then((r) => r.data);
