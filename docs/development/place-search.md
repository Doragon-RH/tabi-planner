# 施設検索の検証

GET /api/v1/places/search?q=施設名&region=地域 に地域限定カタログを接続する。
GET /api/v1/places/catalog?catalog_id=osm%3Anode%2F... で同じカタログ内の施設をIDから再取得できる。
バックエンドのPLACE_CATALOG_PATHに、実際に出典・利用条件を確認して正規化したCatalogPlaceのJSON配列を設定する。
未設定時は503、ID不明時は404を返す。テスト用の施設は自動配信しない。
初期実装は最大5MB・2万件のローカルファイルを検索する開発用で、全国運用にはPostGISのインデックスやデータ更新が必要。

検索・AI推薦は出典、元データID、データ版、ライセンス、位置、原文の営業時間を返す。OSMの実形式IDの場合は元データへのリンクも表示する。営業時間のタグがない場合は不明と表示し、原文を現実の営業時間・営業保証・最適化用の確定区間に自動変換しない。
検索結果から明示的に追加した施設を地図と候補一覧に反映し、同一カタログIDの重複追加を抑止する。同一施設IDまたは完全一致する確定座標が複数候補にある場合は、候補を自動削除せず警告する。現在の最適化モデルでは同一座標の候補を別々に扱えないため、保存済み条件の計算開始も抑止する。別施設の可能性を明示し、編集で解消できる。名称一致・近接だけでは同一施設とは判定しない。異なるソース間の同一施設判定や同一地点にある複数施設の最適化は別途。

## 実地域データの検証手順（手動・開発専用）

例として上野駅周辺の小範囲を選ぶ。公開Overpassは小規模な手動検証のみに使い、実サービス・毎回のCIの依存先にしない。サーバーの利用条件を確認する。
OSMとOvertureの原本は別フォルダに保管し、ライセンスを混同しない。原本・正規化データはGitにコミットしない。

```sh
cd backend
mkdir -p ../data/osm/ueno
uv run --locked python -m app.services.places.fetch_osm_region \
  --bbox 35.7075 139.768 35.7145 139.7795 \
  --output ../data/osm/ueno/raw.json
```

出力のdataset_versionを確認し、取得元と利用条件を記録する。取得したデータから実在施設の名前・IDを独立に確認する。

```sh
uv run --locked python -m app.services.places.import_catalog \
  --source osm --input ../data/osm/ueno/raw.json \
  --output ../data/osm/ueno/catalog.json \
  --dataset-version '<取得時のtimestamp_osm_base>' \
  --reviewed-license 'ODbL-1.0' --region '東京都台東区' \
  --min-records 1
```

任意で `--expect "確認済みの施設名" "osm:node/実際のID"` を複数付けると、地域内検索の上位20件に期待するIDがない場合は出力を作らず終了する。結果には入出力サイズとSHA-256、採否件数・カテゴリ件数、営業時間の有無、検索チェックを含める。OSMノードのみを採用し、施設ポリゴンの中心を出入口とみなさない。

- OSM copyright: https://www.openstreetmap.org/copyright
- Overpass usage: https://wiki.openstreetmap.org/wiki/Overpass_API
- Overpass JSON: https://wiki.openstreetmap.org/wiki/Overpass_JSON

実地域の取得・独立確認・検索精度の評価が済むまでは地域データ検証完了としない。ネットワーク障害時は架空施設で置き換えない。


## 宿泊候補のカタログ検索

GET /api/v1/places/lodging?q=宿泊施設名&region=地域 で宿泊候補のみを検索する。通常の訪問候補検索・AI推薦とは分離し、元の候補優先度に混ぜない。

- OSMのtourism=hotel / hostel / guest_house / motel が付いた名前付きノードを採用する。面・建物の中心座標を宿泊先の出入口とみなさない。
- Overtureは明示的なhotel分類だけを暫定採用する。現行リリースの実データやその他の宿泊分類は別途確認する。
- 旧カタログの is_lodging 未設定はfalseとし、宿泊検索を使うには再取り込みが必要。元データとデータ版、ライセンスを維持する。
- 検索結果は施設・エリア候補であり、空室・価格・チェックイン可能時間を示さない。営業時間タグも予約情報には使わない。
- 参照: https://wiki.openstreetmap.org/wiki/Key:tourism
- 実データでの抽出精度・地域網羅性の検証は未完了。

