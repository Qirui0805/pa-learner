import { useEffect, useState } from "react";
import { listSymbols, deleteSymbol } from "../../api/dataApi";
import { useChartStore } from "../../store/chartStore";
import { ImportDialog } from "./ImportDialog";
import type { SymbolMeta } from "../../types";

export function SymbolPanel() {
  const { symbols, setSymbols, activeSymbol, setActiveSymbol } = useChartStore();
  const [search, setSearch] = useState("");
  const [importOpen, setImportOpen] = useState(false);

  const load = () => listSymbols().then(setSymbols).catch(console.error);

  useEffect(() => { load(); }, []);

  const filtered = symbols.filter((s) =>
    `${s.symbol} ${s.name ?? ""} ${s.exchange}`.toLowerCase().includes(search.toLowerCase())
  );

  const handleDelete = async (e: React.MouseEvent, id: number) => {
    e.stopPropagation();
    if (!confirm("Delete this symbol and its data?")) return;
    await deleteSymbol(id).catch(console.error);
    if (activeSymbol?.id === id) setActiveSymbol(null);
    setSymbols(symbols.filter((s) => s.id !== id));
  };

  const ASSET_BADGE: Record<string, string> = {
    stock_cn: "bg-red-900/40 text-red-300",
    crypto: "bg-amber-900/40 text-amber-300",
    stock_us: "bg-blue-900/40 text-blue-300",
    custom: "bg-slate-700 text-slate-300",
  };

  return (
    <div className="flex flex-col h-full bg-slate-900 border-r border-slate-700">
      {/* Header */}
      <div className="p-3 border-b border-slate-700">
        <div className="flex items-center justify-between mb-2">
          <span className="text-slate-200 font-medium text-sm">Symbols</span>
          <button
            onClick={() => setImportOpen(true)}
            className="text-xs px-2 py-1 bg-amber-500 hover:bg-amber-400 text-slate-900 font-medium rounded transition-colors"
          >
            + Add
          </button>
        </div>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search..."
          className="w-full bg-slate-800 border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500"
        />
      </div>

      {/* Symbol list */}
      <div className="flex-1 overflow-y-auto">
        {filtered.length === 0 ? (
          <div className="p-4 text-center text-slate-500 text-xs">
            {symbols.length === 0 ? "No symbols yet. Click + Add." : "No results."}
          </div>
        ) : (
          filtered.map((s) => (
            <SymbolRow
              key={s.id}
              symbol={s}
              active={activeSymbol?.id === s.id}
              badgeCls={ASSET_BADGE[s.asset_type] ?? ASSET_BADGE.custom}
              onClick={() => setActiveSymbol(s)}
              onDelete={(e) => handleDelete(e, s.id)}
            />
          ))
        )}
      </div>

      <ImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={(s) => {
          setSymbols([s, ...symbols.filter((x) => x.id !== s.id)]);
          setActiveSymbol(s);
        }}
      />
    </div>
  );
}

function SymbolRow({
  symbol,
  active,
  badgeCls,
  onClick,
  onDelete,
}: {
  symbol: SymbolMeta;
  active: boolean;
  badgeCls: string;
  onClick: () => void;
  onDelete: (e: React.MouseEvent) => void;
}) {
  return (
    <div
      onClick={onClick}
      className={`group flex items-start justify-between px-3 py-2.5 cursor-pointer border-b border-slate-800 transition-colors ${
        active ? "bg-slate-700" : "hover:bg-slate-800"
      }`}
    >
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-1.5 mb-0.5">
          <span className="text-slate-100 text-sm font-medium truncate">{symbol.symbol}</span>
          <span className={`text-[10px] px-1 py-0.5 rounded ${badgeCls}`}>{symbol.interval}</span>
        </div>
        {symbol.name && (
          <div className="text-xs text-slate-400 truncate">{symbol.name}</div>
        )}
        <div className="text-[10px] text-slate-500 mt-0.5">
          {symbol.exchange} · {symbol.row_count.toLocaleString()} bars
        </div>
      </div>
      <button
        onClick={onDelete}
        className="opacity-0 group-hover:opacity-100 ml-2 text-slate-500 hover:text-red-400 text-xs transition-all mt-0.5"
      >
        ✕
      </button>
    </div>
  );
}
