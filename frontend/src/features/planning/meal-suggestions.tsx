"use client";

import { useEffect, useRef, useState } from "react";
import { suggestMeals, type MealSuggestion, type MealSuggestionInput, type SearchPlace } from "@/lib/api";
import { MAX_CANDIDATES, type Location, type TripDraft } from "./types";
import { PlaceProvenance } from "./place-provenance";

function point(location: Location | null) {
  return location && location.latitude != null && location.longitude != null &&
    Number.isFinite(location.latitude) && Number.isFinite(location.longitude)
    ? { latitude: location.latitude, longitude: location.longitude } : null;
}

function requestFor(draft: TripDraft): MealSuggestionInput {
  const sightseeing = draft.candidates.filter((c) => c.category !== "restaurant")
    .map((c) => point(c.location)).filter((p) => p !== null);
  const anchors = [point(draft.start_location), point(draft.end_location), ...sightseeing]
    .filter((p) => p !== null);
  const unique = Array.from(new Map(anchors.map((p) => [JSON.stringify(p), p])).values());
  return {
    region: draft.region.trim(), anchors: unique.slice(0, 20),
    excluded_ids: draft.candidates.flatMap((c) => c.location.catalog_id ? [c.location.catalog_id] : []),
    excluded_points: draft.candidates.map((c) => point(c.location)).filter((p) => p !== null),
  };
}

export function MealSuggestions({ draft, onAdd }: { draft: TripDraft; onAdd: (place: SearchPlace) => void }) {
  const input = requestFor(draft);
  const key = JSON.stringify([input.region, input.anchors]);
  return <MealSuggestionResults key={key} draft={draft} input={input} onAdd={onAdd}/>;
}

function MealSuggestionResults({ draft, input, onAdd }: {
  draft: TripDraft; input: MealSuggestionInput; onAdd: (place: SearchPlace) => void;
}) {
  const key = JSON.stringify([input.region, input.anchors]);
  const [snapshot, setSnapshot] = useState<{ key: string; results: MealSuggestion[]; message: string } | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const pending = pendingKey === key;
  const current = snapshot?.key === key ? snapshot : null;

  async function run() {
    if (!input.region || pending) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPendingKey(key);
    setSnapshot(null);
    try {
      const results = await suggestMeals(input, controller.signal);
      if (!controller.signal.aborted) setSnapshot({ key, results, message: results.length ? "" : "追加できる食事候補が見つかりません。" });
    } catch (error) {
      if (!controller.signal.aborted) setSnapshot({ key, results: [], message: error instanceof Error ? error.message : "食事候補の取得に失敗しました。" });
    } finally {
      if (!controller.signal.aborted) setPendingKey(null);
    }
  }
  return <section aria-label="食事候補の提案" className="mt-4 space-y-3 rounded-xl border border-slate-200 p-4">
    <h3 className="font-semibold">食事候補の提案</h3>
    <p className="text-xs text-slate-600">旅行地域の飲食店から、出発・到着地点や登録済み観光地に近い候補を探します。直線距離による暫定順位で、実際の移動時間・営業・空席は未確認です。希望店舗と区別し、追加するかは選べます。</p>
    {!input.region && <p className="text-sm">旅行地域を入力してください。</p>}
    <button type="button" disabled={!input.region || pending || draft.candidates.length >= MAX_CANDIDATES}
      onClick={() => void run()} className="rounded-lg bg-emerald-800 px-4 py-2 text-sm text-white disabled:opacity-50">
      {pending ? "食事候補を取得中…" : "食事候補を提案"}
    </button>
    {current?.message && <p role="status" className="text-sm">{current.message}</p>}
    {current?.results.map(({ place, straight_line_km }) => {
      const added = draft.candidates.some((c) => c.location.catalog_id === place.catalog_id ||
        (c.location.latitude === place.latitude && c.location.longitude === place.longitude));
      const full = draft.candidates.length >= MAX_CANDIDATES;
      return <article key={place.catalog_id} className="flex items-center justify-between gap-3 border-t border-slate-200 pt-3">
        <div className="min-w-0">
          <p className="font-medium">{place.name}</p>
          <p className="text-xs">{straight_line_km === null ? "位置の基準未設定" : "登録地点からの最短直線距離 約" + straight_line_km.toFixed(1) + "km"}</p>
          <PlaceProvenance place={place}/>
        </div>
        <button type="button" disabled={added || full} onClick={() => onAdd(place)}
          className="rounded-lg border border-emerald-800 px-3 py-2 text-xs disabled:opacity-50">{added ? "追加済み" : full ? "候補数上限" : "食事候補に追加"}</button>
      </article>;
    })}
    <p className="text-xs text-slate-500">追加された候補の初期優先度は「興味がある」です。保存後に日付・昼食または夕食・確認済み営業時間を指定して最適化してください。既存の必須昼食・夕食制約は変更しません。</p>
  </section>;
}
