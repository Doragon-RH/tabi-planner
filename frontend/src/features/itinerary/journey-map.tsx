"use client";

import { useEffect, useRef, useState } from "react";
import type { Map as MapInstance } from "maplibre-gl";
import type { Candidate, Location } from "../planning/types";
import type { presentPlan } from "./presentation";
import { journeyMapData } from "./journey-map-data";

const styleUrl = process.env.NEXT_PUBLIC_MAP_STYLE_URL || "https://tiles.openfreemap.org/styles/liberty";
type MapData = ReturnType<typeof journeyMapData>;

function RouteMap({ data }: { data: MapData }) {
  const container = useRef<HTMLDivElement>(null);
  const [message, setMessage] = useState("旅程の地図を読み込んでいます…");
  useEffect(() => {
    let disposed = false;
    let map: MapInstance | undefined;
    const markers: { remove(): void }[] = [];
    async function initialize() {
      try {
        const lib = await import("maplibre-gl");
        if (disposed || !container.current) return;
        lib.setWorkerUrl(new URL("/maplibre/maplibre-gl-worker.mjs", window.location.origin).href);
        map = new lib.Map({
          container: container.current, style: styleUrl, center: [138, 36], zoom: 4,
          maxBounds: [[-180, -85], [180, 85]], renderWorldCopies: false,
          attributionControl: { compact: true }, cooperativeGestures: true,
        });
        map.addControl(new lib.NavigationControl(), "top-right");
        map.on("error", () => {
          if (!disposed) setMessage("地図の一部を取得できませんでした。旅程一覧は引き続き利用できます。");
        });
        map.on("load", () => {
          if (disposed || !map) return;
          try {
            map.addSource("verified-route", {
              type: "geojson",
              data: {
                type: "FeatureCollection",
                features: data.paths.map((path) => ({
                  type: "Feature", properties: { mode: path.mode },
                  geometry: { type: "LineString", coordinates: path.coordinates },
                })),
              },
            });
            map.addLayer({
              id: "verified-route-line", type: "line", source: "verified-route",
              layout: { "line-cap": "round", "line-join": "round" },
              paint: { "line-color": ["match", ["get", "mode"], "WALK", "#64748b", "CAR", "#0f766e", "#1d4ed8"], "line-width": 4 },
            });
            const bounds = new lib.LngLatBounds();
            for (const path of data.paths) path.coordinates.forEach((point) => bounds.extend(point));
            // Mark saved locations independently; do not draw invented connections to snapped paths.
            for (const pin of data.pins) {
              const element = document.createElement("div");
              element.textContent = pin.label;
              element.title = pin.label + "：" + pin.name;
              element.setAttribute("aria-label", element.title);
              element.style.cssText = "background:#fff;border:2px solid #0f766e;border-radius:16px;padding:2px 6px;color:#134e4a;font-size:12px;";
              markers.push(new lib.Marker({ element }).setLngLat(pin.coordinates).addTo(map));
              bounds.extend(pin.coordinates);
            }
            if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 48, maxZoom: 14, duration: 0 });
            setMessage("旅程の地図を読み込みました。");
          } catch {
            setMessage("計算済み経路を地図に表示できませんでした。旅程一覧を確認してください。");
          }
        });
      } catch {
        if (!disposed) setMessage("旅程の地図を表示できません。この端末の設定や通信を確認してください。");
      }
    }
    void initialize();
    return () => { disposed = true; markers.forEach((marker) => marker.remove()); map?.remove(); };
  }, [data]);
  return <div className="space-y-2">
    <div ref={container} aria-label="計算済み経路の地図" className="h-[380px] w-full rounded-lg bg-slate-100 overflow-hidden"/>
    <p role="status" className="text-xs text-slate-600">{message}</p>
    <p className="text-xs text-slate-600">緑：自動車 ／ 青：公共交通等 ／ 灰：徒歩。番号は訪問順です。位置ピンと経路の端点が離れる場合があります。</p>
    <p className="text-xs text-slate-500">地図データ：<a className="underline" href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a> / <a className="underline" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>（地図上の出典表示も参照）。</p>
  </div>;
}

export function JourneyMap({ plan, candidates, startLocation, endLocation }: {
  plan: ReturnType<typeof presentPlan>;
  candidates: Candidate[];
  startLocation?: Location | null;
  endLocation?: Location | null;
}) {
  const [visible, setVisible] = useState(false);
  const [selected, setSelected] = useState(0);
  const index = Math.min(selected, plan.days.length - 1);
  const data = journeyMapData(plan, index, candidates, startLocation, endLocation);
  // RouteMap is recreated only for a changed plan/day or new data, not every parent render.
  const snapshot = JSON.stringify(data);
  return <section aria-label="旅程の経路地図" className="space-y-3 rounded-xl border border-slate-200 p-4">
    <h3 className="font-semibold">旅程の経路地図</h3>
    <label className="block text-sm">表示日
      <select className="ml-2 rounded border border-slate-300 p-2" value={index}
        onChange={(event) => setSelected(Number(event.target.value))}>
        {plan.days.map((day, i) => <option key={day.day} value={i}>{day.day}</option>)}
      </select>
    </label>
    <p className="text-sm">経路形状あり {data.available}区間 ／ 未取得 {data.missing}区間</p>
    <p className="text-xs text-slate-600">計算時に経路エンジンが返した形状のみ表示します。未取得区間は直線で補いません。地図を開くと地図配信元へ表示範囲のタイルを取得します。</p>
    <button type="button" aria-expanded={visible} disabled={!data.paths.length && !data.pins.length}
      className="rounded-lg border border-emerald-800 px-3 py-2 text-sm disabled:opacity-50"
      onClick={() => setVisible(!visible)}>{visible ? "旅程の地図を閉じる" : "旅程の地図を表示"}</button>
    {visible && (data.paths.length > 0 || data.pins.length > 0) && <StableRouteMap key={snapshot} snapshot={snapshot}/>}
    {!data.paths.length && <p className="text-xs text-slate-600">この日の経路形状はありません。訪問順・移動時間は旅程一覧で確認できます。</p>}
  </section>;
}

function StableRouteMap({ snapshot }: { snapshot: string }) {
  const [data] = useState<MapData>(() => JSON.parse(snapshot) as MapData);
  return <RouteMap data={data}/>;
}
