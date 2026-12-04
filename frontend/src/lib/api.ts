import type { DraftValidation, TripDraft } from "@/features/planning/types";
import { checkedLodgingCatalog, type ActivityEvidence, type JobView, type LodgingEvidence, type LodgingCatalogPlace, checkedEntitlement, type PlanEntitlement } from "@/features/itinerary/job-input";

export type HealthResponse = {
  status: "ok";
  service: string;
};

const apiBaseUrl = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8080"
).replace(/\/$/, "");

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(apiBaseUrl + "/health", {
    cache: "no-store",
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw new Error("API request failed");
  const result: unknown = await response.json();
  if (
    typeof result !== "object" ||
    result === null ||
    !("status" in result) ||
    result.status !== "ok" ||
    !("service" in result) ||
    typeof result.service !== "string"
  ) {
    throw new Error("Unexpected API response");
  }
  return { status: "ok", service: result.service };
}

export async function validateTrip(draft: TripDraft): Promise<DraftValidation> {
  const response = await fetch(apiBaseUrl + "/api/v1/planning/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(draft),
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (response.status === 422) {
    throw new Error("入力形式を確認してください。緯度・経度は両方指定し、滞在時間などは範囲内の値にしてください。");
  }
  if (!response.ok) throw new Error("APIとの通信に失敗しました。バックエンドの起動を確認してください。");
  const result: DraftValidation = await response.json();
  if (
    !result ||
    !["needs_input", "ready_for_route_lookup"].includes(result.status) ||
    !Array.isArray(result.issues) ||
    !Array.isArray(result.effective_candidates) ||
    !result.priority_counts
  ) throw new Error("APIの応答形式が正しくありません。");
  return result;
}

export async function lookupOpeningHours(catalogId: string, day: string, signal: AbortSignal): Promise<unknown> {
  const params = new URLSearchParams({ catalog_id: catalogId, day });
  const response = await fetch(apiBaseUrl + "/api/v1/places/opening-hours?" + params, {
    cache: "no-store", signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (response.status === 404) throw new Error("施設が現在のカタログにありません。手動確認してください。");
  if (response.status === 503) throw new Error("施設データが未設定です。営業時間を手動で入力してください。");
  if (!response.ok) throw new Error("営業時間の取得に失敗しました。");
  return await response.json();
}

export type SearchPlace = {
  catalog_id: string;
  name: string;
  latitude: number;
  longitude: number;
  category: import("@/features/planning/types").Category;
  is_lodging?: boolean;
  region: string;
  source: string;
  dataset_version: string;
  license: string;
  opening_hours?: string | null;
  source_url?: string | null;
};

export async function searchPlaces(query: string, region: string): Promise<SearchPlace[]> {
  const params = new URLSearchParams({ q: query, region });
  const response = await fetch(apiBaseUrl + "/api/v1/places/search?" + params, {
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (response.status === 503) throw new Error("施設データはまだ準備されていません。手動登録をご利用ください。");
  if (!response.ok) throw new Error("施設検索に失敗しました。");
  const result: { places: SearchPlace[] } = await response.json();
  if (!Array.isArray(result.places)) throw new Error("施設検索の応答が不正です。");
  return result.places;
}

export async function searchLodging(query: string, region: string, signal: AbortSignal): Promise<LodgingCatalogPlace[]> {
  const params = new URLSearchParams({ q: query, region, limit: "20" });
  const response = await fetch(apiBaseUrl + "/api/v1/places/lodging?" + params, {
    cache: "no-store", signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (response.status === 503) throw new Error("宿泊施設データが未設定です。手動登録をご利用ください。");
  if (!response.ok) throw new Error("宿泊施設検索に失敗しました。");
  return checkedLodgingCatalog(await response.json());
}

export type MealPoint = { latitude: number; longitude: number };
export type MealSuggestionInput = {
  region: string; anchors: MealPoint[]; excluded_ids: string[]; excluded_points: MealPoint[];
};
export type MealSuggestion = { place: SearchPlace; straight_line_km: number | null };
export async function suggestMeals(input: MealSuggestionInput, signal: AbortSignal): Promise<MealSuggestion[]> {
  const response = await fetch(apiBaseUrl + "/api/v1/places/meal-suggestions", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input), cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (response.status === 503) throw new Error("施設データが未設定です。食事候補を手動登録してください。");
  if (!response.ok) throw new Error("食事候補の取得に失敗しました。");
  const data: { suggestions: MealSuggestion[] } = await response.json();
  if (!Array.isArray(data.suggestions) || data.suggestions.length > 10 ||
      data.suggestions.some(({ place, straight_line_km }) => !place ||
        place.category !== "restaurant" || place.is_lodging === true ||
        typeof place.catalog_id !== "string" || !place.catalog_id ||
        typeof place.name !== "string" || !place.name.trim() ||
        !Number.isFinite(place.latitude) || Math.abs(place.latitude) > 90 ||
        !Number.isFinite(place.longitude) || Math.abs(place.longitude) > 180 ||
        (straight_line_km !== null && (!Number.isFinite(straight_line_km) || straight_line_km < 0)))) {
    throw new Error("食事候補の応答形式が不正です。");
  }
  return data.suggestions;
}

export type SuggestedPlace = SearchPlace & { reason: string };

export async function recommendPlaces(region: string, interests: string, excludedIds: string[] = [], signal?: AbortSignal): Promise<SuggestedPlace[]> {
  const response = await fetch(apiBaseUrl + "/api/v1/places/recommend", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ region, interests, excluded_ids: excludedIds }),
    cache: "no-store",
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(75000)]) : AbortSignal.timeout(75000),
  });
  if (response.status === 503) throw new Error("AI推薦は現在利用できません。施設データとローカルLLMの設定を確認してください。");
  if (response.status === 429) throw new Error("他の推薦処理を実行中です。時間をおいて再試行してください。");
  if (!response.ok) throw new Error("候補の推薦に失敗しました。");
  const data: { suggestions: SuggestedPlace[] } = await response.json();
  if (!Array.isArray(data.suggestions) || data.suggestions.length > 10 ||
      data.suggestions.some((place) => !place || typeof place.catalog_id !== "string" || !place.catalog_id.trim() ||
        typeof place.name !== "string" || !place.name.trim() ||
        typeof place.reason !== "string" || !place.reason.trim() ||
        typeof place.category !== "string" || !["sightseeing", "museum", "park", "restaurant", "shopping", "other"].includes(place.category) ||
        !Number.isFinite(place.latitude) || Math.abs(place.latitude) > 90 ||
        !Number.isFinite(place.longitude) || Math.abs(place.longitude) > 180 ||
        typeof place.region !== "string" || typeof place.source !== "string" ||
        typeof place.dataset_version !== "string" || typeof place.license !== "string" ||
        place.is_lodging === true) || new Set(data.suggestions.map((p) => p.catalog_id)).size !== data.suggestions.length) {
    throw new Error("推薦の応答形式が不正です。");
  }
  return data.suggestions;
}

export type StoredTrip = { id: string; owner_id: string; revision: number; draft: TripDraft };
export type TripSummary = { id: string; owner_id: string; revision: number; title: string | null };

export class TripDeletedCleanupError extends Error {
  constructor() {
    super("保存済み旅行は削除されましたが、計算データの削除に失敗しました。開発環境の管理者に確認してください。");
  }
}

async function tripRequest<T>(token: string, path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(apiBaseUrl + "/api/v1/trips" + path, {
    method,
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (response.status === 401) throw new Error("ログインの有効期限が切れました。再度ログインしてください。");
  if (response.status === 409) throw new Error("保存済みの旅行が更新された可能性があります。再取得して確認してください。");
  if (method === "DELETE" && response.status === 503) {
    const error: unknown = await response.json().catch(() => null);
    if (typeof error === "object" && error !== null && "detail" in error &&
        error.detail === "Trip deleted; local job cleanup failed") throw new TripDeletedCleanupError();
  }
  if (!response.ok) throw new Error("旅行データの操作に失敗しました。接続設定や入力を確認してください。");
  if (response.status === 204) return undefined as T;
  return await response.json() as T;
}

export function listTrips(token: string, offset = 0) {
  return tripRequest<TripSummary[]>(token, "?limit=20&offset=" + offset);
}
export function createTrip(token: string, draft: TripDraft) {
  return tripRequest<StoredTrip>(token, "", "POST", draft);
}
export function readTrip(token: string, id: string) {
  return tripRequest<StoredTrip>(token, "/" + encodeURIComponent(id));
}
export function updateTrip(token: string, id: string, revision: number, draft: TripDraft) {
  return tripRequest<StoredTrip>(token, "/" + encodeURIComponent(id), "PATCH", { revision, draft });
}
export function deleteTrip(token: string, id: string, revision: number) {
  return tripRequest<void>(token, "/" + encodeURIComponent(id) + "?revision=" + revision, "DELETE");
}

async function optimizationRequest<T>(token: string, tripId: string, suffix = "", method = "GET", body?: unknown, signal?: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(10000);
  const response = await fetch(apiBaseUrl + "/api/v1/trips/" + encodeURIComponent(tripId) + "/optimization-jobs" + suffix, {
    method, headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body), cache: "no-store",
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (response.status === 401) throw new Error("再度ログインしてください。");
  if (response.status === 403) throw new Error("指定した案数を利用する権限がありません。");
  if (response.status === 404) throw new Error("旅行または開発用の最適化APIが利用できません。");
  if (response.status === 409) throw new Error("旅行の保存版が変更されたか、計算上限に達しました。");
  if (response.status === 422) throw new Error("旅行条件と営業時間・役割・宿泊候補を確認してください。");
  if (!response.ok) throw new Error("最適化APIとの通信に失敗しました。");
  return await response.json() as T;
}
export function getOptimizationJob(token: string, tripId: string, signal?: AbortSignal) {
  return optimizationRequest<JobView | null>(token, tripId, "", "GET", undefined, signal);
}
export async function getOptimizationEntitlement(token: string, tripId: string, signal: AbortSignal): Promise<PlanEntitlement> {
  const response = await fetch(apiBaseUrl + "/api/v1/trips/" + encodeURIComponent(tripId) + "/optimization-entitlement", {
    headers: { Authorization: "Bearer " + token }, cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (!response.ok) throw new Error("利用権限を取得できませんでした。");
  return checkedEntitlement(await response.json());
}
export function startOptimizationJob(token: string, tripId: string, revision: number, windows: ActivityEvidence[], lodging_options: LodgingEvidence[] = [], requested_plans = 1) {
  return optimizationRequest<JobView>(token, tripId, "", "POST", { revision, requested_plans, windows, lodging_options });
}
export function cancelOptimizationJob(token: string, tripId: string, jobId: string) {
  return optimizationRequest<JobView>(token, tripId, "/" + encodeURIComponent(jobId), "DELETE");
}
