import assert from "node:assert/strict";
import test from "node:test";
import { isCurrentResult, presentPlan, resultMessages } from "../src/features/itinerary/presentation.ts";

const candidates = [
  { id: "a", location: { name: "必須施設" }, priority: "must" },
  { id: "b", location: { name: "任意施設" }, priority: "want" },
];
const plan = {
  visits: [{ candidate_id: "a", day: "2027-04-01", arrival: "10:00", departure: "11:00" }],
  excluded: [{ candidate_id: "b", reason: null }],
};

test("selected and excluded candidates are presented without deleting either", () => {
  const view = presentPlan(plan, candidates);
  assert.equal(view.visitCount, 1);
  assert.equal(view.requiredCount, 1);
  assert.equal(view.days[0].visits[0].name, "必須施設");
  assert.equal(view.excluded[0].name, "任意施設");
  assert.equal(view.excluded[0].reason, null);
  assert.equal(candidates.length, 2);
});

test("mandatory exclusions and missing candidates are rejected", () => {
  assert.throws(() => presentPlan({ visits: [], excluded: [{ candidate_id: "a" }, { candidate_id: "b" }] }, candidates));
  assert.throws(() => presentPlan({ ...plan, excluded: [] }, candidates));
  assert.throws(() => presentPlan({ ...plan, excluded: [{ candidate_id: "unknown" }] }, candidates));
});

test("search timeout is distinguished from proven infeasibility", () => {
  assert.notEqual(resultMessages.no_solution_found, resultMessages.infeasible);
  assert.match(resultMessages.no_solution_found, /確定したわけではありません/);
});

test("result identity and revision must match the current trip", () => {
  assert.equal(isCurrentResult({ tripId: "a", revision: 2 }, { tripId: "a", revision: 2 }), true);
  assert.equal(isCurrentResult({ tripId: "a", revision: 2 }, { tripId: "a", revision: 3 }), false);
  assert.equal(isCurrentResult({ tripId: "a", revision: 2 }, { tripId: "b", revision: 2 }), false);
  assert.equal(isCurrentResult({ tripId: "a", revision: 0 }, { tripId: "a", revision: 0 }), false);
});

test("comparison metrics are derived from scheduled visits", () => {
  const view = presentPlan(plan, candidates);
  assert.deepEqual(view.priorityCounts, { must: 1, want: 0, interested: 0 });
  assert.equal(view.dwellSeconds, 3600);
});

test("invalid and overlapping visit times are rejected", () => {
  assert.throws(() => presentPlan({ ...plan, visits: [{ ...plan.visits[0], departure: "09:00" }] }, candidates));
  assert.throws(() => presentPlan({ ...plan, visits: [{ ...plan.visits[0], arrival: "25:00" }] }, candidates));
  assert.throws(() => presentPlan({ visits: [
    plan.visits[0],
    { candidate_id: "b", day: "2027-04-01", arrival: "10:30", departure: "11:30" },
  ], excluded: [] }, candidates));
});

test("suggested lodging is shown for the correct date without claiming a booking", () => {
  const location = { name: "宿泊エリアA", latitude: 35, longitude: 135 };
  const days = [{ date: "2027-04-01", overnight: { mode: "undecided", location: null } }];
  const stay = { day: days[0].date, location, mode: "suggested", source: "fixture" };
  const view = presentPlan({ ...plan, lodging: [stay] }, candidates, days);
  assert.equal(view.days[0].lodging.mode, "suggested");
  assert.equal(view.days[0].lodging.location.name, location.name);
  assert.throws(() => presentPlan(plan, candidates, days));
  assert.throws(() => presentPlan({ ...plan, lodging: [{ ...stay, mode: "booked" }] }, candidates, days));
  const booked = [{ date: days[0].date, overnight: { mode: "booked", location } }];
  assert.equal(presentPlan(plan, candidates, booked).days[0].lodging.mode, "booked");
  assert.throws(() => presentPlan({ ...plan, lodging: [stay] }, candidates, booked));
});
