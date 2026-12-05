import assert from "node:assert/strict";
import test from "node:test";
import { optimizationMode } from "../src/lib/optimization-mode.ts";

test("optimization is disabled by default and conflicting or invalid flags fail closed", () => {
  for (const [local, preview] of [[undefined, undefined], ["0", "0"], ["1", "1"], ["true", "0"], ["0", "true"], ["", "1"]]) {
    assert.equal(optimizationMode(local, preview), "disabled");
  }
  assert.equal(optimizationMode("1", "0"), "local");
  assert.equal(optimizationMode("0", "1"), "preview");
});


test("production optimization is explicit and cannot be combined with development modes", () => {
  assert.equal(optimizationMode("0", "0", "1"), "production");
  for (const flags of [["1", "0", "1"], ["0", "1", "1"], ["1", "1", "1"], ["0", "0", "true"]]) {
    assert.equal(optimizationMode(...flags), "disabled");
  }
});