地図の配信失敗時にも候補名・優先度・滞在時間・座標を保持するブラウザ試験を追加。地図のクレジットと未表示件数を確認する。CIの地図配信は合成スタイル/エラー応答を使用し、実際のタイル配信や実地域の精度は検証していない。


## 上野周辺の施設・道路同時検証（明示実行のみ）

Issue #3/#6 の最初の実地域検証として、既存の上野周辺 bbox を使用する。Regional OSM Verification は workflow_dispatch または同一リポジトリの develop 向けPRへの regional-osm-verification ラベル追加でのみ取得を試みる。通常の push/PR CI・アプリの通信経路には含めない。公開Overpassへの1回の小規模な開発用リクエスト（25秒・32MiBサーバー上限、12MB応答上限）で道路、制限関係、名前付きノードを取得する。失敗時に再試行・別サービスへの切替・架空データへの置換は行わない。商用配信には自己管理データ基盤を用いる。

取得したXMLを同じスナップショットとして施設カタログとOSRM v26.9.0 車用グラフへ取り込む。原本、正規化結果、グラフはGitに追加せず、CIの一時ディレクトリから終了時に除去する。出典・ODbL・地域・スナップショット時刻・入出力SHA-256・件数・サイズ・営業時間の欠損を報告する。OSM XMLの取得時刻と記録の現地更新日を同一視しない。

ローカルでも次のように実行可能（事前に利用条件を確認し、公開Overpassへの連続取得をしない）。ダウンロードに代えて、同じ地域を対象とするレビュー済みXMLを --input で指定できる。XMLの時刻・出典フィールドは実データであることの暗号学的保証ではない。

    cd backend
    uv run --locked python -m scripts.regional_osm prepare --download --directory ../data/osm/ueno-validation
    cd ..
    sh infrastructure/osrm/build-graph.sh data/osm/ueno-validation regional.osm
    docker run --rm -p 127.0.0.1:15000:5000 --mount "type=bind,source=$(pwd)/data/osm/ueno-validation,target=/data,readonly" ghcr.io/project-osrm/osrm-backend:v26.9.0-debian osrm-routed --algorithm mld /data/regional.osrm
    # 別端末のbackendディレクトリで:
    uv run --locked python -m scripts.regional_osm verify --directory ../data/osm/ueno-validation

検索の照合はカテゴリ/宿泊別の代表点を元データから選び、実際のAPIの完全名検索とID検索、名称・位置・版・出典を照合する。これはカタログ内の往復一致であり、独立した正解データに対する精度評価ではない。経路検証では事前に離れた最大4施設を決定し、道路スナップ100m以内の点でRoute/Tableを比較する。到達不能・データ不足・通信失敗は同一視せず、少なくとも1方向の正の経路と形状を必要とする。秒差2秒以内、距離差5mまたは1%以内を暫定の内部整合条件とする。これらは実際の車の到着時間、施設出入口、道路規制、データ完全性を保証しない。境界で道路が途切れるため、地域外に出る経路は評価対象にできない。実データ検証成功の主張は opt-in CI または手動実行の実測結果に限る。

参照: https://dev.overpass-api.de/overpass-doc/en/preface/commons.html 、 https://www.openstreetmap.org/copyright

2026-12-04 の明示実行（Actions run 47318781166）では公開OverpassがHTTP 502を返し、取得前に停止した。実データの施設件数・経路結果は得られていない。自動再試行はしない。通常のOSRM Integration CIに合成XMLからの同一パイプライン試験を追加し、--synthetic-fixture で test-only / synthetic_fixture として区別する。合成データは実地域データの代替ではない。レビュー済みの実地域XMLを入手できた場合は --input でネットワーク取得なしに検証する。


## Overpassに依存しない配布PBFからの地域検証

2026-12-04の再実行（run 47318781166, attempt 2）もOverpassがHTTP 502を返し、実データを取得できなかった。そこで別経路としてGeofabrikの関東PBF配布データを利用できるようにした。公式配布ページ https://download.geofabrik.de/asia/japan/kanto.html と OSM ODbL https://www.openstreetmap.org/copyright を確認し、利用条件を守る。関東ファイルは数百MBなので、通常CIでは取得しない。原本を取得済みであれば以下をローカルで実行する。

    cd backend
    uv run --locked python -m scripts.regional_pbf --input /path/to/kanto.osm.pbf --source-url https://download.geofabrik.de/asia/japan/kanto-latest.osm.pbf --directory /path/to/new-region

