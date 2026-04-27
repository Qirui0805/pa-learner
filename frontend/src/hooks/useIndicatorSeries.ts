import { useEffect, useRef } from "react";
import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { getIndicator } from "../api/indicatorApi";
import type { IndicatorParams, TimeWindowFilter } from "../types";
import { dateToUnixEnd, dateToUnixStart } from "../utils/chartFilters";

// Color palette for indicator lines
const COLORS = [
  "#f59e0b", "#3b82f6", "#10b981", "#ef4444",
  "#8b5cf6", "#ec4899", "#06b6d4", "#84cc16",
];

// Map indicator sub-series name → color
const SERIES_COLORS: Record<string, string> = {
  BOLL_upper: "#94a3b8",
  BOLL_middle: "#f59e0b",
  BOLL_lower: "#94a3b8",
  MACD: "#3b82f6",
  MACD_signal: "#ef4444",
  MACD_hist: "#10b981",
  KDJ_K: "#f59e0b",
  KDJ_D: "#3b82f6",
  KDJ_J: "#10b981",
};

// Indicators rendered on the main (price) pane
const MAIN_PANE_INDICATORS = new Set(["ma", "ema", "boll", "vwap"]);

interface SeriesEntry {
  series: ISeriesApi<SeriesType>;
  paneIdx: number;
}

interface TimedSeriesPoint extends Record<string, unknown> {
  time: unknown;
}

function normalizeSeriesTime(timeValue: unknown): number | null {
  if (typeof timeValue === "number" && Number.isFinite(timeValue)) {
    return timeValue;
  }

  if (typeof timeValue === "string") {
    const parsedDate = Date.parse(timeValue);
    if (!Number.isNaN(parsedDate)) {
      return Math.floor(parsedDate / 1000);
    }

    const parsedNumber = Number(timeValue);
    return Number.isFinite(parsedNumber) ? parsedNumber : null;
  }

  if (
    timeValue &&
    typeof timeValue === "object" &&
    "year" in timeValue &&
    "month" in timeValue &&
    "day" in timeValue
  ) {
    const businessDay = timeValue as { year: number; month: number; day: number };
    return Math.floor(Date.UTC(businessDay.year, businessDay.month - 1, businessDay.day) / 1000);
  }

  return null;
}

function filterSeriesData(
  seriesData: TimedSeriesPoint[],
  replayCutoffTime: number | null
): TimedSeriesPoint[] {
  if (replayCutoffTime === null) {
    return seriesData;
  }

  return seriesData.filter((point) => {
    const pointTime = normalizeSeriesTime(point.time);
    return pointTime !== null && pointTime <= replayCutoffTime;
  });
}

