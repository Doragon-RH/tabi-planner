import assert from "node:assert/strict";
import test from "node:test";
import { candidateConflicts, coordinatesResolved } from "../src/features/planning/candidate-conflicts.ts";

const candidate = (id, name, latitude, longitude, catalog_id = null) => ({
  id, location: { name, latitude, longitude, catalog_id },
  category: "other", priority: "interested", dwell_minutes: null, added_via: "manual",
});

test("exact identity and resolved coordinates are flagged on both rows without deleting either", () => {
  const entries = [
    candidate("1", "A", 35, 135, "osm:node/1"),
    candidate("2", "B", 35, 135),
    candidate("3", "C", 36, 136, "osm:node/1"),
    candidate("4", "A", 35.000001, 135),
    candidate("5", "A", null, null),
    candidate("6", "A", null, null),
  ];
  const result = candidateConflicts(entries);
  assert.deepEqual(result.get("1"), new Set(["coordinates", "catalog"]));
  assert.deepEqual(result.get("2"), new Set(["coordinates"]));
  assert.deepEqual(result.get("3"), new Set(["catalog"]));
  assert.equal(result.size, 3);
  assert.equal(entries.length, 6);
  assert.equal(entries[0].location.name, "A");
});

test("unresolved or nonfinite coordinates never create a false coordinate collision", () => {
  assert.equal(coordinatesResolved({ name: "A", latitude: 0, longitude: 0 }), true);
  assert.equal(coordinatesResolved({ name: "A", latitude: null, longitude: 0 }), false);
  for (const n of [NaN, Infinity, 91]) {
    assert.equal(coordinatesResolved({ name: "A", latitude: n, longitude: 0 }), false);
    assert.equal(candidateConflicts([candidate("1", "A", n, 0), candidate("2", "A", n, 0)]).size, 0);
  }
  assert.equal(candidateConflicts([candidate("1", "A", null, null), candidate("2", "A", null, null)]).size, 0);
});
