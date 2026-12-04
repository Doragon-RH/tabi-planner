import type { Location } from "./types";

export function editLocationName(location: Location, name: string): Location {
  if (location.name.trim() === name.trim()) return { ...location, name };
  return { name, latitude: null, longitude: null, catalog_id: null };
}

export function editLocationCoordinate(
  location: Location,
  key: "latitude" | "longitude",
  value: number | null,
): Location {
  if (location[key] === value) return location;
  if (location.catalog_id) {
    return {
      ...location,
      latitude: null,
      longitude: null,
      catalog_id: null,
      [key]: value,
    };
  }
  return { ...location, [key]: value, catalog_id: null };
}
