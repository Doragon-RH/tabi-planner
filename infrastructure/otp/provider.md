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


## 駅・路線・乗換区間の保存

GTFS GraphQLのItinerary.numberOfTransfersとLeg.mode/from/to/start/end/route/headsign/interlineWithPreviousLegを参照し、最早到着を選択した同じ旅程の詳細だけを使う。区間時刻はestimated.timeがある場合はそれを、ない場合はscheduledTimeを使用し、問い合わせの時刻帯へ正規化する。現在の旅程最適化はJST。利用者の出発指定から最終到着までの経過秒数は従来どおり初期待ち・乗換待ちを含む。

- 求解後の経路再検証で得た詳細をPlan.travel_legs[].transit_detailsへ保存。区間順・時刻範囲・到着一致を再照合し、路線名や停留所名の欠損は推定しない。乗換回数はエンジン提供値のみ。同じ車両を乗り続ける区間は明示する。
- 1区間12セグメント、各名称120文字の暫定上限。詳細不正・過長の場合は集約された移動時間を維持し、詳細未取得と表示する。子プロセスの応答1MB制限を超える場合は全セグメント詳細を除外して保存する（途中で切らない）。過去の結果も引き続き読める。
- GraphQLスキーマの参照先: https://docs.opentripplanner.org/api/dev-2.x/graphql-gtfs/types/Leg
- https://docs.opentripplanner.org/api/dev-2.x/graphql-gtfs/types/Itinerary
- https://docs.opentripplanner.org/api/dev-2.x/graphql-gtfs/types/LegTime
- 公式開発版APIの契約に基づいた模擬応答試験。実サーバーのバージョン差や経路グラフの検証、運賃、リアルタイムの保証、実際の乗り場・徒歩詳細・地図経路形状は未対応。


## 合成GTFS/道路網による実OTPサーバー検証

OTP Integration CIを開発向けPRの関連変更・手動実行に限定して追加する。安定版2.10.0のコンテナタグを固定し、Ubuntuのosmium-toolで自作の合成道路XMLをPBF化する。合成GTFSの2便と運行日例外を固定日付で生成し、IANA Asia/Tokyoの時刻を指定してグラフ構築・保存・読込、127.0.0.1のみのGraphQL問い合わせを検証する。2つの出発時刻に対して同じ予定バスの発着時刻が得られ、経過時間に初期待ちが含まれることを確認する。除外日の検索結果が不明な場合は、到達不能を証明した扱いにしない。試験用データは全て自作で実在の運行・道路を示さない。イメージ取得、グラフ構築、実API互換性はCI成功時にのみ検証済みとする。実地域の許諾、乗換、徒歩・実運行精度、全国網羅性は別途。参考: https://docs.opentripplanner.org/en/v2.10.0/Changelog/ 、https://docs.opentripplanner.org/en/dev-2.x/Container-Image/ 、https://docs.opentripplanner.org/en/latest/BuildConfiguration/


## 公共交通の実ソルバー・独立ワーカー連携

OTP Integration CIは合成GTFS/歩行グラフから実OTPを起動し、評価用Gurobi 14.0.0とSQLite永続キューを使用する独立ワーカーまで検証する。狭い営業時間の必須3候補に対し、始点から予定バスを利用して訪問し、待ち時間、発着時刻、訪問時刻、経路形状、結果の再取得を検査する。運休例外日には実徒歩経路は存在するが、始めの必須施設の時間枠に到達できない場合のinfeasibleを区別する。実地域の公共交通、PostgreSQL接続との同時統合、商用ソルバー、全国規模の性能はまだ検証しない。


## 実地域のGTFS全体に合わせた道路抽出と時刻表照合

scripts.regional_otp prepare はローカルにある確認済みGTFSとOSM PBFのみを使う。GTFS ZIPの圧縮・展開サイズ・ファイル名・行数・固定停留所・運行日・Asia/Tokyoを検査。全停留所とshapes.txtの座標の外接範囲に0.02度の余白を加えて道路PBFを切り出す（幅・高さ0.3度以内、切り出し80MB以内）。道路wayの参照を検証し、出典・元PBFの日時とハッシュ・切り出しハッシュ・GTFSハッシュ・運行日・対象範囲を別記録する。境界をまたぐ全relationや道路の網羅性は保証しない。

対象運行日に実際に予定されている固定停留所バスの候補ODを最大6件選び、実OTP GraphQLのBUS区間の路線名・乗降停留所名・発着時刻が同じGTFSの有効便に存在するか照合する。徒歩のみ、照合不能、通信障害を成功とみなさない。形状付きの照合成功が1件以上なら地域接続試験成功とし、全路線・全時刻の検証や現地精度・商用利用の承認とは区別する。合成CIでも同じ入力準備と照合を実行する。

Regional PBF Verification の手動入力 verify_transit=true または regional-transit-verification ラベルを明示した場合に限り、既存の関東PBF取得を共用して実めぐりんGTFSとOTPを検証する。通常CIは合成データのみ。実データ取得の自動反復・公開サーバー依存・契約・データのGitへの登録は行わない。


## バスから鉄道への乗換試験（合成データ）

既存の単一路線・最適化ワーカー試験に加え、別の合成GTFS/OSMグラフでバスから鉄道へ乗り換える経路を実OTPで確認する。バス09:06〜09:12、鉄道09:19〜09:24、7分の乗換間隔、乗換数1、両交通手段の経路形状、異なる検索開始時刻から同じ到着時刻を得ることを検査する。最初のバスに乗り遅れた検索は同一到着時刻を返さず、運休例外日にはバス・鉄道を使う旅程を返さない（探索結果不明と到達不能は区別）。全て架空の時刻・停留所・路線で、実鉄道データの商用許諾・路線網羅性・乗換精度の検証ではない。本番設定は変更しない。
