# OTP経路検索アダプター

OtpProviderはGTFS GraphQLのplanConnectionを使う。出発日時はタイムゾーン付き、最大8件・検索窓2時間の候補から最も早く到着する結果を取得する。
初期待ち時間を含む出発指定時刻からの経過秒数を返す。距離が不明ならnull。
データ範囲外、運行期間外、検索窓内未発見、GraphQL障害はRoutingUnavailableとし、到達不能とは区別する。
明示的な両モードの接続なしのみNoneとする。結果はロードされたグラフと検索範囲に限定される。
実際のOTPバージョン固定・国内GTFSの取得許諾・グラフ構築・運行日の実測は別途必要。現時点はモックテストのみ。

参考:
- https://docs.opentripplanner.org/api/dev-2.x/graphql-gtfs/queries/planConnection
- https://docs.opentripplanner.org/api/dev-2.x/graphql-gtfs/types/RoutingErrorCode
- https://docs.opentripplanner.org/en/dev-2.x/apis/GTFS-GraphQL-API/

## 旅程最適化との接続

ローカルワーカーで保存済みtransport=public_transportを選ぶとOTP_BASE_URLを使用し、時刻依存ネットワークに接続する。自動車のOSRMへのフォールバックはしない。OTPのplanConnectionの開発版API文書では、デフォルトで全公共交通モードと徒歩（直接移動・駅へのアクセス・駅からの移動・乗換）を使用する。現状の問い合わせはその仕様を前提とし、実際のサーバーバージョンは未検証。完全同一座標は移動不要として0秒・0mを返す。ネットワーク生成の上限120問い合わせと30秒の計算期限、再検証の同一期限を維持。実GTFSグラフの構築・ライセンス確認・乗換詳細は別途。
