import { expect, test } from "@playwright/test";

const enabled = process.env.NEXT_PUBLIC_LOCAL_RECOMMENDATIONS === "1";

test("disabled recommendation UI leaves manual planning available", async ({ page }) => {
  test.skip(enabled, "Local recommendation build");
  let calls = 0;
  await page.route("**/api/v1/places/recommend", async (route) => {
    calls++;
    await route.abort();
  });
  await page.goto("/");
  await page.getByLabel("行きたい地域（任意）").fill("検証市");
  await page.getByLabel("興味・好み（任意）").fill("美術館");
  await expect(page.getByRole("region", { name: "AIによる訪問先の提案" })).toHaveCount(0);
  await expect(page.getByLabel("候補地の名前")).toBeVisible();
  expect(calls).toBe(0);
});

test("AI candidates are explicit, scoped to the current preferences, and excluded once added", async ({ page }) => {
  test.skip(!enabled, "Requires explicitly enabled local recommendations");
  const place = {
    catalog_id: "osm:node/321", name: "検証美術館", latitude: 35, longitude: 135,
    region: "検証市", category: "museum", source: "osm", dataset_version: "fixture",
    license: "test-only", opening_hours: null, reason: "入力文との語句一致（カテゴリ関連語）を含むAI選択候補。登録カテゴリ：博物館・美術館",
  };
  const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*",
    "access-control-allow-methods": "POST, OPTIONS" };
  let calls = 0;
  await page.route("**/api/v1/places/recommend", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    const body = route.request().postDataJSON();
    calls++;
    expect(body.region).toBe("検証市");
    expect(body.excluded_ids).toEqual(calls === 1 ? [] : [place.catalog_id]);
    return route.fulfill({ headers: cors, json: { suggestions: calls === 1 ? [place] : [] } });
  });
  await page.goto("/");
  await page.getByLabel("行きたい地域（任意）").fill("検証市");
  await page.getByLabel("興味・好み（任意）").fill("美術館");
  const area = page.getByRole("region", { name: "AIによる訪問先の提案" });
  await area.getByRole("button", { name: "AIに候補を提案してもらう" }).click();
  await expect(area.getByText(/推薦根拠：入力文との語句一致/)).toBeVisible();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveCount(0);
  await area.getByRole("button", { name: "候補に追加" }).click();
  await expect(area.getByRole("button", { name: "追加済み" })).toBeDisabled();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveValue(place.name);
  await page.getByLabel("興味・好み（任意）").fill("自然");
  await expect(area.getByText(place.name, { exact: true })).toHaveCount(0);
  await area.getByRole("button", { name: "AIに候補を提案してもらう" }).click();
  await expect(area.getByText(/該当する候補がありませんでした/)).toBeVisible();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveValue(place.name);
});
