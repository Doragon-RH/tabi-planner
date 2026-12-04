import { expect, test } from "@playwright/test";

test("search provenance, duplicate prevention and failed searches preserve the draft", async ({ page }) => {
  let fail = false;
  const place = {
    catalog_id: "osm:node/123", name: "検証用施設", latitude: 35, longitude: 135,
    category: "museum", region: "検証市", source: "osm", dataset_version: "fixture",
    license: "test-only", opening_hours: "Mo-Fr 09:00-17:00",
    source_url: "https://www.openstreetmap.org/node/123",
  };
  await page.route("**/api/v1/places/search**", (route) => route.fulfill({
    status: fail ? 503 : 200,
    json: fail ? { detail: "fixture unavailable" } : { places: [place] },
    headers: { "access-control-allow-origin": "*" },
  }));
  await page.goto("/");
  await page.getByLabel("施設検索キーワード").fill("検証");
  await page.getByRole("button", { name: "検索", exact: true }).click();
  await expect(page.getByText("データ記載の営業時間（未確認）: Mo-Fr 09:00-17:00")).toBeVisible();
  await expect(page.getByRole("link", { name: "元データ" })).toHaveAttribute("href", place.source_url);
  const result = page.locator("article").filter({ hasText: "データ記載の営業時間（未確認）" });
  await result.getByRole("button", { name: "候補に追加" }).click();
  await expect(result.getByRole("button", { name: "追加済み" })).toBeDisabled();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveCount(1);
  await page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) }).getByLabel("優先度").selectOption("want");
  await page.getByLabel("希望滞在時間（分）").fill("75");
  fail = true;
  await page.getByLabel("施設検索キーワード").fill("別の検索");
  await page.getByRole("button", { name: "検索", exact: true }).click();
  await expect(page.getByText("施設データはまだ準備されていません。手動登録をご利用ください。")).toBeVisible();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveValue(place.name);
  await expect(page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) }).getByLabel("優先度")).toHaveValue("want");
  await expect(page.getByLabel("希望滞在時間（分）")).toHaveValue("75");
});
