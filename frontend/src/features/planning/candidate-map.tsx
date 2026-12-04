"use client";

import { useEffect, useRef, useState } from "react";
import type { Map as MapInstance, MapMouseEvent } from "maplibre-gl";
import { pinLocation, resolvedPoints } from "./map-points";
import { priorityLabels, type Candidate, type Location } from "./types";

const styleUrl = process.env.NEXT_PUBLIC_MAP_STYLE_URL || "https://tiles.openfreemap.org/styles/liberty";
const button = "rounded-lg border border-emerald-800 px-3 py-2 text-sm disabled:opacity-50";
const colors = { must: "#b91c1c", want: "#14664f", interested: "#475569" } as const;

function InteractiveMap({ candidates, full, onAdd }: {
  candidates: Candidate[];
  full: boolean;
  onAdd: (location: Location) => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapInstance | null>(null);
  const [message, setMessage] = useState("地図を読み込んでいます…");
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<{ latitude: number; longitude: number } | null>(null);
  const [name, setName] = useState("");
  const points = resolvedPoints(candidates);

  useEffect(() => {
    let disposed = false;
    let instance: MapInstance | undefined;
    async function initialize() {
      try {
        const lib = await import("maplibre-gl");
        if (disposed || !container.current) return;
        // Keep the worker and its sibling module at stable same-origin paths.
        lib.setWorkerUrl(new URL("/maplibre/maplibre-gl-worker.mjs", window.location.origin).href);
        instance = new lib.Map({
          container: container.current,
          style: styleUrl,
          center: [138, 36],
          zoom: 4,
          maxBounds: [[-180, -85], [180, 85]],
          renderWorldCopies: false,
          attributionControl: { compact: true },
          cooperativeGestures: true,
        });
        instance.addControl(new lib.NavigationControl(), "top-right");
        instance.on("error", () => {
          if (!disposed) setMessage("地図の一部を取得できませんでした。候補一覧は引き続き利用できます。");
        });
        instance.on("load", () => {
          if (!disposed && instance) {
            setMap(instance);
            setMessage("地図を読み込みました。");
          }
        });
      } catch {
        if (!disposed) setMessage("地図を表示できません。この端末の設定や通信を確認してください。");
      }
    }
    void initialize();
    return () => { disposed = true; instance?.remove(); };
  }, []);

  useEffect(() => {
    if (!map) return;
    let disposed = false;
    const markers: { remove(): void }[] = [];
    async function renderMarkers() {
      const { Marker } = await import("maplibre-gl");
      if (disposed || !map) return;
      for (const point of resolvedPoints(candidates)) {
        const marker = document.createElement("button");
        marker.type = "button";
        marker.textContent = "●";
        marker.title = point.name + " / " + priorityLabels[point.priority];
        marker.setAttribute("aria-label", marker.title);
        marker.style.cssText = "border:2px solid white;border-radius:50%;width:30px;height:30px;box-shadow:0 1px 5px #0005;font-size:18px;cursor:pointer;background:" +
          colors[point.priority] + ";color:white;";
        marker.addEventListener("click", (event) => {
          event.stopPropagation();
          document.getElementById("candidate-" + point.id)?.scrollIntoView({ block: "center", behavior: "smooth" });
        });
        markers.push(new Marker({ element: marker }).setLngLat([point.longitude, point.latitude]).addTo(map));
      }
      if (picked) {
        markers.push(new Marker({ color: "#2563eb" }).setLngLat([picked.longitude, picked.latitude]).addTo(map));
      }
    }
    void renderMarkers().catch(() => { if (!disposed) setMessage("地図上の候補を表示できませんでした。"); });
    return () => { disposed = true; markers.forEach((marker) => marker.remove()); };
  }, [map, candidates, picked]);

  useEffect(() => {
    if (!map || !picking) return;
    function click(event: MapMouseEvent) {
      setPicked({ latitude: event.lngLat.lat, longitude: event.lngLat.lng });
      setPicking(false);
    }
    map.on("click", click);
    map.getCanvas().style.cursor = "crosshair";
    return () => { map.off("click", click); map.getCanvas().style.cursor = ""; };
  }, [map, picking]);

  async function fit() {
    if (!map || !points.length) return;
    if (points.length === 1) {
      map.easeTo({ center: [points[0].longitude, points[0].latitude], zoom: 13 });
      return;
    }
    const { LngLatBounds } = await import("maplibre-gl");
    const bounds = new LngLatBounds();
    points.forEach((point) => bounds.extend([point.longitude, point.latitude]));
    map.fitBounds(bounds, { padding: 50, maxZoom: 14 });
  }

  function add() {
    if (!picked || full) return;
    try {
      onAdd(pinLocation(name, picked.latitude, picked.longitude));
      setPicked(null);
      setName("");
      setMessage("地点を訪問候補に追加しました。");
    } catch { setMessage("地点の名前・座標を確認してください。"); }
  }

  return (
    <div className="space-y-3">
      <div ref={container} aria-label="訪問候補の地図" className="h-[380px] w-full overflow-hidden rounded-lg bg-slate-100" />
      <div className="flex flex-wrap items-center gap-2">
        <button className={button} disabled={!map || !points.length} type="button" onClick={() => void fit()}>候補全体を表示</button>
        <button className={button} disabled={!map || full} aria-pressed={picking} type="button" onClick={() => { setPicking(!picking); setPicked(null); }}>
          {picking ? "地点選択をキャンセル" : "地図から地点を選ぶ"}
        </button>
      </div>
      {picking && <p className="text-sm text-slate-700">地図上の行きたい場所をクリックしてください。</p>}
      {picked && <div className="space-y-2 rounded-lg border border-slate-200 p-3">
        <p className="text-sm">選択した位置：{picked.latitude.toFixed(6)}, {picked.longitude.toFixed(6)}</p>
        <label className="block text-sm font-medium">地図で選んだ地点の名前
          <input className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
        </label>
        <button className={button} disabled={full || !name.trim()} type="button" onClick={add}>選択地点を候補に追加</button>
        <button className={button + " ml-2"} type="button" onClick={() => { setPicked(null); setName(""); }}>キャンセル</button>
      </div>}
      <p role="status" className="text-sm text-slate-600">{message}</p>
      <p className="text-xs text-slate-500">地図データ：<a className="underline" href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a> / <a className="underline" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>（地図上の出典表示も参照）。手動ピンは実在施設として検証済みではありません。</p>
    </div>
  );
}

export function CandidateMap({ candidates, full, onAdd }: {
  candidates: Candidate[];
  full: boolean;
  onAdd: (location: Location) => void;
}) {
  const [visible, setVisible] = useState(false);
  const points = resolvedPoints(candidates);
  return (
    <section className="mb-5 space-y-3 rounded-xl border border-slate-200 p-4">
      <h3 className="font-semibold">訪問候補の地図</h3>
      <p className="text-sm text-slate-600">位置確定 {points.length}件 ／ 未表示 {candidates.length - points.length}件。地図を開くと地図配信元へ表示範囲のタイルを取得します。</p>
      <button className={button} type="button" aria-expanded={visible} onClick={() => setVisible(!visible)}>{visible ? "地図を閉じる" : "地図を表示"}</button>
      {visible && <InteractiveMap candidates={candidates} full={full} onAdd={onAdd} />}
    </section>
  );
}
