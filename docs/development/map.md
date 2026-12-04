# 訪問候補地図

MapLibre GL JS 6.20.0とOpenFreeMapのスタイルを使用する。地図は利用者が明示的に開くまで読み込まない。
NEXT_PUBLIC_MAP_STYLE_URLで配信元を変更できる。配信元は利用規約と商用利用条件を確認して運用する。OpenFreeMapの公開サービスにはSLAがない。
候補の緯度経度と3段階の優先度をピンで表示し、ピンをクリックすると候補一覧に移動する。位置未確定の候補はリストに残る。
手動ピンは地点選択と名前の入力後に候補登録する。実在施設としての確認は別途必要。
WebGL非対応・地図通信エラーでも旅行の入力は保持する。地図を開くと配信元に表示範囲のタイルが要求されるため、個人情報や旅行名を送信しない。
workerとsharedのESMを依存パッケージからpublic/maplibreへビルド時にコピーする。生成物はGit管理しない。
CIは外部配信に依存せずテスト専用の背景スタイルで実ブラウザ操作を試験する。公開スタイルの描画、Cloudflare上でのアセット配信・CSPは別途検証。

参考: https://maplibre.org/maplibre-gl-js/docs/ / https://openfreemap.org/quick_start/
