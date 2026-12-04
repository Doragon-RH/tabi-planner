# Routing

OSRM（自動車）と将来のOpenTripPlanner（公共交通）の共通境界を contracts.py に置く。
OSRMのRoute/Tableアダプターはosrm.py。base URLは管理側が明示し、利用者の入力をそのままURLにしない。
所要時間は秒、距離はm。OSRMは静的な道路経路の推定であり、リアルタイム渋滞や駐車時間は未対応。
NoRouteと通信・データ・不正応答の失敗を区別し、行列の到達不能セルはnullとして保持する。
ユニットテストはHTTP応答を模擬する。実エンジン起動・地域データでの精度検証、API連携は未完了。
参考: https://project-osrm.org/docs/v5.24.0/api/