export function useIndicatorSeries(
  chart: IChartApi | null,
  symbolId: number | null,
  enabledIndicators: Record<string, IndicatorParams>,
  timeframe: string | null,
  startDate: string | null,
  endDate: string | null,
  timeWindowFilter: TimeWindowFilter,
  replayCutoffTime: number | null
) {
  // Map from "indicator_seriesName" → series instance
  const seriesMapRef = useRef<Map<string, SeriesEntry>>(new Map());
  const seriesDataMapRef = useRef<Map<string, TimedSeriesPoint[]>>(new Map());
  // Track next available pane index (pane 0 = main, pane 1 = volume handled elsewhere)
  const nextPaneRef = useRef(2);
  // Track which pane belongs to which indicator group
  const indicatorPaneRef = useRef<Map<string, number>>(new Map());
  const renderKeyRef = useRef<string | null>(null);

  useEffect(() => {
    const seriesMap = seriesMapRef.current;
    const indicatorPaneMap = indicatorPaneRef.current;

    if (!chart || !symbolId) {
      if (chart) {
        for (const entry of seriesMap.values()) {
          try {
            chart.removeSeries(entry.series);
          } catch {
            // Series cleanup can race chart teardown.
          }
        }
      }
      seriesMap.clear();
      seriesDataMapRef.current.clear();
      indicatorPaneMap.clear();
      nextPaneRef.current = 2;
      renderKeyRef.current = null;
      return;
    }

    const renderKey = [
      symbolId,
      timeframe ?? "base",
      startDate ?? "full-start",
      endDate ?? "full-end",
      timeWindowFilter.enabled ? timeWindowFilter.startTime : "all-hours",
      timeWindowFilter.enabled ? timeWindowFilter.endTime : "all-hours",
    ].join(":");

    if (renderKeyRef.current !== renderKey) {
      for (const entry of seriesMap.values()) {
        try {
          chart.removeSeries(entry.series);
        } catch {
          // Series cleanup can race chart teardown.
        }
      }
      seriesMap.clear();
      seriesDataMapRef.current.clear();
      indicatorPaneMap.clear();
      nextPaneRef.current = 2;
      renderKeyRef.current = renderKey;
    }

    // Find indicators to remove
    const toRemove: string[] = [];
    for (const key of seriesMap.keys()) {
      const indicatorId = key.split("__")[0];
      if (!enabledIndicators[indicatorId]) {
        toRemove.push(key);
      }
    }
    for (const key of toRemove) {
      const entry = seriesMap.get(key)!;
      try {
        chart.removeSeries(entry.series);
      } catch {
        // Series cleanup can race chart teardown.
      }
      seriesMap.delete(key);
      seriesDataMapRef.current.delete(key);
    }

    // Clean up orphaned panes tracking
    for (const [indId] of indicatorPaneMap.entries()) {
      if (!enabledIndicators[indId]) {
        indicatorPaneMap.delete(indId);
      }
    }

    // Add new indicators
    for (const [indicatorId, params] of Object.entries(enabledIndicators)) {
      const existingKeys = [...seriesMap.keys()].filter((k) => k.startsWith(indicatorId + "__"));
      if (existingKeys.length > 0) continue; // already rendered

      const isMainPane = MAIN_PANE_INDICATORS.has(indicatorId);
      let paneIdx: number;
      if (isMainPane) {
        paneIdx = 0;
      } else {
        paneIdx = nextPaneRef.current;
        nextPaneRef.current += 1;
        indicatorPaneMap.set(indicatorId, paneIdx);
      }

      getIndicator(symbolId, indicatorId, params, {
        timeframe,
        start: dateToUnixStart(startDate),
        end: dateToUnixEnd(endDate),
        timeWindowStart: timeWindowFilter.enabled ? timeWindowFilter.startTime : undefined,
        timeWindowEnd: timeWindowFilter.enabled ? timeWindowFilter.endTime : undefined,
      })
        .then((result) => {
          if (renderKeyRef.current !== renderKey) {
            return;
          }

          let colorIdx = 0;
          for (const [seriesName, seriesData] of Object.entries(result)) {
            const key = `${indicatorId}__${seriesName}`;
            const typedSeriesData = Array.isArray(seriesData)
              ? (seriesData as TimedSeriesPoint[])
              : [];
            seriesDataMapRef.current.set(key, typedSeriesData);

            const color = SERIES_COLORS[seriesName] ?? COLORS[colorIdx % COLORS.length];
            colorIdx++;

            let entry = seriesMap.get(key);
            if (!entry) {
              let series: ISeriesApi<SeriesType>;
              if (indicatorId === "macd" && seriesName === "MACD_hist") {
                series = chart.addHistogramSeries({
                  color,
                  priceScaleId: `ind_${indicatorId}`,
                  pane: paneIdx,
                } as Parameters<typeof chart.addHistogramSeries>[0]);
              } else {
                series = chart.addLineSeries({
                  color,
                  lineWidth: 1,
                  priceScaleId: isMainPane ? "right" : `ind_${indicatorId}`,
                  pane: paneIdx,
                  lastValueVisible: true,
                  priceLineVisible: false,
                } as Parameters<typeof chart.addLineSeries>[0]);
              }
              entry = { series, paneIdx };
              seriesMap.set(key, entry);
            }

            entry.series.setData(
              filterSeriesData(typedSeriesData, replayCutoffTime) as Parameters<
                typeof entry.series.setData
              >[0]
            );
          }
        })
        .catch(console.error);
    }
  }, [
    chart,
    symbolId,
    enabledIndicators,
    timeframe,
    startDate,
    endDate,
    timeWindowFilter.enabled,
    timeWindowFilter.startTime,
    timeWindowFilter.endTime,
    replayCutoffTime,
  ]);

  useEffect(() => {
    for (const [key, entry] of seriesMapRef.current.entries()) {
      const seriesData = seriesDataMapRef.current.get(key) ?? [];
      entry.series.setData(
        filterSeriesData(seriesData, replayCutoffTime) as Parameters<
          typeof entry.series.setData
        >[0]
      );
    }
  }, [replayCutoffTime]);

  // Cleanup on unmount
  useEffect(() => {
    const seriesMap = seriesMapRef.current;
    const seriesDataMap = seriesDataMapRef.current;
    const indicatorPaneMap = indicatorPaneRef.current;

    return () => {
      seriesMap.clear();
      seriesDataMap.clear();
      nextPaneRef.current = 2;
      indicatorPaneMap.clear();
      renderKeyRef.current = null;
    };
  }, []);
}
