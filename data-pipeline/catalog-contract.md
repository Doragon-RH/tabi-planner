# 施設カタログの初期契約

正規化後の施設は backend/app/services/places/catalog.py の CatalogPlace に合わせる。
source と source_id の組で識別し、OSMは node/way/relation を区別する。Overtureは元IDを保持する。
dataset_version、license、name、latitude、longitude、category、region、opening_hours（不明ならnull）を管理する。
ライセンスと出典の異なるデータは名称だけで統合しない。原本の利用条件を確認してから重複解決を設計する。

初期の PlaceCatalog は小規模データでの検索・推薦の検証用であり、実データ取得・DB格納・API公開はまだ行わない。
テストの合成施設は本番データに登録しない。PostGIS、地理検索、別名検索、実際のデータ取得処理は今後の変更で扱う。
