import type { Candidate, Location } from "../planning/types";
import type { presentPlan, RoutePath } from "./presentation";

type PlanView = ReturnType<typeof presentPlan>;
export type JourneyPin = { name: string; label: string; coordinates: [number, number] };

export function journeyMapData(
  plan: PlanView, dayIndex: number, candidates: Candidate[], start?: Location | null, end?: Location | null
) {
  const day = plan.days[dayIndex];
  if (!day) return { paths: [] as RoutePath[], pins: [] as JourneyPin[], available: 0, missing: 0 };
  const paths = (day.legs ?? []).flatMap((leg) => leg.geometry?.paths ?? []);
  const available = (day.legs ?? []).filter((leg) => leg.geometry != null).length;
  const missing = day.legs === null ? day.visits.length + 1 : day.legs.length - available;
  const pins: JourneyPin[] = [];
  const byId = new Map(candidates.map((c) => [c.id, c.location]));
  function add(location: Location | null | undefined, label: string) {
    if (!location || location.latitude == null || location.longitude == null ||
        !Number.isFinite(location.latitude) || !Number.isFinite(location.longitude) ||
        Math.abs(location.latitude) > 85 || Math.abs(location.longitude) > 180) return;
    pins.push({ name: location.name, label, coordinates: [location.longitude, location.latitude] });
  }
  add(dayIndex === 0 ? start : plan.days[dayIndex - 1].lodging?.location, "出発");
  day.visits.forEach((visit, i) => add(byId.get(visit.candidate_id), String(i + 1)));
  add(day.lodging?.location ?? (dayIndex === plan.days.length - 1 ? end : null), day.lodging ? "宿泊" : "到着");
  return { paths, pins, available, missing };
}
