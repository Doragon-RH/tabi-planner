# 利用者によるアカウント登録・再設定の準備

初期公開のため、既存の検証アカウントのログインに加えてメール確認コードによる新規登録とパスワード再設定を実装する。NEXT_PUBLIC_ACCOUNT_ENROLLMENT=1 の明示設定時だけ表示し、既定は無効。公開設定検査は各環境のauth_email_reviewed=trueを要求する。

Supabase AuthでConfirm emailを有効化し、6桁OTPの有効期間と送信/検証回数の制限、SMTP、迷惑登録への対策、利用規約・プライバシー、Site URLを確認する。infrastructure/auth/confirmation.html と recovery.html を対応メールテンプレートのひな形とする。確認リンクやトークンをブラウザURLに入れず、同じ画面でコードを入力する。設定変更や実メール配信は今回行っていない。

フロントエンドは公開用キーのみを使用。新規登録/リカバリー専用の一時クライアントはpersistSession=false・autoRefreshToken=false・detectSessionInUrl=falseとし、通常の旅行クライアントのセッションとは分離する。リカバリーではコード確認後にパスワードを変更し、変更成功時はglobal signOutを要求してログイン画面に戻る（既発行JWTが直ちに全失効する保証ではない）。登録と再設定のメール送信応答はアカウント存在を表示しない。HTML入力検査とは別に、サーバー側のメール確認・パスワード方針・rate limitが必須。

CIは模擬Authで成功・誤コード・再設定・セッション分離を検証する。本番のSMTPやメール受信、Supabaseの実設定・利用者への提供は未検証。公開前にテスト用環境で実メールフロー、Bot対策、復旧手順を確認してから有効にする。

公式: https://supabase.com/docs/guides/auth/passwords 、https://supabase.com/docs/reference/javascript/auth-verifyotp 、https://supabase.com/docs/guides/auth/auth-email-templates
