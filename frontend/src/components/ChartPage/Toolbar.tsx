import { useEffect, useMemo, useState } from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { deleteAnnotation } from "../../api/annotationApi";
import { useChartStore } from "../../store/chartStore";
import {
  INDICATOR_DEFS,
  type ChartViewRangePreset,
  type DrawingTool,
  type IndicatorParams,
} from "../../types";
import { getTimeframeOptions, intervalToSeconds, normalizeTimeframe } from "../../utils/timeframe";
import { IndicatorParamsModal } from "./IndicatorParamsModal";

const DRAWING_TOOLS: { id: DrawingTool; label: string; icon: string }[] = [
  { id: "cursor", label: "Cursor", icon: "↖" },
  { id: "hline", label: "H-Line", icon: "—" },
  { id: "trendline", label: "Trend Line", icon: "╱" },
  { id: "fibonacci", label: "Fib", icon: "φ" },
  { id: "rectangle", label: "Rectangle", icon: "▭" },
  { id: "text", label: "Text", icon: "T" },
];

const DRAWING_TOOL_HINTS: Record<DrawingTool, { title: string; description: string }> = {
  cursor: {
    title: "Cursor",
    description: "Select, move, or edit existing drawings on the chart.",
  },
  hline: {
    title: "Horizontal Line",
    description: "Click once on the chart to place a support or resistance line.",
  },
  trendline: {
    title: "Trend Line",
    description: "Click twice to set the start and end points of the line.",
  },
  fibonacci: {
    title: "Fibonacci Retracement",
    description: "Click twice to set the swing high/low and generate retracement levels.",
  },
  rectangle: {
    title: "Rectangle Highlight",
    description: "Click twice to mark a highlighted price zone on the chart.",
  },
  text: {
    title: "Text Label",
    description: "Click once to place a note and enter its text.",
  },
};

const VIEW_RANGE_PRESETS: { id: ChartViewRangePreset; label: string }[] = [
  { id: "1d", label: "1D" },
  { id: "3d", label: "3D" },
  { id: "1w", label: "1W" },
  { id: "1m", label: "1M" },
  { id: "all", label: "All" },
];

const REPLAY_SPEED_OPTIONS = [
  { value: 0.5, label: "0.5x" },
  { value: 1, label: "1x" },
  { value: 2, label: "2x" },
  { value: 4, label: "4x" },
  { value: 8, label: "8x" },
];

