import assert from "node:assert/strict";
import test from "node:test";
import { journeyMapData } from "../src/features/itinerary/journey-map-data.ts";
import { presentPlan, travelMinutes } from "../src/features/itinerary/presentation.ts";

const day = "2027-04-01";
const dateTime = (value) => day + "T" + value + "+09:00";
const candidates = [{ id: "a", location: { name: "Museum" }, priority: "must" }];
const plan = {
  visits: [{ candidate_id: "a", day, arrival: "10:00", departure: "11:00" }],
  excluded: [],
};
const days = [{ date: day, activity_start: "09:00", activity_end: "18:00", max_travel_minutes: 30, overnight: null }];
const legs = [
  { day, origin: "Start", destination: "Museum", depart_at: dateTime("09:00:00"), arrive_at: dateTime("09:20:00"), duration_seconds: 1200, distance_meters: 10000 },
  { day, origin: "Museum", destination: "End", depart_at: dateTime("11:00:00"), arrive_at: dateTime("11:05:00"), duration_seconds: 300, distance_meters: null },
];

test("route evidence is shown separately from planned dwell, unknown distance is not zero", () => {
  const view = presentPlan({ ...plan, travel_legs: legs }, candidates, days);
  assert.equal(view.travelSeconds, 1500);
  assert.equal(view.dwellSeconds, 3600);
  assert.equal(view.distanceMeters, null);
  assert.equal(view.days[0].legs.length, 2);
  assert.equal(presentPlan(plan, candidates, days).travelSeconds, null);
  assert.equal(presentPlan({ ...plan, travel_legs: [legs[0], { ...legs[1], distance_meters: 2000 }] }, candidates, days).distanceMeters, 12000);
  assert.equal(travelMinutes(1500), "約25分");
  assert.equal(travelMinutes(0), "0分");
  assert.equal(travelMinutes(10), "1分未満");
});
test("incomplete, inconsistent and over-budget travel evidence is rejected", () => {
  for (const patch of [
    { destination: "Wrong" },
    { duration_seconds: 10 },
    { depart_at: day + "T00:00:00Z" },
    { arrive_at: dateTime("10:01:00"), duration_seconds: 3660 },
    { distance_meters: -5 },
  ]) assert.throws(() => presentPlan({ ...plan, travel_legs: [{ ...legs[0], ...patch }, legs[1]] }, candidates, days));
  assert.throws(() => presentPlan({ ...plan, travel_legs: [legs[0]] }, candidates, days));
  assert.throws(() => presentPlan({ ...plan, travel_legs: [...legs].reverse() }, candidates, days));
  assert.throws(() => presentPlan({ ...plan, travel_legs: legs }, candidates, [{ ...days[0], max_travel_minutes: 24 }]));
});

test("transit details preserve waiting, line names and unknown transfer counts", () => {
  const details = { transfers: null, segments: [
    { mode: "WALK", origin: null, destination: "Station A", depart_at: dateTime("09:02:00"), arrive_at: dateTime("09:05:00"), route_name: null, headsign: null, stay_on_board: null },
    { mode: "RAIL", origin: "Station A", destination: "Station B", depart_at: dateTime("09:10:00"), arrive_at: dateTime("09:20:00"), route_name: "Fixture line", headsign: "Terminal", stay_on_board: false },
  ] };
  const view = presentPlan({ ...plan, travel_legs: [{ ...legs[0], transit_details: details }, legs[1]] }, candidates, days);
  assert.equal(view.travelSeconds, 1500);
  assert.equal(view.days[0].legs[0].transit_details, details);
  for (const bad of [
    { ...details, transfers: 3 },
    { ...details, segments: [...details.segments].reverse() },
    { ...details, segments: details.segments.slice(0, 1) },
    { ...details, segments: [{ ...details.segments[0], origin: "" }, details.segments[1]] },
  ]) assert.throws(() => presentPlan({ ...plan, travel_legs: [{ ...legs[0], transit_details: bad }, legs[1]] }, candidates, days));
});

test("map data uses provider shapes without joining missing legs, and selected day pins", () => {
  const geometry = { paths: [{ mode: "CAR", coordinates: [[135, 35], [135.01, 35.02]] }] };
  const withCoordinates = [{ ...candidates[0], location: { name: "Museum", latitude: 35.02, longitude: 135.01 } }];
  const start = { name: "Start", latitude: 35, longitude: 135 };
  const end = { name: "End", latitude: 35.05, longitude: 135.05 };
  const result = presentPlan({ ...plan, travel_legs: [{ ...legs[0], geometry }, legs[1]] }, withCoordinates, days);
  const data = journeyMapData(result, 0, withCoordinates, start, end);
  assert.deepEqual(data.paths, geometry.paths);
  assert.equal(data.available, 1);
  assert.equal(data.missing, 1);
  assert.deepEqual(data.pins.map(p => p.label), ["出発", "1", "到着"]);
  assert.deepEqual(data.pins[2].coordinates, [135.05, 35.05]);
  assert.deepEqual(journeyMapData(result, 1, withCoordinates, start, end).paths, []);
  for (const bad of [
    { paths: [] },
    { paths: [{ mode: "CAR", coordinates: [[135, 35]] }] },
    { paths: [{ mode: "CAR", coordinates: [[135, 35], [181, 35]] }] },
    { paths: [{ mode: "CAR", coordinates: [[135, 35], [135, 91]] }] },
    { paths: [{ mode: "CAR", coordinates: [[135, 35], [true, 35]] }] },
    { paths: [{ mode: "CAR", coordinates: Array.from({ length: 1201 }, () => [135, 35]) }] },
  ]) assert.throws(() => presentPlan({ ...plan, travel_legs: [{ ...legs[0], geometry: bad }, legs[1]] }, candidates, days));
});
