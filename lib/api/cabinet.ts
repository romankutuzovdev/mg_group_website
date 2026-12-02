import { apiUrl, isApiEnabled } from "@/lib/api/config";
import { ApiError } from "@/lib/api/client";
import type { QuoteSnapshot, SharedQuote } from "@/lib/pricing/share-quote";

const TOKEN_KEY = "mg_cabinet_token";

export type CabinetUser = {
  id: number;
  telegram_id: number;
  username: string;
  first_name: string;
  last_name: string;
  photo_url: string;
  phone?: string;
  is_admin: boolean;
  is_manager?: boolean;
  /** Логист: видит только логистику. */
  is_logist?: boolean;
  /** Менеджер, за которым закреплён клиент. */
  manager_user_id?: number;
  consent_marketing?: boolean;
  consent_service?: boolean;
  created_at: string;
};

export type ClientAccountCreated = {
  user: CabinetUser;
  phone: string;
  login: string;
  password: string;
  sms_sent?: boolean;
  sms_skipped?: boolean;
  sms_error?: string;
};

export type StageKey =
  | "selection"
  | "auction"
  | "origin"
  | "ocean"
  | "belarus"
  | "delivery";

export type OriginRegion = "usa" | "uk" | "china" | "korea";
export type OriginPoint = "dismantle" | "port";
export type DealKind = "car" | "kit";
/** Разборка машинокомплекта США. Пусто: старая сделка на общем бланке США. */
export type DismantleYard = "" | "new_jersey" | "texas";

export type DealStage = {
  key: StageKey;
  label: string;
  status: "pending" | "active" | "done";
  note: string;
  updated_at: string | null;
};

export type DealMedia = {
  id: number;
  deal_id: number;
  stage_key: StageKey | null;
  kind: "photo" | "document";
  url: string;
  filename: string;
  caption: string;
  created_at: string;
};

export type DealSpecs = {
  location?: string;
  odometer?: string;
  category?: string;
  body_style?: string;
  engine?: string;
  cylinders?: string;
  fuel?: string;
  transmission?: string;
  drive?: string;
  exterior_color?: string;
  primary_damage?: string;
  secondary_damage?: string;
  loss_type?: string;
  start_code?: string;
  key_info?: string;
  sale_document?: string;
  seller?: string;
};

export type Deal = {
  purchase_date?: string | null;
  id: number;
  title: string;
  vin: string;
  lot_number: string;
  lot_url?: string;
  /** Внешний трекер для авто под постановку на учёт — клиент видит только ссылку */
  tracking_url?: string;
  /** Dropbox (или др.) с фото разбора — машинокомплект, этап разбора */
  dismantle_photos_url?: string;
  status: "active" | "completed" | "cancelled";
  car_status?: CarStatus;
  note: string;
  price?: number;
  currency?: "USD" | "GBP";
  kind?: DealKind;
  origin_region: OriginRegion;
  origin_point: OriginPoint;
  dismantle_yard?: DismantleYard;
  specs?: DealSpecs;
  client_telegram_id?: number;
  client_name?: string;
  client_username?: string;
  client_manager_user_id?: number;
  manager_user_id?: number;
  manager_telegram_id?: number;
  manager_name?: string;
  manager_username?: string;
  payment_stage1_paid?: boolean;
  payment_stage1_at?: string | null;
  payment_stage1_due?: string | null;
  payment_stage2_paid?: boolean;
  payment_stage2_at?: string | null;
  payment_stage2_due?: string | null;
  created_at: string;
  updated_at: string;
  stages: DealStage[];
  media: DealMedia[];
  claims?: DealClaim[];
};

export const MAP_STAGE_KEYS: StageKey[] = ["origin", "ocean", "belarus", "delivery"];

/** Машинокомплект: аукцион, разборка, дорога до Беларуси. */
export const KIT_STAGE_KEYS: StageKey[] = ["auction", "origin", "belarus"];

export const CAR_STAGE_KEYS: StageKey[] = [
  "selection",
  "auction",
  "origin",
  "ocean",
  "belarus",
  "delivery",
];

export function stageKeysForDeal(deal: Deal): StageKey[] {
  return dealKind(deal) === "kit" ? KIT_STAGE_KEYS : CAR_STAGE_KEYS;
}

export function dealProgress(deal: Deal) {
  const allowed = new Set(stageKeysForDeal(deal));
  const stages = (deal.stages || []).filter((s) => allowed.has(s.key));
  const done = stages.filter((s) => s.status === "done").length;
  const active = stages.find((s) => s.status === "active");
  return {
    done,
    total: Math.max(stages.length, 1),
    current: active?.label || (deal.status === "completed" ? "Готово" : "Ожидание"),
  };
}

export const ORIGIN_REGION_LABELS: Record<OriginRegion, string> = {
  usa: "США",
  uk: "Англия",
  china: "Китай",
  korea: "Корея",
};

