import { expect, test } from "@playwright/test";

test("collect candidates, set priorities and invalidate stale input checks", async ({ page }) => {
  // This verifies actual browser interaction; the planning API is intentionally mocked.
  await page.route("**/api/v1/planning/validate", async (route) => {
    const draft = route.request().postDataJSON();
    expect(draft.candidates[0].priority).toBe("must");
    await route.fulfill({ json: {
      status: "needs_input",
      issues: [{ code: "dates_missing", path: "dates", message: "日付を入力してください。" }],
      priority_counts: { must: 1, want: 0, interested: 0 },
      effective_candidates: [],
    }});
  });
  await page.goto("/");
  await page.getByLabel("候補地の名前").fill("テスト美術館");
  await page.getByRole("button", { name: "候補に追加", exact: true }).click();
  const card = page.locator("article").filter({ has: page.getByLabel("候補地", { exact: true }) });
  await card.getByLabel("優先度").selectOption("must");
  await card.getByLabel("希望滞在時間（分）").fill("90");
  await card.locator("summary").click();
  await card.getByLabel("緯度", { exact: true }).fill("35");
  await card.getByLabel("経度", { exact: true }).fill("135");
  await page.getByRole("button", { name: "旅行条件を確認" }).click();
  await expect(page.getByText("日付を入力してください。", { exact: true })).toBeVisible();
  await card.getByLabel("候補地", { exact: true }).fill("別の美術館");
  await expect(card.getByLabel("緯度", { exact: true })).toHaveValue("");
  await expect(card.getByLabel("経度", { exact: true })).toHaveValue("");
  await expect(card.getByLabel("優先度")).toHaveValue("must");
  await expect(page.getByText("日付を入力してください。", { exact: true })).toHaveCount(0);
});

test("travel date extension preserves existing day conditions", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("開始日", { exact: true }).fill("2027-04-01");
  await page.getByLabel("終了日", { exact: true }).fill("2027-04-02");
  await page.getByLabel("活動開始", { exact: true }).first().fill("10:30");
  await page.getByLabel("移動時間の上限（分）").first().fill("90");
  await page.getByLabel("終了日", { exact: true }).fill("2027-04-03");
  await expect(page.getByLabel("活動開始", { exact: true })).toHaveCount(3);
  await expect(page.getByLabel("活動開始", { exact: true }).first()).toHaveValue("10:30");
  await expect(page.getByLabel("移動時間の上限（分）").first()).toHaveValue("90");
  if (process.env.NEXT_PUBLIC_SUPABASE_URL && process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) {
    await expect(page.getByRole("button", { name: "ログイン", exact: true })).toBeVisible();
  } else {
    await expect(page.getByText("認証・保存サービスは未設定です。", { exact: false })).toBeVisible();
  }
});
