import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  type AutoscaleInfoProvider,
  ColorType,
  CrosshairMode,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type SeriesType,
  type UTCTimestamp,
} from "lightweight-charts";
import { useOHLCV } from "../../hooks/useOHLCV";
import { useAnnotations } from "../../hooks/useAnnotations";
import { useDrawingTools } from "../../hooks/useDrawingTools";
import { useIndicatorSeries } from "../../hooks/useIndicatorSeries";
import { useChartStore } from "../../store/chartStore";
import type { ChartViewRangePreset, OHLCVBar, TimeWindowFilter } from "../../types";
import { dateToUnixStart } from "../../utils/chartFilters";
import { FibFloatingControls } from "./FibFloatingControls";

interface Props {
  symbolId: number | null;
  timeframe: string | null;
  baseInterval: string | null;
  startDate: string | null;
  endDate: string | null;
  viewRangePreset: ChartViewRangePreset;
  timeWindowFilter: TimeWindowFilter;
  enableReplay?: boolean;
}

interface ReplayViewportState {
  logicalWidth: number;
  rightPaddingBars: number;
}

function findReplayStartIndex(data: OHLCVBar[], selectedDate: string | null): number | null {
  if (data.length === 0) {
    return null;
  }

  const targetTime = dateToUnixStart(selectedDate);
  if (typeof targetTime !== "number") {
    return 0;
  }

  const nextIndex = data.findIndex((bar) => bar.time >= targetTime);
  return nextIndex === -1 ? data.length - 1 : nextIndex;
}

function buildReplayViewport(
  chartApi: IChartApi,
  totalBars: number
): ReplayViewportState {
  const logicalRange = chartApi.timeScale().getVisibleLogicalRange();
  if (logicalRange) {
    const lastBarIndex = Math.max(totalBars - 1, 0);
    const logicalWidth = Math.max(20, logicalRange.to - logicalRange.from);
    const rightPaddingBars = Math.max(3, logicalRange.to - lastBarIndex);
    return { logicalWidth, rightPaddingBars };
  }

  return {
    logicalWidth: 120,
    rightPaddingBars: 10,
  };
}

function buildReplayPriceRange(
  data: OHLCVBar[],
  currentIndex: number | null,
  viewport: ReplayViewportState | null
): { minValue: number; maxValue: number } | null {
  if (currentIndex === null || data.length === 0) {
    return null;
  }

  const windowBars = Math.max(
    20,
    Math.round((viewport?.logicalWidth ?? 120) - (viewport?.rightPaddingBars ?? 10))
  );
  const startIndex = Math.max(0, currentIndex - windowBars + 1);
  const windowBarsData = data.slice(startIndex, currentIndex + 1);

  if (windowBarsData.length === 0) {
    return null;
  }

  let minValue = Number.POSITIVE_INFINITY;
  let maxValue = Number.NEGATIVE_INFINITY;

  for (const bar of windowBarsData) {
    minValue = Math.min(minValue, bar.low);
    maxValue = Math.max(maxValue, bar.high);
  }

  if (!Number.isFinite(minValue) || !Number.isFinite(maxValue)) {
    return null;
  }

  const span = maxValue - minValue;
  const padding = span > 0 ? span * 0.12 : Math.max(Math.abs(maxValue) * 0.03, 1);

  return {
    minValue: minValue - padding,
    maxValue: maxValue + padding,
  };
}

