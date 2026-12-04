import type { Candidate, Location, TravelDay } from "../planning/types";
import type { SolveResult, TripVersion } from "./presentation";

export type ActivityKind = "sightseeing" | "lunch" | "dinner" | "cafe";
export type EvidenceInput = { kind: ActivityKind | ""; opens: string; closes: string; score: string; source: string };
export type DatedEvidenceInput = EvidenceInput & { day: string };
export type ActivityEvidence = {
  candidate_id: string; day: string; kind: ActivityKind;
  opens: number; closes: number; score: number; source: string;
};
export type LodgingInput = { location: Location | null; source: string };
export type LodgingEvidence = { day: string; location: Location; source: string };
export const MAX_LODGING_PER_NIGHT = 4;
export const MAX_LODGING_OPTIONS = 40;
export type LodgingCatalogPlace = {
  catalog_id: string; name: string; latitude: number; longitude: number;
  region: string; source: string; dataset_version: string; license: string; is_lodging: true;
};

export function checkedLodgingCatalog(value: unknown): LodgingCatalogPlace[] {
  if (typeof value !== "object" || value === null || !("places" in value) ||
      !Array.isArray(value.places) || value.places.length > 20) throw new Error("宿泊施設検索の応答が不正です。");
  const ids = new Set<string>();
  return value.places.map((place: unknown) => {
    if (typeof place !== "object" || place === null) throw new Error("宿泊施設検索の応答が不正です。");
    const p = place as Partial<LodgingCatalogPlace>;
    if (p.is_lodging !== true || typeof p.catalog_id !== "string" || !p.catalog_id.trim() ||
        p.catalog_id.length > 200 || ids.has(p.catalog_id) ||
        typeof p.name !== "string" || !p.name.trim() || p.name.length > 200 ||
        typeof p.latitude !== "number" || !Number.isFinite(p.latitude) || Math.abs(p.latitude) > 90 ||
        typeof p.longitude !== "number" || !Number.isFinite(p.longitude) || Math.abs(p.longitude) > 180 ||
        typeof p.region !== "string" ||
        typeof p.source !== "string" || !p.source.trim() ||
        typeof p.dataset_version !== "string" || !p.dataset_version.trim() ||
        typeof p.license !== "string" || !p.license.trim()) throw new Error("宿泊施設検索の応答が不正です。");
    const item = p as LodgingCatalogPlace;
    if (lodgingSource(item).length > 500) throw new Error("宿泊施設の出典が長すぎます。");
    ids.add(item.catalog_id);
    return item;
  });
}

function lodgingSource(place: LodgingCatalogPlace): string {
  return place.catalog_id + " / " + place.source + " / " + place.dataset_version + " / " + place.license;
}

export function lodgingCandidateProblem(rows: LodgingInput[], count: number, place: LodgingCatalogPlace): string | null {
  if (rows.some((row) => row.location?.catalog_id === place.catalog_id ||
      (row.location?.latitude === place.latitude && row.location?.longitude === place.longitude))) return "追加済み";
  const blank = rows.some((row) => row.location === null && !row.source.trim());
  if (!blank && (rows.length >= MAX_LODGING_PER_NIGHT || count >= MAX_LODGING_OPTIONS)) return "候補数上限";
  return null;
}

export function addLodgingCatalogPlace(rows: LodgingInput[], count: number, place: LodgingCatalogPlace): LodgingInput[] {
  if (lodgingCandidateProblem(rows, count, place)) return rows;
  const item: LodgingInput = {
    location: { catalog_id: place.catalog_id, name: place.name, latitude: place.latitude, longitude: place.longitude },
    source: lodgingSource(place),
  };
  const blank = rows.findIndex((row) => row.location === null && !row.source.trim());
  return blank >= 0 ? rows.map((row, i) => i === blank ? item : row) : [...rows, item];
}

export function buildLodgingEvidence(days: TravelDay[], inputs: Record<string, LodgingInput[]>): LodgingEvidence[] {
  const nights = days.filter((day) => day.overnight?.mode === "undecided");
  if (Object.keys(inputs).some((date) => !nights.some((day) => day.date === date))) {
    throw new Error("未予約の宿泊日以外に候補が指定されています。");
  }
  const evidence: LodgingEvidence[] = [];
  for (const night of nights) {
    const rows = inputs[night.date] ?? [];
    if (!rows.length || rows.length > MAX_LODGING_PER_NIGHT) throw new Error(night.date + "の宿泊候補を1〜4件入力してください。");
    const points = new Set<string>();
    const ids = new Set<string>();
    for (const row of rows) {
      const place = row.location;
      if (!place?.name.trim() || place.latitude == null || place.longitude == null ||
          !Number.isFinite(place.latitude) || !Number.isFinite(place.longitude) ||
          Math.abs(place.latitude) > 90 || Math.abs(place.longitude) > 180 || !row.source.trim()) {
        throw new Error(night.date + "の宿泊候補の名前・座標・確認元を入力してください。");
      }
      const key = JSON.stringify([place.latitude, place.longitude]);
      if (points.has(key) || (place.catalog_id && ids.has(place.catalog_id))) throw new Error("同じ宿泊候補が重複しています。");
      points.add(key);
      if (place.catalog_id) ids.add(place.catalog_id);
      evidence.push({ day: night.date, location: { ...place, name: place.name.trim() }, source: row.source.trim() });
    }
  }
  if (evidence.length > MAX_LODGING_OPTIONS) throw new Error("宿泊候補は開発用上限40件までです。");
  return evidence;
}

