"use client";

import { useRef, useState } from "react";
import { recommendPlaces, type SuggestedPlace } from "@/lib/api";
import { categoryLabels } from "./types";

export function AiRecommendations({ region, interests, addedIds, full, onAdd }: {
  region: string;
  interests: string;
  addedIds: string[];
  full: boolean;
  onAdd: (place: SuggestedPlace) => void;
}) {
  const [items, setItems] = useState<SuggestedPlace[]>([]);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const active = useRef(false);
  async function request() {
    if (active.current) return;
    active.current = true;
    setItems([]);
    setMessage("");
    setPending(true);
    try {
      const suggestions = await recommendPlaces(region, interests);
      setItems(suggestions);
      if (!suggestions.length) setMessage("該当する候補がありませんでした。地域や好みを変更してください。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "推薦に失敗しました。");
    } finally {
      active.current = false;
      setPending(false);
    }
  }
  return (
    <section className="mt-4 space-y-3 rounded-xl border border-emerald-800/30 bg-emerald-50 p-4 text-sm">
      <h3 className="font-semibold">AIによる訪問先の提案</h3>
      <p className="text-slate-600">地域が未定でも、興味や好みから登録済み施設の候補を探せます。</p>
      <button type="button" disabled={pending || (!region.trim() && !interests.trim())} onClick={request}
        className="rounded-lg bg-emerald-800 px-4 py-2 text-white disabled:opacity-50">
        {pending ? "候補を探しています..." : "AIに候補を提案してもらう"}
      </button>
      {message && <p role="status">{message}</p>}
      {items.map((place) => (
        <article key={place.catalog_id} className="rounded-lg border border-emerald-900/10 bg-white p-3">
          <p className="font-semibold">{place.name}</p>
          <p className="text-xs text-slate-600">{place.region} · {categoryLabels[place.category]}</p>
          <p className="my-2">AIの推薦理由：{place.reason}</p>
          <p className="text-xs text-slate-500">出典: {place.source} / {place.dataset_version} / {place.license}</p>
          <button type="button" disabled={full || addedIds.includes(place.catalog_id)} onClick={() => onAdd(place)}
            className="mt-2 rounded-lg border border-emerald-800 px-3 py-2 disabled:opacity-50">
            {addedIds.includes(place.catalog_id) ? "追加済み" : "候補に追加"}
          </button>
        </article>
      ))}
      <p className="text-xs text-slate-500">開発用の地域限定カタログ・ローカルLLMに対応。AIの理由は営業情報や旅程の実現可能性を保証しません。</p>
    </section>
  );
}
