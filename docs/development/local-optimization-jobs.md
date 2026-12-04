# ローカル永続最適化ジョブ（開発用）

Refs #9, #8, #11, #13

SQLite または明示的に選択したローカルPostgreSQL共有キューと別プロセスのワーカーを使う。既存の旅行保存と認証処理をそのまま利用し、API は保存済みの本人の旅行を取得して revision と照合する。Supabase のスキーマやクラウドは変更しない。

- `APP_ENV=local` で `LOCAL_OPTIMIZATION_DB` または後述の `LOCAL_OPTIMIZATION_POSTGRES_URL` を選択すると API を有効化する。ローカルファイルに旅行内容が入るため、リポジトリにコミットしない。開発データのみを使用する。
- バックエンドとワーカーを同じホスト上で起動し、絶対パスで同じ SQLite を指定する（例: リポジトリの data/optimization.sqlite）。OSRM_BASE_URL を設定する。
- ロック済み開発依存と評価用 Gurobi を用意し、別ターミナルで `uv run --no-sync python -m app.services.optimization.local_worker` を起動する。
- POST /api/v1/trips/{trip_id}/optimization-jobs : revision, requested_plans=1, windows (候補ID、日付、役割、営業開始・終了の分数、スコア、出典)。HTTP 202 とジョブIDを返す。
- GET /api/v1/trips/{trip_id}/optimization-jobs : 現在の保存revisionのジョブを再取得（なければnull）。
- GET /api/v1/trips/{trip_id}/optimization-jobs/{job_id} : 状態・結果。保存revisionが変わっていれば409。DELETE は取消。すべて既存 Bearer 認証を必要とする。
- 保持期間内は同一所有者・旅行・revision を一つの計算に固定。同じ入力は同じジョブを返し、別条件または再計算には旅行を新revisionで保存する。開発時の上限として所有者ごとに同時1件・1時間10件、全体50件待ち、最大1000件保持。
- API は計算しない。ワーカーは原子的に一件を claim し子プロセスで計算する。求解30秒、子プロセス45秒の待ち上限、120秒のlease期限。取消済み・古いleaseの結果を上書きしない。
- 入力の営業時間・出典・スコアは明示指定されたものであり、実際の営業を保証しない。
- 本番の共有DB・分散キュー、実経路・大規模負荷検証、画面接続は後続。課金や本番Gurobi契約はしない。

## 再計画と旧版のジョブ

条件を変更しただけでは計算を開始しない。旅行を新revisionで保存して明示的に最適化を開始すると、同じ所有者・旅行の旧revisionで待機中または実行中のジョブだけを置換する。新入力・権限・回数/容量上限を検証してから、同一SQLiteトランザクションで旧ジョブを取消し、新版をキューに入れる。別の旅行のジョブは変更しない。新規の古いrevisionが既に登録された新版を置換することも拒否する。同一revisionの再送は従来どおり冪等。

旧ジョブが実行中なら取消後もleaseを保持し、旧ワーカーの結果を破棄して終了するまで新版のclaimを行わない（旧処理の即時強制停止ではない）。旧lease失効時は既存の120秒規則を使う。旧版の保存済み結果・取消済みジョブは現状の保持方針を維持する。新旧でDBトランザクションが分かれるため、旅行保存とジョブ作成自体を一つのトランザクションにはしていない。

ブラウザ契約試験で優先度変更、保存競合、再取得・新revisionへの保存、旧結果応答の拒否、新版の計算と候補保持を検証する。実Gurobiの合成データ試験では、旧版で除外された営業時間外の候補を必須に変更すると実行不能となり、黙って除外しないことを確認する。


## ローカル保持期間と旅行削除

開発用の暫定方針として、作成時刻から7日を経過したジョブをleaseがない場合に削除する。期限切れのqueuedジョブも実行しない。APIからのジョブ読み込み・投入とワーカーのclaim時に保守処理を行う。停止中のプロセスから自動的にファイルを消す仕組みではない。保持期間後は同じ保存revisionでも新しいジョブを投入できる。履歴や料金の本番仕様ではない。

認証と所有者・revisionの条件を満たして旅行の保存DB側の削除が成功した場合にのみ、ローカルジョブをpurgeする。入力・出典・結果の列を消し、実行中のleaseを残して結果の復活や同時実行を防ぐ。削除済み旅行の所有者/旅行IDと削除時刻を7日間保持し、削除直前に旅行を読んだ処理のジョブ投入を拒否する。最近1時間のジョブID等の非内容メタデータを残し、削除による回数制限の回避を防ぐ。leaseが解放されて1時間を経過した削除済みジョブ行は除去する。既存SQLiteのjobsテーブル構造は変更せず、新規テーブルを作成する。secure_deleteを有効化するが、バックアップ、ジャーナル、ファイルシステム、既に動作中の子プロセスのメモリまで完全消去する保証はない。

