# デプロイ準備チェックリスト

開発・CI段階ではクラウドを作成しない。利用料金と安全性を確認後、検証環境から設定する。

## 検証環境と本番
| 項目 | develop | main |
| --- | --- | --- |
| Cloudflare Workers | 検証用Worker | 本番Worker |
| Cloud Run | 検証用Service | 本番Service |
| Supabase | 検証用プロジェクト | 本番プロジェクト |
| 認証・秘密情報 | 検証専用 | 本番専用 |

## Cloud Run
- 固定イメージdigestを使う。DockerはPORT変数で待ち受け、非rootで実行する。
- 最小インスタンス0、最大インスタンスと同時リクエスト数を制限する。計算処理の制限は別途設計。
- まずIAMでアクセスを制限した検証Serviceにデプロイする。公開APIの認証・レート制限が整ってから公開範囲を変更する。
- Workload Identity Federation等の短期認証、Artifact Registryの古いイメージ削除、予算通知を準備する。予算通知・最大インスタンス数は厳密な支出上限ではない。
- リリース前に環境変数、ヘルスチェック、ロールバック、CORS許可先を確認。

## Cloudflare
- Next.jsのWorkers向けアダプターは、公式ドキュメント・現在のNext.jsとの互換性を検証してから導入する。
- ビルド時のNEXT_PUBLIC_API_BASE_URLは対応環境のみ設定。ブラウザ公開値に秘密情報を含めない。
- 開発用と本番用で環境・URL・認証を分離。プレビューで実ブラウザのE2Eを実施する。

## Supabase
- RLS・認証・ローカルマイグレーション試験を先に通す。
- 本番に適用する前に検証DBへ適用し、バックアップと復旧を確認。
- APIキー・DB資格情報をGitに格納しない。公開用キー以外をブラウザに渡さない。

## 今回のCI
実際のクラウドへデプロイする代わりに、DockerをPORT=9090・APP_ENV=productionで起動し、ヘルスチェック・非root・ドキュメント非公開・CORS許可先を検証する。
クラウド契約・API公開・自動デプロイは行わない。

参考:
- https://cloud.google.com/run/docs/container-contract
- https://cloud.google.com/run/docs/configuring/max-instances
- https://developers.cloudflare.com/workers/framework-guides/web-apps/nextjs/
