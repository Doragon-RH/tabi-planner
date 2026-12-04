import assert from "node:assert/strict";
import test from "node:test";
import { checkedOpeningHours, hourClock, HOURS_SOURCE_PREFIX } from "../src/features/itinerary/opening-hours-input.ts";

const location = { name: "Museum", catalog_id: "osm:node/1", latitude: 35, longitude: 135 };
const day = "2027-04-05";
const source_label = HOURS_SOURCE_PREFIX + "osm:node/1 / fixture";
const data = {
  place: { ...location, opening_hours: "Mo-Fr 09:00-12:00,13:00-17:00" },
  day, status: "weekly_windows", reason: "weekly_pattern", source_label,
  windows: [{ opens: 540, closes: 720 }, { opens: 780, closes: 1020 }],
};
test("recorded weekly windows are accepted only for the exact current saved facility and date", () => {
  assert.deepEqual(checkedOpeningHours(data, location, day), data);
  assert.equal(hourClock(1440), "24:00");
  assert.equal(hourClock(540), "09:00");
  assert.throws(() => checkedOpeningHours(data, { ...location, latitude: 35.1 }, day));
  assert.throws(() => checkedOpeningHours(data, location, "2027-04-06"));
  for (const patch of [
    { source_label: "official" },
    { windows: [{ opens: 540, closes: 1500 }] },
    { windows: [{ opens: 540, closes: 720 }, { opens: 600, closes: 800 }] },
    { status: "unknown" },
  ]) assert.throws(() => checkedOpeningHours({ ...data, ...patch }, location, day));
  assert.doesNotThrow(() => checkedOpeningHours({ ...data, status: "unknown", reason: "unsupported_syntax", windows: [], source_label: null }, location, day));
});