旅行DBとSQLiteは別システム。リモート削除成功後のSQLite障害・プロセス停止・アプリ外削除に対する原子的な削除保証はない。APIは確認できたローカル削除失敗を503で通知する。画面はこの応答を通常の削除失敗と区別し、削除済み旅行の結果を閉じた上で管理者への確認を案内する。対象データは通常の7日保持期限で削除する。障害時は開発運用者が対象と削除済みであることを確認し、ローカルの保守を行う。本番の保持・削除・監査・バックアップ方針や課金履歴の整合は別途設計する。

## 共有キューへの接続境界

queue_contracts.py にJobRequest/JobView/Claim、JobQueue/WorkerQueue、正規化入力・保存済み入力に対する結果検証を分離した。既存SQLite・API・別プロセスワーカーはこの契約を使い続ける。SQLiteでも完了時に期限切れleaseを保守処理し、他のポーリングがなかった場合でも120秒の境界以降に古いワーカーの結果を保存しない。PostgreSQLアダプターとローカル接続は後述。本番API接続は行っていない。


## 共有PostgreSQLアダプター

postgres_jobs.py は共有schema draftに対するJobQueue実装。DBドライバー依存を持たず、信頼済みトランザクションとパラメータバインドを提供するQuerySessionを注入する。SQLに利用者の入力値を連結しない。DBから返された所有者・旅行・revision・要求案数と正規化入力を検証し、APIの検証済み下書きとDB内のスナップショットが異なる場合は投入トランザクションごとロールバックする。結果はDBのleaseと保存済み入力に対して検証し、取消・削除・失効済みの処理は完了を拒否する。旅行削除はDBのFK cascadeを前提とし、アダプターは残存の有無を確認する。キューDB障害はAPIで詳細を伏せた503として扱う。

単体試験は注入した模擬トランザクションでパラメータ・commit/rollback・所有者照合・lease拒否を確認する。正式migrationと実DBのAPI/worker境界試験は完了し、次節でローカル起動設定を説明する。本番依存ロック、TLS、接続ロール運用は未完了。共有キューを本番で有効化しない。実装の次段階でSupabaseの接続方式に応じたドライバー設定（transaction poolerのprepared statement制限など）を確認する。


## 実PostgreSQLとの接続検証

Supabase Integration CIでは、ロック済みバックエンドに別管理のハッシュ固定済み開発用psycopgを追加し、使い捨てローカルDBに一時的なNOINHERITログインロールを作る。各トランザクションは新しい接続でSET LOCAL ROLEを実行し、専用キューロールでSQLをパラメータバインドする。接続5秒、statement 5秒、lock 2秒、idle in transaction 5秒、prepared statement無効。実AuthトークンとPostgRESTで旅行を保存し、APIの投入・読取・取消、別接続のclaim/finish、古いrevision、他人からの操作、無料枠、旅行削除を検証する。ソルバーはこの試験では実行せず、明示的な合成結果を使う。本番依存・本番接続設定はまだ変更せず、TLSなしの接続はループバック試験限定。本番のTLS/接続プール、専用接続ロールの運用、依存ロック統合と公開API/worker起動は後続。

## ローカル共有キューの起動（任意）

- 開発用のローカルSupabaseに追跡済みmigrationを適用する。APIのAuth/PostgRESTとキュー接続は必ず同一の使い捨てローカルDBを使う。異なるローカルスタックの混在は未検証。
- backendで `uv sync --locked` の後に `uv pip install --no-deps --require-hashes --only-binary :all: -r scripts/queue-test-requirements.txt` を実行する。純PythonドライバーはOSのlibpqが必要。評価用ソルバーは別途開発手順に従う。
- ローカルDB管理者がランダムなパスワードの専用LOGINロール（名前はtabi_queue_で始まる、NOINHERIT・NOSUPERUSER・NOBYPASSRLS・NOCREATEROLE・NOCREATEDB）を作り、tabi_queue_serviceへのSET権限だけを付与する。postgresやservice_roleの資格情報はアプリに渡さない。
- APIとワーカー両方に `APP_ENV=local`、ローカル `SUPABASE_URL`、publishable key、`LOCAL_OPTIMIZATION_POSTGRES_URL` を設定する。接続URLはループバックのpostgres DB、明示ポート、専用ロール、URLエンコードされたパスワードのみ。SQLite用 `LOCAL_OPTIMIZATION_DB` は空にする。秘密は環境変数で渡しコミットしない。Docker Composeの既定構成は変更しない。
- `uv run --no-sync uvicorn app.main:app` と `uv run --no-sync python -m app.services.optimization.local_worker` を別プロセスで起動する。各DB操作は新規接続・短いトランザクション・SET LOCAL ROLE・パラメータバインドを使う。実ログインの権限も検査する。ローカル限定のためTLS無効、hostaddrもループバックへ固定する。プール・公開環境接続はまだ無効。
- CIは実際のcreate_appとワーカー用の同じ設定関数を別インスタンスで使用する。従来の取消等に加え、経路が未設定の実ワーカープロセスの失敗保存を確認する。実Gurobiの成功ケース、ホスト環境TLS・接続プール・負荷・本番運用は後続。


