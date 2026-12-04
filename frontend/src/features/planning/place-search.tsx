"use client";

import { useRef, useState, type FormEvent } from "react";
import { searchPlaces, type SearchPlace } from "@/lib/api";
import { categoryLabels } from "./types";

export function PlaceSearch({ region, addedIds, onAdd }: {
  region: string;
  addedIds: string[];
  onAdd: (place: SearchPlace) => void;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchPlace[]>([]);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const sequence = useRef(0);

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = ++sequence.current;
    setPending(true);
    setResults([]);
    setMessage("");
    try {
      const places = await searchPlaces(query.trim(), region.trim());
      if (id !== sequence.current) return;
      setResults(places);
      if (!places.length) setMessage("該当する施設が見つかりません。手動登録もできます。");
    } catch (error) {
      if (id === sequence.current) setMessage(error instanceof Error ? error.message : "検索に失敗しました。");
    } finally {
      if (id === sequence.current) setPending(false);
    }
  }
  function edit(value: string) {
    sequence.current++;
    setPending(false);
    setQuery(value);
    setResults([]);
    setMessage("");
  }

  return (
    <section className="mb-5 space-y-3 rounded-xl border border-slate-200 p-4">
      <h3 className="font-semibold">施設を検索</h3>
      <form onSubmit={search} className="flex flex-wrap gap-2">
        <input aria-label="施設検索キーワード" value={query} maxLength={200}
          onChange={(event) => edit(event.target.value)}
          placeholder="観光地・飲食店の名前" className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" />
        <button type="submit" disabled={pending || (!query.trim() && !region.trim())}
          className="rounded-lg bg-emerald-800 px-4 py-2 text-sm text-white disabled:opacity-50">
          {pending ? "検索中..." : "検索"}
        </button>
      </form>
      {message && <p role="status" className="text-sm text-slate-600">{message}</p>}
      {results.map((place) => (
        <article key={place.catalog_id} className="flex items-center justify-between gap-3 border-t border-slate-200 pt-3">
          <div className="min-w-0">
            <p className="font-medium">{place.name}</p>
            <p className="text-xs text-slate-600">{place.region} · {categoryLabels[place.category]}</p>
            <p className="text-xs text-slate-500">出典: {place.source} / {place.dataset_version} / {place.license}</p>
          </div>
          <button type="button" disabled={addedIds.includes(place.catalog_id)}
            onClick={() => onAdd(place)}
            className="shrink-0 rounded-lg border border-emerald-800 px-3 py-2 text-sm disabled:opacity-50">
            {addedIds.includes(place.catalog_id) ? "追加済み" : "候補に追加"}
          </button>
        </article>
      ))}
      <p className="text-xs text-slate-500">初期の地域限定カタログに対応。全国検索や地図表示は準備中です。</p>
    </section>
  );
}
