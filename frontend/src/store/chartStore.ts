import { create } from "zustand";
import type {
  Annotation,
  ChartDateRange,
  ChartReplayState,
  ChartViewRangePreset,
  DrawingTool,
  FibLevelSetting,
  IndicatorParams,
  SymbolMeta,
  TimeWindowFilter,
} from "../types";
import { coerceFibLevelSettings, DEFAULT_FIB_LEVELS } from "../utils/fibonacci";

const FIB_LEVELS_STORAGE_KEY = "bar-plot:fib-level-settings";
const SYMBOL_CHART_SETTINGS_STORAGE_KEY = "bar-plot:symbol-chart-settings";
const DEFAULT_VIEW_RANGE_PRESET: ChartViewRangePreset = "3d";
const DEFAULT_TIME_WINDOW_FILTER: TimeWindowFilter = {
  enabled: false,
  startTime: "08:30",
  endTime: "15:00",
};
const DEFAULT_REPLAY_SPEED = 1;
const VIEW_RANGE_PRESETS = new Set<ChartViewRangePreset>(["1d", "3d", "1w", "1m", "all"]);
const INDICATOR_PARAM_KEYS: (keyof IndicatorParams)[] = [
  "period",
  "fast",
  "slow",
  "signal",
  "std_dev",
];

interface SymbolChartSettings {
  selectedTimeframe: string | null;
  dateRange: ChartDateRange;
  viewRangePreset: ChartViewRangePreset;
  timeWindowFilter: TimeWindowFilter;
  showDrawings: boolean;
  enabledIndicators: Record<string, IndicatorParams>;
}

interface ChartState {
  symbols: SymbolMeta[];
  activeSymbol: SymbolMeta | null;
  selectedTimeframe: string | null;
  dateRange: ChartDateRange;
  viewRangePreset: ChartViewRangePreset;
  timeWindowFilter: TimeWindowFilter;
  replay: ChartReplayState;
  showDrawings: boolean;
  enabledIndicators: Record<string, IndicatorParams>;
  annotations: Annotation[];
  activeDrawingTool: DrawingTool;
  fibLevels: FibLevelSetting[];

