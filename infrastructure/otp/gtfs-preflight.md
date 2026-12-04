# GTFSの地域限定検証

backend/app/services/routing/gtfs.py はGTFS ZIPの構造・必須列・容量・運行カレンダーの初期検査を行う。
これはOTPのグラフ構築前のチェックであり、実データの参照整合、運行日、タイムゾーン、乗換、例外運行、路線網羅性、利用許諾を保証しない。
GTFSの完全検証ツール、公式配布元、ライセンス、対象地域、取得日を別途記録する。
Flex等の特殊な仕様はこの初期チェックの対象外。国内の地域データで検証後、OpenTripPlannerの構築・検索アダプターを追加する。

参考: https://gtfs.org/documentation/schedule/reference/

## 指定運行日の監査（地域データ受領後）

バックエンドのディレクトリで以下のCLIを実行する。プレースホルダーは実際の取得元・取得日・版・利用条件の根拠で置き換える。ネットワークへの問い合わせは行わない。

```bash
uv run --locked python -m app.services.routing.gtfs_service /path/to/feed.zip \
  --date YYYY-MM-DD --region '対象地域' \
  --source-url 'https://配布元の公開ページ' \
  --license-evidence '利用条件のURL・文書版' \
  --retrieved-on YYYY-MM-DD --dataset-version '実データ版'
```

- `calendar.txt` の曜日・開始終了日と `calendar_dates.txt` の追加/除外を照合し、`trips.txt` の参照を検査。指定日ごとの有効な便レコード数・路線ID数、宣言された日付範囲、agency_timezoneをJSONに記録する。calendar_datesのみのフィードも対応。
- `scheduled_trips_present`（該当日の便レコードあり）、`no_scheduled_trips_in_span`（日付範囲内で便レコードなし）、`outside_declared_span`（宣言範囲外）、`unknown`（構造・参照不正、読み込み不能、容量上限等）を区別。便レコード数は頻度運行の実発車数や実際の運行を示さず、前日運行日の24時以降の運行は別途照合する。日付範囲は地域の交通網全体やフィードの完全性を保証しない。
- 地域・出典・利用条件の根拠・取得日・データ版・ZIPのSHA-256を記録。商用利用可否を自動認定しない。元データや公開報告を保存する場合は実際の利用条件を確認する。
- 14日、各表50万行、圧縮/展開サイズ500MBの暫定検証上限。終了コード0は監査完了（便なしを含む）、1は監査不能、2はCLI入力不正。
- これは地域データの受領時の事前監査であり、GTFSの完全な検証器ではない。停留所・stop_times・頻度運行・経路網、OTPグラフ、乗換待ち時間、実地域のデータ許諾は別途。現在の試験データは合成データのみ。
