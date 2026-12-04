# GTFSの地域限定検証

backend/app/services/routing/gtfs.py はGTFS ZIPの構造・必須列・容量・運行カレンダーの初期検査を行う。
これはOTPのグラフ構築前の限定チェックであり、乗換、運行の実在、路線網羅性、利用許諾を保証しない。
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
- これは地域データの受領時の事前監査であり、GTFSの完全な検証器ではない。固定停留所とstop_timesの参照・時刻検査を追加した。頻度運行の展開・経路網、OTPグラフ、乗換待ち時間、実地域のデータ許諾は別途。現在の試験データは合成データのみ。


## 固定停留所の時刻・参照整合監査

運行日監査と同時に agency_timezone がローカルのIANAタイムゾーンDBで認識されるか、停留所ID・親駅・緯度経度、便と乗降可能な停留所への参照、各便の2件以上の停車記録、停車順序の一意性、到着から出発および次停留所までの時刻の非減少を検証する。CSVの並び順は要求しない。最初と最後の停留所には時刻の組が必要で、中間のtimepoint=0の両時刻省略は許容し補間しない。24:00:00以降は運行日の延長として扱い、0時に巻き戻さない。実際の暦日別の発車数への変換はしない。

JSONの stop_audit には乗降可能停留所数、停車レコード数、停車時刻付き便数（中間の未入力を含む）、24時以降の出発を持つレコード数、未入力の中間停車数、frequencies.txtの有無を記録。不正・未対応の固定停留所データ・上限超過は全指定日をunknownとし、便なしと混同しない。1表50万行、時刻の時は3桁まで、停車順序は10桁までの開発用範囲に限定する。Flex、frequency展開、乗換規則、完全なGTFS準拠検証、実OTPサーバー・実地域の運行日は後続。参考: https://gtfs.org/documentation/schedule/reference/


## 台東区コミュニティバスの実データ監査

地域検証用に「めぐりん」を選ぶ。公式データカタログのCC BY 4.0表示を根拠とし、現行版を無認証公開URLから一度だけ取得する。鍵付きAPIへの切替や登録は行わない。公式カタログ: https://ckan.odpt.org/ja/dataset/tokyo_taito_city_megurin_ccby40 、取得先: https://api-public.odpt.org/api/v4/files/odpt/TokyoTaitoCity/megurinCCBY40.zip?date=current 。クレジットは台東区 / Taito City Office、データ名、CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/) と加工内容を記載し、公開時は配布元の最新条件も確認する。

Regional PBF Verificationに独立のGTFS監査jobを追加し、明示実行時だけ取得する。JSTの取得日から7日間、固定停留所・運行便・日付を監査する。元ZIPは20MB上限、取得後消去し、SHA-256を取得版の識別子とする。全件unknownや期間外だけでは成功としない。実際の乗車・運行、他事業者の網羅性、乗換、実地域のOTPグラフ構築、商用サービス全体の利用条件の確認は別途。上野の小範囲の道路グラフは台東区全域のバス経路を網羅しない。取得失敗の場合は未検証とする。


### 2026-12-04 実データ取得・監査結果

GitHub Actions run 47345320414 のGTFS監査は成功。配布元: 台東区コミュニティバス（CC BY 4.0表記）。元ZIPのSHA-256: 94c57169a55b4c93aec0cc293a39928c02ca7012b188669ffd578aae59a96274。宣言運行期間2026-03-01〜2027-12-31、JST、4路線、乗降停留所127件、停車レコード8261件、便レコード290件。2026-12-04〜10の各日で有効便レコードは171,119,119,171,171,171,171。監査エラー0件、frequencyなし。実際の運行・乗車人数・商用サービスの適法性を保証する結果ではない。

同runの道路データ取得は、latestのリダイレクトがHTTPを指定したためHTTPS制限で停止。公式の変更告知 https://blog.geofabrik.de/index.php/2025/07/24/download-geofabrik-de-to-use-http-redirects-for-latest-files/ に従い、HEADでリダイレクト先を確認し、同一ホストの関東の日付付きPBFだけHTTPSで直接取得する。別ホスト・資格情報・クエリ等は拒否。HTTP通信を許可する変更はしない。取得成功後に実道路の検証結果を別途記録する。

再試行 run 47376193503 でもlatestのredirect先は厳格な同一ホスト・ファイル名検査で拒否された。GTFS監査は再び成功。次は公式HTTPS一覧（kanto.html）に列挙された7日以内の日付付きPBFのうち最新の1件を選び、外部リンク・相対パスの移動・クエリ・将来日付を拒否して取得する。latestリダイレクト自体を使わず、HTTPに緩和しない。取得できない場合は自動再試行を行わない。
