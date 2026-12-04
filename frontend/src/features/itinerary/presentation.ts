import type { Candidate, Location, TravelDay } from "../planning/types";

export type PlannedVisit = { candidate_id: string; day: string; arrival: string; departure: string };
export type ExcludedCandidate = { candidate_id: string; reason: string | null };
export type PlannedLodging = { day: string; location: Location; mode: "booked" | "suggested"; source?: string | null };
export type TransitSegment = {
  mode: string; origin: string | null; destination: string | null;
  depart_at: string; arrive_at: string; route_name: string | null;
  headsign: string | null; stay_on_board: boolean | null;
};
export type TransitDetails = { segments: TransitSegment[]; transfers: number | null };
export type RoutePath = { mode: string; coordinates: [number, number][] };
export type RouteGeometry = { paths: RoutePath[] };
export type TravelLeg = {
  day: string; origin: string; destination: string; depart_at: string; arrive_at: string;
  duration_seconds: number; distance_meters: number | null;
  transit_details?: TransitDetails | null;
  geometry?: RouteGeometry | null;
};
export type Plan = { visits: PlannedVisit[]; excluded: ExcludedCandidate[]; lodging?: PlannedLodging[]; travel_legs?: TravelLeg[] | null };
export type SolveResult = {
  alternative_search?: "complete" | "exhausted" | "incomplete" | null;
  status: "feasible" | "infeasible" | "no_solution_found" | "failed";
  plans: Plan[];
  detail?: string | null;
};
export type TripVersion = { tripId: string; revision: number };

export function isCurrentResult(calculated: TripVersion, current: TripVersion): boolean {
  return calculated.tripId === current.tripId &&
    Number.isSafeInteger(calculated.revision) && calculated.revision > 0 &&
    calculated.revision === current.revision;
}

function seconds(clock: string): number {
  const match = /^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/.exec(clock);
  if (!match) throw new Error("Invalid visit time");
  const h = Number(match[1]), m = Number(match[2]), s = Number(match[3] ?? 0);
  if (h >= 24 || m >= 60 || s >= 60) throw new Error("Invalid visit time");
  return h * 3600 + m * 60 + s + Number("0." + (match[4] ?? "0"));
}

function localLegTime(timestamp: string, day: string): number {
  if (typeof timestamp !== "string" || !timestamp.startsWith(day + "T") || !timestamp.endsWith("+09:00")) {
    throw new Error("Invalid travel leg local time");
  }
  return seconds(timestamp.slice(11, -6));
}

function optionalTransitText(value: unknown): boolean {
  return value === null || (typeof value === "string" && !!value.trim() && Array.from(value).length <= 120);
}

function checkTransitDetails(details: TransitDetails, day: string, depart: number, arrive: number) {
  if (!Array.isArray(details.segments) || details.segments.length < 1 || details.segments.length > 12 ||
      (details.transfers !== null && (!Number.isInteger(details.transfers) ||
        details.transfers < 0 || details.transfers >= details.segments.length))) {
    throw new Error("Invalid transit details");
  }
  let previous = depart;
  for (const segment of details.segments) {
    if (!segment || typeof segment.mode !== "string" || !/^[A-Z_]{1,32}$/.test(segment.mode) ||
        ![segment.origin, segment.destination, segment.route_name, segment.headsign].every(optionalTransitText) ||
        (segment.stay_on_board !== null && typeof segment.stay_on_board !== "boolean")) {
      throw new Error("Invalid transit segment");
    }
    const start = localLegTime(segment.depart_at, day), end = localLegTime(segment.arrive_at, day);
    if (start < previous || end < start || end > arrive) throw new Error("Transit segment timing is inconsistent");
    previous = end;
  }
  if (previous !== arrive) throw new Error("Incomplete transit details");
}

function checkGeometry(geometry: RouteGeometry) {
  if (!Array.isArray(geometry.paths) || geometry.paths.length < 1 || geometry.paths.length > 12) throw new Error("Invalid route geometry");
  let count = 0;
  for (const path of geometry.paths) {
    if (!path || typeof path.mode !== "string" || !/^[A-Z_]{1,32}$/.test(path.mode) ||
        !Array.isArray(path.coordinates) || path.coordinates.length < 2) throw new Error("Invalid route path");
    count += path.coordinates.length;
    if (count > 1200 || path.coordinates.some((point) => !Array.isArray(point) || point.length !== 2 ||
      typeof point[0] !== "number" || typeof point[1] !== "number" ||
      !Number.isFinite(point[0]) || !Number.isFinite(point[1]) || Math.abs(point[0]) > 180 || Math.abs(point[1]) > 85)) {
      throw new Error("Invalid route coordinate");
    }
  }
}

