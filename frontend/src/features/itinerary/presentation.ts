import type { Candidate, Location, TravelDay } from "../planning/types";

export type PlannedVisit = { candidate_id: string; day: string; arrival: string; departure: string };
export type ExcludedCandidate = { candidate_id: string; reason: string | null };
export type PlannedLodging = { day: string; location: Location; mode: "booked" | "suggested"; source?: string | null };
export type Plan = { visits: PlannedVisit[]; excluded: ExcludedCandidate[]; lodging?: PlannedLodging[] };
export type SolveResult = {
  status: "feasible" | "infeasible" | "no_solution_found" | "failed";
  plans: Plan[];
  detail?: string | null;
};
export type TripVersion = { tripId: string; revision: number };

export function isCurrentResult(calculated: TripVersion, current: TripVersion): boolean {
  return calculated.tripId === current.tripId &&
    Number.isSafeInteger(calculated.revision) && calculated.revision > 0 &&
    calculated.revision === current.revision;
}

function seconds(clock: string): number {
  const match = /^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/.exec(clock);
  if (!match) throw new Error("Invalid visit time");
  const h = Number(match[1]), m = Number(match[2]), s = Number(match[3] ?? 0);
  if (h >= 24 || m >= 60 || s >= 60) throw new Error("Invalid visit time");
  return h * 3600 + m * 60 + s + Number("0." + (match[4] ?? "0"));
}

export type NamedVisit = PlannedVisit & { name: string; priority: Candidate["priority"] };
export type NamedExclusion = ExcludedCandidate & { name: string; priority: Candidate["priority"] };

export function presentPlan(plan: Plan, candidates: Candidate[], travelDays?: TravelDay[]) {
  const byId = new Map(candidates.map((candidate) => [candidate.id, candidate]));
  const seen = new Set<string>();
  function get(id: string): Candidate {
    const candidate = byId.get(id);
    if (!candidate || seen.has(id)) throw new Error("Inconsistent plan candidate identity");
    seen.add(id);
    return candidate;
  }
  const visits: NamedVisit[] = plan.visits.map((visit) => {
    const candidate = get(visit.candidate_id);
    if (seconds(visit.departure) <= seconds(visit.arrival)) throw new Error("Invalid visit duration");
    return { ...visit, name: candidate.location.name, priority: candidate.priority };
  });
  const excluded: NamedExclusion[] = plan.excluded.map((item) => {
    const candidate = get(item.candidate_id);
    if (candidate.priority === "must") throw new Error("Missing mandatory visit");
    return { ...item, name: candidate.location.name, priority: candidate.priority };
  });
  if (seen.size !== byId.size || byId.size !== candidates.length) {
    throw new Error("Incomplete plan candidate partition");
  }
  const stays = new Map<string, PlannedLodging>();
  for (const stay of plan.lodging ?? []) {
    const location = stay.location;
    if (stays.has(stay.day) || !location?.name?.trim() || location.latitude == null ||
        location.longitude == null || !Number.isFinite(location.latitude) || !Number.isFinite(location.longitude) ||
        Math.abs(location.latitude) > 90 || Math.abs(location.longitude) > 180 ||
        !["booked", "suggested"].includes(stay.mode) || (stay.mode === "suggested" && !stay.source?.trim())) {
      throw new Error("Invalid lodging result");
    }
    if (travelDays) {
      const night = travelDays.find((day) => day.date === stay.day)?.overnight;
      if (!night) throw new Error("Unexpected lodging date");
      if (night.mode === "booked" && (stay.mode !== "booked" ||
          night.location?.name !== location.name || night.location.latitude !== location.latitude ||
          night.location.longitude !== location.longitude ||
          (night.location.catalog_id ?? null) !== (location.catalog_id ?? null))) {
        throw new Error("Booked lodging changed");
      }
      if (night.mode === "undecided" && stay.mode !== "suggested") throw new Error("Unexpected lodging mode");
    }
    stays.set(stay.day, stay);
  }
  if (travelDays) {
    for (const day of travelDays) {
      if (day.overnight?.mode === "undecided" && !stays.has(day.date)) throw new Error("Missing suggested lodging");
      // Previously persisted results may predate the lodging field. A saved booked location is fixed.
      if (day.overnight?.mode === "booked" && day.overnight.location && !stays.has(day.date)) {
        stays.set(day.date, { day: day.date, location: day.overnight.location, mode: "booked" });
      }
    }
  }
  const days = Array.from(new Set([...visits.map((visit) => visit.day), ...stays.keys()])).sort().map((day) => ({
    day,
    lodging: stays.get(day),
    visits: visits.filter((visit) => visit.day === day).sort((a, b) => seconds(a.arrival) - seconds(b.arrival)),
  }));
  for (const day of days) {
    for (let i = 1; i < day.visits.length; i++) {
      if (seconds(day.visits[i].arrival) < seconds(day.visits[i - 1].departure)) {
        throw new Error("Overlapping visits");
      }
    }
  }
  const priorityCounts = { must: 0, want: 0, interested: 0 };
  for (const visit of visits) priorityCounts[visit.priority]++;
  const dwellSeconds = visits.reduce((sum, visit) => sum + seconds(visit.departure) - seconds(visit.arrival), 0);
  return { days, excluded, visitCount: visits.length, requiredCount: priorityCounts.must, priorityCounts, dwellSeconds };
}

export const resultMessages = {
  infeasible: "入力した条件と計算モデルの範囲では実行可能な旅程がないことが確認されました。条件を変更してください。",
  no_solution_found: "計算で実行可能な旅程を見つけられませんでした。実行不可能と確定したわけではありません。",
  failed: "計算処理に失敗しました。時間をおいて再試行してください。",
} as const;
