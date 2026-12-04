"use client";

import { useState } from "react";
import { JourneyMap } from "./journey-map";
import { priorityLabels, type Candidate, type Location, type TravelDay, type Transport } from "../planning/types";
import { isCurrentResult, presentPlan, resultMessages, travelMinutes, type SolveResult, type TravelLeg, type TripVersion } from "./presentation";

const transitModeLabels: Record<string, string> = {
  WALK: "徒歩", BUS: "バス", COACH: "長距離バス", RAIL: "鉄道", SUBWAY: "地下鉄",
  TRAM: "路面電車", MONORAIL: "モノレール", FERRY: "フェリー", AIRPLANE: "航空機",
  CABLE_CAR: "ケーブルカー", FUNICULAR: "ケーブル鉄道", GONDOLA: "ゴンドラ",
  TROLLEYBUS: "トロリーバス", TAXI: "タクシー", FLEX: "予約型交通", TRANSIT: "公共交通",
};

function TravelLegLine({ leg, transport }: { leg: TravelLeg; transport?: Transport | null }) {
  const details = leg.transit_details;
  return <div className="my-2 border-l-2 border-slate-300 py-1 pl-3 text-xs text-slate-600">
    <p>{leg.origin} → {leg.destination}</p>
    <p>移動 {leg.depart_at.slice(11, 19)}発・{leg.arrive_at.slice(11, 19)}到着見込み ／ {travelMinutes(leg.duration_seconds)}
      {leg.distance_meters === null ? " ／ 移動距離不明" : " ／ 約" + (leg.distance_meters / 1000).toFixed(1) + "km"}</p>
    {transport === "public_transport" && (details ? <div className="mt-2 rounded-lg bg-slate-50 p-2">
      <p className="font-medium">{details.transfers === null ? "乗換回数不明" : "乗換 " + details.transfers + "回"}</p>
      <ol className="mt-2 space-y-2">
        {details.segments.map((segment, index) => <li key={index} className="border-t border-slate-200 pt-2">
          <p className="font-medium">{transitModeLabels[segment.mode] ?? segment.mode}{segment.route_name ? " · " + segment.route_name : ""}</p>
          <p>{segment.depart_at.slice(11, 16)} {segment.origin ?? "地点名不明"} → {segment.arrive_at.slice(11, 16)} {segment.destination ?? "地点名不明"}</p>
          {segment.headsign && <p>{segment.headsign} 行き</p>}
          {segment.stay_on_board === true && <p>前の区間と同じ車両（乗車継続）</p>}
        </li>)}
      </ol>
      <p className="mt-2 text-slate-500">時刻表・経路データに基づく案内。区間の間の待ち時間も移動合計に含みます。</p>
    </div> : leg.duration_seconds > 0 && <p className="mt-1">路線・停留所の詳細は未取得</p>)}
  </div>;
}

