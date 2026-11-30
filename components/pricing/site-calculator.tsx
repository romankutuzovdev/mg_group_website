"use client";

import { useState } from "react";
import { CalculatorForm } from "@/components/pricing/calculator-form";
import { EstimateNotice } from "@/components/pricing/estimate-notice";
import { RestorationCalculator } from "@/components/pricing/restoration-calculator";
import { CustomsByPanel } from "@/components/pricing/customs-by-panel";
import { cn } from "@/lib/utils";

export type CalculatorMode = "kit-uk" | "kit-usa" | "car" | "moto" | "customs";

const MODES: {
  id: CalculatorMode;
  label: string;
  href: string;
  blurb: string;
}[] = [
  {
    id: "kit-uk",
    label: "Комплект · Англия",
    href: "/calculator/mashinokomplekt/",
    blurb:
      "Машинокомплект Copart UK: ставка в фунтах, аукционные сборы, доставка с площадки и разбор.",
  },
  {
    id: "kit-usa",
    label: "Комплект · США",
    href: "/calculator/mashinokomplekt/",
    blurb:
      "Машинокомплект IAAI / Copart USA: ставка в долларах, сборы, мили до порта и разбор.",
  },
  {
    id: "car",
    label: "Авто под восстановление",
    href: "/calculator/vosstanovlenie/",
    blurb:
      "Другая формула: целое авто без разбора, сбор по ставке, доставка Klaipeda или Poti и таможня РБ.",
  },
  {
    id: "moto",
    label: "Мото",
    href: "/calculator/moto/",
    blurb:
      "Мотоцикл из США по ссылке Bid.cars: аукционные сборы, доставка и растаможка в РБ по объёму двигателя.",
  },
  {
    id: "customs",
    label: "Растаможка",
    href: "/calculator/rastamozhka/",
    blurb: "Таможенные платежи в РБ по цене и году авто.",
  },
];

type Props = {
  /** Active calculator (как вкладки в боте) */
  mode?: CalculatorMode;
  /** Show mode switcher */
  showSwitcher?: boolean;
  /** Kit form: start on USA or UK when mode is a kit */
  kitDefaultTab?: "uk" | "usa";
};

function CustomsStandalone() {
  const [price, setPrice] = useState("12000");
  const [year, setYear] = useState("2018");
  return (
    <div className="space-y-4 rounded-xl border border-border bg-white p-4 sm:p-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs font-semibold uppercase tracking-wide text-text-muted">
          Цена авто (USD)
          <input
            type="number"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border px-3 py-2 text-sm font-normal normal-case tracking-normal text-text-primary"
          />
        </label>
        <label className="block text-xs font-semibold uppercase tracking-wide text-text-muted">
          Год
          <input
            type="number"
            value={year}
            onChange={(e) => setYear(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border px-3 py-2 text-sm font-normal normal-case tracking-normal text-text-primary"
          />
        </label>
      </div>
      <CustomsByPanel recordHistory priceUsd={Number(price) || null} year={Number(year) || null} />
      <EstimateNotice />
    </div>
  );
}

function kitTabFromMode(mode: CalculatorMode, fallback: "uk" | "usa"): "uk" | "usa" {
  if (mode === "kit-usa") return "usa";
  if (mode === "kit-uk") return "uk";
  return fallback;
}

/**
 * Public site calculator — same split as the desktop bot:
 * машинокомплекты Англия и США, авто под восстановление, мото, растаможка.
 */
export function SiteCalculator({
  mode: modeProp = "kit-uk",
  showSwitcher = true,
  kitDefaultTab = "uk",
}: Props) {
  const [mode, setMode] = useState<CalculatorMode>(modeProp);
  const active = MODES.find((item) => item.id === mode) ?? MODES[0];
  const kitTab = kitTabFromMode(mode, kitDefaultTab);

  return (
    <div className="space-y-5">
      {showSwitcher ? (
        <div className="space-y-2">
          <div className="grid gap-1.5 rounded-xl border border-border bg-zinc-50 p-1 sm:grid-cols-2 xl:grid-cols-5">
            {MODES.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setMode(item.id)}
                aria-pressed={mode === item.id}
                className={cn(
                  "min-h-11 rounded-lg px-3 py-2.5 text-sm font-semibold transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
                  mode === item.id
                    ? "bg-white text-zinc-900 shadow-sm"
                    : "text-text-secondary hover:text-zinc-900",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
          <p className="text-sm text-text-secondary">{active.blurb}</p>
        </div>
      ) : null}

      {mode === "kit-uk" || mode === "kit-usa" ? (
        <CalculatorForm
          defaultTab={kitTab}
          hideTabs={showSwitcher}
          onMarketChange={(tab) => setMode(tab === "uk" ? "kit-uk" : "kit-usa")}
        />
      ) : null}

      {mode === "car" || mode === "moto" ? (
        <RestorationCalculator key={mode} vehicleKind={mode === "moto" ? "motorcycle" : "car"} />
      ) : null}

      {mode === "customs" ? <CustomsStandalone /> : null}
    </div>
  );
}
