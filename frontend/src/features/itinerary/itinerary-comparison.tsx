"use client";

import { useState } from "react";
import { priorityLabels, type Candidate } from "../planning/types";
import { presentPlan, resultMessages, type SolveResult } from "./presentation";

export function ItineraryComparison({ result, candidates }: {
  result: SolveResult;
  candidates: Candidate[];
}) {
  const [selected, setSelected] = useState(0);
  if (result.status !== "feasible") {
    return <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">{resultMessages[result.status]}</p>;
  }
  if (!result.plans.length) {
    return <p role="alert">旅行プランの結果が不正です。</p>;
  }
  let plans: ReturnType<typeof presentPlan>[];
  try {
    plans = result.plans.map((plan) => presentPlan(plan, candidates));
  } catch {
    return <p role="alert">訪問候補と計算結果が一致しません。再計算してください。</p>;
  }
  const index = Math.min(selected, plans.length - 1);
  const plan = plans[index];
  return (
    <section className="space-y-5 rounded-2xl border border-slate-200 bg-white p-5">
      <div>
        <h2 className="text-xl font-bold">旅行プラン</h2>
        <p className="mt-2 text-sm text-slate-600">候補の採否と訪問順を比較できます。移動・営業時間・宿泊条件の詳細表示は今後対応します。</p>
      </div>
      <div className="flex flex-wrap gap-2" aria-label="プラン選択">
        {plans.map((item, i) => (
          <button key={i} type="button" aria-pressed={index === i} onClick={() => setSelected(i)}
            className={"rounded-lg border px-4 py-3 text-sm " + (index === i ? "border-emerald-800 bg-emerald-50" : "border-slate-200")}>
            <span className="block font-semibold">プラン {i + 1}</span>
            訪問 {item.visitCount}件 ／ 除外 {item.excluded.length}件
          </button>
        ))}
      </div>
      {plan.days.map((day) => (
        <div key={day.day}>
          <h3 className="mb-2 font-semibold">{day.day}</h3>
          <ol className="space-y-2">
            {day.visits.map((visit) => (
              <li key={visit.candidate_id} className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-600">{visit.arrival.slice(0, 5)}〜{visit.departure.slice(0, 5)}</p>
                <p className="font-medium">{visit.name}</p>
                <p className="text-xs text-emerald-800">{priorityLabels[visit.priority]}</p>
              </li>
            ))}
          </ol>
        </div>
      ))}
      <div className="rounded-xl bg-slate-50 p-4">
        <h3 className="font-semibold">今回のプランに含まれなかった候補</h3>
        <p className="mt-1 text-sm text-slate-600">候補リストから削除されたわけではありません。条件や優先度を変更すると別のプランになる場合があります。</p>
        {plan.excluded.length === 0 ? <p className="mt-3 text-sm">除外候補なし</p> : (
          <ul className="mt-3 space-y-2">
            {plan.excluded.map((item) => (
              <li key={item.candidate_id} className="border-t border-slate-200 pt-2 text-sm">
                <p className="font-medium">{item.name} · {priorityLabels[item.priority]}</p>
                <p className="text-xs text-slate-600">{item.reason || "具体的な除外理由は未確定"}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