export function ItineraryComparison({ result, candidates, travelDays, transport, startLocation, endLocation, calculated, current, onReplan }: {
  result: SolveResult;
  candidates: Candidate[];
  travelDays?: TravelDay[];
  transport?: Transport | null;
  startLocation?: Location | null;
  endLocation?: Location | null;
  calculated: TripVersion;
  current: TripVersion;
  onReplan?: () => void;
}) {
  const [selected, setSelected] = useState(0);
  if (!isCurrentResult(calculated, current)) {
    return <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
      旅行条件が変更されたため、以前の計算結果は表示しません。
      {onReplan && <button type="button" onClick={onReplan} className="ml-2 underline">再計画する</button>}
    </div>;
  }
  if (result.status !== "feasible") {
    return <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">{resultMessages[result.status]}</p>;
  }
  if (!result.plans.length) {
    return <p role="alert">旅行プランの結果が不正です。</p>;
  }
  let plans: ReturnType<typeof presentPlan>[];
  try {
    plans = result.plans.map((plan) => presentPlan(plan, candidates, travelDays));
  } catch {
    return <p role="alert">訪問候補と計算結果が一致しません。再計算してください。</p>;
  }
  const index = Math.min(selected, plans.length - 1);
  const plan = plans[index];
  return (
    <section className="space-y-5 rounded-2xl border border-slate-200 bg-white p-5">
      <div>
        <h2 className="text-xl font-bold">旅行プラン</h2>
        {transport === "public_transport" && <p className="mt-2 text-sm">公共交通・徒歩の時刻表による見積もり（待ち時間込み）。実際の乗換・運行状況は別途確認してください。</p>}
        {result.alternative_search === "exhausted" && <p className="mt-2 text-sm">今回の計算モデルでは、これ以上異なる旅程は見つからないことが確認されました。</p>}
        {result.alternative_search === "incomplete" && <p className="mt-2 text-sm">追加案の探索または経路確認が完了しませんでした。確認できた案のみ表示します。</p>}
        <p className="mt-2 text-sm text-slate-600">候補の採否と訪問順を比較できます。移動時間は計算時の経路データによる見積もりであり、当日の交通状況を保証しません。営業時間・宿泊地の空室・料金・チェックイン時間は別途確認してください。</p>
      </div>
      <div className="flex flex-wrap gap-2" aria-label="プラン選択">
        {plans.map((item, i) => (
          <button key={i} type="button" aria-pressed={index === i} onClick={() => setSelected(i)}
            className={"rounded-lg border px-4 py-3 text-sm " + (index === i ? "border-emerald-800 bg-emerald-50" : "border-slate-200")}>
            <span className="block font-semibold">プラン {i + 1}</span>
            <span className="block">訪問 {item.visitCount}件 ／ 除外 {item.excluded.length}件</span>
            <span className="block text-xs">必須 {item.priorityCounts.must}・希望 {item.priorityCounts.want}・興味 {item.priorityCounts.interested}</span>
            <span className="block text-xs">滞在合計 約{Math.round(item.dwellSeconds / 60)}分</span>
            <span className="block text-xs">{item.travelSeconds === null ? "移動時間未取得" : "移動合計 " + travelMinutes(item.travelSeconds)}</span>
            {item.distanceMeters !== null && <span className="block text-xs">移動距離 約{(item.distanceMeters / 1000).toFixed(1)}km</span>}
          </button>
        ))}
      </div>
      {plan.days.length > 0 && <JourneyMap key={calculated.tripId + ":" + calculated.revision + ":" + index}
        plan={plan} candidates={candidates} startLocation={startLocation} endLocation={endLocation} />}
      {plan.days.length === 0 && <p className="text-sm text-slate-600">この案に採用された訪問候補はありません。</p>}
      {plan.days.map((day) => (
        <div key={day.day}>
          <h3 className="mb-2 font-semibold">{day.day}</h3>
          <ol className="space-y-2">
            {day.visits.map((visit, i) => (
              <li key={visit.candidate_id}>
                {day.legs && <TravelLegLine leg={day.legs[i]} transport={transport} />}
                <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-600">{visit.arrival.slice(0, 5)}〜{visit.departure.slice(0, 5)}</p>
                <p className="font-medium">{visit.name}</p>
                <p className="text-xs text-emerald-800">{priorityLabels[visit.priority]}</p>
                </div>
              </li>
            ))}
          </ol>
          {day.legs && <TravelLegLine leg={day.legs[day.legs.length - 1]} transport={transport} />}
          {day.legs === null && <p className="text-xs text-slate-500">この保存結果の移動区間データはありません。</p>}
          {day.lodging && <div className="mt-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
            <p className="text-xs">{day.lodging.mode === "booked" ? "予約済み宿泊先（固定）" : "提案宿泊地（未予約）"}</p>
            <p className="font-medium">{day.lodging.location.name}</p>
            {day.lodging.mode === "suggested" && <p className="text-xs text-slate-600">確認元: {day.lodging.source} ／ 空室・料金未確認</p>}
          </div>}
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
      {onReplan && <button type="button" onClick={onReplan} className="rounded-lg border border-emerald-800 px-4 py-2 text-sm">条件を変更して再計画する</button>}
    </section>
  );
}