export const DISMANTLE_YARD_LABELS: Record<Exclude<DismantleYard, "">, string> = {
  new_jersey: "New Jersey",
  texas: "Texas",
};

export type CarStatus =
  | ""
  | "purchased"
  | "at_yard"
  | "in_transit"
  | "at_port"
  | "customs"
  | "arrived"
  | "delivered";

export const CAR_STATUS_LABELS: Record<Exclude<CarStatus, "">, string> = {
  purchased: "Выкуплена",
  at_yard: "На площадке",
  in_transit: "В пути",
  at_port: "В порту",
  customs: "На таможне",
  arrived: "Прибыла в РБ",
  delivered: "Выдана клиенту",
};

export type DealClaim = {
  id: number;
  deal_id: number;
  text: string;
  status: "open" | "resolved";
  created_at: string;
  photos: DealMedia[];
};

/** Same rule as deal_has_arrived on the API. */
export function dealHasArrived(deal: Deal): boolean {
  if (deal.status === "completed") return true;
  if (deal.car_status === "arrived" || deal.car_status === "delivered") return true;
  const keys = stageKeysForDeal(deal);
  const last = keys[keys.length - 1];
  return (deal.stages || []).some((s) => s.key === last && s.status === "done");
}

export const DEAL_KIND_LABELS: Record<DealKind, string> = {
  car: "Авто под постановку на учёт",
  kit: "Машинокомплект",
};

export function dealKind(deal: Deal): DealKind {
  if (deal.kind === "car" || deal.kind === "kit") return deal.kind;
  return deal.origin_point === "port" ? "car" : "kit";
}

export function regionLabel(region: OriginRegion | string): string {
  return ORIGIN_REGION_LABELS[region as OriginRegion] || region;
}

export type TelegramLoginUser = {
  id: number;
  first_name?: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
  auth_date: number;
  hash: string;
};

export function getCabinetToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setCabinetToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (!token) {
    window.localStorage.removeItem(TOKEN_KEY);
    return;
  }
  window.localStorage.setItem(TOKEN_KEY, token);
}

const CABINET_FETCH_TIMEOUT_MS = 25_000;

