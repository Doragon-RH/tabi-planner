# GTFSの地域限定検証

backend/app/services/routing/gtfs.py はGTFS ZIPの構造・必須列・容量・運行カレンダーの初期検査を行う。
これはOTPのグラフ構築前のチェックであり、実データの参照整合、運行日、タイムゾーン、乗換、例外運行、路線網羅性、利用許諾を保証しない。
GTFSの完全検証ツール、公式配布元、ライセンス、対象地域、取得日を別途記録する。
Flex等の特殊な仕様はこの初期チェックの対象外。国内の地域データで検証後、OpenTripPlannerの構築・検索アダプターを追加する。

参考: https://gtfs.org/documentation/schedule/reference/
