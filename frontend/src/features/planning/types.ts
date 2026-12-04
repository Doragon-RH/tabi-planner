export type Priority = "must" | "want" | "interested";
export type Category = "sightseeing" | "museum" | "park" | "restaurant" | "shopping" | "other";
export type Transport = "car" | "public_transport";
export type Location = {
  name: string;
  latitude: number | null;
  longitude: number | null;
  catalog_id?: string | null;
};
export type Candidate = {
  id: string;
  location: Location;
  category: Category;
  priority: Priority;
  dwell_minutes: number | null;
  added_via: "manual" | "search" | "ai" | "meal_suggestion";
};
export type Lodging = { mode: "booked" | "undecided"; location: Location | null };
export type TravelDay = {
  date: string;
  activity_start: string | null;
  activity_end: string | null;
  max_travel_minutes: number | null;
  overnight: Lodging | null;
};
export type TripDraft = {
  title: string;
  region: string;
  interests: string;
  date_start: string | null;
  date_end: string | null;
  transport: Transport | null;
  start_location: Location | null;
  end_location: Location | null;
  meal_suggestions: boolean;
  days: TravelDay[];
  candidates: Candidate[];
};
export type DraftValidation = {
  status: "needs_input" | "ready_for_route_lookup";
  issues: { code: string; path: string; message: string }[];
  priority_counts: Record<Priority, number>;
  effective_candidates: {
    id: string;
    dwell_minutes: number;
    dwell_source: "user" | "category_default";
  }[];
};
export const priorityLabels: Record<Priority, string> = {
  must: "絶対に行きたい",
  want: "行きたい",
  interested: "興味がある",
};
export const categoryLabels: Record<Category, string> = {
  sightseeing: "観光地",
  museum: "博物館・美術館",
  park: "自然・公園",
  restaurant: "飲食店",
  shopping: "買い物",
  other: "その他",
};
export const defaultDwell: Record<Category, number> = {
  sightseeing: 60,
  museum: 90,
  park: 60,
  restaurant: 60,
  shopping: 45,
  other: 60,
};
export const MAX_TRIP_DAYS = 14;
export const MAX_CANDIDATES = 100;

export function emptyLocation(): Location {
  return { name: "", latitude: null, longitude: null };
}
export function emptyDraft(): TripDraft {
  return {
    title: "",
    region: "",
    interests: "",
    date_start: null,
    date_end: null,
    transport: null,
    start_location: null,
    end_location: null,
    meal_suggestions: false,
    days: [],
    candidates: [],
  };
}
export function buildDays(start: string | null, end: string | null, previous: TravelDay[]): TravelDay[] {
  if (!start || !end) return [];
  const first = Date.parse(start + "T00:00:00Z");
  const last = Date.parse(end + "T00:00:00Z");
  const count = (last - first) / 86400000 + 1;
  if (!Number.isInteger(count) || count < 1 || count > MAX_TRIP_DAYS) return [];
  return Array.from({ length: count }, (_, i) => {
    const date = new Date(first + i * 86400000).toISOString().slice(0, 10);
    const existing = previous.find((day) => day.date === date);
    return {
      date,
      activity_start: existing ? existing.activity_start : "09:00",
      activity_end: existing ? existing.activity_end : "18:00",
      max_travel_minutes: existing?.max_travel_minutes ?? null,
      overnight: i === count - 1 ? null : existing?.overnight ?? { mode: "undecided", location: null },
    };
  });
}
