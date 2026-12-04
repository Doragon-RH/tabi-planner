import { expect, test } from "@playwright/test";

test("meal suggestions preserve the original requested restaurant and remain optional", async ({ page }) => {
  let fail = false;
  const hotel = { catalog_id: "osm:node/123", name: "提案飲食店", latitude: 35.15, longitude: 135,
    region: "検証地域", category: "restaurant", source: "osm", dataset_version: "fixture",
    license: "test-only", is_lodging: false, opening_hours: null };
  const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*",
    "access-control-allow-methods": "POST, OPTIONS" };
  await page.route("**/api/v1/places/meal-suggestions", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    expect(route.request().postDataJSON().region).toBe("検証地域");
    return route.fulfill({ status: fail ? 503 : 200, headers: cors,
      json: fail ? {} : { suggestions: [{ place: hotel, straight_line_km: 1.2 }] } });
  });
  await page.goto("/");
  await page.getByLabel("行きたい地域（任意）").fill("検証地域");
  await page.getByLabel("候補地の名前").fill("希望飲食店");
  await page.getByRole("button", { name: "候補に追加", exact: true }).click();
  const original = page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) }).first();
  await original.getByLabel("優先度").selectOption("must");
  await page.getByLabel("旅程に合った食事場所も提案してほしい").check();
  const area = page.getByRole("region", { name: "食事候補の提案" });
  await area.getByRole("button", { name: "食事候補を提案" }).click();
  await expect(area.getByText("営業時間不明")).toBeVisible();
  await area.getByRole("button", { name: "食事候補に追加" }).click();
  await expect(area.getByRole("button", { name: "追加済み" })).toBeDisabled();
  const candidates = page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) });
  await expect(candidates).toHaveCount(2);
  await expect(candidates.first().getByLabel("優先度")).toHaveValue("must");
  await expect(candidates.last().getByLabel("優先度")).toHaveValue("interested");
  await expect(candidates.last().getByText("飲食店 · 食事提案")).toBeVisible();
  fail = true;
  await area.getByRole("button", { name: "食事候補を提案" }).click();
  await expect(area.getByText("施設データが未設定です。食事候補を手動登録してください。")).toBeVisible();
  await expect(candidates).toHaveCount(2);
});