export function Toolbar() {
  const {
    enabledIndicators,
    activeSymbol,
    selectedTimeframe,
    dateRange,
    viewRangePreset,
    timeWindowFilter,
    replay,
    showDrawings,
    activeDrawingTool,
    toggleIndicator,
    setIndicatorParams,
    setSelectedTimeframe,
    setDateRange,
    setViewRangePreset,
    updateTimeWindowFilter,
    setReplaySelectedDate,
    setReplaySpeed,
    startReplay,
    stopReplay,
    playReplay,
    pauseReplay,
    stepReplayForward,
    setShowDrawings,
    setDrawingTool,
    annotations,
    setAnnotations,
  } = useChartStore();

  const [pendingIndicator, setPendingIndicator] = useState<string | null>(null);
  const [replayPanelOpen, setReplayPanelOpen] = useState(false);
  const drawingToolHint = DRAWING_TOOL_HINTS[activeDrawingTool];

  const timeframeOptions = useMemo(
    () => (activeSymbol ? getTimeframeOptions(activeSymbol.interval) : []),
    [activeSymbol]
  );
  const showTimeWindowFilter = useMemo(() => {
    if (!activeSymbol) return false;
    const seconds = intervalToSeconds(activeSymbol.interval);
    return seconds !== null && seconds < 24 * 60 * 60;
  }, [activeSymbol]);
  const replayMinDate = dateRange.startDate ?? activeSymbol?.start_date ?? undefined;
  const replayMaxDate = dateRange.endDate ?? activeSymbol?.end_date ?? undefined;
  const replayHasBars = replay.totalBars > 0;
  const replayCurrentIndex = replay.currentIndex;
  const replayHasCursor =
    replay.enabled && replayCurrentIndex !== null && replay.totalBars > 0;
  const replayAtEnd =
    replayCurrentIndex !== null && replayHasCursor && replayCurrentIndex >= replay.totalBars - 1;
  const replayStatus = replay.enabled
    ? replayAtEnd
      ? `Replay finished at bar ${replayCurrentIndex! + 1} / ${replay.totalBars}`
      : replayHasCursor
        ? `Bar ${replayCurrentIndex! + 1} / ${replay.totalBars}`
        : replayHasBars
          ? "Preparing replay window..."
          : "No bars available for the current filters."
    : "Hide future bars and reveal one candle at a time.";
  const replayPanelVisible = activeSymbol && (replay.enabled || replayPanelOpen);
  const replayButtonActive = Boolean(replayPanelVisible);

  useEffect(() => {
    if (!activeSymbol || !selectedTimeframe) return;
    const normalizedSelected = normalizeTimeframe(selectedTimeframe);
    if (!timeframeOptions.some((option) => option.value === normalizedSelected)) {
      setSelectedTimeframe(timeframeOptions[0]?.value ?? normalizeTimeframe(activeSymbol.interval));
    }
  }, [activeSymbol, selectedTimeframe, setSelectedTimeframe, timeframeOptions]);

  const handleStartDateChange = (value: string) => {
    const startDate = value || null;
    const endDate =
      startDate && dateRange.endDate && startDate > dateRange.endDate
        ? startDate
        : dateRange.endDate;
    setDateRange({ startDate, endDate });
  };

  const handleEndDateChange = (value: string) => {
    const endDate = value || null;
    const startDate =
      endDate && dateRange.startDate && endDate < dateRange.startDate
        ? endDate
        : dateRange.startDate;
    setDateRange({ startDate, endDate });
  };

  const handleIndicatorClick = (id: string) => {
    const indicatorDef = INDICATOR_DEFS.find((def) => def.id === id)!;
    if (enabledIndicators[id]) {
      toggleIndicator(id, indicatorDef.defaultParams);
      return;
    }

    if (indicatorDef.paramFields.length === 0) {
      toggleIndicator(id, indicatorDef.defaultParams);
      return;
    }

    setPendingIndicator(id);
  };

  const handleParamsConfirm = (params: IndicatorParams) => {
    if (!pendingIndicator) return;
    if (enabledIndicators[pendingIndicator]) {
      setIndicatorParams(pendingIndicator, params);
    } else {
      toggleIndicator(pendingIndicator, params);
    }
    setPendingIndicator(null);
  };

  const handleClearDrawings = async () => {
    const annotationIds = annotations.map((annotation) => annotation.id);
    setAnnotations([]);
    await Promise.allSettled(annotationIds.map((annotationId) => deleteAnnotation(annotationId)));
  };

  const handleToggleDrawingsVisibility = () => {
    const nextShowDrawings = !showDrawings;
    setShowDrawings(nextShowDrawings);
    if (!nextShowDrawings) {
      setDrawingTool("cursor");
    }
  };

  const handleReplayButtonClick = () => {
    if (!activeSymbol) {
      return;
    }
    if (replay.enabled) {
      setReplayPanelOpen(true);
      return;
    }
    setReplayPanelOpen((open) => !open);
  };

  const handleCloseReplayPanel = () => {
    if (replay.enabled) {
      stopReplay();
    }
    setReplayPanelOpen(false);
  };

  return (
    <div className="flex items-center gap-3 px-3 py-2 bg-slate-800 border-b border-slate-700 flex-wrap">
      <button
        onClick={handleReplayButtonClick}
        disabled={!activeSymbol}
        className={`inline-flex h-8 items-center gap-2 rounded-md border px-3 text-xs font-medium transition-colors ${
          replayButtonActive
            ? "border-slate-500 bg-slate-950 text-slate-100 shadow-[0_0_0_1px_rgba(148,163,184,0.08)]"
            : "border-slate-700 bg-slate-800 text-slate-300 hover:border-slate-500 hover:bg-slate-700"
        } disabled:cursor-not-allowed disabled:border-slate-800 disabled:bg-slate-900 disabled:text-slate-600`}
      >
        <span className="text-[11px] tracking-[0.16em] uppercase">Replay</span>
      </button>

      {replayPanelVisible && (
        <div className="inline-flex min-h-8 items-center gap-1 rounded-md border border-slate-700 bg-slate-950 px-1.5 py-1 shadow-[0_8px_24px_rgba(15,23,42,0.22)]">
          <div className="inline-flex items-center rounded px-2 py-1 text-[11px] text-slate-300">
            <span className="mr-2 text-slate-500">Select date</span>
            <input
              type="date"
              value={replay.selectedDate ?? ""}
              min={replayMinDate}
              max={replayMaxDate}
              onChange={(event) => setReplaySelectedDate(event.target.value || null)}
              className="rounded bg-transparent px-1 py-0.5 text-[11px] text-slate-100 focus:outline-none"
            />
          </div>
          <div className="h-5 w-px bg-slate-800" />
          <button
            onClick={() => startReplay()}
            disabled={!replay.selectedDate}
            className="inline-flex h-7 items-center rounded px-2.5 text-[11px] text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100 disabled:cursor-not-allowed disabled:text-slate-600"
          >
            {replay.enabled ? "Restart" : "Start"}
          </button>
          <button
            onClick={() => {
              if (replay.isPlaying) {
                pauseReplay();
              } else {
                playReplay();
              }
            }}
            disabled={!replayHasCursor || (!replay.isPlaying && replayAtEnd)}
            className="inline-flex h-7 items-center rounded px-2.5 text-[11px] text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100 disabled:cursor-not-allowed disabled:text-slate-600"
          >
            {replay.isPlaying ? "Pause" : "Play"}
          </button>
          <button
            onClick={() => stepReplayForward()}
            disabled={!replay.enabled || !replayHasBars || replayAtEnd}
            className="inline-flex h-7 items-center rounded px-2.5 text-[11px] text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100 disabled:cursor-not-allowed disabled:text-slate-600"
          >
            Next
          </button>
          <div className="h-5 w-px bg-slate-800" />
          <select
            value={String(replay.speed)}
            onChange={(event) => setReplaySpeed(Number(event.target.value))}
            className="h-7 rounded bg-transparent px-2 text-[11px] text-slate-300 focus:outline-none"
          >
            {REPLAY_SPEED_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <div className="h-5 w-px bg-slate-800" />
          <div className="min-w-[150px] px-2 text-[11px] text-slate-500">
            {replayStatus}
          </div>
          <button
            onClick={handleCloseReplayPanel}
            className="inline-flex h-7 items-center rounded px-2 text-[11px] text-slate-500 transition-colors hover:bg-slate-800 hover:text-slate-200"
          >
            Close
          </button>
        </div>
      )}

      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button className="px-3 py-1.5 text-sm bg-slate-700 hover:bg-slate-600 text-slate-200 rounded flex items-center gap-1.5 transition-colors">
            Indicators
            <span className="text-xs text-slate-400">▾</span>
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content
            className="bg-slate-800 border border-slate-700 rounded-lg p-1 shadow-xl z-50 min-w-36"
            sideOffset={4}
          >
            {INDICATOR_DEFS.map((def) => (
              <DropdownMenu.Item
                key={def.id}
                className="flex items-center justify-between gap-4 px-3 py-1.5 rounded text-sm cursor-pointer hover:bg-slate-700 outline-none"
                onSelect={(event) => {
                  event.preventDefault();
                  handleIndicatorClick(def.id);
                }}
              >
                <span className={enabledIndicators[def.id] ? "text-amber-400" : "text-slate-300"}>
                  {def.label}
                </span>
                {enabledIndicators[def.id] && <span className="text-amber-400 text-xs">✓</span>}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>

      {timeframeOptions.length > 0 && (
        <>
          <div className="w-px h-5 bg-slate-600" />
          <div className="flex items-center gap-1">
            {timeframeOptions.map((option) => {
              const active = selectedTimeframe
                ? normalizeTimeframe(selectedTimeframe) === option.value
                : false;

              return (
                <button
                  key={option.value}
                  onClick={() => setSelectedTimeframe(option.value)}
                  className={`px-2.5 py-1 text-xs rounded transition-colors ${
                    active
                      ? "bg-amber-500 text-slate-900"
                      : "bg-slate-700 hover:bg-slate-600 text-slate-300"
                  }`}
                >
                  {option.label}
                </button>
              );
            })}
          </div>
        </>
      )}

      <div className="w-px h-5 bg-slate-600" />
      <div className="flex items-center gap-1">
        {VIEW_RANGE_PRESETS.map((preset) => (
          <button
            key={preset.id}
            onClick={() => setViewRangePreset(preset.id)}
            className={`px-2.5 py-1 text-xs rounded transition-colors ${
              viewRangePreset === preset.id
                ? "bg-amber-500 text-slate-900"
                : "bg-slate-700 hover:bg-slate-600 text-slate-300"
            }`}
          >
            {preset.label}
          </button>
        ))}
      </div>

      {activeSymbol && (
        <>
          <div className="w-px h-5 bg-slate-600" />
          <div className="flex items-center gap-2 flex-wrap">
            <input
              type="date"
              value={dateRange.startDate ?? ""}
              min={activeSymbol.start_date ?? undefined}
              max={dateRange.endDate ?? activeSymbol.end_date ?? undefined}
              onChange={(event) => handleStartDateChange(event.target.value)}
              className="bg-slate-700 border border-slate-600 rounded px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-amber-500"
            />
            <span className="text-slate-500 text-xs">~</span>
            <input
              type="date"
              value={dateRange.endDate ?? ""}
              min={dateRange.startDate ?? activeSymbol.start_date ?? undefined}
              max={activeSymbol.end_date ?? undefined}
              onChange={(event) => handleEndDateChange(event.target.value)}
              className="bg-slate-700 border border-slate-600 rounded px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-amber-500"
            />
            <button
              onClick={() => setDateRange({
                startDate: activeSymbol.start_date ?? null,
                endDate: activeSymbol.end_date ?? null,
              })}
              className="px-2 py-1 text-xs rounded bg-slate-700 hover:bg-slate-600 text-slate-300 transition-colors"
            >
              Full
            </button>
          </div>
        </>
      )}

      {showTimeWindowFilter && (
        <>
          <div className="w-px h-5 bg-slate-600" />
          <div className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/70 px-2 py-1.5">
            <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={timeWindowFilter.enabled}
                onChange={(event) => updateTimeWindowFilter({ enabled: event.target.checked })}
                className="rounded border-slate-600 bg-slate-700 text-amber-500 focus:ring-amber-500"
              />
              <span>Time Filter</span>
            </label>
            <input
              type="time"
              step={60}
              value={timeWindowFilter.startTime}
              disabled={!timeWindowFilter.enabled}
              onChange={(event) => updateTimeWindowFilter({ startTime: event.target.value })}
              className="rounded border border-slate-600 bg-slate-700 px-2 py-1 text-xs text-slate-200 focus:border-amber-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-40"
            />
            <span className="text-slate-500 text-xs">to</span>
            <input
              type="time"
              step={60}
              value={timeWindowFilter.endTime}
              disabled={!timeWindowFilter.enabled}
              onChange={(event) => updateTimeWindowFilter({ endTime: event.target.value })}
              className="rounded border border-slate-600 bg-slate-700 px-2 py-1 text-xs text-slate-200 focus:border-amber-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-40"
            />
            <span className="hidden text-[10px] text-slate-500 xl:inline">no TZ conversion</span>
          </div>
        </>
      )}

      <div className="w-px h-5 bg-slate-600" />

      <div className="flex items-center gap-1">
        {DRAWING_TOOLS.map((tool) => (
          <button
            key={tool.id}
            title={DRAWING_TOOL_HINTS[tool.id].description}
            onClick={() => setDrawingTool(tool.id)}
            className={`min-w-8 h-8 px-2 text-sm rounded flex items-center justify-center transition-colors border ${
              activeDrawingTool === tool.id
                ? "bg-amber-500 text-slate-900 border-amber-300 shadow-[0_0_0_1px_rgba(253,224,71,0.4)]"
                : "bg-slate-700 hover:bg-slate-600 text-slate-300 border-slate-600"
            }`}
          >
            {tool.icon}
          </button>
        ))}
      </div>

      <div className="min-w-[220px] px-3 py-2 rounded-lg border border-amber-500/30 bg-amber-500/10">
        <div className="text-[11px] font-medium text-amber-300">
          {drawingToolHint.title}
        </div>
        <div className="text-[11px] text-slate-300">
          {drawingToolHint.description}
        </div>
      </div>

      {annotations.length > 0 && (
        <>
          <div className="w-px h-5 bg-slate-600" />
          <button
            onClick={handleToggleDrawingsVisibility}
            className={`px-2 py-1 text-xs transition-colors ${
              showDrawings
                ? "text-slate-400 hover:text-slate-200"
                : "text-amber-300 hover:text-amber-200"
            }`}
          >
            {showDrawings ? "Hide drawings" : "Show drawings"}
          </button>
          <button
            onClick={() => { void handleClearDrawings(); }}
            className="px-2 py-1 text-xs text-slate-400 hover:text-red-400 transition-colors"
          >
            Clear drawings
          </button>
        </>
      )}

      {pendingIndicator && (
        <IndicatorParamsModal
          def={INDICATOR_DEFS.find((def) => def.id === pendingIndicator)!}
          currentParams={enabledIndicators[pendingIndicator] ?? {}}
          onConfirm={handleParamsConfirm}
          onCancel={() => setPendingIndicator(null)}
        />
      )}
    </div>
  );
}
