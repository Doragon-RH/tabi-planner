import type { Candidate } from "../planning/types";
import type { SolveResult, TripVersion } from "./presentation";

export type ActivityKind = "sightseeing" | "lunch" | "dinner" | "cafe";
export type EvidenceInput = { kind: ActivityKind | ""; opens: string; closes: string; score: string; source: string };
export type ActivityEvidence = {
  candidate_id: string; day: string; kind: ActivityKind;
  opens: number; closes: number; score: number; source: string;
};
export type JobState = "queued" | "running" | "completed" | "failed" | "cancelled";
export type JobView = {
  id: string; trip_id: string; revision: number; state: JobState; result: SolveResult | null;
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
export function buildEvidence(candidates: Candidate[], day: string, inputs: Record<string, EvidenceInput>): ActivityEvidence[] {
  if (!day || !candidates.length) throw new Error("旅行日と訪問候補を設定してください。");
  const result = candidates.map((candidate) => {
    const value = inputs[candidate.id];
    if (!value || !value.kind || !value.opens || !value.closes || !value.source.trim()) {
      throw new Error(candidate.location.name + "の役割・営業時間・確認元を入力してください。");
    }
    const opens = minutes(value.opens), closes = minutes(value.closes);
    const meal = value.kind === "lunch" || value.kind === "dinner";
    const score = meal ? 0 : Number(value.score);
    if (closes <= opens || (!meal && !value.score.trim()) || !Number.isFinite(score) || score < 0 || score > 100) {
      throw new Error(candidate.location.name + "の営業時間・評価スコアを確認してください。");
    }
    return { candidate_id: candidate.id, day, kind: value.kind, opens, closes, score, source: value.source.trim() };
  });
  if (!result.some((w) => w.kind === "lunch") || !result.some((w) => w.kind === "dinner")) {
    throw new Error("初版モデルには昼食・夕食の候補がそれぞれ必要です。");
  }
  return result;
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
  if (job.state === "completed" || job.state === "failed") {
    const result = job.result;
    if (!result || !["feasible", "infeasible", "no_solution_found", "failed"].includes(result.status) ||
        !Array.isArray(result.plans) || (job.state === "failed") !== (result.status === "failed") ||
        (result.status === "feasible" ? result.plans.length !== 1 : result.plans.length !== 0)) {
      throw new Error("計算結果の形式が不正です。");
    }
  } else if (job.result !== null) {
    throw new Error("未完了の計算に結果が含まれています。");
  }
  return job as JobView;
}
