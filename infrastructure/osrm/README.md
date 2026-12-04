# OSRM

対象地域のOSMデータから車用グラフを生成し、Route / Table APIを検証する。
データ取得先・更新方法・コンテナバージョン・ライセンスを検証時に記録する。
グラフやPBFをGitへ登録しない。公共デモサーバーを本番の依存先にしない。

## 地域グラフの構築
OSRM v26.9.0を固定。承認済みのOSM地域切り出しファイルを専用ディレクトリに置く。データ版、出典、ライセンス、取得日と対象範囲を記録する。

    sh infrastructure/osrm/build-graph.sh data/osrm-region region.osm.pbf
    docker run --rm -p 127.0.0.1:5000:5000 --mount "type=bind,source=$(pwd)/data/osrm-region,target=/data,readonly" ghcr.io/project-osrm/osrm-backend:v26.9.0-debian osrm-routed --algorithm mld /data/region.osrm

ネイティブ起動FastAPIでは OSRM_BASE_URL=http://127.0.0.1:5000 を設定する。Docker間の接続はネットワークを明示する。
CIは人工の道路ネットワークを構築して実OSRMのRoute/Table応答を検証する。実際の道路データ・精度・全国の必要メモリは未検証。人工グラフは本番利用禁止。
参考: https://github.com/Project-OSRM/osrm-backend
