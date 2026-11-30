/**
 * Private personal-use import to Belarus, HS 8711; checked 2026-11-30.
 * EAEU tariff chapter 87 (22.01.2026), Customs Code art.267, BY Tax Code art.122/138.
 * Transport and insurance are excluded from the personal-use customs value.
 */
export const MOTORCYCLE_CUSTOMS_SOURCES = [
  { label: "Ставки ЕТТ ЕАЭС, группа 87", url: "https://eec.eaeunion.org/comission/department/catr/ett/ru.2022/ru.87_2022_22.01.2026.pdf" },
  { label: "Разъяснения ГТК Беларуси", url: "https://www.customs.gov.by/fizicheskim-litsam/nasha-konsultatsiya/" },
  { label: "ТК ЕАЭС, статья 267", url: "https://eec.eaeunion.org/upload/iblock/93c/TK-EAES.pdf" },
  { label: "Налоговый кодекс РБ, НДС: статьи 122 и 138", url: "https://nalog.gov.by/upload/doc/Глава%2014%20НК%20%28НДС%29.DOCX" },
  { label: "ГТК: возмещение 50% по Указу №140", url: "https://www.customs.gov.by/news/vnimaniyu-roditeley-v-mnogodetnykh-semyakh-i-tamozhennykh-predstaviteley/" },
] as const;

type Input = {
  customsValueUsd: number;
  usdByn: number;
  engineCc?: number | null;
  electric?: boolean;
  benefit50?: boolean;
  servicesByn?: number;
};

export type MotorcycleCustomsResult = {
  ok: true;
  hsGroup: string;
  dutyRate: number;
  engineCc: number | null;
  electric: boolean;
  customsValueUsd: number;
  customsValueByn: number;
  dutyByn: number;
  vatByn: number;
  customsOpsFeeByn: number;
  servicesByn: number;
  totalByn: number;
  totalUsd: number;
  usdByn: number;
  benefit50: boolean;
} | { ok: false; error: string; totalByn: 0; totalUsd: null };

const money = (amount: number) => Math.round((amount + Number.EPSILON) * 100) / 100;

export function calculateMotorcycleCustoms(input: Input): MotorcycleCustomsResult {
  const fail = (error: string): MotorcycleCustomsResult => ({ ok: false, error, totalByn: 0, totalUsd: null });
  if (!Number.isFinite(input.customsValueUsd) || input.customsValueUsd <= 0) return fail("Укажите таможенную стоимость мотоцикла больше нуля");
  if (!Number.isFinite(input.usdByn) || input.usdByn <= 0) return fail("Укажите действующий курс USD/BYN");
  const servicesByn = input.servicesByn ?? 0;
  if (!Number.isFinite(servicesByn) || servicesByn < 0) return fail("Дополнительные расходы не могут быть отрицательными");
  const cc = input.engineCc;
  if (!input.electric && (cc == null || !Number.isFinite(cc) || cc <= 0)) return fail("Укажите объём двигателя мотоцикла в см³");
  const dutyRate = input.electric || cc! <= 250 ? .14 : cc! <= 800 ? .15 : .10;
  const hsGroup = input.electric ? "871160" : cc! <= 50 ? "871110" : cc! <= 250 ? "871120" : cc! <= 500 ? "871130" : cc! <= 800 ? "871140" : "871150";
  const customsValueByn = money(input.customsValueUsd * input.usdByn);
  if (!Number.isFinite(customsValueByn)) return fail("Проверьте таможенную стоимость и курс");
  const fullDuty = money(customsValueByn * dutyRate);
  const fullVat = money((customsValueByn + fullDuty) * .20);
  const factor = input.benefit50 ? .5 : 1;
  const dutyByn = money(fullDuty * factor);
  const vatByn = money(fullVat * factor);
  const customsOpsFeeByn = 120;
  const totalByn = money(dutyByn + vatByn + customsOpsFeeByn + servicesByn);
  if (!Number.isFinite(totalByn)) return fail("Проверьте суммы расчёта");
  return {
    ok: true, hsGroup, dutyRate, engineCc: input.electric ? null : cc!, electric: Boolean(input.electric), customsValueUsd: input.customsValueUsd, customsValueByn,
    dutyByn, vatByn, customsOpsFeeByn, servicesByn, totalByn,
    totalUsd: money(totalByn / input.usdByn), usdByn: input.usdByn, benefit50: Boolean(input.benefit50),
  };
}

/** Read only the engine field: a model name or cylinder count is not displacement. */
export function parseMotorcycleEngineCc(engine?: string | null): number | null {
  const text = String(engine || "").trim();
  if (!text || /^-/.test(text)) return null;
  const cc = text.match(/(\d+(?:[.,]\d+)?)\s*(?:cc\b|cm\s*(?:3|³)|см\s*(?:3|³))/i);
  const litres = text.match(/(\d+(?:[.,]\d+)?)\s*(?:l\b|л\b|lit(?:er|re)s?\b)/i);
  const raw = /^\d{2,4}$/.test(text) ? Number(text) : null;
  const value = cc ? Number(cc[1].replace(",", ".")) : litres ? Number(litres[1].replace(",", ".")) * 1000 : raw;
  return value != null && Number.isFinite(value) && value > 0 ? value : null;
}

export function motorcycleLotType(bodyStyle?: string | null): "motorcycle" | "other" | "unknown" {
  const text = String(bodyStyle || "");
  if (/\b(?:atv|utv|quad|side.by.side|snowmobile|watercraft|boat|sedan|suv|coupe|pickup|truck|van|hatchback)\b|квадро|снегоход|гидроцикл/i.test(text)) return "other";
  if (/\b(?:motor\s*cycle|motorbike|motorcross|motocross|scooter|moped|sport.?bike|dirt.?bike|cruiser)\b|мотоцикл|мопед|скутер/i.test(text)) return "motorcycle";
  return "unknown";
}
