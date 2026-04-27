import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import type { IndicatorDef, IndicatorParams } from "../../types";

interface Props {
  def: IndicatorDef;
  currentParams: IndicatorParams;
  onConfirm: (params: IndicatorParams) => void;
  onCancel: () => void;
}

export function IndicatorParamsModal({ def, currentParams, onConfirm, onCancel }: Props) {
  const [params, setParams] = useState<IndicatorParams>({ ...def.defaultParams, ...currentParams });

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onCancel(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/50 z-40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 z-50 bg-slate-800 border border-slate-700 rounded-lg p-6 w-72 shadow-xl">
          <Dialog.Title className="text-slate-100 font-medium mb-4">{def.label} Settings</Dialog.Title>
          <div className="space-y-3">
            {def.paramFields.map((field) => (
              <label key={field.key} className="flex items-center justify-between gap-4">
                <span className="text-slate-300 text-sm">{field.label}</span>
                <input
                  type="number"
                  className="w-20 bg-slate-700 border border-slate-600 rounded px-2 py-1 text-sm text-slate-100 text-right"
                  value={(params[field.key] as number) ?? field.default}
                  onChange={(e) =>
                    setParams({ ...params, [field.key]: parseFloat(e.target.value) })
                  }
                />
              </label>
            ))}
          </div>
          <div className="flex gap-2 mt-5 justify-end">
            <button
              onClick={onCancel}
              className="px-3 py-1.5 text-sm text-slate-400 hover:text-slate-200 transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => onConfirm(params)}
              className="px-4 py-1.5 text-sm bg-amber-500 hover:bg-amber-400 text-slate-900 font-medium rounded transition-colors"
            >
              Apply
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
