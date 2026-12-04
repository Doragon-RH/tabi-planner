import type { Location } from "../planning/types";

export const HOURS_SOURCE_PREFIX = "OSM opening_hours（記載値・未確認） / ";
export type OpeningHours = {
  place: { catalog_id: string; name: string; latitude: number; longitude: number; opening_hours: string | null };
  day: string;
  status: "weekly_windows" | "no_weekly_window" | "unknown";
  reason: "weekly_pattern" | "missing" | "unsupported_syntax" | "unsupported_source";
  windows: { opens: number; closes: number }[];
  source_label: string | null;
};

export function checkedOpeningHours(value: unknown, location: Location, day: string): OpeningHours {
  if (typeof value !== "object" || value === null) throw new Error("営業時間の応答が不正です。");
  const data = value as Partial<OpeningHours>;
  const place = data.place;
  if (data.day !== day || !place || place.catalog_id !== location.catalog_id ||
      place.name !== location.name || place.latitude !== location.latitude || place.longitude !== location.longitude) {
    throw new Error("保存した施設とカタログの情報が一致しません。手動確認してください。");
  }
  if (place.opening_hours !== null && (typeof place.opening_hours !== "string" || place.opening_hours.length > 1000)) {
    throw new Error("営業時間の応答が不正です。");
  }
  if (!Array.isArray(data.windows) || data.windows.length > 8 ||
      !["weekly_windows", "no_weekly_window", "unknown"].includes(data.status ?? "") ||
      !["weekly_pattern", "missing", "unsupported_syntax", "unsupported_source"].includes(data.reason ?? "")) {
    throw new Error("営業時間の応答が不正です。");
  }
  if (data.status === "weekly_windows") {
    if (data.reason !== "weekly_pattern" || !place.opening_hours ||
        typeof data.source_label !== "string" || data.source_label.length > 500 ||
        !data.source_label.startsWith(HOURS_SOURCE_PREFIX + place.catalog_id + " / ") ||
        !data.windows.length) throw new Error("営業時間の根拠が不正です。");
  } else if (data.windows.length || data.source_label !== null ||
      (data.status === "no_weekly_window") !== (data.reason === "weekly_pattern")) {
    throw new Error("営業時間の応答が不正です。");
  }
  let previous = -1;
  for (const w of data.windows) {
    if (!w || !Number.isInteger(w.opens) || !Number.isInteger(w.closes) ||
        w.opens < 0 || w.closes > 1440 || w.opens >= w.closes || w.opens <= previous) {
      throw new Error("営業時間の区間が不正です。");
    }
    previous = w.closes;
  }
  return data as OpeningHours;
}

export function hourClock(minute: number): string {
  return String(Math.floor(minute / 60)).padStart(2, "0") + ":" + String(minute % 60).padStart(2, "0");
}