## 実ソルバーと共有キューの開発用統合試験

Shared Queue Solver Development CI は develop 向けPRを対象に、既存と同じ評価用 Gurobi 14.0.0、実 OSRM 26.9.0 の合成道路グラフ、使い捨て Supabase、実 API と子プロセスワーカーを一緒に検証する。実在施設・営業時間・現地交通の精度検証ではない。3件の必須候補を持つ小さな時間セル問題を解き、訪問順・営業時間・4区間の距離/時間/形状を結果としてDBに保存し、認証付きAPIから再取得する。さらに必須候補を営業時間外にして新版を投入し、旧版結果を拒否し、実行不能を空の計画として保存する。旅行削除とキューの消去も確認する。main の通常CI・本番ソルバー・クラウド設定は変更しない。


## 公開用DB接続の準備（まだ起動設定には接続しない）

Supabaseの最新の接続・SSL仕様に合わせ、hosted_queue.py に独立した接続境界を追加。Auth APIの標準プロジェクトURLと同一プロジェクトのdirect endpoint（5432）またはdashboardから取得したshared session pooler（5432、専用ロール.project-ref）を許容し、transaction pooler・管理者ロール・任意ホスト・DSNオプション・ローカル接続を拒否する。プロジェクトごとのroot certificateをファイルとして用意し、verify-fullでホストとCAを検証する。GSSへの代替とprepared statementsは無効。トランザクション内のstatement/lock/idle timeout、実ログイン権限確認とSET LOCAL ROLEを共通化し、一プロセス一同時接続・短いトランザクションに制限する。これは接続プールではなく、総インスタンス数の上限・プールサイズ・TLS強制・専用ロール運用を別途決める必要がある。

単体試験はドライバー境界・エラー秘匿を検証し、既存実ローカルDBのrole検査も再実行する。実ホスト証明書・ネットワーク・poolerと実DBのTLS試験、依存ロックとコンテナへのドライバー追加、API/workerの公開起動は未実施。公開環境のoptimization APIは引き続き無効。参照: https://supabase.com/docs/guides/database/connecting-to-postgres 、https://supabase.com/docs/guides/platform/ssl-enforcement


## ワーカーの停止・計算時間の厳格化

SIGTERM/SIGINTは主プロセスの停止イベントに変換し、新規ジョブの取得を止める。待機と障害時バックオフも停止可能。実行中の子プロセスは最大0.25秒間隔で停止を確認し、結果が未確定なら終了して失敗結果を1回だけ保存する。保存の成否が不明な場合は再計算せず既存のリース失効に任せる。停止は経路なしの証明ではない。子プロセスの終了を確認できなければ追加ジョブを処理しない。

従来のpipeで部分フレームを受信するとpoll後もブロックし得るため、独立プロセスの終了を待ち、45秒を超えたら強制停止する。結果はジョブごとの非公開一時ディレクトリ（0700）内の0600ファイルに書き、正常終了後のみ最大1MBを読む。通常終了・失敗・タイムアウト時に一時ディレクトリを削除する。強制終了やOS障害時は残存し得るため、本番では永続ボリュームを使わない。停止時のDB接続と保存の厳密な終了時間、実ホストの停止猶予、商用ソルバーの動作は本番相当環境で別途検証する。


## 独立した公開候補ワーカーの起動構成

Dockerfile.worker はAPIイメージと分離し、Linux amd64 / Python 3.12のGurobi 14.0.0・psycopg 3.3.4のwheelを配布元SHA-256で固定してインストールする。既存uv.lockを保持し、libpq5とCA証明書をOSパッケージとして導入する（OSパッケージ・ベースイメージdigestの固定は公開前に別途）。非rootでHTTPをlistenしない。デフォルトは --check-config だけで接続しない。実行には --run、APP_ENV=preview/production、HOSTED_QUEUE_WORKER_ENABLED=1、HOSTED_SOLVER_LICENSE_REVIEWED=1、絶対パスのGRB_LICENSE_FILEとHOSTED_QUEUE_CA_FILE、専用tabi_queue_worker_ログインとHOSTED_QUEUE_DATABASE_URL、同じSUPABASE_URL、HTTPSのOSRM_BASE_URLとOTP_BASE_URLが必要。管理者・APIログイン、local設定、未承認ライセンスを拒否する。実際のライセンス種別や商用利用権はコードから証明できず、運用者が契約・ライセンスを確認したうえで明示設定する。実行モードではジョブ取得前に小さな求解を試すが、商用権限の証明にはならない。既存のTLS境界・停止処理を利用する。CIはネットワークなしの開発用制限付きライセンスでパッケージと小規模求解、起動拒否を確認する。公開APIは依然無効。ホスト上のライセンス、実TLS接続、ルーティングのアクセス制御、インスタンス制限・停止猶予・予算は別途確認し、クラウドへのpush/deployは行わない。
