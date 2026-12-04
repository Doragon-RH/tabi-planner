"use client";

import { LocationEditor } from "../planning/location-editor";
import type { TravelDay } from "../planning/types";
import { MAX_LODGING_OPTIONS, MAX_LODGING_PER_NIGHT, addLodgingCatalogPlace, lodgingCandidateProblem, type LodgingInput } from "./job-input";
import { LodgingSearch } from "./lodging-search";

const button = "rounded-lg border border-emerald-800 px-3 py-2 text-xs disabled:opacity-50";

export function LodgingOptions({ days, region, inputs, onChange, busy }: {
  days: TravelDay[];
  region: string;
  inputs: Record<string, LodgingInput[]>;
  onChange: (value: Record<string, LodgingInput[]>) => void;
  busy: boolean;
}) {
  const nights = days.filter((day) => day.overnight?.mode === "undecided");
  const count = Object.values(inputs).reduce((sum, rows) => sum + rows.length, 0);
  if (!nights.length) return null;
  function edit(day: string, index: number, patch: Partial<LodgingInput>) {
    onChange({ ...inputs, [day]: inputs[day].map((row, i) => i === index ? { ...row, ...patch } : row) });
  }
  return (
    <section className="space-y-3 rounded-xl bg-slate-50 p-3" aria-label="未予約の宿泊候補">
      <h4 className="font-semibold">未予約の宿泊候補</h4>
      <p className="text-xs text-slate-600">宿泊施設や宿泊エリアの代表地点を指定すると、当日と翌日の移動を考慮して選択します。空室・価格・チェックイン時間は未確認です。予約は行いません。</p>
      {nights.map((night) => {
        const rows = inputs[night.date] ?? [];
        return <fieldset key={night.date} disabled={busy} className="space-y-3 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-sm font-medium">{night.date}の宿泊候補</legend>
          <LodgingSearch key={night.date + ":" + region} region={region} disabled={busy}
            problem={(place) => lodgingCandidateProblem(rows, count, place)}
            onAdd={(place) => onChange({ ...inputs, [night.date]: addLodgingCatalogPlace(rows, count, place) })}/>
          {rows.map((row, i) => <div key={i} className="space-y-2 rounded-lg bg-white p-2">
            <LocationEditor label={"宿泊候補 " + (i + 1)} value={row.location} onChange={(location) => edit(night.date, i, {
              location,
              ...(row.location?.catalog_id && row.location.catalog_id !== location?.catalog_id ? { source: "" } : {}),
            })}/>
            <label className="block text-xs">宿泊候補の確認元<input className="mt-1 w-full rounded-lg border border-slate-300 p-2" required maxLength={500}
              value={row.source} onChange={(e) => edit(night.date, i, { source: e.target.value })}/></label>
            {rows.length > 1 && <button type="button" className={button} onClick={() => onChange({
              ...inputs, [night.date]: rows.filter((_, index) => index !== i),
            })}>この宿泊候補を削除</button>}
          </div>)}
          <button type="button" className={button} disabled={rows.length >= MAX_LODGING_PER_NIGHT || count >= MAX_LODGING_OPTIONS}
            onClick={() => onChange({ ...inputs, [night.date]: [...rows, { location: null, source: "" }] })}>宿泊候補を追加</button>
        </fieldset>;
      })}
    </section>
  );
}
