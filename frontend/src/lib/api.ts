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
