import { test } from "node:test";
import assert from "node:assert/strict";
import { checkHostedBuild } from "../scripts/hosted-build-config.mjs";

const fixture = {
  TABI_HOSTED_BUILD: "preview",
  NEXT_PUBLIC_API_BASE_URL: "https://api.fixture.example",
  NEXT_PUBLIC_SUPABASE_URL: "https://auth.fixture.example",
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_fixture",
};
test("hosted build accepts explicit preview and production with matching flags", () => {
  assert.equal(checkHostedBuild(fixture), "preview");
  assert.equal(checkHostedBuild({ ...fixture, TABI_HOSTED_BUILD: "production",
    NEXT_PUBLIC_PRODUCTION_OPTIMIZATION: "1" }), "production");
});
test("hosted build rejects unsafe configuration without revealing values", () => {
  for (const changed of [
    { TABI_HOSTED_BUILD: "" },
    { NEXT_PUBLIC_API_BASE_URL: "http://localhost:8080" },
    { NEXT_PUBLIC_API_BASE_URL: "https://api.fixture.example/path" },
    { NEXT_PUBLIC_API_BASE_URL: "https://127.0.0.1" },
    { NEXT_PUBLIC_API_BASE_URL: fixture.NEXT_PUBLIC_SUPABASE_URL },
    { NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_secret_do_not_log" },
    { NEXT_PUBLIC_LOCAL_RECOMMENDATIONS: "1" },
    { NEXT_PUBLIC_LOCAL_OPTIMIZATION: "1" },
    { NEXT_PUBLIC_PRODUCTION_OPTIMIZATION: "1" },
    { NEXT_PUBLIC_PREVIEW_OPTIMIZATION: "true" },
  ]) assert.throws(() => checkHostedBuild({ ...fixture, ...changed }), error => {
    assert.ok(!String(error).includes("sb_secret_do_not_log"));
    return true;
  });
});

test("account enrollment requires a separate build review", () => {
  assert.throws(() => checkHostedBuild({ ...fixture, NEXT_PUBLIC_ACCOUNT_ENROLLMENT: "1" }), /email review/);
  assert.equal(checkHostedBuild({ ...fixture, NEXT_PUBLIC_ACCOUNT_ENROLLMENT: "1", TABI_AUTH_EMAIL_REVIEWED: "1" }), "preview");
});
