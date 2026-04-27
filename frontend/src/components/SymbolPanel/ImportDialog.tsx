import { useState, useRef } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as Tabs from "@radix-ui/react-tabs";
import { importCSV, importAKShare, importBinance, importYahoo } from "../../api/dataApi";
import type { SymbolMeta } from "../../types";

interface Props {
  open: boolean;
  onClose: () => void;
  onImported: (symbol: SymbolMeta) => void;
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-slate-400">{label}</span>
      {children}
    </label>
  );
}

const inputCls = "bg-slate-700 border border-slate-600 rounded px-2 py-1.5 text-sm text-slate-100 w-full focus:outline-none focus:border-amber-500";

export function ImportDialog({ open, onClose, onImported }: Props) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const wrap = async (fn: () => Promise<SymbolMeta>) => {
    setLoading(true);
    setError(null);
    try {
      const result = await fn();
      onImported(result);
      onClose();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Unknown error");
    } finally {
      setLoading(false);
    }
  };

  // CSV form
  const [csvSymbol, setCsvSymbol] = useState("");
  const [csvExchange, setCsvExchange] = useState("CUSTOM");
  const [csvAssetType, setCsvAssetType] = useState("custom");
  const [csvInterval, setCsvInterval] = useState("1d");
  const [csvName, setCsvName] = useState("");

  const handleCSV = () =>
    wrap(async () => {
      const file = fileRef.current?.files?.[0];
      if (!file) throw new Error("No file selected");
      const fd = new FormData();
      fd.append("file", file);
      fd.append("symbol", csvSymbol || file.name.replace(/\.[^.]+$/, ""));
      fd.append("exchange", csvExchange);
      fd.append("asset_type", csvAssetType);
      fd.append("interval", csvInterval);
      if (csvName) fd.append("name", csvName);
      return importCSV(fd);
    });

  // AKShare form
  const [akSymbol, setAkSymbol] = useState("");
  const [akName, setAkName] = useState("");
  const [akStart, setAkStart] = useState("2020-01-01");
  const [akEnd, setAkEnd] = useState(new Date().toISOString().slice(0, 10));
  const [akInterval, setAkInterval] = useState("daily");

  const handleAK = () =>
    wrap(() => importAKShare({ symbol: akSymbol, name: akName || undefined, start: akStart, end: akEnd, interval: akInterval }));

  // Binance form
  const [bnSymbol, setBnSymbol] = useState("BTCUSDT");
  const [bnInterval, setBnInterval] = useState("1d");
  const [bnStart, setBnStart] = useState("2020-01-01");
  const [bnEnd, setBnEnd] = useState(new Date().toISOString().slice(0, 10));

  const handleBinance = () =>
    wrap(() => importBinance({ symbol: bnSymbol, interval: bnInterval, start: bnStart, end: bnEnd }));

  // Yahoo form
  const [yfSymbol, setYfSymbol] = useState("AAPL");
  const [yfInterval, setYfInterval] = useState("1d");
  const [yfStart, setYfStart] = useState("2020-01-01");
  const [yfEnd, setYfEnd] = useState(new Date().toISOString().slice(0, 10));
  const [yfName, setYfName] = useState("");

  const handleYahoo = () =>
    wrap(() => importYahoo({ symbol: yfSymbol, interval: yfInterval, start: yfStart, end: yfEnd, name: yfName || undefined }));

  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/60 z-40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 z-50 bg-slate-800 border border-slate-700 rounded-xl w-96 shadow-2xl">
          <div className="p-5 border-b border-slate-700">
            <Dialog.Title className="text-slate-100 font-medium">Import Data</Dialog.Title>
          </div>

          <Tabs.Root defaultValue="csv">
            <Tabs.List className="flex px-4 pt-3 gap-1">
              {(["csv", "akshare", "binance", "yahoo"] as const).map((t) => (
                <Tabs.Trigger
                  key={t}
                  value={t}
                  className="px-3 py-2 text-sm rounded-t transition-colors text-slate-400 hover:text-slate-200 data-[state=active]:bg-slate-700 data-[state=active]:text-amber-400"
                >
                  {t === "csv" ? "CSV" : t === "akshare" ? "AKShare" : t === "binance" ? "Binance" : "Yahoo"}
                </Tabs.Trigger>
              ))}
            </Tabs.List>

            {/* CSV */}
            <Tabs.Content value="csv" className="p-4 space-y-3">
              <Field label="CSV / Excel File">
                <input ref={fileRef} type="file" accept=".csv,.xlsx,.xls" className={inputCls} />
              </Field>
              <div className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2 text-xs text-slate-300 space-y-1.5">
                <div className="font-medium text-slate-200">CSV 格式说明</div>
                <div>支持 <code className="text-amber-300">.csv</code>、<code className="text-amber-300">.xlsx</code>、<code className="text-amber-300">.xls</code></div>
                <div>必填列：<code className="text-amber-300">time</code>、<code className="text-amber-300">open</code>、<code className="text-amber-300">high</code>、<code className="text-amber-300">low</code>、<code className="text-amber-300">close</code></div>
                <div><code className="text-amber-300">volume</code> 可选，缺失时默认按 <code className="text-amber-300">0</code> 处理</div>
                <div>时间列支持：<code className="text-amber-300">time</code> / <code className="text-amber-300">date</code> / <code className="text-amber-300">datetime</code> / <code className="text-amber-300">timestamp</code> / <code className="text-amber-300">日期</code> / <code className="text-amber-300">时间</code></div>
                <div>价格列支持中英文别名，如 <code className="text-amber-300">开盘</code>、<code className="text-amber-300">最高</code>、<code className="text-amber-300">最低</code>、<code className="text-amber-300">收盘</code>、<code className="text-amber-300">成交量</code></div>
                <div>时间值可使用 Unix 秒级时间戳，或可识别的日期时间字符串</div>
                <div>示例表头：<code className="text-amber-300">time,open,high,low,close,volume</code></div>
              </div>
              <Field label="Symbol">
                <input value={csvSymbol} onChange={(e) => setCsvSymbol(e.target.value)} placeholder="e.g. AAPL" className={inputCls} />
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Exchange">
                  <input value={csvExchange} onChange={(e) => setCsvExchange(e.target.value)} placeholder="CUSTOM" className={inputCls} />
                </Field>
                <Field label="Asset Type">
                  <select value={csvAssetType} onChange={(e) => setCsvAssetType(e.target.value)} className={inputCls}>
                    <option value="custom">Custom</option>
                    <option value="stock_us">US Stock</option>
                    <option value="stock_cn">CN Stock</option>
                    <option value="crypto">Crypto</option>
                  </select>
                </Field>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Interval">
                  <select value={csvInterval} onChange={(e) => setCsvInterval(e.target.value)} className={inputCls}>
                    {["1m","5m","15m","30m","1h","4h","1d","1w"].map((i) => <option key={i}>{i}</option>)}
                  </select>
                </Field>
                <div />
              </div>
              <Field label="Name (optional)">
                <input value={csvName} onChange={(e) => setCsvName(e.target.value)} className={inputCls} />
              </Field>
              <ImportButton loading={loading} onClick={handleCSV} />
            </Tabs.Content>

            {/* AKShare */}
            <Tabs.Content value="akshare" className="p-4 space-y-3">
              <Field label="Stock Code (A-Share)">
                <input value={akSymbol} onChange={(e) => setAkSymbol(e.target.value)} placeholder="e.g. 600519" className={inputCls} />
              </Field>
              <Field label="Name (optional)">
                <input value={akName} onChange={(e) => setAkName(e.target.value)} placeholder="e.g. 贵州茅台" className={inputCls} />
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Start">
                  <input type="date" value={akStart} onChange={(e) => setAkStart(e.target.value)} className={inputCls} />
                </Field>
                <Field label="End">
                  <input type="date" value={akEnd} onChange={(e) => setAkEnd(e.target.value)} className={inputCls} />
                </Field>
              </div>
              <Field label="Period">
                <select value={akInterval} onChange={(e) => setAkInterval(e.target.value)} className={inputCls}>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                  <option value="monthly">Monthly</option>
                </select>
              </Field>
              <ImportButton loading={loading} onClick={handleAK} />
            </Tabs.Content>

            {/* Binance */}
            <Tabs.Content value="binance" className="p-4 space-y-3">
              <Field label="Symbol">
                <input value={bnSymbol} onChange={(e) => setBnSymbol(e.target.value)} placeholder="e.g. BTCUSDT" className={inputCls} />
              </Field>
              <Field label="Interval">
                <select value={bnInterval} onChange={(e) => setBnInterval(e.target.value)} className={inputCls}>
                  {["1m","5m","15m","30m","1h","4h","1d","1w"].map((i) => <option key={i}>{i}</option>)}
                </select>
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Start">
                  <input type="date" value={bnStart} onChange={(e) => setBnStart(e.target.value)} className={inputCls} />
                </Field>
                <Field label="End">
                  <input type="date" value={bnEnd} onChange={(e) => setBnEnd(e.target.value)} className={inputCls} />
                </Field>
              </div>
              <ImportButton loading={loading} onClick={handleBinance} />
            </Tabs.Content>

            {/* Yahoo */}
            <Tabs.Content value="yahoo" className="p-4 space-y-3">
              <Field label="Ticker">
                <input value={yfSymbol} onChange={(e) => setYfSymbol(e.target.value)} placeholder="e.g. AAPL" className={inputCls} />
              </Field>
              <Field label="Name (optional)">
                <input value={yfName} onChange={(e) => setYfName(e.target.value)} className={inputCls} />
              </Field>
              <Field label="Interval">
                <select value={yfInterval} onChange={(e) => setYfInterval(e.target.value)} className={inputCls}>
                  {["1d","1wk","1mo"].map((i) => <option key={i}>{i}</option>)}
                </select>
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Start">
                  <input type="date" value={yfStart} onChange={(e) => setYfStart(e.target.value)} className={inputCls} />
                </Field>
                <Field label="End">
                  <input type="date" value={yfEnd} onChange={(e) => setYfEnd(e.target.value)} className={inputCls} />
                </Field>
              </div>
              <ImportButton loading={loading} onClick={handleYahoo} />
            </Tabs.Content>
          </Tabs.Root>

          {error && (
            <div className="px-5 pb-4 text-red-400 text-xs">{error}</div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function ImportButton({ loading, onClick }: { loading: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      disabled={loading}
      className="w-full py-2 bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-slate-900 font-medium text-sm rounded transition-colors"
    >
      {loading ? "Importing..." : "Import"}
    </button>
  );
}
