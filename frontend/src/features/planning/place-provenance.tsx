import type { SearchPlace } from "@/lib/api";

export function PlaceProvenance({ place }: { place: SearchPlace }) {
  // The source tag is not a verified opening window. Never infer open/closed from raw text.
  const source = place.source_url;
  const safeOsmLink = typeof source === "string" &&
    /^https:\/\/www\.openstreetmap\.org\/(node|way|relation)\/[1-9][0-9]*$/.test(source);
  return (
    <div className="space-y-1 text-xs text-slate-500">
      <p>出典: {place.source} / {place.dataset_version} / {place.license}
        {safeOsmLink && <> · <a href={source} target="_blank" rel="noreferrer" className="underline">元データ</a></>}
      </p>
      <p>{place.opening_hours ? "データ記載の営業時間（未確認）: " + place.opening_hours : "営業時間不明"}</p>
    </div>
  );
}
