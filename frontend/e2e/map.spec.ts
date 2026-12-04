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