async function cabinetFetch<T>(
  path: string,
  init?: RequestInit,
  timeoutMs: number = CABINET_FETCH_TIMEOUT_MS,
): Promise<T> {
  if (!isApiEnabled()) {
    throw new ApiError("API URL is not configured (NEXT_PUBLIC_API_URL)", 0);
  }
  const [pathname, query = ""] = path.split("?");
  const cleanPath = pathname.replace(/\/+$/, "") || "/";
  const url = apiUrl(query ? `${cleanPath}?${query}` : cleanPath);
  const token = getCabinetToken();

  const externalSignal = init?.signal;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  const onExternalAbort = () => ctrl.abort();
  externalSignal?.addEventListener("abort", onExternalAbort);

  try {
    const res = await fetch(url, {
      ...init,
      signal: ctrl.signal,
      headers: {
        Accept: "application/json",
        ...(init?.body && !(init.body instanceof FormData)
          ? { "Content-Type": "application/json" }
          : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init?.headers,
      },
    });
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      let detail = "";
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (typeof parsed.detail === "string") {
          detail = parsed.detail;
        } else if (Array.isArray(parsed.detail)) {
          // FastAPI / Pydantic validation errors
          detail = parsed.detail
            .map((item: unknown) => {
              if (!item || typeof item !== "object") return String(item);
              const row = item as { loc?: unknown[]; msg?: string };
              const loc = Array.isArray(row.loc)
                ? row.loc.filter((x) => x !== "body").join(".")
                : "";
              const msg = row.msg || "";
              return loc && msg ? `${loc}: ${msg}` : msg || loc || JSON.stringify(item);
            })
            .filter(Boolean)
            .join("; ");
        }
      } catch {
        /* plain text */
      }
      const statusHint =
        res.status === 404
          ? "Эндпоинт не найден (обновите API на сервере)"
          : res.status === 502 || res.status === 504
            ? "Сервер API не отвечает"
            : "";
      throw new ApiError(
        detail || statusHint || `API ${res.status}: ${cleanPath}`,
        res.status,
        text,
      );
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err instanceof DOMException && err.name === "AbortError") {
      if (externalSignal?.aborted) throw err;
      throw new ApiError(
        "Сервер не ответил вовремя. Обновите вкладку или попробуйте снова.",
        408,
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
    externalSignal?.removeEventListener("abort", onExternalAbort);
  }
}

/** Local/dev flags for cabinet UI (no Telegram). */
export async function fetchAuthConfig(): Promise<{
  dev_enabled?: boolean;
}> {
  return cabinetFetch("/api/v1/auth/config");
}

/** @deprecated use fetchAuthConfig — kept for old callers */
export async function fetchTelegramAuthConfig(): Promise<{
  bot_username: string;
  enabled: boolean;
  dev_enabled?: boolean;
}> {
  return cabinetFetch("/api/v1/auth/telegram/config");
}

export async function loginWithTelegram(
  user: TelegramLoginUser,
): Promise<{ access_token: string; user: CabinetUser }> {
  const body: Record<string, string | number> = {
    id: Number(user.id),
    first_name: user.first_name || "",
    auth_date: Number(user.auth_date),
    hash: String(user.hash || ""),
  };
  if (user.last_name) body.last_name = user.last_name;
  if (user.username) body.username = user.username;
  if (user.photo_url) body.photo_url = user.photo_url;

  const data = await cabinetFetch<{ access_token: string; user: CabinetUser }>(
    "/api/v1/auth/telegram",
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
  setCabinetToken(data.access_token);
  return data;
}

/** Silent login for Telegram Mini App (`Telegram.WebApp.initData`). */
export async function loginWithTelegramWebApp(
  initData: string,
): Promise<{ access_token: string; user: CabinetUser }> {
  const data = await cabinetFetch<{ access_token: string; user: CabinetUser }>(
    "/api/v1/auth/telegram/webapp",
    {
      method: "POST",
      body: JSON.stringify({ init_data: initData }),
    },
  );
  setCabinetToken(data.access_token);
  return data;
}

export async function loginWithPassword(
  login: string,
  password: string,
  opts?: { consent_service?: boolean; consent_privacy?: boolean },
): Promise<{ access_token: string; user: CabinetUser }> {
  const data = await cabinetFetch<{ access_token: string; user: CabinetUser }>(
    "/api/v1/auth/password",
    {
      method: "POST",
      body: JSON.stringify({
        login,
        password,
        consent_service: Boolean(opts?.consent_service),
        consent_privacy: Boolean(opts?.consent_privacy),
      }),
    },
  );
  setCabinetToken(data.access_token);
  return data;
}

export async function registerSendCode(
  phone: string,
): Promise<{ ok: boolean; phone: string; status: string; debug_code?: string; hint?: string }> {
  return cabinetFetch("/api/v1/auth/register/send-code", {
    method: "POST",
    body: JSON.stringify({ phone }),
  });
}

export async function registerConfirm(body: {
  phone: string;
  code: string;
  password: string;
  first_name?: string;
  last_name?: string;
  consent_marketing?: boolean;
  consent_service?: boolean;
  consent_privacy?: boolean;
}): Promise<{ access_token: string; user: CabinetUser }> {
  const data = await cabinetFetch<{ access_token: string; user: CabinetUser }>(
    "/api/v1/auth/register/confirm",
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
  setCabinetToken(data.access_token);
  return data;
}

export async function loginDev(
  role: "manager" | "client" = "manager",
): Promise<{ access_token: string; user: CabinetUser }> {
  const qs = role === "client" ? "?role=client" : "?role=manager";
  const data = await cabinetFetch<{ access_token: string; user: CabinetUser }>(
    `/api/v1/auth/dev${qs}`,
    { method: "POST" },
  );
  setCabinetToken(data.access_token);
  return data;
}

export async function fetchMe(): Promise<CabinetUser> {
  return cabinetFetch("/api/v1/me");
}

export type CarSearch = {
  id: number;
  region: "" | "usa" | "uk" | "korea" | "china";
  make: string;
  model: string;
  year_from: number | null;
  year_to: number | null;
  max_bid: number | null;
  created_at: string;
  catalog_count?: number;
  notified_now?: number;
};

export async function fetchCarSearches(): Promise<CarSearch[]> {
  return cabinetFetch("/api/v1/pricing/searches");
}

export async function createCarSearch(body: {
  region: string;
  make: string;
  model: string;
  year_from?: number | null;
  year_to?: number | null;
  max_bid?: number | null;
}): Promise<CarSearch> {
  return cabinetFetch("/api/v1/pricing/searches", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteCarSearch(id: number): Promise<void> {
  await cabinetFetch(`/api/v1/pricing/searches/${id}`, { method: "DELETE" });
}

export type QuoteHistoryKind = "usa" | "uk" | "restoration" | "motorcycle" | "customs";

export type QuoteHistoryEntry = {
  id: number;
  user_id: number;
  telegram_id: number;
  username: string;
  first_name: string;
  last_name: string;
  kind: QuoteHistoryKind;
  title: string;
  lot_url: string;
  location: string;
  bid: number | null;
  currency: "USD" | "GBP";
  total_usd: number | null;
  summary: string;
  created_at: string;
};

export type QuoteHistoryInput = {
  kind: QuoteHistoryKind;
  title?: string;
  lot_url?: string;
  location?: string;
  bid?: number | null;
  currency?: "USD" | "GBP";
  total_usd?: number | null;
  summary?: string;
};

export async function saveQuoteHistory(body: QuoteHistoryInput): Promise<QuoteHistoryEntry> {
  return cabinetFetch("/api/v1/pricing/history", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function fetchMyQuoteHistory(): Promise<QuoteHistoryEntry[]> {
  return cabinetFetch("/api/v1/pricing/history");
}

export async function fetchAllQuoteHistory(): Promise<QuoteHistoryEntry[]> {
  return cabinetFetch("/api/v1/pricing/history/all");
}

export async function createSharedQuote(quote: QuoteSnapshot): Promise<SharedQuote> {
  return cabinetFetch("/api/v1/pricing/shared-quotes", { method: "POST", body: JSON.stringify(quote) });
}

export async function fetchSharedQuote(id: string): Promise<SharedQuote> {
  return cabinetFetch(`/api/v1/pricing/shared-quotes/${encodeURIComponent(id)}`);
}

export async function fetchMyDeals(): Promise<Deal[]> {
  return cabinetFetch("/api/v1/me/deals");
}

export async function fetchMyDeal(id: number): Promise<Deal> {
  return cabinetFetch(`/api/v1/me/deals/${id}`);
}

export async function fetchAdminUsers(): Promise<CabinetUser[]> {
  return cabinetFetch("/api/v1/admin/users");
}

/** Любой менеджер закрепляет клиента вместе со всеми его сделками. */
export async function assignClientManager(
  userId: number,
  managerId: number,
  expectedManagerId: number,
): Promise<CabinetUser> {
  return cabinetFetch(`/api/v1/admin/clients/${userId}/manager`, {
    method: "PUT",
    body: JSON.stringify({
      manager_user_id: managerId,
      expected_manager_user_id: expectedManagerId,
    }),
  });
}

/** Админ назначает или снимает роли; не переданная роль не меняется. */
export async function adminSetUserRoles(
  userId: number,
  roles: { is_manager?: boolean; is_logist?: boolean },
): Promise<CabinetUser> {
  return cabinetFetch(`/api/v1/admin/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(roles),
  });
}

/** Только админ: сменить логин (телефон) и/или пароль любому пользователю. */
export async function adminSetUserCredentials(
  userId: number,
  body: { phone?: string; password?: string },
): Promise<CabinetUser> {
  return cabinetFetch(`/api/v1/admin/users/${userId}/credentials`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

export async function adminCreateClientAccount(body: {
  phone: string;
  password: string;
  first_name?: string;
  last_name?: string;
  send_sms?: boolean;
}): Promise<ClientAccountCreated> {
  return cabinetFetch("/api/v1/admin/clients", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function adminResetClientPassword(
  userId: number,
  password: string,
  opts?: { send_sms?: boolean },
): Promise<ClientAccountCreated> {
  return cabinetFetch(`/api/v1/admin/clients/${userId}/password`, {
    method: "POST",
    body: JSON.stringify({ password, send_sms: opts?.send_sms ?? true }),
  });
}

/** Удалить аккаунт без сделок (вместе с избранным, поисками и просчётами). */
export async function adminDeleteUser(userId: number): Promise<void> {
  await cabinetFetch(`/api/v1/admin/users/${userId}`, { method: "DELETE" });
}

export async function adminRenameClient(
  userId: number,
  name: { first_name: string; last_name: string },
): Promise<CabinetUser> {
  return cabinetFetch(`/api/v1/admin/clients/${userId}/name`, {
    method: "PATCH",
    body: JSON.stringify(name),
  });
}

export async function adminDeleteDeal(dealId: number): Promise<void> {
  await cabinetFetch(`/api/v1/admin/deals/${dealId}`, { method: "DELETE" });
}

export async function adminDeleteDealPhoto(dealId: number, mediaId: number): Promise<void> {
  await cabinetFetch(`/api/v1/admin/deals/${dealId}/media/${mediaId}`, { method: "DELETE" });
}

/** Generate a short readable password for a new client account. */
export function generateClientPassword(length = 8): string {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
  const bytes = new Uint8Array(Math.max(6, Math.min(32, length)));
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => alphabet[b % alphabet.length]).join("");
}

export type ContainerStage =
  | "loading"
  | "departed"
  | "ocean"
  | "customs"
  | "arrived"
  | "unloading"
  | "done";

export type LogisticsDealCard = {
  deal_id: number;
  title: string;
  vin: string;
  lot_number: string;
  kind: DealKind;
  origin_region: OriginRegion;
  status: Deal["status"];
  client_name: string;
  client_phone: string;
  container_id: number | null;
  cover_url?: string;
  engine?: string;
  primary_damage?: string;
};

export type ShippingContainer = {
  id: number;
  code: string;
  title: string;
  stage: ContainerStage;
  stage_label: string;
  note: string;
  created_at: string;
  updated_at: string;
  deals: LogisticsDealCard[];
};

export type SmsTemplate = {
  id: number;
  title: string;
  body: string;
  kind: string;
  created_at: string;
  updated_at: string;
};

export type LogisticsBoard = {
  pool: LogisticsDealCard[];
  containers: ShippingContainer[];
  stages: { key: string; label: string }[];
  templates: SmsTemplate[];
};

export type ContainerMoveResult = {
  container: ShippingContainer;
  sms_sent: number;
  sms_failed: number;
  sms_skipped: number;
  /** SMS уходят в фоне по одной с паузой (~2 с). */
  sms_queued?: number;
  recipients: string[];
};

export async function fetchLogisticsBoard(): Promise<LogisticsBoard> {
  return cabinetFetch("/api/v1/admin/logistics/board");
}

export async function adminCreateContainer(body: {
  code: string;
  title?: string;
  stage?: ContainerStage;
  note?: string;
}): Promise<ShippingContainer> {
  return cabinetFetch("/api/v1/admin/logistics/containers", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function adminUpdateContainer(
  containerId: number,
  body: { code?: string; title?: string; note?: string },
): Promise<ShippingContainer> {
  return cabinetFetch(`/api/v1/admin/logistics/containers/${containerId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function adminDeleteContainer(containerId: number): Promise<void> {
  await cabinetFetch(`/api/v1/admin/logistics/containers/${containerId}`, {
    method: "DELETE",
  });
}

export async function adminAddDealToContainer(
  containerId: number,
  dealId: number,
): Promise<ShippingContainer> {
  return cabinetFetch(`/api/v1/admin/logistics/containers/${containerId}/deals`, {
    method: "POST",
    body: JSON.stringify({ deal_id: dealId }),
  });
}

export async function adminRemoveDealFromContainer(
  containerId: number,
  dealId: number,
): Promise<ShippingContainer> {
  return cabinetFetch(
    `/api/v1/admin/logistics/containers/${containerId}/deals/${dealId}`,
    { method: "DELETE" },
  );
}

export async function adminMoveContainer(
  containerId: number,
  body: {
    stage: ContainerStage;
    message: string;
    send_sms?: boolean;
    template_id?: number | null;
  },
): Promise<ContainerMoveResult> {
  return cabinetFetch(`/api/v1/admin/logistics/containers/${containerId}/move`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export type SmsLogStatus = "queued" | "sent" | "delivered" | "failed" | "skipped";

/** Журнал SMS при смене этапа контейнера (что ушло, что дошло). */
export type SmsLogEntry = {
  id: number;
  container_id: number | null;
  container_code: string;
  stage: string;
  stage_label: string;
  deal_ids: number[];
  cars: string;
  client_name: string;
  phone: string;
  message: string;
  status: SmsLogStatus;
  status_label: string;
  sms_id: number | null;
  error: string;
  created_at: string;
  sent_at: string;
  delivered_at: string;
  checked_at: string;
};

export type SmsLogRefreshResult = {
  checked: number;
  delivered: number;
  failed: number;
  entries: SmsLogEntry[];
};

function smsLogQuery(params: { containerId?: number | null; limit?: number }): string {
  const q = new URLSearchParams();
  if (params.containerId) q.set("container_id", String(params.containerId));
  if (params.limit) q.set("limit", String(params.limit));
  const str = q.toString();
  return str ? `?${str}` : "";
}

export async function fetchSmsLog(
  params: { containerId?: number | null; limit?: number } = {},
): Promise<SmsLogEntry[]> {
  return cabinetFetch(`/api/v1/admin/logistics/sms-log${smsLogQuery(params)}`);
}

/** Спросить SMS.BY, какие отправленные SMS доставлены; вернуть обновлённый журнал. */
export async function refreshSmsLog(
  params: { containerId?: number | null; limit?: number } = {},
): Promise<SmsLogRefreshResult> {
  return cabinetFetch(`/api/v1/admin/logistics/sms-log/refresh${smsLogQuery(params)}`, {
    method: "POST",
  });
}

export async function adminCreateSmsTemplate(payload: {
  title: string;
  body: string;
}): Promise<SmsTemplate> {
  return cabinetFetch("/api/v1/admin/logistics/sms-templates", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function adminUpdateSmsTemplate(
  templateId: number,
  body: { title?: string; body?: string },
): Promise<SmsTemplate> {
  return cabinetFetch(`/api/v1/admin/logistics/sms-templates/${templateId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function adminDeleteSmsTemplate(templateId: number): Promise<void> {
  await cabinetFetch(`/api/v1/admin/logistics/sms-templates/${templateId}`, {
    method: "DELETE",
  });
}

export async function fetchAdminDeals(): Promise<Deal[]> {
  return cabinetFetch("/api/v1/admin/deals");
}

export async function adminCreateDeal(body: {
  purchase_date?: string | null;
  telegram_id: number;
  title: string;
  vin?: string;
  lot_number?: string;
  lot_url?: string;
  tracking_url?: string;
  dismantle_photos_url?: string;
  note?: string;
  price?: number;
  currency?: "USD" | "GBP";
  status?: Deal["status"];
  kind?: DealKind;
  origin_region?: OriginRegion;
  origin_point?: OriginPoint;
  dismantle_yard?: DismantleYard;
  specs?: DealSpecs;
  manager_user_id?: number | null;
  payment_stage1_due?: string;
  payment_stage2_due?: string;
}): Promise<Deal> {
  return cabinetFetch("/api/v1/admin/deals", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function adminUpdateDeal(
  dealId: number,
  body: Partial<{
    purchase_date: string | null;
    car_status: CarStatus;
    title: string;
    vin: string;
    lot_number: string;
    lot_url: string;
    tracking_url: string;
    dismantle_photos_url: string;
    note: string;
    price: number;
    currency: "USD" | "GBP";
    status: Deal["status"];
    kind: DealKind;
    origin_region: OriginRegion;
    origin_point: OriginPoint;
    dismantle_yard: DismantleYard;
    specs: DealSpecs;
    manager_user_id: number | null;
    payment_stage1_due: string;
    payment_stage2_due: string;
  }>,
): Promise<Deal> {
  return cabinetFetch(`/api/v1/admin/deals/${dealId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Подтянуть характеристики сделки (цвет, двигатель, …) из лота в каталоге. Пустые поля, или все при overwrite. */
export async function adminFillDealSpecsFromLot(
  dealId: number,
  opts: { overwrite?: boolean } = {},
): Promise<Deal> {
  const q = opts.overwrite ? "?overwrite=true" : "";
  return cabinetFetch(`/api/v1/admin/deals/${dealId}/specs-from-lot${q}`, { method: "POST" });
}

export type SpecsBackfillResult = {
  updated: number[];
  unchanged: number[];
  not_found: number[];
  checked: number;
};

/** Заполнить из каталога пустые характеристики у всех сделок без цвета или двигателя. */
export async function adminBackfillDealSpecs(): Promise<SpecsBackfillResult> {
  return cabinetFetch(`/api/v1/admin/deals/specs-backfill`, { method: "POST" });
}

export async function adminUpdatePayment(
  dealId: number,
  /** paid_on — дата оплаты YYYY-MM-DD из календаря; без неё сервер ставит «сейчас». */
  body: { stage: 1 | 2; paid: boolean; paid_on?: string },
): Promise<Deal> {
  return cabinetFetch(`/api/v1/admin/deals/${dealId}/payment`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function adminUpdateStage(
  dealId: number,
  stageKey: StageKey,
  body: { status: DealStage["status"]; note?: string },
): Promise<Deal> {
  return cabinetFetch(`/api/v1/admin/deals/${dealId}/stages/${stageKey}`, {
    method: "POST",
    body: JSON.stringify({ status: body.status, note: body.note || "" }),
  });
}

export async function adminUploadDealMedia(
  dealId: number,
  file: File,
  stageKey?: StageKey | null,
  caption = "",
): Promise<DealMedia> {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", "photo");
  if (stageKey) form.append("stage_key", stageKey);
  form.append("caption", caption);
  return cabinetFetch(`/api/v1/admin/deals/${dealId}/media`, {
    method: "POST",
    body: form,
  });
}

export async function createDealClaim(dealId: number, text: string, files: File[]): Promise<Deal> {
  const form = new FormData();
  form.append("text", text);
  for (const file of files) form.append("files", file);
  return cabinetFetch(`/api/v1/me/deals/${dealId}/claims`, { method: "POST", body: form });
}

export async function adminSetClaimStatus(
  dealId: number,
  claimId: number,
  status: DealClaim["status"],
): Promise<Deal> {
  return cabinetFetch(`/api/v1/admin/deals/${dealId}/claims/${claimId}`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });
}

/** Server downloads an auction photo itself and stores it with the deal. */
export async function adminImportDealMediaFromUrl(
  dealId: number,
  url: string,
  index: number,
  stageKey: StageKey | null = "auction",
  caption = "С аукциона",
): Promise<DealMedia> {
  // Bid.cars photos go through the Windows Chrome: one can take ~40 s.
  return cabinetFetch(
    `/api/v1/admin/deals/${dealId}/media/from-url`,
    {
      method: "POST",
      body: JSON.stringify({ url, index, stage_key: stageKey, caption }),
    },
    90_000,
  );
}

export function mediaAbsoluteUrl(path: string): string {
  const token = getCabinetToken();
  const base = path.startsWith("http") ? path : apiUrl(path);
  if (!token) return base;
  const join = base.includes("?") ? "&" : "?";
  return `${base}${join}access_token=${encodeURIComponent(token)}`;
}

export type PurchasedWholeCarAdmin = {
  id: string;
  year: number;
  make: string;
  model: string;
  trim: string;
  image: string;
  source: string;
  region: "США" | "Англия";
  purchasedAt: string;
  damage: string;
  odometer: string;
  auctionPrice: number;
  delivery: number;
  dismantle: number;
  deliveryAndFees: number;
  totalCost: number;
  marketBy: number;
  currency: "USD" | "GBP";
  href: string | null;
  note: string;
  published: boolean;
  createdAt: string;
};

export type PurchasedWholeCarPayload = {
  year: number;
  make: string;
  model: string;
  trim?: string;
  image_url?: string;
  source?: string;
  region?: "США" | "Англия";
  purchased_at?: string;
  damage?: string;
  odometer?: string;
  auction_price?: number;
  delivery?: number;
  dismantle?: number;
  delivery_and_fees?: number | null;
  total_cost?: number | null;
  market_by?: number;
  currency?: "USD" | "GBP";
  href?: string;
  note?: string;
  published?: boolean;
};

function resolveAdminMedia(path: string): string {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  return apiUrl(path);
}

export async function adminListPurchasedCars(): Promise<PurchasedWholeCarAdmin[]> {
  const data = await cabinetFetch<{ items: PurchasedWholeCarAdmin[] }>(
    "/api/v1/admin/purchased-cars",
  );
  return data.items.map((item) => ({
    ...item,
    image: resolveAdminMedia(item.image),
  }));
}

export async function adminCreatePurchasedCar(
  body: PurchasedWholeCarPayload,
): Promise<PurchasedWholeCarAdmin> {
  const car = await cabinetFetch<PurchasedWholeCarAdmin>("/api/v1/admin/purchased-cars", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return { ...car, image: resolveAdminMedia(car.image) };
}

export async function adminDeletePurchasedCar(id: string): Promise<void> {
  await cabinetFetch(`/api/v1/admin/purchased-cars/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function adminUploadPurchasedCarPhoto(
  id: string,
  file: File,
): Promise<PurchasedWholeCarAdmin> {
  const form = new FormData();
  form.append("file", file);
  const car = await cabinetFetch<PurchasedWholeCarAdmin>(
    `/api/v1/admin/purchased-cars/${encodeURIComponent(id)}/photo`,
    { method: "POST", body: form },
  );
  return { ...car, image: resolveAdminMedia(car.image) };
}

export type FavoriteLot = {
  lot_id: string;
  slug: string;
  title: string;
  year: number;
  make: string;
  model: string;
  image_url: string;
  current_bid: number;
  currency: string;
  auction_date: string;
  region: string;
  source: string;
  created_at: string;
};

export async function fetchFavorites(): Promise<FavoriteLot[]> {
  return cabinetFetch("/api/v1/favorites");
}

export async function fetchFavoriteIds(): Promise<string[]> {
  const data = await cabinetFetch<{ ids: string[] }>("/api/v1/favorites/ids");
  return data.ids || [];
}

export async function addFavorite(lotId: string): Promise<FavoriteLot> {
  return cabinetFetch("/api/v1/favorites", {
    method: "POST",
    body: JSON.stringify({ lot_id: lotId }),
  });
}

export async function removeFavorite(lotId: string): Promise<void> {
  await cabinetFetch(`/api/v1/favorites/${encodeURIComponent(lotId)}`, {
    method: "DELETE",
  });
}

export type DismantleCell = {
  key: string;
  num: number | null;
  section: string;
  name: string;
  name_en?: string;
  qty: string;
  packing: string;
  note: string;
  is_note_only: boolean;
};

export type DismantleMapColumns = {
  qty: string;
  qty_hint?: string | null;
  packing?: string | null;
  note: string;
  name_en?: boolean;
};

export type DismantleMap = {
  deal_id: number;
  title: string;
  variant?: "uk" | "usa" | "usa_nj" | "usa_tx" | string;
  origin_region?: string;
  dismantle_yard?: DismantleYard;
  vehicle_label: string;
  vehicle_header_hint: string;
  general_note?: string;
  /** Шапка бланка New Jersey: «авто · цвет · VIN» и «Engine · Stock#». */
  header_lines?: string[];
  /** Код машины на разборке (New Jersey, «X000»). Ставит менеджер. */
  yard_code?: string;
  sections: string[];
  cells: DismantleCell[];
  columns?: DismantleMapColumns;
  qty_choices?: string[];
  updated_at: string | null;
  has_saved_content: boolean;
  completed?: boolean;
  completed_at?: string | null;
};

export async function fetchDismantleMap(dealId: number): Promise<DismantleMap> {
  return cabinetFetch(`/api/v1/me/deals/${dealId}/dismantle-map`);
}

export type DismantleMapSource = {
  deal_id: number;
  deal_title: string;
  vin: string;
  lot_number: string;
  filled_cells: number;
  completed: boolean;
  updated_at: string | null;
};

export async function fetchDismantleMapSources(dealId: number): Promise<DismantleMapSource[]> {
  return cabinetFetch(`/api/v1/me/deals/${dealId}/dismantle-map/sources`);
}

export async function copyDismantleMap(dealId: number, sourceDealId: number): Promise<DismantleMap> {
  return cabinetFetch(`/api/v1/me/deals/${dealId}/dismantle-map/copy`, {
    method: "POST",
    body: JSON.stringify({ source_deal_id: sourceDealId }),
  });
}

export async function patchDismantleMeta(
  dealId: number,
  body: { vehicle_label?: string; general_note?: string; completed?: boolean; yard_code?: string },
): Promise<DismantleMap> {
  return cabinetFetch(`/api/v1/me/deals/${dealId}/dismantle-map`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function patchDismantleCell(
  dealId: number,
  itemKey: string,
  body: { qty?: string; packing?: string; note?: string },
): Promise<DismantleCell> {
  return cabinetFetch(
    `/api/v1/me/deals/${dealId}/dismantle-map/cells/${encodeURIComponent(itemKey)}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  );
}

export async function downloadDismantleMapXlsx(dealId: number): Promise<void> {
  if (!isApiEnabled()) {
    throw new ApiError("API URL is not configured (NEXT_PUBLIC_API_URL)", 0);
  }
  const token = getCabinetToken();
  const res = await fetch(apiUrl(`/api/v1/me/deals/${dealId}/dismantle-map.xlsx`), {
    headers: {
      Accept: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new ApiError(`API ${res.status}: dismantle-map.xlsx`, res.status, text);
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(cd);
  const filename = match?.[1] || `karta_razbora_${dealId}.xlsx`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/* ---------- Витрина: «На главную» и «Купили» из калькуляторов ---------- */

export type ShowcaseKind = "restoration" | "kit";

export type ShowcaseBreakdownLine = { label: string; amount: number };

export type ShowcasePick = {
  id: number;
  kind: ShowcaseKind;
  title: string;
  year: number | null;
  make: string;
  model: string;
  image_url: string;
  region: string;
  source: string;
  damage: string;
  odometer: string;
  bid: number | null;
  currency: "USD" | "GBP";
  total_usd: number | null;
  summary: string;
  location?: string;
  images: string[];
  specs: Record<string, string>;
  breakdown: ShowcaseBreakdownLine[];
  on_home: boolean;
  bought: boolean;
  bought_at: string;
  created_at: string;
  updated_at: string;
  /** Только в кабинете. */
  lot_url?: string;
  manager_user_id?: number;
  manager_name?: string;
};

export type ShowcasePickInput = {
  kind: ShowcaseKind;
  title?: string;
  year?: number | null;
  make?: string;
  model?: string;
  image_url?: string;
  lot_url?: string;
  region?: string;
  source?: string;
  location?: string;
  damage?: string;
  odometer?: string;
  bid?: number | null;
  currency?: "USD" | "GBP";
  total_usd?: number | null;
  summary?: string;
  images?: string[];
  specs?: Record<string, string>;
  breakdown?: ShowcaseBreakdownLine[];
  on_home?: boolean;
  bought?: boolean;
};

export async function fetchShowcasePick(id: number): Promise<ShowcasePick> {
  return cabinetFetch(`/api/v1/showcase/${id}`);
}

export async function fetchShowcase(
  section: "home" | "bought",
  kind: "" | ShowcaseKind = "",
  limit = 12,
): Promise<ShowcasePick[]> {
  const qs = new URLSearchParams({ section, limit: String(limit) });
  if (kind) qs.set("kind", kind);
  const res = await cabinetFetch<{ items: ShowcasePick[] }>(`/api/v1/showcase?${qs}`);
  return res.items || [];
}

export async function staffListShowcase(): Promise<ShowcasePick[]> {
  return cabinetFetch("/api/v1/cabinet/showcase");
}

export async function staffSaveShowcasePick(body: ShowcasePickInput): Promise<ShowcasePick> {
  return cabinetFetch("/api/v1/cabinet/showcase", { method: "POST", body: JSON.stringify(body) });
}

export async function staffPatchShowcasePick(
  id: number,
  body: { on_home?: boolean; bought?: boolean; total_usd?: number },
): Promise<ShowcasePick> {
  return cabinetFetch(`/api/v1/cabinet/showcase/${id}`, { method: "PATCH", body: JSON.stringify(body) });
}

export async function staffDeleteShowcasePick(id: number): Promise<void> {
  await cabinetFetch(`/api/v1/cabinet/showcase/${id}`, { method: "DELETE" });
}
