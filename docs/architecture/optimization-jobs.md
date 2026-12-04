# 最適化ジョブの状態管理

入力revisionと下書きのコピーを保存し、queued → running → completed/failed/cancelled と遷移させる。
同一利用者・旅行・revisionの実行中ジョブは重複させない。キャンセル済みジョブに遅れて届いた計算結果を採用しない。
completedは計算処理の終了であり、実行可能解が存在することを意味しない。
初期実装は単一プロセスのインメモリ参照実装であり、公開API・ワーカー・DB・Realtimeへの接続、認証、タイムアウト、永続化は未対応。
本番ではSupabase等のDBトランザクションによるジョブ確保、worker lease、再試行、結果revision照合を設計する。
