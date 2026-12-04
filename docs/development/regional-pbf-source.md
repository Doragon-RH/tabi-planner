# 関東PBFの安全な取得経路（未検証）

Refs #3, #6

上野周辺の施設・自動車経路の同一OSMスナップショットによる検証。OverpassはHTTP 502が2回。Geofabrikの明示実行ではrun 47345320414でHTTPへのredirectを拒否、47376193503で同一配布元の日付付きURLとして解決できず拒否、47376832633で公式HTTPS一覧から7日以内の対象リンクを選べず停止した。HTTPS限定・800MB上限・自動リトライなしを維持する。実施設・道路検証は未成功。公式配布先 https://download.geofabrik.de/asia/japan/kanto.html 。公開一覧のrecent fileのみを選ぶ試験を追加し、実取得不能の場合はoperatorが利用条件を確認したPBFを別途用意して既存scripts.regional_pbfで切り出す。頻繁な外部取得を避け、今回の自動再試行を終了する。台東区実GTFSの独立成功は#82に分離する。
