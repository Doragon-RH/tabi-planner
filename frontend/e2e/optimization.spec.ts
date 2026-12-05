import { expect, test } from "@playwright/test";

const owner = "11111111-1111-4111-8111-111111111111";
const tripId = "22222222-2222-4222-8222-222222222222";
const jobId = "33333333-3333-4333-8333-333333333333";
const date = "2027-04-01";
const names = ["昼食店", "観光施設", "夕食店", "任意施設"];
const roles = ["lunch", "sightseeing", "dinner", "sightseeing"];
const candidates = names.map((name, i) => ({
  id: "44444444-4444-4444-8444-" + String(i + 1).padStart(12, "0"),
  location: { name, latitude: 35 + i * 0.01, longitude: 135, catalog_id: null },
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
const queued = { id: jobId, trip_id: tripId, revision: 1, state: "queued", result: null };
const completed = {
  ...queued, state: "completed",
  result: { status: "feasible", plans: [{
    visits: candidates.slice(0, 3).map((c, i) => ({
      candidate_id: c.id, day: date, arrival: ["11:00", "14:00", "18:00"][i],
      departure: ["11:30", "14:30", "18:30"][i],
    })),
    excluded: [{ candidate_id: candidates[3].id, reason: null }],
    travel_legs: [
      { origin: depot.name, destination: names[0], depart: "09:00:00", arrive: "09:05:00" },
      { origin: names[0], destination: names[1], depart: "11:30:00", arrive: "11:35:00" },
      { origin: names[1], destination: names[2], depart: "14:30:00", arrive: "14:35:00" },
      { origin: names[2], destination: depot.name, depart: "18:30:00", arrive: "18:35:00" },
    ].map((leg, i) => ({
      day: date, origin: leg.origin, destination: leg.destination,
      depart_at: date + "T" + leg.depart + "+09:00",
      arrive_at: date + "T" + leg.arrive + "+09:00",
      duration_seconds: 300, distance_meters: i === 3 ? null : 2500,
      geometry: i === 0 ? { paths: [{ mode: "CAR", coordinates: [[135, 35], [135.001, 35.002]] }] } : null,
    })),
  }], detail: null },
};
const cors = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, PATCH, DELETE, OPTIONS",
  "access-control-allow-headers": "*",
};

const preview = process.env.NEXT_PUBLIC_PREVIEW_OPTIMIZATION === "1";
const production = process.env.NEXT_PUBLIC_PRODUCTION_OPTIMIZATION === "1";
const hosted = preview || production;
test.skip(process.env.NEXT_PUBLIC_LOCAL_OPTIMIZATION !== "1" && !hosted, "Dedicated mock-auth optimization build");

for (const scenario of (hosted ? ["single", "transit"] : ["single", "transit", "paid", "fixed", "undecided", "catalog"])) {
const paid = scenario === "paid";
const transit = scenario === "transit";
const multi = scenario !== "single" && !paid && !transit;
const catalog = scenario === "catalog";
const undecided = scenario === "undecided" || catalog;
test(`saved ${scenario} trip can generate and recover a plan without showing stale results`, async ({ page }) => {
  const next = "2027-04-02";
  const saved = multi ? { ...trip, draft: { ...draft, date_end: next, days: [
    { ...draft.days[0], overnight: undecided ? { mode: "undecided", location: null } : { mode: "booked", location: depot } },
    { ...draft.days[0], date: next },
  ] } } : transit ? { ...trip, draft: { ...draft, transport: "public_transport" } } : trip;
  // Browser/API contract test only; no real Auth service, database, route engine or solver.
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
  const hotel = { catalog_id: "osm:node/123", name: "検索宿泊施設", latitude: 35.15, longitude: 135,
    region: draft.region, source: "osm", dataset_version: "fixture", license: "test-only", is_lodging: true };
  let searchFailed = false;
  await page.route("**/api/v1/places/lodging?**", async (route) => {
    if (searchFailed) return route.fulfill({ status: 503, headers: cors, json: {} });
    return route.fulfill({ headers: cors, json: { places: [hotel] } });
  });
  const requested = paid ? 3 : 1;
  const job = { ...queued, requested_plans: requested };
  const secondPlan = { ...completed.result.plans[0], visits: [
    ...completed.result.plans[0].visits.slice(0, 2),
    { candidate_id: candidates[3].id, day: date, arrival: "16:00", departure: "16:30" },
    completed.result.plans[0].visits[2],
  ], excluded: [], travel_legs: null };
  const transitPlan = { ...completed.result.plans[0], travel_legs: completed.result.plans[0].travel_legs.map((leg, i) => ({ ...leg,
    geometry: i === 0 ? { paths: [
      { mode: "BUS", coordinates: [[135, 35], [135.001, 35.002]] },
      { mode: "RAIL", coordinates: [[135.001, 35.002], [135.003, 35.004]] },
    ] } : null,
    transit_details: i === 0 ? { transfers: 1, segments: [
      { mode: "BUS", origin: "検証停留所A", destination: "検証停留所B", depart_at: date + "T09:01:00+09:00", arrive_at: date + "T09:02:00+09:00", route_name: "検証バス路線", headsign: "検証駅", stay_on_board: false },
      { mode: "RAIL", origin: "検証停留所B", destination: "検証駅", depart_at: date + "T09:03:00+09:00", arrive_at: leg.arrive_at, route_name: "検証鉄道路線", headsign: null, stay_on_board: false },
    ] } : null,
  })) };
  const finished = paid ? { ...completed, requested_plans: requested, result: {
    ...completed.result, plans: [...completed.result.plans, secondPlan], alternative_search: "incomplete",
  } } : transit ? { ...completed, requested_plans: 1, result: { ...completed.result, plans: [transitPlan] } } : { ...completed, requested_plans: 1 };
  let submitted = false;
  let polls = 0;
  let revision = 1;
  let currentDraft = saved.draft;
  let returnStaleOnce = false;
  let newSubmitted = false;
  let patches = 0;
  let deleted = false;
  const nextJob = { ...queued, id: "55555555-5555-4555-8555-555555555555", revision: 2, requested_plans: 1 };
  await page.route("**/api/v1/trips**", async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    expect(req.headers().authorization).toBe("Bearer " + token);
    if (hosted) expect(new URL(req.url()).origin).toBe("https://api.fixture.example");
    const path = new URL(req.url()).pathname;
    if (path.endsWith("/optimization-entitlement")) return route.fulfill({ headers: cors, json: { tier: paid ? "paid" : "free", max_plans: requested } });
    if (path.endsWith("/optimization-jobs")) {
      if (revision === 2) {
        if (req.method() === "POST") {
          const body = req.postDataJSON();
          expect(body.revision).toBe(2);
          expect(body.requested_plans).toBe(1);
          expect(body.windows.map((w: { candidate_id: string }) => w.candidate_id)).toEqual(candidates.map(c => c.id));
          newSubmitted = true;
          return route.fulfill({ status: 202, headers: cors, json: nextJob });
        }
        if (returnStaleOnce) {
          returnStaleOnce = false;
          return route.fulfill({ headers: cors, json: finished });
        }
        return route.fulfill({ headers: cors, json: newSubmitted ? { ...nextJob, state: "completed", result: { status: "feasible", plans: [secondPlan], detail: null } } : null });
      }
      if (req.method() === "POST") {
        const body = req.postDataJSON();
        expect(body.revision).toBe(1);
        expect(body.requested_plans).toBe(requested);
        expect(body.lodging_options).toHaveLength(undecided ? 1 : 0);
        if (undecided) {
          expect(body.lodging_options[0].day).toBe(date);
          expect(body.lodging_options[0].location.name).toBe(catalog ? hotel.name : "宿泊エリアA");
          if (catalog) {
            expect(body.lodging_options[0].location.catalog_id).toBe(hotel.catalog_id);
            expect(body.lodging_options[0].source).toContain("osm:node/123");
          }
        }
        expect(body.windows.map((w: { kind: string }) => w.kind)).toEqual(multi ? ["lunch", "lunch", "sightseeing", "dinner", "dinner", "sightseeing"] : roles);
        if (multi) expect(body.windows.filter((w: { day: string }) => w.day === next)).toHaveLength(2);
        expect(body.windows[0].score).toBe(0);
        expect(body.windows[multi ? 2 : 1].score).toBe(8);
        submitted = true;
        return route.fulfill({ status: 202, headers: cors, json: job });
      }
      return route.fulfill({ headers: cors, json: !submitted ? null : (++polls < 2 ? { ...job, state: "running" } : multi ? { ...job, state: "completed", result: { status: "infeasible", plans: [], detail: null } } : finished) });
    }
    if (path === "/api/v1/trips/" + tripId) {
      if (req.method() === "DELETE") {
        expect(new URL(req.url()).searchParams.get("revision")).toBe(String(revision));
        deleted = true;
        if (scenario === "single") return route.fulfill({ status: 503, headers: cors, json: { detail: "Trip deleted; local job cleanup failed" } });
        return route.fulfill({ status: 204, headers: cors });
      }
      if (req.method() === "PATCH") {
        const body = req.postDataJSON();
        expect(scenario).toBe("single");
        expect(body.revision).toBe(1);
        expect(body.draft.candidates).toHaveLength(4);
        expect(body.draft.candidates[3].priority).toBe("must");
        patches++;
        if (patches === 1) return route.fulfill({ status: 409, headers: cors, json: {} });
        revision = 2;
        currentDraft = body.draft;
        returnStaleOnce = true;
      }
      return route.fulfill({ headers: cors, json: { ...saved, revision, draft: currentDraft } });
    }
    return route.fulfill({ headers: cors, json: deleted ? [] : [{ id: tripId, owner_id: owner, revision, title: draft.title }] });
  });
  await page.route("https://tiles.openfreemap.org/styles/liberty", (route) => route.fulfill({
    json: { version: 8, sources: {}, layers: [{ id: "background", type: "background", paint: { "background-color": "#e2e8f0" } }] },
    headers: cors,
  }));
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/");
  await page.getByLabel("メールアドレス").fill(user.email);
  await page.getByLabel("パスワード").fill("fixture-password");
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  const openSaved = async () => {
    await page.getByRole("button", { name: "保存済み旅行を取得" }).click();
    await page.getByRole("button", { name: "読み込み", exact: true }).click();
    await page.getByRole("button", { name: "この旅行を開く" }).click();
  };
  await openSaved();
  const section = page.getByRole("region", { name: "旅程の計算" });
  await expect(section.getByRole("heading", { name: production ? "旅程を計算する" : preview ? "旅程を計算する（検証環境）" : "旅程を計算する（開発用）" })).toBeVisible();
  if (transit) await expect(section.getByText(production ? /公共交通（時刻表）/ : preview ? /公共交通（時刻表・検証環境）/ : /公共交通（時刻表・開発検証用）/)).toBeVisible();
  if (undecided) {
    const options = section.getByRole("region", { name: "未予約の宿泊候補" });
    if (catalog) {
      const query = options.getByLabel("宿泊施設検索キーワード");
      await query.fill("検索");
      await query.press("Enter");
      await options.getByRole("button", { name: "宿泊候補に追加" }).click();
      await expect(options.getByRole("button", { name: "追加済み" })).toBeDisabled();
      await expect(options.getByLabel("宿泊候補 1", { exact: true })).toHaveValue(hotel.name);
      await expect(options.getByLabel("宿泊候補の確認元")).toHaveValue("osm:node/123 / osm / fixture / test-only");
      searchFailed = true;
      await query.fill("失敗");
      await options.getByRole("button", { name: "宿泊施設検索", exact: true }).click();
      await expect(options.getByText("宿泊施設データが未設定です。手動登録をご利用ください。")).toBeVisible();
      await expect(options.getByLabel("宿泊候補 1", { exact: true })).toHaveValue(hotel.name);
    } else {
    await options.getByLabel("宿泊候補 1", { exact: true }).fill("宿泊エリアA");
    await options.getByText("位置情報（経路計算の検証用・後から入力可能）", { exact: true }).click();
    await options.getByLabel("緯度", { exact: true }).fill("35.1");
    await options.getByLabel("経度", { exact: true }).fill("135");
    await options.getByLabel("宿泊候補の確認元").fill("fixture");
    }
  }
  for (let i = 0; i < names.length; i++) {
    const group = section.getByRole("group", { name: names[i], exact: true });
    await group.getByLabel("活動の役割").selectOption(roles[i]);
    await group.getByLabel("営業開始").fill("09:00");
    await group.getByLabel("営業終了").fill("20:00");
    await group.getByLabel("営業時間の確認元").fill("fixture");
    if (roles[i] === "sightseeing") await group.getByLabel("評価スコア").fill("8");
    if (multi && (roles[i] === "lunch" || roles[i] === "dinner")) {
      await group.getByRole("button", { name: "営業区間を追加" }).click();
      await group.getByLabel("訪問可能日").last().selectOption(next);
      await group.getByLabel("活動の役割").last().selectOption(roles[i]);
      await group.getByLabel("営業開始").last().fill("09:00");
      await group.getByLabel("営業終了").last().fill("20:00");
      await group.getByLabel("営業時間の確認元").last().fill("fixture");
    }
  }
  if (paid) await section.getByLabel("生成するプラン数").selectOption("3");
  else await expect(section.getByLabel("生成するプラン数")).toHaveCount(0);
  await section.getByRole("button", { name: "最適化を開始" }).click();
  await expect(section.getByText("計算完了", { exact: true })).toBeVisible();
  if (multi) await expect(section.getByText(/計算モデルの範囲では実行可能な旅程がない/)).toBeVisible();
  else await expect(section.getByRole("heading", { name: "旅行プラン", exact: true })).toBeVisible();
  if (!multi) {
    await expect(section.getByText("具体的な除外理由は未確定")).toBeVisible();
    await expect(section.getByText("移動合計 約20分", { exact: true })).toBeVisible();
    await expect(section.getByText(/移動距離不明/)).toBeVisible();
    if (scenario === "single" || transit) {
      const map = section.getByRole("region", { name: "旅程の経路地図" });
      await expect(map.getByText("経路形状あり 1区間 ／ 未取得 3区間", { exact: true })).toBeVisible();
      await expect(map.getByLabel("計算済み経路の地図")).toHaveCount(0);
      await map.getByRole("button", { name: "旅程の地図を表示" }).click();
      await expect(map.getByText("旅程の地図を読み込みました。", { exact: true })).toBeVisible({ timeout: 20000 });
      await expect(map.getByLabel("計算済み経路の地図").locator(".maplibregl-canvas")).toBeVisible();
      await map.getByRole("button", { name: "旅程の地図を閉じる" }).click();
      await expect(map.getByLabel("計算済み経路の地図")).toHaveCount(0);
    }
    if (transit) {
      await expect(section.getByText(/公共交通・徒歩の時刻表による見積もり/)).toBeVisible();
      await expect(section.getByText("乗換 1回", { exact: true })).toBeVisible();
      await expect(section.getByText("鉄道 · 検証鉄道路線", { exact: true })).toBeVisible();
      await expect(section.getByText("09:03 検証停留所B → 09:05 検証駅", { exact: true })).toBeVisible();
      await expect(section.getByText("路線・停留所の詳細は未取得")).toHaveCount(3);
    }
  }
  if (paid) {
    await expect(section.getByText("取得したプラン：2 / 3案")).toBeVisible();
    await expect(section.getByText(/追加案の探索または経路確認が完了しませんでした/)).toBeVisible();
    await section.getByRole("button", { name: /プラン 2/ }).click();
    await expect(section.getByText("任意施設", { exact: true })).toBeVisible();
  }
  await page.getByLabel("候補地", { exact: true }).first().fill("変更後の候補");
  await expect(page.getByText("旅行条件が変更されたため、以前の計算結果は表示しません。再保存してください。")).toBeVisible();
  await expect(section).toHaveCount(0);
  await openSaved();
  await expect(section.getByText("計算完了", { exact: true })).toBeVisible();
  if (multi) await expect(section.getByText(/計算モデルの範囲では実行可能な旅程がない/)).toBeVisible();
  else await expect(section.getByRole("heading", { name: "旅行プラン", exact: true })).toBeVisible();

  if (scenario === "single") {
    const candidate = page.locator("#candidate-" + candidates[3].id);
    const priority = candidate.getByLabel("優先度");
    await section.getByRole("button", { name: "条件を変更して再計画する" }).click();
    await priority.selectOption("must");
    await expect(section).toHaveCount(0);
    await expect(candidate.getByLabel("候補地", { exact: true })).toHaveValue(names[3]);
    await page.getByRole("button", { name: "旅行を保存", exact: true }).click();
    await expect(page.getByText("保存済みの旅行が更新された可能性があります。再取得して確認してください。")).toBeVisible();
    await expect(priority).toHaveValue("must");
    await expect(section).toHaveCount(0);

    await openSaved();
    await expect(section.getByRole("heading", { name: "旅行プラン", exact: true })).toBeVisible();
    await priority.selectOption("must");
    await page.getByRole("button", { name: "旅行を保存", exact: true }).click();
    await expect(section.getByRole("alert")).toHaveText("計算結果が現在の旅行と一致しません。");
    await expect(section.getByRole("heading", { name: "旅行プラン", exact: true })).toHaveCount(0);
    await section.getByRole("button", { name: "計算状態を更新" }).click();
    await expect(section.getByRole("button", { name: "最適化を開始" })).toBeVisible();
    for (let i = 0; i < names.length; i++) {
      const group = section.getByRole("group", { name: names[i], exact: true });
      await group.getByLabel("活動の役割").selectOption(roles[i]);
      await group.getByLabel("営業開始").fill("09:00");
      await group.getByLabel("営業終了").fill("20:00");
      await group.getByLabel("営業時間の確認元").fill("fixture");
      if (roles[i] === "sightseeing") await group.getByLabel("評価スコア").fill("8");
    }
    await section.getByRole("button", { name: "最適化を開始" }).click();
    await expect(section.getByRole("heading", { name: "旅行プラン", exact: true })).toBeVisible();
    await expect(section.getByText("除外候補なし", { exact: true })).toBeVisible();
    await expect(section.getByText("任意施設", { exact: true })).toBeVisible();
    await expect(priority).toHaveValue("must");
    await expect(page.getByLabel("候補地", { exact: true })).toHaveCount(4);
    expect(patches).toBe(2);
    expect(newSubmitted).toBe(true);
  }

  if (scenario === "single" || transit) {
    await page.getByRole("button", { name: "保存済み旅行を取得" }).click();
    await page.locator("#my-trips").getByRole("button", { name: "削除", exact: true }).click();
    const message = scenario === "single"
      ? "保存済み旅行は削除されましたが、計算データの削除に失敗しました。開発環境の管理者に確認してください。"
      : "保存済み旅行を削除しました。現在の入力は残っています。";
    await expect(page.getByText(message, { exact: true })).toBeVisible();
    await expect(section).toHaveCount(0);
    await expect(page.getByRole("button", { name: "読み込み", exact: true })).toHaveCount(0);
    await expect(page.getByLabel("候補地", { exact: true })).toHaveCount(4);
    expect(deleted).toBe(true);
  }
});

}
