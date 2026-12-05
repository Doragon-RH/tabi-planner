import { expect, test } from "@playwright/test";

test("static hosted build has the expected release UI and local map assets", async ({ page }) => {
  test.skip(process.env.TABI_STATIC_EXPORT !== "1", "Dedicated hosted static build");
  await page.goto("/");
  await expect(page.getByText("開発者向け API疎通確認")).toHaveCount(0);
  await expect(page.getByText("開発版", { exact: true })).toHaveCount(0);
  await expect(page.getByText("検証版", { exact: true })).toHaveCount(
    process.env.TABI_HOSTED_BUILD === "preview" ? 1 : 0,
  );
  const worker = await page.request.get("/maplibre/maplibre-gl-worker.mjs");
  expect(worker.status()).toBe(200);
  expect((await worker.body()).length).toBeGreaterThan(0);
});
