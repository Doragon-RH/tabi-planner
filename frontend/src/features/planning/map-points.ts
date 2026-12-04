import type { Candidate, Location } from "./types";

export type MapPoint = {
  id: string;
  name: string;
  longitude: number;
  latitude: number;
  priority: Candidate["priority"];
};

export function resolvedPoints(candidates: Candidate[]): MapPoint[] {
  return candidates.flatMap((candidate) => {
    const { latitude, longitude, name } = candidate.location;
    if (latitude === null || longitude === null || !Number.isFinite(latitude) ||
        !Number.isFinite(longitude) || Math.abs(latitude) > 85 || Math.abs(longitude) > 180) return [];
    return [{ id: candidate.id, name, latitude, longitude, priority: candidate.priority }];
  });
}

export function pinLocation(name: string, latitude: number, longitude: number): Location {
  const normalized = name.trim();
  if (!normalized || normalized.length > 200 || !Number.isFinite(latitude) ||
      !Number.isFinite(longitude) || Math.abs(latitude) > 85 || Math.abs(longitude) > 180) {
    throw new Error("Invalid manual map location");
  }
  return {
    name: normalized,
    latitude: Number(latitude.toFixed(6)),
    longitude: Number(longitude.toFixed(6)),
    catalog_id: null,
  };
}
