# デプロイ準備チェックリスト

> **2026-12-05 方針更新:** 今後の公開先・費用判断は[長期低コスト運用方針](../architecture/low-cost-operation.md)に従う。以下のCloud Run / Gurobi前提の手順は既存実装・開発時の検証記録として保持する。OCI / HiGHS向けに移行・再検証するまで、そのまま新規契約・本番稼働を行わない。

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


## オフライン公開設定チェック

`infrastructure/release-config.example.json` は架空のドメインと公開用キーダミー値を含む設定の見本であり、デプロイ用の実設定ではない。実環境を準備した後にローカルの非コミットファイルにコピーし、Cloudflareのビルド変数とCloud Runの環境変数に合わせて値を置き換える。公開用キー以外の認証情報・秘密鍵・トークンを記載しない。

```sh
cd backend
uv run --locked python -m scripts.release_preflight ../infrastructure/release-config.example.json
```

- develop用はAPP_ENV=preview、main用はAPP_ENV=production。両環境ともHTTPSの正規化されたオリジン（パス・末尾スラッシュなし）を使用し、フロント・API・Supabaseの各オリジンが環境間で重複しないことを確認する。
- フロントとバックエンドのAPI/Auth接続先・公開用キーが一致し、CORSは対応するフロントの1オリジンのみ、NEXT_PUBLIC_LOCAL_OPTIMIZATION=0。未知の設定項目やsecretキー・旧JWTキーを拒否し、入力値を出力しない。
- このCLIは設定ファイル内の整合性だけを検査する。実際のクラウド設定、DNS、TLS、IAM、Supabaseプロジェクト所有権・RLS、コスト、キーの有効性、OpenNext互換性は検証しない。別ドメインが同一実体を指していないことも公開前に確認する。
- Cloud RunがK_SERVICEを注入している場合、APP_ENVの明示的な非local設定を必須とする。未知のAPP_ENV、曖昧なCORSオリジンを起動時に拒否。preview/productionでは、ローカル用設定が混ざっても計算キュー・検証権限・経路診断・Ollama推薦を有効化しない。
- Supabaseは公開用sb_publishable_キーを使用し、現在のmigrationの明示GRANTとRLSを維持。公開DBのキーや権限は変更しない。

公式参照: https://supabase.com/docs/guides/getting-started/api-keys

まだクラウドの構築、実環境設定やデプロイ・ロールバック・E2Eは行っていない。


## イメージ切替・ロールバックのローカル試験

Release Rollback Rehearsal CIはdevelop向けの関連変更と手動実行でのみ、PR基点と候補のバックエンドをロック済み依存から別々のDockerイメージとしてビルドする。手動実行では同じcommitを使用し、ラベルによって試験上のイメージIDを区別する。候補はpreviewとして別ポートで起動し、既存production相当のインスタンスを維持する。両方の起動・非root・認証なし拒否・CORSの相互隔離・ローカル機能無効化を実HTTPで検査した後、同一の候補イメージIDをproduction相当に昇格し、旧IDへ戻して再検証する。Cloud Run相当の環境でlocal設定なら起動を拒否することも確認する。

この試験は127.0.0.1だけで、架空のドメインと設定値を使用する。クラウドの作成、push、秘密情報、実際のDNS/TLS/IAM、トラフィック配分、DBマイグレーションの後方互換・復旧、Cloudflareの公開ビルドは検証しない。起動確認はlivenessであって依存サービスのreadiness保証ではない。本番ではArtifact Registryの不変digest、環境別の実設定、Cloud Run revisionのトラフィック操作とDB互換性を別途検証する。これはリリース手順の一部を事前に反復可能にするローカル試験で、実際のデプロイは行わない。


## 公開APIのリソース制限

preview / production のASGI層で、アプリへの同時リクエストを1プロセス16件、ボディを2MiB、ボディ受信時間を10秒に制限する。Content-Lengthだけでなく分割受信の実サイズも検査し、過大入力413、受信期限408、同時実行上限503（Retry-After: 1）を返す。未完了・不正なボディを認証・DB・JSON処理に渡さない。CORS処理は外側に置き、許可Originに対する制限レスポンスにもCORSヘッダーを返す。低負荷のGET/HEAD /healthは生存確認として分離する。localは従来動作を維持する。

これらは暫定の防御的な初期値で、実負荷試験後に調整する。プロセス単位の上限は利用者単位・全インスタンス共通のレート制限や厳密な費用上限ではない。公開前にCloud Runの同時実行数・最大インスタンス、入口側のレート制限、認証APIの利用枠を別途設定・測定する。公開設定の有効化・課金・契約は行わない。


## 検証環境のキューAPI（明示的opt-in）

