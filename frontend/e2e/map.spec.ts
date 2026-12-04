import { expect, test } from "@playwright/test";

test("map renders a test-only style and a manually chosen location can be added", async ({ page }) => {
  await page.route("https://tiles.openfreemap.org/styles/liberty", (route) => route.fulfill({
    json: { version: 8, sources: {}, layers: [{ id: "background", type: "background", paint: { "background-color": "#e2e8f0" } }] },
    headers: { "access-control-allow-origin": "*" },
  }));
  await page.goto("/");
  await page.getByRole("button", { name: "地図を表示", exact: true }).click();
  await expect(page.getByText("地図を読み込みました。", { exact: true })).toBeVisible({ timeout: 20000 });
  await page.getByRole("button", { name: "地図から地点を選ぶ" }).click();
  await page.locator(".maplibregl-canvas").click({ position: { x: 170, y: 140 } });
  await page.getByLabel("地図で選んだ地点の名前").fill("手動ピン");
  await page.getByRole("button", { name: "選択地点を候補に追加" }).click();
  await expect(page.getByLabel("候補地", { exact: true })).toHaveValue("手動ピン");
  await expect(page.getByText("位置確定 1件 ／ 未表示 0件。", { exact: false })).toBeVisible();
});


test("coincident candidates stay editable and survive unavailable map data", async ({ page }) => {
  await page.route("https://tiles.openfreemap.org/styles/liberty", (route) =>
    route.fulfill({ status: 503, body: "test map unavailable", headers: { "access-control-allow-origin": "*" } }));
  await page.goto("/");
  for (const name of ["同じ座標A", "同じ座標B"]) {
    await page.getByLabel("候補地の名前").fill(name);
    await page.getByRole("button", { name: "候補に追加", exact: true }).click();
  }
  const cards = page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) });
  await expect(cards).toHaveCount(2);
  await expect(page.getByText(/位置情報未確定：候補は保持/)).toHaveCount(2);
  await expect(page.getByText(/位置確定 0件 ／ 未表示 2件/)).toBeVisible();
  await cards.first().getByLabel("優先度").selectOption("must");
  await cards.first().getByLabel("希望滞在時間（分）").fill("85");
  for (let index = 0; index < 2; index++) {
    const card = cards.nth(index);
    await card.locator("summary").click();
    await card.getByLabel("緯度", { exact: true }).fill("35");
    await card.getByLabel("経度", { exact: true }).fill("135");
  }
  await expect(page.getByText(/現在の計算モデルでは別々に計算できない/)).toBeVisible();
  await expect(page.getByText("同じ座標の候補があります。別施設の可能性もあるため確認してください。", { exact: true })).toHaveCount(2);
  await expect(page.getByText(/位置確定 2件 ／ 未表示 0件/)).toBeVisible();

  await page.getByRole("button", { name: "地図を表示", exact: true }).click();
  await expect(page.getByText(/地図の一部を取得できませんでした|地図を表示できません/)).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("link", { name: /OpenStreetMap contributors/ })).toBeVisible();
  await expect(cards.first().getByLabel("候補地", { exact: true })).toHaveValue("同じ座標A");
  await expect(cards.first().getByLabel("優先度")).toHaveValue("must");
  await expect(cards.first().getByLabel("希望滞在時間（分）")).toHaveValue("85");
  await expect(cards.nth(1).getByLabel("候補地", { exact: true })).toHaveValue("同じ座標B");
  await page.getByRole("button", { name: "地図を閉じる", exact: true }).click();
  await cards.nth(1).getByLabel("経度", { exact: true }).fill("135.1");
  await expect(page.getByText(/現在の計算モデルでは別々に計算できない/)).toHaveCount(0);
  await expect(cards).toHaveCount(2);
});
