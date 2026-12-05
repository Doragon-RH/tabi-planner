# 旅行下書きの永続化案

trips.sql はレビュー用SQLであり、まだ適用可能なマイグレーションとして扱わない。
初期版はTripDraft全体をJSONBで保存し、日別条件と候補を同じトランザクションで更新する。
検索・旅程・ジョブ・施設は後続設計で正規化する。PostGISは施設データの設計時に導入する。

Supabase CLIでローカル初期化し、migration newでマイグレーションを生成する。
ローカルDBでRLSを検証するまではクラウドに適用しない。
匿名・別ユーザー・所有者変更・revision競合・削除の試験を必須とする。
更新・削除では現在revisionを条件に指定する。競合時は再取得して再編集する。
ユーザーのJWTとpublishable keyをPostgRESTに渡し、RLSを維持する。
注意: API利用者による直接更新でもrevisionは増えるが、revision条件を必須とする強制は別途RPC等で検討する。

## 最適化ジョブ共有DB案

optimization_queue.sql はレビュー時点の履歴用draft。正式版はCLI 3.5.0が生成した `supabase/migrations/20261204110720_optimization_queue.sql`。draftは再適用せず、Database CIでは追跡済みmigrationを使う。check_optimization_queue.py は固定名のローカルDockerコンテナに接続し、並行セッション・権限・状態遷移・削除を検証する。本番DBへ適用しない。使い捨て新規DBでRLS・権限・並行実行・lint・advisorsを確認する。詳細は docs/architecture/optimization-jobs.md。


## 施設カタログ・利用権限台帳

catalog.sql と billing.sql は履歴用draft。CLI 3.5.0が生成し使い捨てDBで適用・lint・advisors・非公開RLSを確認した正式ファイルは `supabase/migrations/20261205012333_facility_catalog.sql` と `supabase/migrations/20261205012334_billing_ledger.sql`。既存draftを手動で再適用しない。統合試験はマイグレーション適用済みDBで実施し、試験用レコード・ログインだけを消去する。秘密情報や本番用ログインはmigrationに含めない。公開DBへの適用は別途承認・バックアップ・検証が必要。旧draftを先に手動適用した開発DBでは履歴の衝突を避けるため、そのデータをバックアップして新規の使い捨てDBを使う。既存データがあるDBを自動で削除・resetしない。