export function ChartContainer({
  symbolId,
  timeframe,
  baseInterval,
  startDate,
  endDate,
  viewRangePreset,
  timeWindowFilter,
  enableReplay = false,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const deleteLayerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const replayViewportRef = useRef<ReplayViewportState | null>(null);
  const replayPriceRangeRef = useRef<{ minValue: number; maxValue: number } | null>(null);
  const replayEnabledRef = useRef(false);

  const [chart, setChart] = useState<IChartApi | null>(null);
  const [mainSeries, setMainSeries] = useState<ISeriesApi<SeriesType> | null>(null);

  const {
    enabledIndicators,
    activeDrawingTool,
    showDrawings,
    replay,
    pauseReplay,
    stepReplayForward,
    syncReplayWindow,
  } = useChartStore();
  const { data, loading, error } = useOHLCV(
    symbolId,
    timeframe,
    baseInterval,
    startDate,
    endDate,
    timeWindowFilter
  );

  useAnnotations(symbolId);

  const replayStartIndex = useMemo(
    () => (enableReplay && replay.enabled ? findReplayStartIndex(data, replay.selectedDate) : null),
    [data, enableReplay, replay.enabled, replay.selectedDate]
  );
  const effectiveReplayIndex =
    enableReplay && replay.enabled ? (replay.currentIndex ?? replayStartIndex) : null;
  const visibleData = useMemo(() => {
    if (!enableReplay || !replay.enabled) {
      return data;
    }
    if (effectiveReplayIndex === null) {
      return [];
    }
    return data.slice(0, effectiveReplayIndex + 1);
  }, [data, effectiveReplayIndex, enableReplay, replay.enabled]);
  const replayCutoffTime =
    effectiveReplayIndex !== null && effectiveReplayIndex >= 0 && effectiveReplayIndex < data.length
      ? data[effectiveReplayIndex].time
      : null;

  useEffect(() => {
    if (!enableReplay) {
      return;
    }
    syncReplayWindow(replay.enabled ? replayStartIndex : null, data.length);
  }, [data.length, enableReplay, replay.enabled, replayStartIndex, syncReplayWindow]);

  useEffect(() => {
    const chartApi = chartRef.current;
    if (!enableReplay || !chartApi) {
      return;
    }

    if (replay.enabled && (!replayEnabledRef.current || replayViewportRef.current === null)) {
      replayViewportRef.current = buildReplayViewport(chartApi, data.length);
    }

    if (!replay.enabled) {
      replayViewportRef.current = null;
      replayPriceRangeRef.current = null;
    }

    replayEnabledRef.current = replay.enabled;
  }, [data.length, enableReplay, replay.enabled]);

  useEffect(() => {
    if (!enableReplay || !replay.enabled || !replay.isPlaying) {
      return;
    }
    if (replay.currentIndex === null || replay.totalBars === 0) {
      return;
    }
    if (replay.currentIndex >= replay.totalBars - 1) {
      pauseReplay();
      return;
    }

    const delayMs = Math.max(80, 1000 / replay.speed);
    const timeoutId = window.setTimeout(() => {
      stepReplayForward();
    }, delayMs);

    return () => {
      window.clearTimeout(timeoutId);
    };
  }, [
    enableReplay,
    pauseReplay,
    replay.currentIndex,
    replay.enabled,
    replay.isPlaying,
    replay.speed,
    replay.totalBars,
    stepReplayForward,
  ]);

  useEffect(() => {
    replayPriceRangeRef.current =
      enableReplay && replay.enabled
        ? buildReplayPriceRange(data, effectiveReplayIndex, replayViewportRef.current)
        : null;
  }, [data, effectiveReplayIndex, enableReplay, replay.enabled]);

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const c = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#0f172a" },
        textColor: "#94a3b8",
      },
      grid: {
        vertLines: { color: "#1e293b" },
        horzLines: { color: "#1e293b" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#334155" },
      timeScale: {
        borderColor: "#334155",
        timeVisible: true,
        secondsVisible: false,
      },
      width: el.clientWidth,
      height: el.clientHeight,
    });

    const autoscaleInfoProvider: AutoscaleInfoProvider = (original) => {
      if (!enableReplay || !replayEnabledRef.current || !replayPriceRangeRef.current) {
        return original();
      }

      return {
        priceRange: replayPriceRangeRef.current,
      };
    };

    const candle = c.addCandlestickSeries({
      upColor: "#22c55e",
      downColor: "#ef4444",
      borderUpColor: "#22c55e",
      borderDownColor: "#ef4444",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
      autoscaleInfoProvider,
    });

    const volume = c.addHistogramSeries({
      color: "#334155",
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    c.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.85, bottom: 0 },
    });

    chartRef.current = c;
    candleSeriesRef.current = candle;
    volumeSeriesRef.current = volume;
    setChart(c);
    setMainSeries(candle);

    const ro = new ResizeObserver(() => {
      c.applyOptions({ width: el.clientWidth, height: el.clientHeight });
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      c.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      setChart(null);
      setMainSeries(null);
    };
  }, [enableReplay]);

  useEffect(() => {
    const candle = candleSeriesRef.current;
    const volume = volumeSeriesRef.current;
    if (!candle || !volume) return;

    if (visibleData.length === 0) {
      candle.setData([]);
      volume.setData([]);
      return;
    }

    candle.setData(
      visibleData.map((bar: OHLCVBar) => ({
        time: bar.time as UTCTimestamp,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      }))
    );
    volume.setData(
      visibleData.map((bar: OHLCVBar) => ({
        time: bar.time as UTCTimestamp,
        value: bar.volume,
        color: bar.close >= bar.open ? "rgba(34,197,94,0.4)" : "rgba(239,68,68,0.4)",
      }))
    );
  }, [visibleData]);

  useEffect(() => {
    const chartApi = chartRef.current;
    if (!chartApi) return;

    if (enableReplay && replay.enabled) {
      if (effectiveReplayIndex === null) {
        return;
      }

      const viewport = replayViewportRef.current ?? buildReplayViewport(chartApi, data.length);
      const to = effectiveReplayIndex + viewport.rightPaddingBars;
      const from = Math.max(-0.5, to - viewport.logicalWidth);

      chartApi.timeScale().setVisibleLogicalRange({ from, to });
      return;
    }

    if (visibleData.length === 0) return;

    if (viewRangePreset === "all") {
      chartApi.timeScale().fitContent();
      return;
    }

    const durationMap: Record<Exclude<ChartViewRangePreset, "all">, number> = {
      "1d": 24 * 60 * 60,
      "3d": 3 * 24 * 60 * 60,
      "1w": 7 * 24 * 60 * 60,
      "1m": 30 * 24 * 60 * 60,
    };

    const latestTime = visibleData[visibleData.length - 1].time;
    const earliestTime = visibleData[0].time;
    const from = Math.max(earliestTime, latestTime - durationMap[viewRangePreset]);

    chartApi.timeScale().setVisibleRange({
      from: from as UTCTimestamp,
      to: latestTime as UTCTimestamp,
    });
  }, [data.length, effectiveReplayIndex, enableReplay, replay.enabled, viewRangePreset, visibleData]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    el.style.cursor = !showDrawings || activeDrawingTool === "cursor" ? "default" : "crosshair";
  }, [activeDrawingTool, showDrawings]);

  useIndicatorSeries(
    chart,
    symbolId,
    enabledIndicators,
    timeframe,
    startDate,
    endDate,
    timeWindowFilter,
    enableReplay && replay.enabled ? replayCutoffTime : null
  );
  useDrawingTools(chart, mainSeries, symbolId, svgRef, containerRef, deleteLayerRef);

  return (
    <div className="relative w-full h-full">
      <div ref={containerRef} className="w-full h-full" />
      <svg
        ref={svgRef}
        className="absolute inset-0 w-full h-full pointer-events-none z-20"
        style={{ overflow: "visible" }}
      />
      <div
        ref={deleteLayerRef}
        className="absolute inset-0 w-full h-full pointer-events-none z-30"
      />
      <FibFloatingControls />
      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-slate-900/60">
          <span className="text-slate-400 text-sm">Loading...</span>
        </div>
      )}
      {error && (
        <div className="absolute inset-0 flex items-center justify-center">
          <span className="text-red-400 text-sm">{error}</span>
        </div>
      )}
      {!symbolId && !loading && (
        <div className="absolute inset-0 flex items-center justify-center">
          <span className="text-slate-500 text-sm">Select a symbol to view chart</span>
        </div>
      )}
    </div>
  );
}
