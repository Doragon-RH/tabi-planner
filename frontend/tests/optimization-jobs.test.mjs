import assert from "node:assert/strict";
import test from "node:test";
import { activeJob, buildEvidence, buildTripEvidence, buildLodgingEvidence, checkedLodgingCatalog, addLodgingCatalogPlace, lodgingCandidateProblem, checkedJob, checkedEntitlement, initialEvidence } from "../src/features/itinerary/job-input.ts";

const candidates = [
  { id: "a", category: "restaurant", location: { name: "昼食" } },
  { id: "b", category: "restaurant", location: { name: "夕食" } },
  { id: "c", category: "sightseeing", location: { name: "観光" } },
];
const inputs = {
  a: { kind: "lunch", opens: "10:00", closes: "14:00", score: "", source: "fixture" },
  b: { kind: "dinner", opens: "17:00", closes: "24:00", score: "", source: "fixture" },
  c: { kind: "sightseeing", opens: "09:00", closes: "17:00", score: "8", source: "fixture" },
};
test("explicit activity evidence, no fabricated hours or score", () => {
  assert.equal(initialEvidence(candidates[0]).kind, "");
  assert.equal(initialEvidence(candidates[2]).score, "");
  const windows = buildEvidence(candidates, "2027-04-01", inputs);
  assert.equal(windows[0].score, 0);
  assert.equal(windows[1].closes, 1440);
  assert.equal(windows[2].score, 8);
  assert.throws(() => buildEvidence(candidates, "2027-04-01", { ...inputs, c: { ...inputs.c, score: "" } }));
  assert.throws(() => buildEvidence(candidates, "2027-04-01", { ...inputs, b: { ...inputs.b, kind: "lunch" } }));
  assert.throws(() => buildEvidence(candidates, "2027-04-01", { ...inputs, c: { ...inputs.c, source: "" } }));
});
test("job results require matching saved trip and revision", () => {
  const current = { tripId: "trip", revision: 1 };
  const queued = { id: "job", trip_id: "trip", revision: 1, state: "queued", result: null };
  assert.equal(activeJob(checkedJob(queued, current)), true);
  assert.throws(() => checkedJob({ ...queued, revision: 2 }, current));
  assert.throws(() => checkedJob({ ...queued, trip_id: "different" }, current));
  assert.throws(() => checkedJob({ ...queued, state: "completed" }, current));
  assert.throws(() => checkedJob({ ...queued, result: { status: "feasible", plans: [] } }, current));
  assert.throws(() => checkedJob(queued, current, "different-job"));
  const done = checkedJob({ ...queued, state: "completed", result: { status: "infeasible", plans: [] } }, current);
  assert.equal(activeJob(done), false);
});

test("multiple day evidence keeps dates and prevents duplicate windows", () => {
  const dates = ["2027-04-01", "2027-04-02"];
  const rows = Object.fromEntries(Object.entries(inputs).map(([id, value]) => [
    id, dates.map((day) => ({ ...value, day })),
  ]));
  const result = buildTripEvidence(candidates, dates, rows);
  assert.equal(result.length, 6);
  assert.equal(result.filter((w) => w.candidate_id === "c").length, 2);
  assert.throws(() => buildTripEvidence(candidates, dates, { ...rows, a: [rows.a[0]] }), /2027-04-02/);
  assert.throws(() => buildTripEvidence(candidates, dates, { ...rows, c: [...rows.c, rows.c[0]] }), /重複/);
  assert.throws(() => buildTripEvidence(candidates, dates, { ...rows, c: [{ ...rows.c[0], day: "2027-04-03" }] }));
});

test("undecided lodging requires explicit, unique, sourced options", () => {
  const days = [
    { date: "2027-04-01", overnight: { mode: "undecided", location: null } },
    { date: "2027-04-02", overnight: null },
  ];
  const row = { location: { name: "宿泊エリアA", latitude: 35, longitude: 135 }, source: "fixture" };
  assert.deepEqual(buildLodgingEvidence(days, { [days[0].date]: [row] }), [{ day: days[0].date, ...row }]);
  assert.throws(() => buildLodgingEvidence(days, {}), /宿泊候補/);
  assert.throws(() => buildLodgingEvidence(days, { [days[0].date]: [row, row] }), /重複/);
  assert.throws(() => buildLodgingEvidence(days, { [days[0].date]: [{ ...row, source: "" }] }));
  assert.throws(() => buildLodgingEvidence(days, { [days[1].date]: [row] }));
});

test("catalog lodging candidates preserve provenance, replace only a blank row and prevent duplicates", () => {
  const place = {
    catalog_id: "osm:node/123", name: "Fixture hotel", latitude: 35, longitude: 135,
    region: "fixture", source: "osm", dataset_version: "v1", license: "ODbL-1.0", is_lodging: true,
  };
  const [checked] = checkedLodgingCatalog({ places: [place] });
  assert.throws(() => checkedLodgingCatalog({ places: [{ ...place, is_lodging: false }] }));
  assert.throws(() => checkedLodgingCatalog({ places: [place, place] }));
  assert.throws(() => checkedLodgingCatalog({ places: [{ ...place, latitude: 91 }] }));
  const partial = { location: { name: "manual", latitude: null, longitude: null }, source: "" };
  const rows = addLodgingCatalogPlace([partial, { location: null, source: "" }], 2, checked);
  assert.equal(rows.length, 2);
  assert.equal(rows[0], partial);
  assert.equal(rows[1].location.catalog_id, place.catalog_id);
  assert.match(rows[1].source, /osm:node\/123.*v1.*ODbL-1.0/);
  assert.equal(lodgingCandidateProblem(rows, 2, checked), "追加済み");
  assert.equal(addLodgingCatalogPlace(rows, 2, checked), rows);
  assert.equal(lodgingCandidateProblem([partial], 40, checked), "候補数上限");
  assert.equal(addLodgingCatalogPlace([{ location: null, source: "" }], 40, checked).length, 1);
});

test("paid plan counts must be granted by the server and partial results are explicit", () => {
  assert.deepEqual(checkedEntitlement({ tier: "free", max_plans: 1 }), { tier: "free", max_plans: 1 });
  assert.throws(() => checkedEntitlement({ tier: "free", max_plans: 3 }));
  assert.throws(() => checkedEntitlement({ tier: "paid", max_plans: 4 }));
  const current = { tripId: "trip", revision: 1 };
  const job = { id: "job", trip_id: "trip", revision: 1, state: "completed", requested_plans: 3,
    result: { status: "feasible", plans: [{}], alternative_search: "incomplete" } };
  assert.equal(checkedJob(job, current).result.plans.length, 1);
  assert.throws(() => checkedJob({ ...job, result: { ...job.result, alternative_search: "complete" } }, current));
  assert.throws(() => checkedJob({ ...job, requested_plans: 1, result: { ...job.result, plans: [{}, {}] } }, current));
});
