"use client";

import { useEffect, useState } from "react";
import { fetchDismantleMapSources, type DismantleMapSource } from "@/lib/api/cabinet";

export function DismantleMapTemplatePicker({ dealId, variant, disabled, copying, onCopy }: {
  dealId: number;
  variant?: string;
  disabled: boolean;
  copying: boolean;
  onCopy: (sourceDealId: number) => void;
}) {
  const [sources, setSources] = useState<DismantleMapSource[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setSources([]);
    setSelected("");
    void fetchDismantleMapSources(dealId).then((next) => {
      if (active) setSources(next);
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : "Не удалось загрузить карты-образцы");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [dealId, variant, retry]);

  const source = sources.find((item) => String(item.deal_id) === selected);

  return (
    <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-3 sm:p-4">
      <h4 className="text-sm font-semibold text-zinc-900">Заполнить по образцу</h4>
      <p className="mt-1 text-xs leading-relaxed text-zinc-600">
        Выберите заполненную карту другой машины этого клиента с таким же бланком.
        Перенесутся количества, упаковка, примечания и общий комментарий.
        Шапка и код новой машины сохранятся.
      </p>
      {loading ? <p role="status" className="mt-3 text-sm text-zinc-600">Загружаем карты…</p> : error ? (
        <div className="mt-3">
          <p role="alert" className="text-sm text-red-700">{error}</p>
          <button type="button" className="mt-1 min-h-11 text-sm font-medium text-emerald-800 underline" onClick={() => setRetry((value) => value + 1)}>Повторить загрузку</button>
        </div>
      ) : sources.length ? (
        <>
          <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
            <label className="block min-w-0 flex-1 text-xs font-medium text-zinc-700">
              Машина-образец
              <select
                value={selected}
                disabled={disabled || copying}
                onChange={(event) => setSelected(event.target.value)}
                className="mt-1 min-h-11 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-base text-zinc-900 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-600 focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500/30 disabled:opacity-60 sm:text-sm"
              >
                <option value="">Выберите машину</option>
                {sources.map((item) => <option key={item.deal_id} value={item.deal_id}>
                  {[item.deal_title, item.lot_number ? `лот #${item.lot_number}` : item.vin ? `VIN …${item.vin.slice(-6)}` : `#${item.deal_id}`].join(" · ")}
                </option>)}
              </select>
            </label>
            <button
              type="button"
              disabled={disabled || copying || !source}
              onClick={() => { if (source) onCopy(source.deal_id); }}
              className="inline-flex min-h-11 shrink-0 items-center justify-center rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-emerald-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-600 disabled:opacity-50"
            >
              {copying ? "Копируем…" : "Применить образец"}
            </button>
          </div>
          {source ? <p className="mt-2 text-xs text-zinc-600 [overflow-wrap:anywhere]">
            {source.vin ? `VIN: ${source.vin} · ` : ""}
            {source.filled_cells ? `Заполнено позиций: ${source.filled_cells}` : source.completed ? "Карта отмечена заполненной" : "Заполнен общий комментарий"}
          </p> : null}
          <p className="mt-2 text-xs text-zinc-500">После переноса проверьте карту и отметьте её как заполненную.</p>
        </>
      ) : <p className="mt-3 text-sm text-zinc-600">У этого клиента пока нет других заполненных карт такого же бланка.</p>}
    </div>
  );
}
