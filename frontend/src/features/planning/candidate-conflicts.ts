import type { Candidate, Location } from "./types";

export function coordinatesResolved(location: Location): boolean {
  return location.latitude != null && location.longitude != null &&
    Number.isFinite(location.latitude) && Number.isFinite(location.longitude) &&
    Math.abs(location.latitude) <= 90 && Math.abs(location.longitude) <= 180;
}

export type CandidateConflict = "catalog" | "coordinates";

// Exact identity and exact resolved coordinates only. Similar names are not identity.
export function candidateConflicts(candidates: Candidate[]): Map<string, Set<CandidateConflict>> {
  const result = new Map<string, Set<CandidateConflict>>();
  function mark(id: string, kind: CandidateConflict) {
    const kinds = result.get(id) ?? new Set<CandidateConflict>();
    kinds.add(kind);
    result.set(id, kinds);
  }
  for (let i = 0; i < candidates.length; i++) {
    const left = candidates[i];
    for (let j = i + 1; j < candidates.length; j++) {
      const right = candidates[j];
      const a = left.location, b = right.location;
      if (a.catalog_id && a.catalog_id === b.catalog_id) {
        mark(left.id, "catalog");
        mark(right.id, "catalog");
      }
      if (coordinatesResolved(a) && coordinatesResolved(b) &&
          a.latitude === b.latitude && a.longitude === b.longitude) {
        mark(left.id, "coordinates");
        mark(right.id, "coordinates");
      }
    }
  }
  return result;
}
