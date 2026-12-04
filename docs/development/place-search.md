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
