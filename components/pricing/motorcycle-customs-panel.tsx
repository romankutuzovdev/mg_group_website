"use client";

import { useEffect, useMemo, useState } from "react";
import { fetchNbrbRates, FALLBACK_BYN_RATES } from "@/lib/pricing/customs-by";
import {
  calculateMotorcycleCustoms,
  MOTORCYCLE_CUSTOMS_SOURCES,
  parseMotorcycleEngineCc,
  type MotorcycleCustomsResult,
} from "@/lib/pricing/motorcycle-customs";

const amount = (value: number, currency = "BYN") => `${value.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ${currency}`;
const field = "mt-1 w-full rounded-lg border border-border bg-white px-3 py-2 text-sm text-text-primary";

export function MotorcycleCustomsPanel({ priceUsd, engine, fuel, lotKey, onResult }: {
  priceUsd: number | null;
  engine?: string | null;
  fuel?: string | null;
  lotKey?: string | null;
  onResult?: (result: MotorcycleCustomsResult | null) => void;
}) {
  const [cc, setCc] = useState("");
  const [electric, setElectric] = useState(false);
  const [customsValue, setCustomsValue] = useState<string | null>(null);
  const [rateOverride, setRateOverride] = useState<string | null>(null);
  const [rates, setRates] = useState(FALLBACK_BYN_RATES);
  const [services, setServices] = useState("0");
  const [benefit50, setBenefit50] = useState(false);

  useEffect(() => { let active = true; void fetchNbrbRates().then((next) => { if (active) setRates(next); }); return () => { active = false; }; }, []);
  useEffect(() => {
    const parsed = parseMotorcycleEngineCc(engine);
    setCc(parsed ? String(parsed) : "");
    setElectric(/electric|электро/i.test(`${fuel || ""} ${engine || ""}`));
    setCustomsValue(null);
  }, [lotKey, engine, fuel]);

  const usdByn = Number(rateOverride ?? rates.USD);
  const value = Number(customsValue ?? priceUsd);
  const result = useMemo(() => calculateMotorcycleCustoms({
    customsValueUsd: value,
    usdByn,
    engineCc: Number(cc) || null,
    electric,
    servicesByn: Number(services),
    benefit50,
  }), [value, usdByn, cc, electric, services, benefit50]);
  useEffect(() => { onResult?.(result); }, [result, onResult]);

  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-display text-base font-semibold">Растаможка мотоцикла в РБ</h3>
        <p className="mt-1 text-xs text-text-muted">Для физлица и личного пользования · ТН ВЭД 8711 · ставки проверены 30.11.2026</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs font-medium text-text-secondary">
          Двигатель
          <select className={field} value={electric ? "electric" : "fuel"} onChange={(event) => setElectric(event.target.value === "electric")}>
            <option value="fuel">Бензиновый / ДВС</option>
            <option value="electric">Электромотоцикл</option>
          </select>
        </label>
        {!electric ? (
          <label className="block text-xs font-medium text-text-secondary">
            Объём двигателя, см³
            <input className={field} type="number" min="0.01" step="any" value={cc} onChange={(event) => setCc(event.target.value)} placeholder="Например, 599" />
          </label>
        ) : null}
        <label className="block text-xs font-medium text-text-secondary sm:col-span-2">
          Таможенная стоимость, USD
          <input className={field} type="number" min="0.01" step="0.01" value={customsValue ?? (priceUsd || "")} onChange={(event) => setCustomsValue(event.target.value)} />
          <span className="mt-1 block text-xs leading-relaxed text-text-muted">По умолчанию — ставка и аукционный сбор как ориентир по инвойсу. При личном ввозе перевозка и страхование в эту стоимость не входят. При необходимости укажите стоимость по документам.</span>
        </label>
        <label className="block text-xs font-medium text-text-secondary">
          Курс USD/BYN
          <input className={field} type="number" min="0.0001" step="0.0001" value={rateOverride ?? rates.USD} onChange={(event) => setRateOverride(event.target.value)} />
          <span className="mt-1 block text-xs text-text-muted">{rateOverride !== null ? "Указан вручную" : rates.source === "nbrb" ? "Курс НБРБ" : "Ориентировочный курс — проверьте перед оплатой"}</span>
        </label>
        <label className="block text-xs font-medium text-text-secondary">
          Оформление и регистрация дополнительно, BYN
          <input className={field} type="number" min="0" step="0.01" value={services} onChange={(event) => setServices(event.target.value)} />
          <span className="mt-1 block text-xs text-text-muted">Декларант, СВХ, документы и регистрация — по согласованной стоимости.</span>
        </label>
      </div>
      <label className="flex items-start gap-2 text-sm text-text-secondary">
        <input type="checkbox" className="mt-1" checked={benefit50} onChange={(event) => setBenefit50(event.target.checked)} />
        <span>Есть подтверждённое право на возмещение 50% по Указу №140<span className="mt-1 block text-xs text-text-muted">Возмещение уменьшает пошлину и НДС. Таможенный сбор и услуги оплачиваются полностью.</span></span>
      </label>
      {result.ok ? (
        <>
          <p className="text-sm font-medium text-text-secondary">{result.electric ? "Электромотоцикл" : `Объём двигателя: ${result.engineCc?.toLocaleString("ru-RU")} см³`}</p>
          <p className="text-xs text-text-muted">Группа {result.hsGroup} · пошлина {Math.round(result.dutyRate * 100)}% · НДС 20%{benefit50 ? " · с учётом возмещения 50%" : ""}</p>
          <dl className="space-y-2 text-sm">
            {[
              ["Таможенная стоимость", amount(result.customsValueByn)],
              [`Пошлина ${Math.round(result.dutyRate * 100)}%`, amount(result.dutyByn)],
              ["НДС 20% от стоимости и полной пошлины", amount(result.vatByn)],
              ["Таможенный сбор", amount(result.customsOpsFeeByn)],
              ...(result.servicesByn > 0 ? [["Оформление и регистрация", amount(result.servicesByn)]] : []),
            ].map(([label, value]) => <div key={label} className="flex justify-between gap-3"><dt className="text-text-muted">{label}</dt><dd className="shrink-0 font-medium">{value}</dd></div>)}
            <div className="flex justify-between gap-3 border-t border-border pt-2 font-semibold"><dt>Растаможка итого</dt><dd>{amount(result.totalByn)}</dd></div>
            <div className="text-right font-semibold text-accent-dark">≈ {amount(result.totalUsd, "USD")}</div>
          </dl>
        </>
      ) : <p role="status" className="text-sm text-text-secondary">{result.error}</p>}
      <p className="text-xs leading-relaxed text-text-muted">Объём нужен из характеристик двигателя, а не из названия модели. Квадроциклы, UTV и гидроциклы требуют отдельной классификации и этим расчётом не покрываются.</p>
      <details className="text-xs text-text-muted">
        <summary className="cursor-pointer font-medium text-text-secondary">Источники ставок и правил</summary>
        <ul className="mt-2 space-y-2">{MOTORCYCLE_CUSTOMS_SOURCES.map((source) => <li key={source.url}><a href={source.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">{source.label}</a></li>)}</ul>
      </details>
    </div>
  );
}
