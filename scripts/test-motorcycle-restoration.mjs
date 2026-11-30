import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import ts from "typescript";

const require = createRequire(import.meta.url);
require.extensions[".ts"] = (module, filename) => {
  module._compile(ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true },
  }).outputText, filename);
};
const { quoteRestoration } = require("../lib/pricing/restoration-quote.ts");
const { calculateMotorcycleCustoms } = require("../lib/pricing/motorcycle-customs.ts");
const { restorationQuoteSnapshot, QUOTE_KIND_LABELS } = require("../lib/pricing/share-quote.ts");
const input = { bid: 3000, auctionFeesUsd: 500, vehicleSize: "moto", auctionPlatform: "iaai", location: "HOUSTON - Texas - IAAI", oceanDestination: "poti" };

test("motorcycle freight uses motorcycle inland, ocean and Poti rates", () => {
  const quote = quoteRestoration(input);
  assert.equal(quote.delivery.inlandUsd, 200);
  assert.equal(quote.delivery.oceanUsd, 550);
  assert.equal(quote.minskDeliveryUsd, 900);
  assert.equal(quote.grandUsd, 5548.75);
  assert.equal(quoteRestoration({ ...input, potiVehicle: "moto_truck" }).grandUsd, 5648.75);
});
test("a previous car transport selection cannot override the motorcycle Poti rate", () => {
  assert.equal(quoteRestoration({ ...input, potiVehicle: "truck" }).minskDeliveryUsd, 900);
});
test("an agreed Klaipeda motorcycle rate replaces the car rate, including an explicit zero", () => {
  const quote = quoteRestoration({ ...input, oceanDestination: "klaipeda", minskDeliveryUsd: 777 });
  assert.equal(quote.delivery.oceanUsd, 525);
  assert.equal(quote.minskDeliveryUsd, 777);
  assert.equal(quote.grandUsd, 5399.88);
  assert.equal(quoteRestoration({ ...input, oceanDestination: "klaipeda", minskDeliveryUsd: 0 }).minskDeliveryUsd, 0);
  assert.equal(quoteRestoration({ ...input, vehicleSize: "regular", oceanDestination: "klaipeda" }).minskDeliveryUsd, 960);
});
test("a shared motorcycle calculation preserves its label and counts insurance and customs once", () => {
  const quote = quoteRestoration(input);
  const customs = calculateMotorcycleCustoms({ customsValueUsd: 3500, usdByn: 3, engineCc: 599 });
  const snapshot = restorationQuoteSnapshot(quote, { title: "Мото", summary: "599 см³" }, [
    { label: "Страхование", amount: 75, currency: "USD" },
  ], customs, "motorcycle");
  assert.equal(snapshot.kind, "motorcycle");
  assert.equal(QUOTE_KIND_LABELS.motorcycle, "Мото");
  assert.equal(snapshot.total_usd, Math.round(quote.grandUsd + customs.totalUsd + 75));
  assert.equal(Math.round(snapshot.breakdown.reduce((sum, line) => sum + line.amount, 0)), snapshot.total_usd);
  assert.match(snapshot.summary, /599 см³/);
});