export type PlanEntitlement = { tier: "free" | "paid"; max_plans: number };

export function checkedEntitlement(value: unknown): PlanEntitlement {
  if (typeof value !== "object" || value === null) throw new Error("利用権限の応答が不正です。");
  const item = value as Partial<PlanEntitlement>;
  if ((item.tier === "free" && item.max_plans === 1) ||
      (item.tier === "paid" && (item.max_plans === 2 || item.max_plans === 3))) return item as PlanEntitlement;
  throw new Error("利用権限の応答が不正です。");
}

export type JobState = "queued" | "running" | "completed" | "failed" | "cancelled";
export type JobView = {
  id: string; trip_id: string; revision: number; state: JobState; result: SolveResult | null; requested_plans?: number;
};

export function initialEvidence(candidate: Candidate): EvidenceInput {
  return { kind: candidate.category === "restaurant" ? "" : "sightseeing", opens: "", closes: "", score: "", source: "" };
}
function minutes(clock: string): number {
  if (clock === "24:00") return 1440;
  const match = /^(\d{2}):(\d{2})$/.exec(clock);
  if (!match || +match[1] >= 24 || +match[2] >= 60) throw new Error("営業時間は時:分で入力してください。");
  return +match[1] * 60 + +match[2];
}
export function buildTripEvidence(
  candidates: Candidate[], dates: string[], inputs: Record<string, DatedEvidenceInput[]>,
): ActivityEvidence[] {
  if (!dates.length || !candidates.length) throw new Error("旅行日と訪問候補を設定してください。");
  const seen = new Set<string>();
  const result: ActivityEvidence[] = [];
  for (const candidate of candidates) {
    const rows = inputs[candidate.id];
    if (!rows?.length) throw new Error(candidate.location.name + "の営業情報を入力してください。");
    for (const value of rows) {
      if (!dates.includes(value.day) || !value.kind || !value.opens || !value.closes || !value.source.trim()) {
        throw new Error(candidate.location.name + "の日付・役割・営業時間・確認元を入力してください。");
      }
      const opens = minutes(value.opens), closes = minutes(value.closes);
      const meal = value.kind === "lunch" || value.kind === "dinner";
      const score = meal ? 0 : Number(value.score);
      if (closes <= opens || (!meal && !value.score.trim()) || !Number.isFinite(score) || score < 0 || score > 100) {
        throw new Error(candidate.location.name + "の営業時間・評価スコアを確認してください。");
      }
      const key = JSON.stringify([candidate.id, value.day, value.kind, opens, closes]);
      if (seen.has(key)) throw new Error(candidate.location.name + "の同一営業区間が重複しています。");
      seen.add(key);
      result.push({ candidate_id: candidate.id, day: value.day, kind: value.kind, opens, closes, score, source: value.source.trim() });
    }
  }
  if (result.length > 300) throw new Error("営業区間は開発用の上限300件までです。");
  for (const day of dates) {
    if (!result.some((w) => w.day === day && w.kind === "lunch") ||
        !result.some((w) => w.day === day && w.kind === "dinner")) {
      throw new Error(day + "の昼食・夕食の候補がそれぞれ必要です。");
    }
  }
  return result;
}

export function buildEvidence(candidates: Candidate[], day: string, inputs: Record<string, EvidenceInput>): ActivityEvidence[] {
  return buildTripEvidence(candidates, [day], Object.fromEntries(
    Object.entries(inputs).map(([id, value]) => [id, [{ ...value, day }]])
  ));
}

export function activeJob(job: JobView | null): boolean {
  return job?.state === "queued" || job?.state === "running";
}

export function checkedJob(value: unknown, version: TripVersion, jobId?: string): JobView {
  if (typeof value !== "object" || value === null) throw new Error("計算結果の形式が不正です。");
  const job = value as Partial<JobView>;
  if (typeof job.id !== "string" || !job.id || (jobId && job.id !== jobId) ||
      job.trip_id !== version.tripId || job.revision !== version.revision ||
      !["queued", "running", "completed", "failed", "cancelled"].includes(job.state ?? "")) {
    throw new Error("計算結果が現在の旅行と一致しません。");
  }
  const limit = job.requested_plans ?? 1;
  if (!Number.isInteger(limit) || limit < 1 || limit > 3) throw new Error("計算案数が不正です。");
  if (job.state === "completed" || job.state === "failed") {
    const result = job.result;
    if (!result || !["feasible", "infeasible", "no_solution_found", "failed"].includes(result.status) ||
        !Array.isArray(result.plans) || (job.state === "failed") !== (result.status === "failed") ||
        (result.status === "feasible" ? result.plans.length < 1 || result.plans.length > limit : result.plans.length !== 0) ||
        (result.status === "feasible" && limit > 1 &&
          (result.plans.length === limit ? result.alternative_search !== "complete" :
            !["exhausted", "incomplete"].includes(result.alternative_search ?? "")))) {
      throw new Error("計算結果の形式が不正です。");
    }
  } else if (job.result !== null) {
    throw new Error("未完了の計算に結果が含まれています。");
  }
  return job as JobView;
}
