import type { DraftValidation, TripDraft } from "@/features/planning/types";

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

export type SearchPlace = {
  catalog_id: string;
  name: string;
  latitude: number;
  longitude: number;
  category: import("@/features/planning/types").Category;
  region: string;
  source: string;
  dataset_version: string;
  license: string;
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

export type SuggestedPlace = SearchPlace & { reason: string };

export async function recommendPlaces(region: string, interests: string): Promise<SuggestedPlace[]> {
  const response = await fetch(apiBaseUrl + "/api/v1/places/recommend", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ region, interests }),
    cache: "no-store",
    signal: AbortSignal.timeout(75000),
  });
  if (response.status === 503) throw new Error("AI推薦は現在利用できません。施設データとローカルLLMの設定を確認してください。");
  if (response.status === 429) throw new Error("他の推薦処理を実行中です。時間をおいて再試行してください。");
  if (!response.ok) throw new Error("候補の推薦に失敗しました。");
  const data: { suggestions: SuggestedPlace[] } = await response.json();
  if (!Array.isArray(data.suggestions)) throw new Error("推薦の応答形式が不正です。");
  return data.suggestions;
}
