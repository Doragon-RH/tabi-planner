import assert from "node:assert/strict";
import test from "node:test";
import { buildDays } from "../src/features/planning/types.ts";
import {
  editLocationCoordinate,
  editLocationName,
} from "../src/features/planning/location-edit.ts";

const original = {
  name: "テスト施設",
  latitude: 35,
  longitude: 135,
  catalog_id: "osm:node/1",
};

test("renaming a facility invalidates its former identity and position", () => {
  assert.deepEqual(editLocationName(original, "別の施設"), {
    name: "別の施設",
    latitude: null,
    longitude: null,
    catalog_id: null,
  });
  assert.equal(original.latitude, 35);
});

test("whitespace-only changes do not discard coordinates", () => {
  assert.equal(editLocationName(original, " テスト施設 ").catalog_id, original.catalog_id);
});

test("editing a catalog coordinate does not retain the other catalog coordinate", () => {
  const manual = editLocationCoordinate(original, "latitude", 36);
  assert.equal(manual.catalog_id, null);
  assert.equal(manual.longitude, null);
  assert.deepEqual(editLocationCoordinate(manual, "longitude", 136), {
    name: original.name,
    latitude: 36,
    longitude: 136,
    catalog_id: null,
  });
});

test("date extension retains conditions of existing travel days", () => {
  const previous = buildDays("2027-04-01", "2027-04-02", []);
  previous[0].activity_start = "10:30";
  previous[0].max_travel_minutes = 90;
  previous[0].overnight = { mode: "booked", location: original };
  const next = buildDays("2027-04-01", "2027-04-03", previous);
  assert.equal(next.length, 3);
  assert.deepEqual(next[0], previous[0]);
  assert.equal(next[1].overnight.mode, "undecided");
  assert.equal(next[2].overnight, null);
});

test("invalid date ranges do not create travel days", () => {
  assert.deepEqual(buildDays("2027-04-03", "2027-04-01", []), []);
  assert.deepEqual(buildDays("2027-04-01", "2027-05-01", []), []);
});
