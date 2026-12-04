"use client";

import { emptyLocation, type Location } from "./types";

const field = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 outline-none focus:border-emerald-700 focus:ring-2 focus:ring-emerald-700/20";

export function LocationEditor({ label, value, onChange }: {
  label: string;
  value: Location | null;
  onChange: (value: Location | null) => void;
}) {
  const location = value ?? emptyLocation();
  function patch(p: Partial<Location>) {
    const next = { ...location, ...p };
    onChange(!next.name && next.latitude === null && next.longitude === null ? null : next);
  }

  return (
    <div className="space-y-2">
      <label className="block text-sm font-medium text-slate-700">
        {label}
        <input className={field + " mt-1.5"} placeholder="場所の名前" value={location.name} maxLength={200}
          onChange={(e) => patch({ name: e.target.value, catalog_id: null })} />
      </label>
      <details className="text-xs text-slate-500">
        <summary className="cursor-pointer">位置情報（経路計算の検証用・後から入力可能）</summary>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <label>緯度
            <input className={field + " mt-1"} type="number" step="any" min={-90} max={90}
              value={location.latitude ?? ""}
              onChange={(e) => patch({ latitude: e.target.value === "" ? null : e.target.valueAsNumber })} />
          </label>
          <label>経度
            <input className={field + " mt-1"} type="number" step="any" min={-180} max={180}
              value={location.longitude ?? ""}
              onChange={(e) => patch({ longitude: e.target.value === "" ? null : e.target.valueAsNumber })} />
          </label>
        </div>
        <p className="mt-1">施設検索による自動取得は今後対応します。手入力する場合は両方を指定してください。</p>
      </details>
    </div>
  );
}