function checkTravelLeg(leg: TravelLeg, day: string) {
  if (leg.day !== day || typeof leg.origin !== "string" || !leg.origin.trim() ||
      typeof leg.destination !== "string" || !leg.destination.trim() ||
      !Number.isFinite(leg.duration_seconds) || leg.duration_seconds < 0 ||
      (leg.distance_meters !== null && (!Number.isFinite(leg.distance_meters) || leg.distance_meters < 0))) {
    throw new Error("Invalid travel leg");
  }
  const depart = localLegTime(leg.depart_at, day), arrive = localLegTime(leg.arrive_at, day);
  if (arrive < depart || Math.abs(arrive - depart - leg.duration_seconds) > 0.000002) {
    throw new Error("Inconsistent travel duration");
  }
  if (leg.transit_details != null) checkTransitDetails(leg.transit_details, day, depart, arrive);
  if (leg.geometry != null) checkGeometry(leg.geometry);
  if (leg.geometry != null && leg.transit_details != null &&
      leg.geometry.paths.map((path) => path.mode).join(",") !== leg.transit_details.segments.map((segment) => segment.mode).join(",")) {
    throw new Error("Route shape does not match transit details");
  }
  return { depart, arrive };
}

export function travelMinutes(duration: number): string {
  if (duration === 0) return "0分";
  return duration < 60 ? "1分未満" : "約" + Math.round(duration / 60) + "分";
}

export type NamedVisit = PlannedVisit & { name: string; priority: Candidate["priority"] };
export type NamedExclusion = ExcludedCandidate & { name: string; priority: Candidate["priority"] };

