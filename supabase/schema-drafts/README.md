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

optimization_queue.sql は実装前のレビュー用draft。Database CIの使い捨てローカルDBだけで試験する。check_optimization_queue.py は固定名のローカルDockerコンテナに接続し、並行セッション・権限・状態遷移・削除を検証する。本番DBへ適用しない。CLIでmigrationを生成し、RLS・権限とadvisorsを再確認してから正式なmigrationにする。詳細は docs/architecture/optimization-jobs.md。
