# 関東PBFの安全な取得経路（未検証）

Refs #3, #6

上野周辺の施設・自動車経路の同一OSMスナップショットによる検証。OverpassはHTTP 502が2回。Geofabrikの明示実行ではrun 47345320414でHTTPへのredirectを拒否、47376193503で同一配布元の日付付きURLとして解決できず拒否、47376832633で公式HTTPS一覧から7日以内の対象リンクを選べず停止した。HTTPS限定・800MB上限・自動リトライなしを維持する。実施設・道路検証は未成功。公式配布先 https://download.geofabrik.de/asia/japan/kanto.html 。公開一覧のrecent fileのみを選ぶ試験を追加し、実取得不能の場合はoperatorが利用条件を確認したPBFを別途用意して既存scripts.regional_pbfで切り出す。頻繁な外部取得を避け、今回の自動再試行を終了する。台東区実GTFSの独立成功は#82に分離する。

2026-11-19の公式告知 https://blog.geofabrik.de/index.php/2026/11/19/download-server-housekeeping/ により配布パスが変更されていたことを確認。旧 /asia/japan/kanto.html と /asia/japan/kanto-YYMMDD.osm.pbf ではなく /asia/japan/kanto/ と /asia/japan/kanto/kanto-YYMMDD.osm.pbf が新構造。新latestのHEADで200またはリダイレクトを確認し、新パス・同一ホスト・7日以内のファイルのみHTTPSで1回取得する。GETはリダイレクトを追わない。旧一覧からの抽出方式を廃止する。これまでの失敗は維持し、公式変更に基づく修正後の明示検証を1回に限定する。取得成功はCIで確認するまで主張しない。

run 47379212508 では新URLの解決に成功（kanto-261203.osm.pbf）。528,928,352 bytes中431,562,752 bytesを300秒で取得したがcurl(28)の総時間上限で停止。TLS・容量上限はそのまま、総取得時間600秒とし、低速/停止が90秒続いたら終了する。自動再試行・並列ダウンロードはしない。今回の根本原因を修正した明示実行を一度だけ行う。


## 同一実地域カタログのPostGIS格納検証

既存の明示実行PBFワークフローに verify_catalog または regional-catalog-verification ラベルを追加する。別のダウンロードを増やさず、同じ一回のPBF取得・地域切り出し・OSRM確認で生成したcatalog.json/地域XMLとimport-reportのバイト数、SHA-256、元PBFの時点・出典・ライセンス情報を検査する。専用取込roleで使い捨てローカルSupabaseへ格納し、読取roleで全施設レコードの同一性、カテゴリ別の名称・地域検索、ID参照、半径250mの地理検索を確認する。検索・格納時間を記録するが負荷試験やSLAではない。地理距離は経路距離ではない。適用済みマイグレーションは維持し、試験データと一時ロール設定だけロールバックする。公開クラウドへの適用・データのGit登録・実在/現地営業の独立確認・公開承認はしない。通常CIでは入力改変と合成データ混入の拒否を検証し、外部取得は明示的な一回だけにする。
