import assert from "node:assert/strict";
import test from "node:test";
import { presentPlan, resultMessages } from "../src/features/itinerary/presentation.ts";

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
