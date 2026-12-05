import { expect, test } from "@playwright/test";

const enabled = process.env.NEXT_PUBLIC_ACCOUNT_ENROLLMENT === "1";
test("account creation is opt-in", async ({ page }) => {
  test.skip(enabled, "Dedicated account enrollment build");
  await page.goto("/");
  await expect(page.getByRole("button", { name: "新規登録", exact: true })).toHaveCount(0);
});

for (const mode of ["signup", "reset"] as const) {
  test(`email-code ${mode} uses an isolated session and returns to login`, async ({ page }) => {
    test.skip(!enabled, "Dedicated account enrollment build");
    const user = {
      id: "11111111-1111-4111-8111-111111111111", aud: "authenticated", role: "authenticated",
      email: "fixture@example.test", app_metadata: {}, user_metadata: {}, created_at: new Date().toISOString(),
    };
    const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
    const expiry = Math.floor(Date.now() / 1000) + 3600;
    const token = encode({ alg: "HS256", typ: "JWT" }) + "." +
      encode({ sub: user.id, exp: expiry, aud: "authenticated", role: "authenticated" }) + ".fixture";
    const cors = { "access-control-allow-origin": "*", "access-control-allow-methods": "*", "access-control-allow-headers": "*" };
    const calls: string[] = [];
    let verifyAttempts = 0;
    await page.route("https://auth.fixture.example/auth/v1/**", async route => {
      const req = route.request();
      if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
      const path = new URL(req.url()).pathname.split("/").at(-1)!;
      calls.push(path);
      if (path === "signup" || path === "recover") {
        expect(req.postDataJSON().email).toBe(user.email);
        return route.fulfill({ headers: cors, json: path === "signup" ? user : {} });
      }
      if (path === "verify") {
        expect(req.postDataJSON().type).toBe(mode === "signup" ? "email" : "recovery");
        if (++verifyAttempts === 1) return route.fulfill({ status: 400, headers: cors, json: { code: "otp_expired", message: "fixture" } });
        expect(req.postDataJSON().token).toBe("123456");
        return route.fulfill({ headers: cors, json: {
          access_token: token, refresh_token: "fixture-refresh", expires_in: 3600,
          expires_at: expiry, token_type: "bearer", user,
        } });
      }
      if (path === "user" && req.method() === "PUT") {
        expect(req.headers().authorization).toBe("Bearer " + token);
        expect(req.postDataJSON().password).toBe("fixture-password-12");
        return route.fulfill({ headers: cors, json: user });
      }
      if (path === "logout") return route.fulfill({ status: 204, headers: cors });
      return route.fulfill({ status: 404, headers: cors, json: {} });
    });
    await page.goto("/");
    await page.getByRole("button", { name: mode === "signup" ? "新規登録" : "パスワードを忘れた場合", exact: true }).click();
    await page.getByLabel("メールアドレス").fill(user.email);
    if (mode === "signup") await page.getByLabel("新しいパスワード").fill("fixture-password-12");
    await page.getByRole("button", { name: "確認コードを送信" }).click();
    for (const code of ["000000", "123456"]) {
      await page.getByLabel("メール確認コード").fill(code);
      if (mode === "reset") await page.getByLabel("新しいパスワード").fill("fixture-password-12");
      await page.getByRole("button", { name: mode === "signup" ? "メールを確認" : "パスワードを更新", exact: true }).click();
      if (code === "000000") await expect(page.getByText("確認コードを確認できませんでした。", { exact: false })).toBeVisible();
    }
    await expect(page.getByText(mode === "signup" ? "メール確認が完了しました。" : "パスワードを更新しました。", { exact: false })).toBeVisible();
    expect(calls).toContain(mode === "signup" ? "signup" : "recover");
    expect(calls).toContain("logout");
    if (mode === "reset") expect(calls).toContain("user");
    await expect(page.getByRole("button", { name: "旅行を保存", exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "ログイン画面に戻る" }).click();
    await expect(page.getByRole("button", { name: "ログイン", exact: true })).toBeVisible();
  });
}
