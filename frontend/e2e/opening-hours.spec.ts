import { expect, test } from "@playwright/test";

const owner = "11111111-1111-4111-8111-111111111111";
const tripId = "22222222-2222-4222-8222-222222222222";
const date = "2027-04-01";
const names = ["昼食店", "観光施設", "夕食店", "任意施設"];
const candidates = names.map((name, i) => ({
  id: "44444444-4444-4444-8444-" + String(i + 1).padStart(12, "0"),
  location: { name, latitude: 35 + i * 0.01, longitude: 135, catalog_id: i === 0 ? "osm:node/123" : null },
  category: i === 0 || i === 2 ? "restaurant" : "sightseeing",
  priority: i === 1 ? "must" : "interested",
  dwell_minutes: 30, added_via: "manual",
}));
const depot = { name: "出発地点", latitude: 35, longitude: 135, catalog_id: null };
const draft = {
  title: "検証用旅行", region: "検証地域", interests: "", date_start: date, date_end: date,
  transport: "car", start_location: depot, end_location: depot, meal_suggestions: false,
  days: [{ date, activity_start: "09:00", activity_end: "20:00", max_travel_minutes: null, overnight: null }],
  candidates,
};
const trip = { id: tripId, owner_id: owner, revision: 1, draft };
const cors = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, PATCH, DELETE, OPTIONS",
  "access-control-allow-headers": "*",
};
test.skip(process.env.NEXT_PUBLIC_LOCAL_OPTIMIZATION !== "1", "Dedicated mock-auth optimization build");

test("catalog hours require explicit adoption and manual changes clear automatic provenance", async ({ page }) => {
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const expiry = Math.floor(Date.now() / 1000) + 3600;
  const user = {
    id: owner, aud: "authenticated", role: "authenticated", email: "fixture@example.test",
    app_metadata: { provider: "email", providers: ["email"] }, user_metadata: {},
    created_at: new Date().toISOString(),
  };
  const token = encode({ alg: "HS256", typ: "JWT" }) + "." +
    encode({ sub: owner, exp: expiry, aud: "authenticated", role: "authenticated" }) + ".fixture";
  await page.route("https://auth.fixture.example/auth/v1/**", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    if (route.request().url().includes("/token")) return route.fulfill({ headers: cors, json: {
      access_token: token, refresh_token: "fixture-refresh", expires_in: 3600,
      expires_at: expiry, token_type: "bearer", user,
    } });
    if (route.request().url().endsWith("/user")) return route.fulfill({ headers: cors, json: user });
    return route.fulfill({ status: 404, headers: cors, json: {} });
  });
  let unsupported = false;
  const location = candidates[0].location;
  const source = "OSM opening_hours（記載値・未確認） / osm:node/123 / fixture";
  await page.route("**/api/v1/places/opening-hours?**", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    expect(params.get("catalog_id")).toBe(location.catalog_id);
    expect(params.get("day")).toBe(date);
    return route.fulfill({ headers: cors, json: {
      place: { ...location, opening_hours: unsupported ? "Mo-Fr 09:00-17:00; PH off" : "Mo-Fr 09:00-12:00,13:00-17:00" },
      day: date,
      status: unsupported ? "unknown" : "weekly_windows",
      reason: unsupported ? "unsupported_syntax" : "weekly_pattern",
      windows: unsupported ? [] : [{ opens: 540, closes: 720 }, { opens: 780, closes: 1020 }],
      source_label: unsupported ? null : source,
    } });
  });
  await page.route("**/api/v1/trips**", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    expect(route.request().headers().authorization).toBe("Bearer " + token);
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/optimization-entitlement")) return route.fulfill({ headers: cors, json: { tier: "free", max_plans: 1 } });
    if (path.endsWith("/optimization-jobs")) return route.fulfill({ headers: cors, json: null });
    if (path === "/api/v1/trips/" + tripId) return route.fulfill({ headers: cors, json: trip });
    return route.fulfill({ headers: cors, json: [{ id: tripId, owner_id: owner, revision: 1, title: draft.title }] });
  });
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/");
  await page.getByLabel("メールアドレス").fill(user.email);
  await page.getByLabel("パスワード").fill("fixture-password");
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  await page.getByRole("button", { name: "保存済み旅行を取得" }).click();
  await page.getByRole("button", { name: "読み込み", exact: true }).click();
  await page.getByRole("button", { name: "この旅行を開く" }).click();
  const group = page.getByRole("region", { name: "旅程の計算" }).getByRole("group", { name: names[0], exact: true });
  await group.getByLabel("活動の役割").selectOption("lunch");
  await group.getByRole("button", { name: "データ記載の営業時間を取得" }).click();
  await expect(group.getByRole("button", { name: "09:00〜12:00 を入力", exact: true })).toBeVisible();
  await expect(group.getByLabel("営業開始")).toHaveValue("");
  await group.getByRole("button", { name: "13:00〜17:00 を入力", exact: true }).click();
  await expect(group.getByLabel("営業開始")).toHaveValue("13:00");
  await expect(group.getByLabel("営業終了")).toHaveValue("17:00");
  await expect(group.getByLabel("営業時間の確認元")).toHaveValue(source);
  await expect(group.getByLabel("活動の役割")).toHaveValue("lunch");
  await group.getByLabel("営業終了").fill("16:30");
  await expect(group.getByLabel("営業時間の確認元")).toHaveValue("");
  await group.getByLabel("営業時間の確認元").fill("公式確認");
  unsupported = true;
  await group.getByRole("button", { name: "データ記載の営業時間を取得" }).click();
  await expect(group.getByText(/営業時間不明：未記載または対応外/)).toBeVisible();
  await expect(group.getByLabel("営業終了")).toHaveValue("16:30");
  await expect(group.getByLabel("営業時間の確認元")).toHaveValue("公式確認");
});