osmium-toolが必要。元PBFのサイズ上限800MB、切り出し80MB、XML12MB。元のハッシュ、サイズ、PBFヘッダーのreplication timestamp、配布元URL、osmium版を記録。取得日をデータ版に代用しない。smart抽出で道路wayとrestrictionを補完してからフィルタし、参照整合を確認する。XMLに元々存在しないOverpassのmeta/noteは捏造せず、出典は親PBFの別メタデータとして記録する。切り出し地域は従来と同じ上野周辺。元データからの施設採用と道路検証を同じXMLで行う。PBFの出典が正しいことをハッシュのみで保証するわけではない。

Regional PBF Verificationは明示実行または同一リポジトリのdevelop向けPRに regional-pbf-verification ラベルを付けた場合だけ、固定配布URLから一回取得する。サイズ・接続・総時間を制限し、自動リトライしない。合成CIでは自作XMLをPBFに変換して同じ処理を実行し、test-onlyを保持する。元データはGitへ登録せず、CI終了時に削除する。実地域での成功は明示実行の結果によって別途記録する。参照整合とRoute/Table一致は道路網全体の完全性や独立した現地精度を保証しない。

参照: https://docs.osmcode.org/osmium/latest/osmium-extract.html 、https://docs.osmcode.org/osmium/latest/osmium-tags-filter.html 、https://docs.osmcode.org/osmium/latest/osmium-fileinfo.html


## 公開環境のカタログ境界

preview / production では `PLACE_CATALOG_PATH` と別管理のレビュー済み `PLACE_CATALOG_SHA256` をアプリ作成時に固定する。ファイル全体のSHA-256、サイズ、レコード上限、重複ID、出典・地域、既知の合成データの印を検査し、失敗時は検索・施設参照・食事候補・営業時間取得を503にする。既存OSM/Overtureの初期対応ライセンス表記だけを許容する。ライセンス表記やハッシュは提供元・実在・商用許諾の独立確認を代替しない。運用者が原本・加工・帰属・実際の検索検証をレビューしたdigestだけを環境に指定する。検証済みの不変スナップショットはプロセス内で再利用し、更新は新digestを設定して再起動する。localでは従来どおり合成試験とファイル再読込を許可する。本番データ、公開URL、PostGIS、運用設定は未変更。


## PostGISへの段階的移行

施設をsource・dataset_version・licenseごとの不変スナップショットとして別管理する。元JSONのSHA-256を版IDとして保持し、重複ID・混在ライセンス・上限超過を拒否する。PostGISのgeography(point,4326)とGiST索引を利用し、正規化済み名称・地域・カテゴリ検索、個別ID参照、半径内の直線距離（メートル）検索を試験する。名前検索は既存ファイル版との一致を確認する。距離は道路距離ではない。読み取り専用ロールとインポート専用ロール、非公開スキーマ・RLS・Data APIロール拒否を検証する。正式SQLは `supabase/migrations/20261205012333_facility_catalog.sql`。旧schema-drafts/catalog.sqlは履歴として保持する。実CIでは使い捨てローカルDBで試験データのトランザクションのみロールバックする。合成データは明示的な試験モードでのみ検索できる。既存公開環境の承認済みファイル経路は変更しない。実地域1,170件の格納・検索、ローカルAPI接続は検証済み。全国向け性能とクラウド運用は後続。参考: https://supabase.com/docs/guides/database/extensions/postgis


## ローカルPostGIS検索API接続

ファイルとDBを共通のCatalogReader境界に揃え、既存検索・施設参照・宿泊・食事・営業時間・推薦候補抽出にDB実装を接続する。名称検索はDB側、食事・推薦は地域/カテゴリをSQLで絞ってから従来のランキングを再利用する（最大20,000件の地域版を前提。全国規模には未対応）。DBの版digestをアプリ生成時に固定し、エラー時は空検索にせず503を返す。APP_ENV=localを明示し、LOCAL_PLACE_POSTGRES_URLにloopback上の専用tabi_catalog_api_ログイン、LOCAL_PLACE_POSTGRES_SHA256に取り込み済み版を指定する。合成版はLOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC=1を明示したlocalだけ。PLACE_CATALOG_PATHとの同時指定、管理者/取込ロール、外部ホストを拒否する。読み取り専用transaction・実ログイン権限・SET LOCAL ROLE・接続/statement/lock timeout・プロセス同時2接続で実行する。driverは既存のレビュー済み開発依存を別途導入する。実DBの読取role上でAPIレスポンスと従来ランキングの一致をCI検証し、接続境界は模擬driverで拒否/例外秘匿を試験する。独立ログインと実地域DB取り込みはローカルで検証済み。preview/productionのDB利用は未実施。公開環境の承認済みファイルは変えない。


