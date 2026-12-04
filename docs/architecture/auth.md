# 認証境界（初期実装）

FastAPIから設定済みSupabase Authの /auth/v1/user に利用者のアクセストークンとpublishable keyを送って本人確認する。自作JWTデコードやuser_metadataで認可しない。
認証失敗と認証サービスの障害を区別する。非匿名の認証済み利用者のみ許可する初期方針。
今後、認証依存関係を旅行APIに接続し、ユーザーIDと旅行所有者の照合、RLSを組み合わせる。
ログインUI、実プロジェクトでのJWT・認証の統合テストは未実施。秘密キーは使わない。
参考: https://supabase.com/docs/guides/auth/jwts


## JWTの検証境界と公開用キー

署名検証は設定済みSupabase Authの /auth/v1/user に元のトークンを送信して行う。署名アルゴリズムを自作せず、秘密JWT鍵をAPIやブラウザへ配布しない。JWT形式、許容アルゴリズム（HS256/ES256/RS256）、発行元（設定URL + /auth/v1 の完全一致）、対象（authenticatedのみ）、有効期限（exp、猶予なし）、nbf（存在時）、認証済み非匿名role、sub UUIDを照合する。ネットワーク待機中の期限切れも拒否し、Authから返った利用者IDとsubが一致する場合にだけ本人として扱う。JWTデコードだけでは認証しない。ユーザーメタデータを権限判定に使わない。

AuthとPostgRESTの設定キーはsb_publishable_形式に限定し、ローカルloopback環境に限って旧anon JWTの設定を許容する。旧service_role JWTやsb_secret_を設定キーとして使用しない。カスタムドメインでトークンのissが設定URLと異なる構成や第三者Authは現在未対応。

単体試験ではネットワーク境界で各クレーム・署名拒否・利用者照合を検証する。ローカルSupabase統合試験では本物のログインJWT、署名改変、API時刻を期限に進めた場合の拒否、二人の利用者のRLSとログアウト後のrefresh拒否を確認する。ログアウト済みaccess tokenの即時失効は保証せず、Authへの毎回の問い合わせによる遅延・可用性依存は残る。本番プロジェクトの実設定、鍵ローテーション、異なるissuer、レート制限は別途検証する。

公式: https://supabase.com/docs/guides/auth/jwts 、 https://supabase.com/docs/guides/auth/jwt-fields 、 https://supabase.com/docs/guides/getting-started/api-keys
