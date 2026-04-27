import { useEffect, useMemo, useRef, useState } from "react";
import { useChartStore } from "../../store/chartStore";
import type { FibLevelSetting } from "../../types";
import { DEFAULT_FIB_LEVELS, formatFibLevelLabel } from "../../utils/fibonacci";

interface FibLevelRowProps {
  index: number;
  level: FibLevelSetting;
  canRemove: boolean;
  onToggle: (index: number, enabled: boolean) => void;
  onCommitValue: (index: number, value: number) => void;
  onRemove: (index: number) => void;
}

function FibLevelRow({
  index,
  level,
  canRemove,
  onToggle,
  onCommitValue,
  onRemove,
}: FibLevelRowProps) {
  const [draftValue, setDraftValue] = useState(formatFibLevelLabel(level.value));

  useEffect(() => {
    setDraftValue(formatFibLevelLabel(level.value));
  }, [level.value]);

  const commit = () => {
    const parsed = Number(draftValue);
    if (!Number.isFinite(parsed)) {
      setDraftValue(formatFibLevelLabel(level.value));
      return;
    }
    onCommitValue(index, parsed);
  };

  return (
    <div className="flex items-center gap-2">
      <input
        type="checkbox"
        checked={level.enabled}
        onChange={(event) => onToggle(index, event.target.checked)}
        className="rounded border-slate-600 bg-slate-700 text-amber-500 focus:ring-amber-500"
      />
      <input
        type="text"
        value={draftValue}
        onChange={(event) => setDraftValue(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            commit();
          }
        }}
        className="w-20 rounded border border-slate-600 bg-slate-800 px-2 py-1 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
      />
      <button
        type="button"
        onClick={() => onRemove(index)}
        disabled={!canRemove}
        className="h-6 w-6 rounded border border-slate-600 bg-slate-800 text-xs text-slate-400 transition-colors hover:text-red-400 disabled:cursor-not-allowed disabled:opacity-40"
      >
        x
      </button>
    </div>
  );
}

export function FibFloatingControls() {
  const {
    activeDrawingTool,
    fibLevels,
    setDrawingTool,
    setFibLevels,
    updateFibLevel,
    addFibLevel,
    removeFibLevel,
    resetFibLevels,
  } = useChartStore();

  const [showSettings, setShowSettings] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const enabledFibLevels = useMemo(
    () => fibLevels.filter((level) => level.enabled),
    [fibLevels]
  );

  const enabledSummary = useMemo(() => {
    if (enabledFibLevels.length === 0) {
      return "No levels enabled";
    }

    return enabledFibLevels.map((level) => formatFibLevelLabel(level.value)).join(", ");
  }, [enabledFibLevels]);

  useEffect(() => {
    if (activeDrawingTool !== "fibonacci") {
      setShowSettings(false);
    }
  }, [activeDrawingTool]);

  useEffect(() => {
    if (!showSettings) {
      return;
    }

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (
        (triggerRef.current && target && triggerRef.current.contains(target)) ||
        (panelRef.current && target && panelRef.current.contains(target))
      ) {
        return;
      }
      setShowSettings(false);
    };

    document.addEventListener("pointerdown", handlePointerDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
    };
  }, [showSettings]);

  if (activeDrawingTool !== "fibonacci") {
    return null;
  }

  return (
    <div className="absolute left-1/2 top-4 z-40 flex -translate-x-1/2 flex-col items-center pointer-events-none">
      <div className="pointer-events-auto flex items-center gap-3 rounded-2xl border border-slate-700 bg-slate-950/95 px-3 py-2 shadow-[0_18px_60px_rgba(15,23,42,0.45)] backdrop-blur">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-amber-400/30 bg-amber-500/10 text-lg text-amber-300">
          f
        </div>
        <div className="min-w-0">
          <div className="text-[10px] uppercase tracking-[0.2em] text-amber-300">
            Fibonacci
          </div>
          <div className="max-w-[14rem] truncate text-xs text-slate-300">
            {enabledSummary}
          </div>
        </div>
        <button
          ref={triggerRef}
          type="button"
          onClick={() => setShowSettings((current) => !current)}
          className="rounded-xl border border-slate-600 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-700"
        >
          Settings
        </button>
        <button
          type="button"
          onClick={() => setDrawingTool("cursor")}
          className="rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200"
        >
          Done
        </button>
      </div>

      {showSettings && (
        <div
          ref={panelRef}
          className="pointer-events-auto mt-3 w-[22rem] max-w-[calc(100vw-8rem)] rounded-2xl border border-slate-700 bg-slate-900/95 p-4 shadow-[0_24px_80px_rgba(15,23,42,0.55)] backdrop-blur"
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-sm font-semibold text-slate-100">Fib Levels</div>
              <div className="mt-1 text-[11px] text-slate-400">
                Toggle levels and edit values without resizing the chart.
              </div>
            </div>
            <button
              type="button"
              onClick={() => setShowSettings(false)}
              className="rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-slate-400 transition-colors hover:bg-slate-800 hover:text-slate-200"
            >
              Close
            </button>
          </div>

          <div className="mt-4 grid grid-cols-2 gap-2">
            {fibLevels.map((level, index) => (
              <FibLevelRow
                key={`${index}-${level.value}`}
                index={index}
                level={level}
                canRemove={fibLevels.length > 1}
                onToggle={(rowIndex, enabled) => updateFibLevel(rowIndex, { enabled })}
                onCommitValue={(rowIndex, value) => updateFibLevel(rowIndex, { value })}
                onRemove={(rowIndex) => removeFibLevel(rowIndex)}
              />
            ))}
          </div>

          <div className="mt-4 rounded-xl border border-slate-800 bg-slate-950/70 p-3">
            <div className="text-[11px] font-medium text-slate-200">Enabled Levels</div>
            <div className="mt-1 text-[11px] leading-5 text-slate-400">
              {enabledSummary}
            </div>
          </div>

          <div className="mt-4 flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => addFibLevel()}
              className="rounded-xl border border-slate-600 px-3 py-2 text-[11px] font-medium text-slate-200 transition-colors hover:bg-slate-800"
            >
              Add Level
            </button>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => resetFibLevels()}
                className="rounded-xl border border-slate-600 px-3 py-2 text-[11px] font-medium text-slate-200 transition-colors hover:bg-slate-800"
              >
                Reset
              </button>
              <button
                type="button"
                onClick={() => setFibLevels(DEFAULT_FIB_LEVELS.map((level) => ({ ...level })))}
                className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] font-medium text-amber-200 transition-colors hover:bg-amber-500/20"
              >
                TV-like
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