  setSymbols: (symbols: SymbolMeta[]) => void;
  setActiveSymbol: (s: SymbolMeta | null) => void;
  setSelectedTimeframe: (timeframe: string | null) => void;
  setDateRange: (dateRange: ChartDateRange) => void;
  setViewRangePreset: (preset: ChartViewRangePreset) => void;
  setTimeWindowFilter: (filter: TimeWindowFilter) => void;
  updateTimeWindowFilter: (patch: Partial<TimeWindowFilter>) => void;
  setReplaySelectedDate: (selectedDate: string | null) => void;
  setReplaySpeed: (speed: number) => void;
  startReplay: () => void;
  stopReplay: () => void;
  playReplay: () => void;
  pauseReplay: () => void;
  stepReplayForward: () => void;
  syncReplayWindow: (startIndex: number | null, totalBars: number) => void;
  setShowDrawings: (showDrawings: boolean) => void;
  toggleIndicator: (id: string, params: IndicatorParams) => void;
  setIndicatorParams: (id: string, params: IndicatorParams) => void;
  setDrawingTool: (tool: DrawingTool) => void;
  setFibLevels: (levels: FibLevelSetting[]) => void;
  updateFibLevel: (index: number, patch: Partial<FibLevelSetting>) => void;
  addFibLevel: () => void;
  removeFibLevel: (index: number) => void;
  resetFibLevels: () => void;
  setAnnotations: (annotations: Annotation[]) => void;
  addAnnotation: (a: Annotation) => void;
  removeAnnotation: (id: number) => void;
  updateAnnotation: (a: Annotation) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function cloneFibLevels(levels: FibLevelSetting[]): FibLevelSetting[] {
  return levels.map((level) => ({ ...level }));
}

function cloneDateRange(dateRange: ChartDateRange): ChartDateRange {
  return {
    startDate: dateRange.startDate,
    endDate: dateRange.endDate,
  };
}

function cloneTimeWindowFilter(filter: TimeWindowFilter): TimeWindowFilter {
  return {
    enabled: filter.enabled,
    startTime: filter.startTime,
    endTime: filter.endTime,
  };
}

function cloneEnabledIndicators(
  indicators: Record<string, IndicatorParams>
): Record<string, IndicatorParams> {
  return Object.fromEntries(
    Object.entries(indicators).map(([id, params]) => [id, { ...params }])
  );
}

function cloneSymbolChartSettings(settings: SymbolChartSettings): SymbolChartSettings {
  return {
    selectedTimeframe: settings.selectedTimeframe,
    dateRange: cloneDateRange(settings.dateRange),
    viewRangePreset: settings.viewRangePreset,
    timeWindowFilter: cloneTimeWindowFilter(settings.timeWindowFilter),
    showDrawings: settings.showDrawings,
    enabledIndicators: cloneEnabledIndicators(settings.enabledIndicators),
  };
}

function normalizeSelectedTimeframe(
  timeframe: string | null | undefined,
  symbol: SymbolMeta | null
): string | null {
  if (typeof timeframe === "string" && timeframe.trim()) {
    return timeframe;
  }
  return symbol?.interval ?? null;
}

function normalizeDateRange(dateRange: ChartDateRange, symbol: SymbolMeta | null): ChartDateRange {
  let startDate = dateRange.startDate;
  let endDate = dateRange.endDate;

  if (!startDate && symbol?.start_date) {
    startDate = symbol.start_date;
  }
  if (!endDate && symbol?.end_date) {
    endDate = symbol.end_date;
  }

  if (symbol?.start_date && startDate && startDate < symbol.start_date) {
    startDate = symbol.start_date;
  }
  if (symbol?.end_date && endDate && endDate > symbol.end_date) {
    endDate = symbol.end_date;
  }

  if (startDate && endDate && startDate > endDate) {
    startDate = endDate;
  }

  return { startDate, endDate };
}

function resolveReplaySelectedDate(
  selectedDate: string | null | undefined,
  dateRange: ChartDateRange,
  symbol: SymbolMeta | null
): string | null {
  const minDate = dateRange.startDate ?? symbol?.start_date ?? null;
  const maxDate = dateRange.endDate ?? symbol?.end_date ?? null;

  if (!selectedDate) {
    return minDate ?? maxDate ?? null;
  }
  if (minDate && selectedDate < minDate) {
    return minDate;
  }
  if (maxDate && selectedDate > maxDate) {
    return maxDate;
  }
  return selectedDate;
}

function coerceTimeValue(value: unknown, fallback: string): string {
  return typeof value === "string" && /^\d{2}:\d{2}$/.test(value) ? value : fallback;
}

function normalizeTimeWindowFilter(filter: TimeWindowFilter): TimeWindowFilter {
  return {
    enabled: Boolean(filter.enabled),
    startTime: coerceTimeValue(filter.startTime, DEFAULT_TIME_WINDOW_FILTER.startTime),
    endTime: coerceTimeValue(filter.endTime, DEFAULT_TIME_WINDOW_FILTER.endTime),
  };
}

function coerceViewRangePreset(value: unknown): ChartViewRangePreset {
  return typeof value === "string" && VIEW_RANGE_PRESETS.has(value as ChartViewRangePreset)
    ? (value as ChartViewRangePreset)
    : DEFAULT_VIEW_RANGE_PRESET;
}

function coerceBoolean(value: unknown, fallback: boolean): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function coerceEnabledIndicators(raw: unknown): Record<string, IndicatorParams> {
  if (!isRecord(raw)) {
    return {};
  }

  const indicators: Record<string, IndicatorParams> = {};
  for (const [indicatorId, params] of Object.entries(raw)) {
    if (!isRecord(params)) {
      continue;
    }

    const normalized: IndicatorParams = {};
    for (const key of INDICATOR_PARAM_KEYS) {
      const value = params[key];
      if (typeof value === "number" && Number.isFinite(value)) {
        normalized[key] = value;
      }
    }
    indicators[indicatorId] = normalized;
  }

  return indicators;
}

function buildSymbolStorageKey(symbol: Pick<SymbolMeta, "exchange" | "symbol" | "interval">): string {
  return `${symbol.exchange}:${symbol.symbol}:${symbol.interval}`.toUpperCase();
}

function createDefaultSymbolChartSettings(symbol: SymbolMeta | null): SymbolChartSettings {
  return {
    selectedTimeframe: symbol?.interval ?? null,
    dateRange: normalizeDateRange(
      {
        startDate: symbol?.start_date ?? null,
        endDate: symbol?.end_date ?? null,
      },
      symbol
    ),
    viewRangePreset: DEFAULT_VIEW_RANGE_PRESET,
    timeWindowFilter: cloneTimeWindowFilter(DEFAULT_TIME_WINDOW_FILTER),
    showDrawings: true,
    enabledIndicators: {},
  };
}

function createReplayState(
  selectedDate: string | null,
  speed = DEFAULT_REPLAY_SPEED
): ChartReplayState {
  return {
    enabled: false,
    isPlaying: false,
    selectedDate,
    speed,
    startIndex: null,
    currentIndex: null,
    totalBars: 0,
  };
}

function resetReplayState(
  replay: ChartReplayState,
  selectedDate = replay.selectedDate
): ChartReplayState {
  return {
    ...replay,
    enabled: false,
    isPlaying: false,
    selectedDate,
    startIndex: null,
    currentIndex: null,
    totalBars: 0,
  };
}

function loadFibLevels(): FibLevelSetting[] {
  if (typeof window === "undefined") {
    return cloneFibLevels(DEFAULT_FIB_LEVELS);
  }

  try {
    const raw = window.localStorage.getItem(FIB_LEVELS_STORAGE_KEY);
    if (!raw) {
      return cloneFibLevels(DEFAULT_FIB_LEVELS);
    }
    const parsed = coerceFibLevelSettings(JSON.parse(raw));
    return parsed ?? cloneFibLevels(DEFAULT_FIB_LEVELS);
  } catch {
    return cloneFibLevels(DEFAULT_FIB_LEVELS);
  }
}

function saveFibLevels(levels: FibLevelSetting[]) {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(FIB_LEVELS_STORAGE_KEY, JSON.stringify(levels));
}

function loadSymbolChartSettingsMap(): Record<string, unknown> {
  if (typeof window === "undefined") {
    return {};
  }

  try {
    const raw = window.localStorage.getItem(SYMBOL_CHART_SETTINGS_STORAGE_KEY);
    if (!raw) {
      return {};
    }

    const parsed = JSON.parse(raw);
    return isRecord(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function saveSymbolChartSettingsMap(map: Record<string, unknown>) {
  if (typeof window === "undefined") {
    return;
  }

  window.localStorage.setItem(SYMBOL_CHART_SETTINGS_STORAGE_KEY, JSON.stringify(map));
}

function loadSymbolChartSettings(symbol: SymbolMeta): SymbolChartSettings {
  const defaults = createDefaultSymbolChartSettings(symbol);
  const settingsMap = loadSymbolChartSettingsMap();
  const rawSettings = settingsMap[buildSymbolStorageKey(symbol)];

  if (!isRecord(rawSettings)) {
    return defaults;
  }

  return {
    selectedTimeframe: normalizeSelectedTimeframe(rawSettings.selectedTimeframe as string | null, symbol),
    dateRange: normalizeDateRange(
      {
        startDate:
          typeof rawSettings.dateRange === "object" &&
          rawSettings.dateRange !== null &&
          "startDate" in rawSettings.dateRange &&
          typeof rawSettings.dateRange.startDate === "string"
            ? rawSettings.dateRange.startDate
            : defaults.dateRange.startDate,
        endDate:
          typeof rawSettings.dateRange === "object" &&
          rawSettings.dateRange !== null &&
          "endDate" in rawSettings.dateRange &&
          typeof rawSettings.dateRange.endDate === "string"
            ? rawSettings.dateRange.endDate
            : defaults.dateRange.endDate,
      },
      symbol
    ),
    viewRangePreset: coerceViewRangePreset(rawSettings.viewRangePreset),
    timeWindowFilter: normalizeTimeWindowFilter({
      enabled:
        typeof rawSettings.timeWindowFilter === "object" &&
        rawSettings.timeWindowFilter !== null &&
        "enabled" in rawSettings.timeWindowFilter
          ? Boolean(rawSettings.timeWindowFilter.enabled)
          : defaults.timeWindowFilter.enabled,
      startTime:
        typeof rawSettings.timeWindowFilter === "object" &&
        rawSettings.timeWindowFilter !== null &&
        "startTime" in rawSettings.timeWindowFilter
          ? String(rawSettings.timeWindowFilter.startTime)
          : defaults.timeWindowFilter.startTime,
      endTime:
        typeof rawSettings.timeWindowFilter === "object" &&
        rawSettings.timeWindowFilter !== null &&
        "endTime" in rawSettings.timeWindowFilter
          ? String(rawSettings.timeWindowFilter.endTime)
          : defaults.timeWindowFilter.endTime,
    }),
    showDrawings: coerceBoolean(rawSettings.showDrawings, defaults.showDrawings),
    enabledIndicators: coerceEnabledIndicators(rawSettings.enabledIndicators),
  };
}

function persistSymbolChartSettings(symbol: SymbolMeta, settings: SymbolChartSettings) {
  const settingsMap = loadSymbolChartSettingsMap();
  settingsMap[buildSymbolStorageKey(symbol)] = cloneSymbolChartSettings(settings);
  saveSymbolChartSettingsMap(settingsMap);
}

function buildPersistedSettings(
  state: Pick<
    ChartState,
    | "activeSymbol"
    | "selectedTimeframe"
    | "dateRange"
    | "viewRangePreset"
    | "timeWindowFilter"
    | "showDrawings"
    | "enabledIndicators"
  >,
  overrides: Partial<SymbolChartSettings> = {}
): SymbolChartSettings {
  return {
    selectedTimeframe: normalizeSelectedTimeframe(
      overrides.selectedTimeframe ?? state.selectedTimeframe,
      state.activeSymbol
    ),
    dateRange: normalizeDateRange(
      overrides.dateRange ? cloneDateRange(overrides.dateRange) : cloneDateRange(state.dateRange),
      state.activeSymbol
    ),
    viewRangePreset: overrides.viewRangePreset ?? state.viewRangePreset,
    timeWindowFilter: normalizeTimeWindowFilter(
      overrides.timeWindowFilter
        ? cloneTimeWindowFilter(overrides.timeWindowFilter)
        : cloneTimeWindowFilter(state.timeWindowFilter)
    ),
    showDrawings: overrides.showDrawings ?? state.showDrawings,
    enabledIndicators: cloneEnabledIndicators(
      overrides.enabledIndicators ?? state.enabledIndicators
    ),
  };
}

export const useChartStore = create<ChartState>((set, get) => ({
  symbols: [],
  activeSymbol: null,
  selectedTimeframe: null,
  dateRange: { startDate: null, endDate: null },
  viewRangePreset: DEFAULT_VIEW_RANGE_PRESET,
  timeWindowFilter: cloneTimeWindowFilter(DEFAULT_TIME_WINDOW_FILTER),
  replay: createReplayState(null),
  showDrawings: true,
  enabledIndicators: {},
  annotations: [],
  activeDrawingTool: "cursor",
  fibLevels: loadFibLevels(),

  setSymbols: (symbols) => set({ symbols }),
  setActiveSymbol: (s) =>
    set((state) => {
      if (!s) {
        return {
          activeSymbol: null,
          selectedTimeframe: null,
          dateRange: { startDate: null, endDate: null },
          viewRangePreset: DEFAULT_VIEW_RANGE_PRESET,
          timeWindowFilter: cloneTimeWindowFilter(DEFAULT_TIME_WINDOW_FILTER),
          replay: createReplayState(null, state.replay.speed),
          showDrawings: true,
          annotations: [],
          enabledIndicators: {},
        };
      }

      const restoredSettings = loadSymbolChartSettings(s);
      const replayDate = resolveReplaySelectedDate(
        state.replay.selectedDate,
        restoredSettings.dateRange,
        s
      );
      return {
        activeSymbol: s,
        selectedTimeframe: restoredSettings.selectedTimeframe,
        dateRange: restoredSettings.dateRange,
        viewRangePreset: restoredSettings.viewRangePreset,
        timeWindowFilter: restoredSettings.timeWindowFilter,
        replay: createReplayState(replayDate, state.replay.speed),
        showDrawings: restoredSettings.showDrawings,
        annotations: [],
        enabledIndicators: restoredSettings.enabledIndicators,
      };
    }),
  setSelectedTimeframe: (timeframe) =>
    set((state) => {
      const selectedTimeframe = normalizeSelectedTimeframe(timeframe, state.activeSymbol);
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { selectedTimeframe })
        );
      }
      return {
        selectedTimeframe,
        replay: resetReplayState(state.replay),
      };
    }),
  setDateRange: (dateRange) =>
    set((state) => {
      const nextDateRange = normalizeDateRange(dateRange, state.activeSymbol);
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { dateRange: nextDateRange })
        );
      }
      return {
        dateRange: nextDateRange,
        replay: resetReplayState(
          state.replay,
          resolveReplaySelectedDate(state.replay.selectedDate, nextDateRange, state.activeSymbol)
        ),
      };
    }),
  setViewRangePreset: (preset) =>
    set((state) => {
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { viewRangePreset: preset })
        );
      }
      return { viewRangePreset: preset };
    }),
  setTimeWindowFilter: (timeWindowFilter) =>
    set((state) => {
      const nextFilter = normalizeTimeWindowFilter(timeWindowFilter);
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { timeWindowFilter: nextFilter })
        );
      }
      return {
        timeWindowFilter: nextFilter,
        replay: resetReplayState(state.replay),
      };
    }),
  updateTimeWindowFilter: (patch) =>
    set((state) => {
      const nextFilter = normalizeTimeWindowFilter({
        ...state.timeWindowFilter,
        ...patch,
      });
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { timeWindowFilter: nextFilter })
        );
      }
      return {
        timeWindowFilter: nextFilter,
        replay: resetReplayState(state.replay),
      };
    }),
  setReplaySelectedDate: (selectedDate) =>
    set((state) => {
      const nextSelectedDate = resolveReplaySelectedDate(
        selectedDate,
        state.dateRange,
        state.activeSymbol
      );
      return {
        replay: {
          ...state.replay,
          isPlaying: false,
          selectedDate: nextSelectedDate,
          startIndex: null,
          currentIndex: state.replay.enabled ? null : state.replay.currentIndex,
        },
      };
    }),
  setReplaySpeed: (speed) =>
    set((state) => ({
      replay: {
        ...state.replay,
        speed,
      },
    })),
  startReplay: () =>
    set((state) => ({
      replay: {
        ...state.replay,
        enabled: true,
        isPlaying: false,
        startIndex: null,
        currentIndex: null,
      },
    })),
  stopReplay: () =>
    set((state) => ({
      replay: resetReplayState(state.replay),
    })),
  playReplay: () =>
    set((state) => {
      if (!state.replay.enabled || state.replay.totalBars === 0) {
        return {};
      }
      if (state.replay.currentIndex !== null && state.replay.currentIndex >= state.replay.totalBars - 1) {
        return {};
      }
      return {
        replay: {
          ...state.replay,
          isPlaying: true,
        },
      };
    }),
  pauseReplay: () =>
    set((state) => ({
      replay: {
        ...state.replay,
        isPlaying: false,
      },
    })),
  stepReplayForward: () =>
    set((state) => {
      if (!state.replay.enabled || state.replay.totalBars === 0) {
        return {};
      }

      const fallbackIndex = state.replay.startIndex ?? 0;
      const baseIndex =
        state.replay.currentIndex === null ? fallbackIndex : state.replay.currentIndex;
      const nextIndex = Math.min(baseIndex + 1, state.replay.totalBars - 1);

      return {
        replay: {
          ...state.replay,
          currentIndex: nextIndex,
          isPlaying: nextIndex < state.replay.totalBars - 1 && state.replay.isPlaying,
        },
      };
    }),
  syncReplayWindow: (startIndex, totalBars) =>
    set((state) => {
      const safeTotalBars = Math.max(0, totalBars);
      if (!state.replay.enabled) {
        return {
          replay: {
            ...state.replay,
            totalBars: safeTotalBars,
          },
        };
      }

      if (safeTotalBars === 0 || startIndex === null) {
        return {
          replay: {
            ...state.replay,
            isPlaying: false,
            startIndex: null,
            currentIndex: null,
            totalBars: safeTotalBars,
          },
        };
      }

      const safeStartIndex = Math.min(Math.max(startIndex, 0), safeTotalBars - 1);
      const nextCurrentIndex =
        state.replay.currentIndex === null ||
        state.replay.currentIndex < safeStartIndex ||
        state.replay.currentIndex >= safeTotalBars
          ? safeStartIndex
          : state.replay.currentIndex;

      return {
        replay: {
          ...state.replay,
          startIndex: safeStartIndex,
          currentIndex: nextCurrentIndex,
          totalBars: safeTotalBars,
          isPlaying: nextCurrentIndex < safeTotalBars - 1 && state.replay.isPlaying,
        },
      };
    }),
  setShowDrawings: (showDrawings) =>
    set((state) => {
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { showDrawings })
        );
      }
      return { showDrawings };
    }),
  toggleIndicator: (id, params) =>
    set((state) => {
      const enabledIndicators = cloneEnabledIndicators(state.enabledIndicators);
      if (enabledIndicators[id]) {
        delete enabledIndicators[id];
      } else {
        enabledIndicators[id] = { ...params };
      }
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { enabledIndicators })
        );
      }
      return { enabledIndicators };
    }),
  setIndicatorParams: (id, params) =>
    set((state) => {
      const enabledIndicators = {
        ...cloneEnabledIndicators(state.enabledIndicators),
        [id]: { ...params },
      };
      if (state.activeSymbol) {
        persistSymbolChartSettings(
          state.activeSymbol,
          buildPersistedSettings(state, { enabledIndicators })
        );
      }
      return { enabledIndicators };
    }),
  setDrawingTool: (tool) => set({ activeDrawingTool: tool }),
  setFibLevels: (levels) => {
    saveFibLevels(levels);
    set({ fibLevels: levels });
  },
  updateFibLevel: (index, patch) => {
    const next = get().fibLevels.map((level, currentIndex) =>
      currentIndex === index ? { ...level, ...patch } : level
    );
    saveFibLevels(next);
    set({ fibLevels: next });
  },
  addFibLevel: () => {
    const next = [...get().fibLevels, { value: 1, enabled: false }];
    saveFibLevels(next);
    set({ fibLevels: next });
  },
  removeFibLevel: (index) => {
    const next = get().fibLevels.filter((_, currentIndex) => currentIndex !== index);
    const finalLevels = next.length > 0 ? next : cloneFibLevels(DEFAULT_FIB_LEVELS);
    saveFibLevels(finalLevels);
    set({ fibLevels: finalLevels });
  },
  resetFibLevels: () => {
    const next = cloneFibLevels(DEFAULT_FIB_LEVELS);
    saveFibLevels(next);
    set({ fibLevels: next });
  },
  setAnnotations: (annotations) => set({ annotations }),
  addAnnotation: (a) => set({ annotations: [...get().annotations, a] }),
  removeAnnotation: (id) =>
    set({ annotations: get().annotations.filter((a) => a.id !== id) }),
  updateAnnotation: (updated) =>
    set({ annotations: get().annotations.map((a) => (a.id === updated.id ? updated : a)) }),
}));
