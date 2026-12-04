# 認証付き旅行保存API

SupabaseプロジェクトURLとpublishable keyをバックエンド環境変数 SUPABASE_URL / SUPABASE_PUBLISHABLE_KEY に設定する。実DBはCLIで作成・検証するまでは接続しない。

Authorization: Bearer <user access token> を使う。
- GET /api/v1/account/me
- POST /api/v1/trips (TripDraft)
- GET /api/v1/trips/{id}
- PATCH /api/v1/trips/{id} ({revision, draft})
- DELETE /api/v1/trips/{id}?revision=1

入力の所有者IDを信頼せず、Authによる本人確認とPostgRESTのRLSを使う。更新・削除の競合は409、取得できない旅行は404、認証失敗は401、サービス障害は503。
現段階の試験はAuth・PostgRESTのモック。RLS実DB試験、CLIマイグレーション、ログイン画面・旅行一覧は未対応。
