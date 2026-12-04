# 経路検索の開発用診断API

POST /api/v1/routing/route は APP_ENV=local のみ使用できる。
origin/destinationはlatitudeとlongitude、transportはcarまたはpublic_transport、departureはタイムゾーン付き日時。
OSRM_BASE_URLまたはOTP_BASE_URLで設定済みのプロバイダーを利用する。利用者の入力URLには接続しない。
route_foundはロード済みグラフに基づく所要時間（秒）・距離（m）、no_routeはプロバイダーが明示的に接続なしと返した場合。未設定・データ不足・通信失敗は503。
自動車は静的推定、公共交通は時刻表に基づく。旅程全体の実現可能性・現在の運行・渋滞を保証しない。
実OSRMの人工グラフを使うCIを追加した。実地域データや実OTP、全国対応は別途検証する。
