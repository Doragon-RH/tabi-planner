# Overture Placesの地域限定実データ検証

#3の開発用検証。公式配布版2026-11-18.0の上野周辺（東経139.77〜139.78、北緯35.71〜35.72）の施設に限定する。公式Pythonクライアント overturemaps 2.1.1 のSTACインデックスと匿名S3アクセスでGeoParquetを読み、施設ID、名称、カテゴリ、営業状態、出典、正確なPointのみ抽出する。アカウント登録やAWS資格情報を使用しない。全件一括取得はしない。5000件・10MBの出力上限、ArrowのCPU・I/O各2スレッド、CIの600秒期限で実行する（転送バイト数・メモリ量そのものの上限ではない）。STACインデックスが使用できない場合は全世界のファイル走査にフォールバックせず、検証を失敗させる。クライアントはバージョン固定、開発用依存は公式リポジトリの同バージョンのロックに基づきハッシュ固定する。DuckDBの拡張配布サーバーでHTTP 403が発生したため取得方法を変更した。

公式帰属情報ではMetaのPlacesデータはCDLA Permissive 2.0。他出典との混合を避けるため、この検証はmeta（原本のlicenseがnullまたはCDLA-Permissive-2.0）と、Overture自身の寄与（CDLA-Permissive-2.0を明記）だけを許容する。実際の固定版の地域抽出にはOverture自身の属性別出典が含まれるため、同じライセンスを明記する場合に限定し審査対象に加える。null自体は許諾の根拠ではない。すべての属性別出典も同じポリシーで審査する。Overture Maps Foundation、Metaへの出典表示、配布元のライセンス条件を記録する。OSMカタログへの混合や公開DBへの登録は行わない。

取り込み結果のID・座標・カテゴリ・地域・名称検索を検証し、件数、出典、ハッシュ、除外数を報告する。取得や検証が失敗した場合は成功としない。実データの営業・存在・網羅性、全国展開、商用提供の承認は別の課題。CIの原本は一時領域にのみ保持して消去する。

参照:
- https://docs.overturemaps.org/blog/2026/11/18/release-notes/
- https://docs.overturemaps.org/guides/places/
- https://docs.overturemaps.org/attribution/#places
- https://docs.overturemaps.org/schema/reference/common/source_item/
