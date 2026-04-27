import { useEffect, useState } from "react";
import { ChartPage } from "./components/ChartPage";
import { VideoSummaryPage } from "./components/VideoSummaryPage";
import { SymbolPanel } from "./components/SymbolPanel";

type AppMode = "analyze" | "video-summary";

const APP_MODE_STORAGE_KEY = "bar-plot:app-mode";

export default function App() {
  const [mode, setMode] = useState<AppMode>(() => {
    if (typeof window === "undefined") return "analyze";
    const stored = window.localStorage.getItem(APP_MODE_STORAGE_KEY);
    return stored === "video-summary" ? "video-summary" : "analyze";
  });

  useEffect(() => {
    window.localStorage.setItem(APP_MODE_STORAGE_KEY, mode);
  }, [mode]);

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/95 px-5 py-3">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-semibold tracking-[0.2em] text-slate-200 uppercase">Bar Plot</div>
            <div className="mt-1 text-xs text-slate-500">
              Analyze markets or turn course videos into structured, chart-linked notes.
            </div>
          </div>

          <div className="inline-flex rounded-full border border-slate-800 bg-slate-900 p-1">
            <button
              onClick={() => setMode("analyze")}
              className={`rounded-full px-4 py-2 text-sm transition ${
                mode === "analyze"
                  ? "bg-amber-500 text-slate-950"
                  : "text-slate-300 hover:bg-slate-800"
              }`}
            >
              Analyze
            </button>
            <button
              onClick={() => setMode("video-summary")}
              className={`rounded-full px-4 py-2 text-sm transition ${
                mode === "video-summary"
                  ? "bg-amber-500 text-slate-950"
                  : "text-slate-300 hover:bg-slate-800"
              }`}
            >
              Video Summary
            </button>
          </div>
        </div>
      </header>

      <div className="flex flex-1 min-h-0 overflow-hidden">
        {mode === "analyze" ? (
          <>
            <div className="min-h-0 w-56 flex-shrink-0">
              <SymbolPanel />
            </div>
            <div className="min-h-0 flex-1 min-w-0">
              <ChartPage />
            </div>
          </>
        ) : (
          <div className="min-h-0 flex-1 min-w-0 overflow-y-auto">
            <VideoSummaryPage />
          </div>
        )}
      </div>
    </div>
  );
}