## 専用取込ログインからのローカル施設インポート

正式マイグレーションがローカルで適用され、専用のNOINHERIT・非特権tabi_catalog_import_ログインにtabi_catalog_importerへのSET権限、別のtabi_catalog_api_ログインにtabi_catalog_readerへのSET権限を用意したローカルDBだけで使用する。管理者/取込ログインを検索APIに使用しない。秘密付き接続URLは環境変数から渡し、Gitへ記録しない。

```sh
# backend ディレクトリ。APP_ENV=localとLOCAL_PLACE_POSTGRES_IMPORT_URLを安全に設定済みとする。
uv run --no-sync python -m app.services.places.local_import --catalog /path/catalog.json --sha256 <reviewed-sha256>
```

独立確認済みdigestの一致、容量、出典/版/ライセンスを接続前に検査し、専用ロールへの切替と単一トランザクションで取り込む。版の重複や失敗は変更をロールバックする。合成は明示的な --synthetic-fixture のみ。これは公開承認や実在確認ではない。CLIはschemaを作成せず、外部接続・本番/previewの実行も拒否する。開発CIではマイグレーション適用済みの使い捨てローカルDBに一時ログインを作成し、実取込、重複拒否、別DB接続のFastAPI、合成拒否を検証し、作成分だけ削除する。実環境へのマイグレーション適用・接続設定は未変更。


## 検証環境のPostGIS読み取り（明示opt-in）

既存の公開用ファイル経路を維持し、別の設定として明示APP_ENV=previewかつHOSTED_PLACE_POSTGRES_ENABLED=1のみ、マイグレーション適用済みDBの読み取りを有効化する。HOSTED_PLACE_CATALOG_REVIEWED=1、独立レビュー済みのHOSTED_PLACE_POSTGRES_SHA256、専用tabi_catalog_api_ログインのHOSTED_PLACE_POSTGRES_URL、SUPABASE_URLと同一プロジェクト、絶対パスのHOSTED_PLACE_POSTGRES_CA_FILEが必須。TLS verify-full、read-only transaction、SET LOCAL ROLE、時間/接続数制限。直接接続またはsession poolerのみ。合成版の許可、ローカル設定、ファイル版との混在、productionでの有効化は拒否する。DBから返すレコードについても既存のレビュー可能な出典・ID・ライセンス条件を再検査する。これはデータが実在することや商用利用を独立して承認するものではなく、実DBのTLS/接続設定・承認済みデータの取込・実環境確認は運用準備で行う。既存のpsycopgを含むAPIイメージを使用し、クラウドDBの変更・デプロイはしない。


## 本番用カタログの準備と独立取込CLI

productionでも既定は無効。HOSTED_PRODUCTION_RELEASE_REVIEWED=1 に加えて従来のHOSTED_PLACE_CATALOG_REVIEWED=1、専用読取ログイン、固定digest、同じプロジェクトのTLS設定を明示した場合のみPostGIS読み取りを構成する。既存のファイル版も維持する。

運用者は別の環境で `python -m app.services.places.hosted_import --check --catalog /path/catalog.json --sha256 <reviewed-digest>` を使い、ネットワークなしで原本と照合済みの正規化スナップショットを事前検査できる。実環境の準備と独立のレビュー後に限り、同CLIの --apply で専用tabi_catalog_import_ログインのHOSTED_PLACE_POSTGRES_IMPORT_URLを使用して新しい不変版を単一トランザクションで取り込める。productionでは別のreleaseレビューを要求し、読取/ローカル資格情報や合成許可との混在を拒否する。verify-full、CA、専用SET ROLEを維持する。既存版の置換・削除・公開digestの切替はしない。失敗や通信切断時はDBの結果を確認してから再実行する。模擬driver試験であり、実クラウドへの取り込み・商用承認・公開は行っていない。
