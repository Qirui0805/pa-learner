import client from "./client";
import type { OHLCVBar, SymbolMeta } from "../types";

const IMPORT_TIMEOUT_MS = 10 * 60 * 1000;

export const listSymbols = (): Promise<SymbolMeta[]> =>
  client.get("/data/symbols").then((r) => r.data);

export const deleteSymbol = (id: number): Promise<void> =>
  client.delete(`/data/symbols/${id}`).then(() => undefined);

export const importCSV = (formData: FormData): Promise<SymbolMeta> =>
  client.post("/data/import/csv", formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: IMPORT_TIMEOUT_MS,
  }).then((r) => r.data);

export const importAKShare = (params: {
  symbol: string; name?: string; start: string; end: string; interval: string;
}): Promise<SymbolMeta> =>
  client.post("/data/import/akshare", params, {
    timeout: IMPORT_TIMEOUT_MS,
  }).then((r) => r.data);

export const importBinance = (params: {
  symbol: string; interval: string; start: string; end: string;
}): Promise<SymbolMeta> =>
  client.post("/data/import/binance", params, {
    timeout: IMPORT_TIMEOUT_MS,
  }).then((r) => r.data);

export const importYahoo = (params: {
  symbol: string; interval: string; start: string; end: string; name?: string;
}): Promise<SymbolMeta> =>
  client.post("/data/import/yahoo", params, {
    timeout: IMPORT_TIMEOUT_MS,
  }).then((r) => r.data);

export const getOHLCV = (
  symbolId: number,
  options?: {
    start?: number;
    end?: number;
    timeWindowStart?: string;
    timeWindowEnd?: string;
  }
): Promise<OHLCVBar[]> =>
  client.get(`/data/ohlcv/${symbolId}`, {
    params: {
      start: options?.start,
      end: options?.end,
      time_window_start: options?.timeWindowStart || undefined,
      time_window_end: options?.timeWindowEnd || undefined,
    },
  }).then((r) => r.data);
