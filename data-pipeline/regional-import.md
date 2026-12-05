# 地域限定施設データ取り込み

施設データの正規化を実行するCLIを backend/app/services/places/import_catalog.py に追加した。
外部データの自動取得は行わない。対象地域を切り出し、元ファイル・配布元・取得日・データ版・ライセンスと出典を確認して保存する。
Overtureは提供元ごとにライセンスが異なるため、承認済みライセンスの集合に分割して取り込む。元データのsource情報は原本側で追跡できるようにする。
OSMとOvertureの混合・配布条件を自動判断しない。異なる出典の施設は同じ名前でも統合しない。

OSMはOverpass形式のJSONのnodeのみ採用する。way/relationの中心は入口や到達可能な道路上とは限らないため、現段階では除外して件数を記録する。
OvertureはPointのGeoJSON FeatureCollection（propertiesにid、names、basic_category/taxonomyを保持）を入力する。2026年9月以降のカテゴリ変更に対応し、古いcategories.primaryも補助的に読む。
現在は観光地、博物館、公園、飲食店、買い物の限定的なカテゴリ変換。ホテルやその他施設、営業時間の解析、重複統合は後続で扱う。
各ファイルの地域ラベルは作業者が確認する。

例（backendディレクトリで、承認済みの地域別データを用意した場合）:

    uv run --locked python -m app.services.places.import_catalog --source osm --input ../data/region.json --output ../data/catalog.json --dataset-version reviewed-export-date --reviewed-license ODbL-1.0 --region reviewed-region

出力はPLACE_CATALOG_PATHに設定可能。既存出力は上書きしない。容量・件数上限はローカル検索APIと同じ。
実データの取得、地域網羅性、施設の現在の営業・入口、PostGIS格納は未検証。

参照:
- https://docs.overturemaps.org/guides/places/
- https://docs.overturemaps.org/getting-data/
- https://wiki.openstreetmap.org/wiki/Overpass_JSON

## Overtureの出典レビュー

OvertureのCLI取り込みでは `--overture-source-policy` が必須。
対象のデータ版・取り込み先ライセンスに対して確認済みの出典名と
原本のライセンス表記を組にしてJSONに記録する。
以下は形式説明用の架空例であり、実際のライセンス承認ではない。

    {
      "dataset_version": "reviewed-release",
      "reviewed_license": "CDLA-Permissive-2.0",
      "sources": [{"dataset": "reviewed-source", "license": null}]
    }

`license: null` はライセンスを自動認定する意味ではなく、原本に表記がない
場合に、その出典の配布条件を別途確認した上で明示的に登録する値。
GeoJSONのproperties.sources内で、全体を表すproperty=""と全ての属性別出典を確認する。
未登録の出典・ライセンス表記、原本の出典欠落、不正な形式の施設は
unapproved_provenanceとして除外する。報告にポリシーファイルのSHA-256を残す。

原本・ポリシー・利用条件の確認記録はデータ版ごとに保管し、
実データのレビュー・配布可否・必要な帰属表示は別途確認する。
合成テストのみであり、現時点では実Overtureデータの商用利用を承認していない。

公式仕様: https://docs.overturemaps.org/schema/reference/common/source_item/