export function presentPlan(plan: Plan, candidates: Candidate[], travelDays?: TravelDay[]) {
  const byId = new Map(candidates.map((candidate) => [candidate.id, candidate]));
  const seen = new Set<string>();
  function get(id: string): Candidate {
    const candidate = byId.get(id);
    if (!candidate || seen.has(id)) throw new Error("Inconsistent plan candidate identity");
    seen.add(id);
    return candidate;
  }
  const visits: NamedVisit[] = plan.visits.map((visit) => {
    const candidate = get(visit.candidate_id);
    if (seconds(visit.departure) <= seconds(visit.arrival)) throw new Error("Invalid visit duration");
    return { ...visit, name: candidate.location.name, priority: candidate.priority };
  });
  const excluded: NamedExclusion[] = plan.excluded.map((item) => {
    const candidate = get(item.candidate_id);
    if (candidate.priority === "must") throw new Error("Missing mandatory visit");
    return { ...item, name: candidate.location.name, priority: candidate.priority };
  });
  if (seen.size !== byId.size || byId.size !== candidates.length) {
    throw new Error("Incomplete plan candidate partition");
  }
  const stays = new Map<string, PlannedLodging>();
  for (const stay of plan.lodging ?? []) {
    const location = stay.location;
    if (stays.has(stay.day) || !location?.name?.trim() || location.latitude == null ||
        location.longitude == null || !Number.isFinite(location.latitude) || !Number.isFinite(location.longitude) ||
        Math.abs(location.latitude) > 90 || Math.abs(location.longitude) > 180 ||
        !["booked", "suggested"].includes(stay.mode) || (stay.mode === "suggested" && !stay.source?.trim())) {
      throw new Error("Invalid lodging result");
    }
    if (travelDays) {
      const night = travelDays.find((day) => day.date === stay.day)?.overnight;
      if (!night) throw new Error("Unexpected lodging date");
      if (night.mode === "booked" && (stay.mode !== "booked" ||
          night.location?.name !== location.name || night.location.latitude !== location.latitude ||
          night.location.longitude !== location.longitude ||
          (night.location.catalog_id ?? null) !== (location.catalog_id ?? null))) {
        throw new Error("Booked lodging changed");
      }
      if (night.mode === "undecided" && stay.mode !== "suggested") throw new Error("Unexpected lodging mode");
    }
    stays.set(stay.day, stay);
  }
  if (travelDays) {
    for (const day of travelDays) {
      if (day.overnight?.mode === "undecided" && !stays.has(day.date)) throw new Error("Missing suggested lodging");
      // Previously persisted results may predate the lodging field. A saved booked location is fixed.
      if (day.overnight?.mode === "booked" && day.overnight.location && !stays.has(day.date)) {
        stays.set(day.date, { day: day.date, location: day.overnight.location, mode: "booked" });
      }
    }
  }
  const legs = plan.travel_legs;
  if (legs != null && (!Array.isArray(legs) || legs.length > 114 || !legs.length)) throw new Error("Invalid travel evidence");
  const legDates = (legs ?? []).map((leg) => leg.day);
  if (travelDays && legDates.some((day) => !travelDays.some((item) => item.date === day))) throw new Error("Unexpected travel day");
  const dates = [...visits.map((visit) => visit.day), ...stays.keys(), ...legDates];
  if (legs != null && travelDays) dates.push(...travelDays.map((day) => day.date));
  const days = Array.from(new Set(dates)).sort().map((day) => ({
    day,
    lodging: stays.get(day),
    legs: legs == null ? null : legs.filter((leg) => leg.day === day),
    visits: visits.filter((visit) => visit.day === day).sort((a, b) => seconds(a.arrival) - seconds(b.arrival)),
  }));
  for (const day of days) {
    for (let i = 1; i < day.visits.length; i++) {
      if (seconds(day.visits[i].arrival) < seconds(day.visits[i - 1].departure)) {
        throw new Error("Overlapping visits");
      }
    }
  }
  if (legs != null) {
    let previousDestination: string | null = null;
    let cursor = 0;
    for (const day of days) {
      const dayLegs = day.legs!;
      if (dayLegs.length !== day.visits.length + 1) throw new Error("Incomplete travel legs");
      const bounds = travelDays?.find((item) => item.date === day.day);
      let expectedDeparture = bounds?.activity_start ? seconds(bounds.activity_start) : null;
      for (const [index, leg] of dayLegs.entries()) {
        if (leg !== legs[cursor++]) throw new Error("Out of order travel legs");
        const { depart, arrive } = checkTravelLeg(leg, day.day);
        if ((previousDestination !== null && leg.origin !== previousDestination) ||
            (expectedDeparture !== null && depart !== expectedDeparture)) throw new Error("Disconnected travel leg");
        const visit = day.visits[index];
        if (visit) {
          if (leg.destination !== visit.name || arrive > seconds(visit.arrival)) throw new Error("Travel leg misses visit");
          expectedDeparture = seconds(visit.departure);
        } else {
          if (day.lodging && leg.destination !== day.lodging.location.name) throw new Error("Travel leg misses lodging");
          if (bounds?.activity_end && arrive > seconds(bounds.activity_end)) throw new Error("Travel leg misses daily deadline");
        }
        previousDestination = leg.destination;
      }
      if (bounds?.max_travel_minutes != null &&
          dayLegs.reduce((sum, leg) => sum + leg.duration_seconds, 0) > bounds.max_travel_minutes * 60) {
        throw new Error("Daily travel limit exceeded");
      }
    }
    if (cursor !== legs.length) throw new Error("Unexpected travel evidence");
  }
  const priorityCounts = { must: 0, want: 0, interested: 0 };
  for (const visit of visits) priorityCounts[visit.priority]++;
  const dwellSeconds = visits.reduce((sum, visit) => sum + seconds(visit.departure) - seconds(visit.arrival), 0);
  const travelSeconds = legs == null ? null : legs.reduce((sum, leg) => sum + leg.duration_seconds, 0);
  const distanceMeters = legs == null || legs.some((leg) => leg.distance_meters === null)
    ? null : legs.reduce((sum, leg) => sum + (leg.distance_meters ?? 0), 0);
  return { days, excluded, visitCount: visits.length, requiredCount: priorityCounts.must, priorityCounts, dwellSeconds, travelSeconds, distanceMeters };
}

export const resultMessages = {
  infeasible: "入力した条件と計算モデルの範囲では実行可能な旅程がないことが確認されました。条件を変更してください。",
  no_solution_found: "計算で実行可能な旅程を見つけられませんでした。実行不可能と確定したわけではありません。",
  failed: "計算処理に失敗しました。時間をおいて再試行してください。",
} as const;
