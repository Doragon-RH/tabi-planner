# ローカル永続最適化ジョブ（開発用）

Refs #9, #8, #11, #13

SQLite のローカル専用ジョブキューと別プロセスのワーカーを使う。既存の旅行保存と認証処理をそのまま利用し、API は保存済みの本人の旅行を取得して revision と照合する。Supabase のスキーマやクラウドは変更しない。

- `APP_ENV=local` かつ `LOCAL_OPTIMIZATION_DB` を明示した場合だけ API を有効化する。ローカルファイルに旅行内容が入るため、リポジトリにコミットしない。開発データのみを使用する。
- バックエンドとワーカーを同じホスト上で起動し、絶対パスで同じ SQLite を指定する（例: リポジトリの data/optimization.sqlite）。OSRM_BASE_URL を設定する。
- ロック済み開発依存と評価用 Gurobi を用意し、別ターミナルで `uv run --no-sync python -m app.services.optimization.local_worker` を起動する。
- POST /api/v1/trips/{trip_id}/optimization-jobs : revision, requested_plans=1, windows (候補ID、日付、役割、営業開始・終了の分数、スコア、出典)。HTTP 202 とジョブIDを返す。
- GET /api/v1/trips/{trip_id}/optimization-jobs : 現在の保存revisionのジョブを再取得（なければnull）。
- GET /api/v1/trips/{trip_id}/optimization-jobs/{job_id} : 状態・結果。保存revisionが変わっていれば409。DELETE は取消。すべて既存 Bearer 認証を必要とする。
- 同一所有者・旅行・revision は一つの計算に固定。同じ入力は同じジョブを返し、別条件または再計算には旅行を新revisionで保存する。開発時の上限として所有者ごとに同時1件・1時間10件、全体50件待ち、最大1000件保持。
- API は計算しない。ワーカーは原子的に一件を claim し子プロセスで計算する。求解30秒、子プロセス45秒の待ち上限、120秒のlease期限。取消済み・古いleaseの結果を上書きしない。
- 入力の営業時間・出典・スコアは明示指定されたものであり、実際の営業を保証しない。
- 本番の共有DB・分散キュー、期限切れデータの削除、利用者の旅行削除との連動、実経路・大規模負荷検証、画面接続は後続。課金や本番Gurobi契約はしない。
