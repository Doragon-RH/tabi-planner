import assert from "node:assert/strict";
import test from "node:test";
import { pinLocation, resolvedPoints } from "../src/features/planning/map-points.ts";

test("only resolved coordinates are plotted and priorities are preserved", () => {
  const candidates = [
    { id: "a", priority: "must", location: { name: "A", latitude: 35, longitude: 135 } },
    { id: "b", priority: "want", location: { name: "B", latitude: null, longitude: null } },
    { id: "c", priority: "interested", location: { name: "C", latitude: 91, longitude: 0 } },
  ];
  assert.deepEqual(resolvedPoints(candidates), [{ id: "a", priority: "must", name: "A", latitude: 35, longitude: 135 }]);
  assert.equal(candidates.length, 3);
});

test("manual pins remain manual and validate coordinates", () => {
  assert.deepEqual(pinLocation(" 地点 ", 35.12345678, 135), {
    name: "地点", latitude: 35.123457, longitude: 135, catalog_id: null,
  });
  assert.throws(() => pinLocation("", 35, 135));
  assert.throws(() => pinLocation("地点", 35, Infinity));
});
