import type { Candidate } from "../planning/types";

export type PlannedVisit = { candidate_id: string; day: string; arrival: string; departure: string };
export type ExcludedCandidate = { candidate_id: string; reason: string | null };
export type Plan = { visits: PlannedVisit[]; excluded: ExcludedCandidate[] };
export type SolveResult = {
  status: "feasible" | "infeasible" | "no_solution_found" | "failed";
  plans: Plan[];
  detail?: string | null;
};
export type NamedVisit = PlannedVisit & { name: string; priority: Candidate["priority"] };
export type NamedExclusion = ExcludedCandidate & { name: string; priority: Candidate["priority"] };

export function presentPlan(plan: Plan, candidates: Candidate[]) {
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
  const days = Array.from(new Set(visits.map((visit) => visit.day))).sort().map((day) => ({
    day,
    visits: visits.filter((visit) => visit.day === day).sort((a, b) => a.arrival.localeCompare(b.arrival)),
  }));
  return { days, excluded, visitCount: visits.length, requiredCount: visits.filter((visit) => visit.priority === "must").length };
}

export const resultMessages = {
  infeasible: "指定条件で実行可能な旅程がないことが確認されました。条件を変更してください。",
  no_solution_found: "計算で実行可能な旅程を見つけられませんでした。実行不可能と確定したわけではありません。",
  failed: "計算処理に失敗しました。時間をおいて再試行してください。",
} as const;
