import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("../lib/pricing/motorcycle-customs.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 } });
const { calculateMotorcycleCustoms, parseMotorcycleEngineCc, motorcycleLotType } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("motorcycle duty respects the 250 and 800 cc tariff boundaries", () => {
  for (const [cc, rate, duty, vat, total] of [
    [49, .14, 4200, 6840, 11160], [250, .14, 4200, 6840, 11160],
    [250.4, .15, 4500, 6900, 11520], [251, .15, 4500, 6900, 11520], [800, .15, 4500, 6900, 11520],
    [800.4, .10, 3000, 6600, 9720], [801, .10, 3000, 6600, 9720], [1800, .10, 3000, 6600, 9720],
  ]) {
    const result = calculateMotorcycleCustoms({ customsValueUsd: 10000, usdByn: 3, engineCc: cc });
    assert.equal(result.ok, true);
    assert.equal(result.dutyRate, rate, `${cc} cc`);
    assert.equal(result.dutyByn, duty);
    assert.equal(result.vatByn, vat);
    assert.equal(result.totalByn, total);
  }
});
test("electric motorcycles use 14 percent duty and VAT, without the passenger EV exemption", () => {
  const result = calculateMotorcycleCustoms({ customsValueUsd: 10000, usdByn: 3, electric: true });
  assert.equal(result.ok, true);
  assert.equal(result.dutyRate, .14);
  assert.equal(result.vatByn, 6840);
  assert.equal(result.hsGroup, "871160");
});
test("confirmed 50 percent relief reduces duty and VAT but not declaration and services", () => {
  const result = calculateMotorcycleCustoms({ customsValueUsd: 10000, usdByn: 3, engineCc: 250, benefit50: true, servicesByn: 250 });
  assert.equal(result.dutyByn, 2100);
  assert.equal(result.vatByn, 3420);
  assert.equal(result.customsOpsFeeByn, 120);
  assert.equal(result.totalByn, 5890);
});
test("invalid prices, rates, displacement and service amounts cannot produce a total", () => {
  const base = { customsValueUsd: 3000, usdByn: 3, engineCc: 600 };
  for (const patch of [{ customsValueUsd: 0 }, { customsValueUsd: Infinity }, { usdByn: 0 }, { engineCc: null }, { engineCc: -1 }, { servicesByn: -1 }]) {
    const result = calculateMotorcycleCustoms({ ...base, ...patch });
    assert.equal(result.ok, false);
    assert.equal(result.totalUsd, null);
  }
});
test("motorcycle engine parser accepts cc and litres without mistaking cylinder count for litres", () => {
  for (const [text, cc] of [["599 cc", 599], ["998 см³", 998], ["0.65L 2 CYL", 650], ["1801", 1801], ["125 cm3", 125], ["250.4 cc", 250.4], ["800,4 см³", 800.4]])
    assert.equal(parseMotorcycleEngineCc(text), cc, text);
  for (const text of ["2", "4 cyl.", "Unknown", "", "Electric"])
    assert.equal(parseMotorcycleEngineCc(text), null, text);
});
test("ATVs and passenger cars cannot silently use the motorcycle tariff", () => {
  assert.equal(motorcycleLotType("Motorcycle"), "motorcycle");
  assert.equal(motorcycleLotType("Cruiser"), "motorcycle");
  assert.equal(motorcycleLotType("ATV / Quad"), "other");
  assert.equal(motorcycleLotType("Sedan"), "other");
  assert.equal(motorcycleLotType(""), "unknown");
});
