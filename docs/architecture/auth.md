# 認証境界（初期実装）

FastAPIから設定済みSupabase Authの /auth/v1/user に利用者のアクセストークンとpublishable keyを送って本人確認する。自作JWTデコードやuser_metadataで認可しない。
認証失敗と認証サービスの障害を区別する。非匿名の認証済み利用者のみ許可する初期方針。
今後、認証依存関係を旅行APIに接続し、ユーザーIDと旅行所有者の照合、RLSを組み合わせる。
ログインUI、実プロジェクトでのJWT・認証の統合テストは未実施。秘密キーは使わない。
参考: https://supabase.com/docs/guides/auth/jwts