通常のDockerfileと公開設定は維持する。別のDockerfile.queue-apiはハッシュ固定のpsycopgとlibpq/CAを含み、Gurobiを含めない。HOSTED_QUEUE_API_ENABLED=1かつ明示APP_ENV=previewのみ、既存の認証済み旅行/最適化ジョブルートを共有DBキューへ接続する。HOSTED_SOLVER_LICENSE_REVIEWED=1、同一Supabaseプロジェクトに結び付いたHOSTED_QUEUE_DATABASE_URL、絶対パスのHOSTED_QUEUE_CA_FILE、sb_publishable_キー、専用tabi_queue_api_ログインを必須にする。ワーカー専用ログイン・ローカルキュー/検証権限・ワーカー起動フラグの混在を拒否する。productionでは有効化を拒否し、既定の0では従来どおりルートなし。検証環境でも有料台帳には接続せず無料1案の上限を維持する。

APIはジョブをキューに登録するだけで、既存の独立ワーカーが同じDBのジョブを取得する構成。設定承認フラグは実際のワーカー稼働や商用許諾を証明しない。既存の共有queue_service権限はAPI/workerで共通であり、DB権限のさらなる分離、実TLS接続、ワーカーreadiness・負荷・障害対応、フロントの公開向け有効化、実際のクラウド利用は後続。CIはネットワークなしで別イメージ・依存・認証境界・本番拒否を確認する。クラウドへのデプロイはしない。


## 検証環境のブラウザからの計算

フロントの `NEXT_PUBLIC_PREVIEW_OPTIMIZATION=1` とバックエンドの `HOSTED_QUEUE_API_ENABLED=1` を検証環境だけで明示して有効化する。既存のlocalフラグとの同時指定はUIを無効にする。両方の公開フラグは既定0、productionはオフライン設定検査で1を拒否する。フロントのフラグはUI表示のみで、認証・所有者・最大案数・受付制限は従来どおりAPI側で強制する。検証用UIは設定済みアカウントで保存済み旅行から無料1案を生成し、計算状態・再読込・再計画・削除を既存APIで扱う。別のHTTPSオリジンを模したPlaywright試験を追加する。実クラウドへの接続・契約・デプロイは行わない。AI・決済は検証環境でまだ無効。


## 初期公開向けの無料旅程計算の接続条件

本番用コードでは従来のpreviewと別に NEXT_PUBLIC_PRODUCTION_OPTIMIZATION を追加し、local/preview/production の複数同時指定や不正値を拒否する。既定はすべて0。APP_ENV=production と HOSTED_QUEUE_API_ENABLED=1 に加え、HOSTED_PRODUCTION_RELEASE_REVIEWED=1 および HOSTED_SOLVER_LICENSE_REVIEWED=1 を運用者が明示しない限り、APIは起動時に有効化を拒否する。独立ワーカーも同じproductionレビューを要求し、API・workerの混在やlocal課金設定を拒否する。既存の認証、所有者照合、共有キュー、無料1案制限、TLS verify-full、データ保持期限を維持する。

公開設定検査でproductionのUIとAPIフラグの一致・レビューを確認する。CIは実クラウドに接続せず、模擬認証ブラウザ操作・設定拒否・API専用イメージを検証する。この変更は本番公開やレビューそのものではない。実環境での専用DB権限、SSL強制、認証、経路/カタログ、負荷、ワーカー稼働、運用・商用ライセンス承認を確認するまでレビュー値を1に設定しない。AI推薦と有料権限は引き続き無効。接続仕様: https://supabase.com/docs/guides/database/connecting-to-postgres


## Cloudflare向け静的フロントエンド

現時点の画面は単一の静的ルートで、認証・旅行保存・計算はブラウザから別APIへ接続する。SSR、Server Actionsなどを利用していないため、Next.jsの既存のstatic exportを採用し、初期公開にOpenNextを追加しない。通常のnpm run build/startは従来通り。公開設定を事前にrelease_preflightで確認し、明示TABI_HOSTED_BUILD=previewまたはproductionと対応するNEXT_PUBLIC_*値を環境変数として設定してnpm run build:hostedを実行する。ローカル接続先・秘密キー・他環境の計算フラグ・開発推薦を拒否する。成果物はfrontend/out、Cloudflare Workers Static Assetsの環境別設定はwrangler.preview.jsoncとwrangler.production.jsonc。公開値のみをビルドに渡す。通常の開発UIは維持し、公開ビルドでは開発者向け疎通UIを非表示とする。

CIでは両環境をローカル静的HTTPサーバーで実際にブラウザE2E検証する。Cloudflareのアカウント、Wranglerによる実アップロード、DNS、認証接続や本番の配信・キャッシュ挙動は未検証。Workersの設定名は仮名なので実環境で確認する。後からサーバー側の動的機能を導入する際はOpenNext等を再検討する。

公式: https://nextjs.org/docs/app/guides/static-exports 、https://developers.cloudflare.com/workers/static-assets/
