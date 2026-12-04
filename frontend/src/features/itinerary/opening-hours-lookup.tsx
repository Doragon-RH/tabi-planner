"use client";

import { useEffect, useRef, useState } from "react";
import { lookupOpeningHours } from "@/lib/api";
import type { Location } from "../planning/types";
import { checkedOpeningHours, hourClock, type OpeningHours } from "./opening-hours-input";
import type { EvidenceInput } from "./job-input";

export function OpeningHoursLookup({ location, day, disabled, onSelect }: {
  location: Location;
  day: string;
  disabled: boolean;
  onSelect: (patch: Pick<EvidenceInput, "opens" | "closes" | "source">) => void;
}) {
  const [result, setResult] = useState<OpeningHours | null>(null);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function load() {
    if (!location.catalog_id || !day || disabled || pending) return;
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setMessage("");
    setResult(null);
    try {
      const value = await lookupOpeningHours(location.catalog_id, day, controller.signal);
      if (!controller.signal.aborted) setResult(checkedOpeningHours(value, location, day));
    } catch (error) {
      if (!controller.signal.aborted) setMessage(error instanceof Error ? error.message : "営業時間の取得に失敗しました。");
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }

  if (!location.catalog_id || !day) return null;
  return <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs sm:col-span-2">
    <button type="button" disabled={disabled || pending} onClick={() => void load()}
      className="rounded border border-emerald-800 px-3 py-2 disabled:opacity-50">
      {pending ? "営業時間を取得中…" : "データ記載の営業時間を取得"}
    </button>
    {message && <p role="status">{message}</p>}
    {result && <>
      <p className="break-words">データ記載：{result.place.opening_hours ?? "なし"}</p>
      {result.status === "unknown" ? <p>営業時間不明：未記載または対応外の記法・データです。手動で確認してください。</p> :
        result.status === "no_weekly_window" ? <p>記載された曜日パターンには営業区間がありません。実際の休業は未確認です。</p> :
        <>
          <p>曜日パターンから読み取った候補です。祝日・臨時変更・実際の営業状況は未確認です。確認して使用する区間を選んでください。</p>
          <div className="flex flex-wrap gap-2">
            {result.windows.map((window) => <button type="button" key={window.opens} disabled={disabled}
              onClick={() => onSelect({ opens: hourClock(window.opens), closes: hourClock(window.closes), source: result.source_label! })}
              className="rounded border border-emerald-800 px-3 py-2 disabled:opacity-50">
              {hourClock(window.opens)}〜{hourClock(window.closes)} を入力
            </button>)}
          </div>
          <p>複数区間を使う場合は営業区間を追加し、それぞれ選択してください。役割・評価スコアは変更しません。</p>
        </>}
    </>}
  </div>;
}
