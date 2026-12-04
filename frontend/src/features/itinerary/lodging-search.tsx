"use client";

import { useEffect, useRef, useState } from "react";
import { searchLodging } from "@/lib/api";
import { type LodgingCatalogPlace } from "./job-input";

export function LodgingSearch({ region, disabled, problem, onAdd }: {
  region: string;
  disabled: boolean;
  problem: (place: LodgingCatalogPlace) => string | null;
  onAdd: (place: LodgingCatalogPlace) => void;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<LodgingCatalogPlace[]>([]);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function edit(value: string) {
    request.current?.abort();
    setQuery(value);
    setResults([]);
    setMessage("");
    setPending(false);
  }
  async function run() {
    if (disabled || pending || (!query.trim() && !region.trim())) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    setResults([]);
    setMessage("");
    try {
      const places = await searchLodging(query.trim(), region.trim(), controller.signal);
      if (controller.signal.aborted) return;
      setResults(places);
      if (!places.length) setMessage("該当する宿泊施設はありません。手動で候補を入力できます。");
    } catch (error) {
      if (!controller.signal.aborted) setMessage(error instanceof Error ? error.message : "検索に失敗しました。");
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
    <p className="text-sm font-medium">宿泊施設を検索</p>
    <div className="flex flex-wrap gap-2">
      <input aria-label="宿泊施設検索キーワード" value={query} maxLength={200} disabled={disabled}
        onChange={(event) => edit(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing) { event.preventDefault(); void run(); } }}
        className="min-w-0 flex-1 rounded-lg border border-slate-300 p-2 text-sm" placeholder="宿泊施設名（空欄なら旅行地域）"/>
      <button type="button" disabled={disabled || pending || (!query.trim() && !region.trim())}
        onClick={() => void run()} className="rounded-lg border border-emerald-800 px-3 py-2 text-sm disabled:opacity-50">宿泊施設検索</button>
    </div>
    {pending && <p role="status" className="text-xs">宿泊施設を検索中…</p>}
    {message && <p role="status" className="text-xs">{message}</p>}
    {results.map((place) => {
      const blocked = problem(place);
      return <article key={place.catalog_id} className="flex items-center justify-between gap-2 border-t border-slate-200 pt-2">
        <div className="min-w-0">
          <p className="text-sm font-medium">{place.name}</p>
          <p className="break-words text-xs text-slate-600">{place.region} / {place.source} / {place.dataset_version} / {place.license}</p>
          <p className="text-xs text-slate-600">空室・料金・チェックイン時間は未確認</p>
        </div>
        <button type="button" disabled={disabled || !!blocked} onClick={() => onAdd(place)}
          className="shrink-0 rounded-lg border border-emerald-800 px-3 py-2 text-xs disabled:opacity-50">{blocked ?? "宿泊候補に追加"}</button>
      </article>;
    })}
  </div>;
}
