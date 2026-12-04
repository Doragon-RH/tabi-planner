# 旅行計画データモデル（設計案）

現段階ではAPI入出力モデルのみ実装する。以下は永続化のための設計案であり、DBスキーマやマイグレーションは未適用。

| エンティティ | 目的・主な項目 |
| --- | --- |
| trips | id、owner_id、title、region、interests、開始日・終了日、移動手段、出発地点・到着地点、食事提案希望、revision |
| trip_days | trip_id、date、活動開始・終了時刻、移動上限、宿泊条件 |
| trip_candidates | id、trip_id、facility_id（任意）、手動登録位置のスナップショット、カテゴリ、優先度、滞在時間、追加経路 |
| places | 施設ID、名称、位置、カテゴリ、営業時間（不明を許容）、出典、更新情報 |
| place_sources | OSM/Overture等の原本ID、データ版、ライセンス。統合条件を検証してから物理設計 |
| optimization_jobs | id、trip_id、入力revision、状態、開始・終了、データ版、ソルバー情報 |
| itineraries | id、job_id、評価方針、実行可能性、合計訪問数・移動時間・滞在時間 |
| itinerary_items | itinerary_id、日付、順番、種別（訪問／移動／食事／宿泊等）、地点参照、時刻、移動根拠 |
| itinerary_exclusions | itinerary_id、candidate_id、除外理由（確認できた場合のみ） |
| conversations / messages | trip_id、会話、推薦された施設ID。AI推薦と候補採用は別管理 |

## 設計上の注意
- trips.owner_id はSupabase AuthのユーザーIDを参照する。子テーブルは親tripの所有権を確認するRLSを設計する。
- ユーザーが登録した候補は最適化で削除せず、各旅程における採否を別に保存する。
- 候補採用や日程の変更でrevisionを更新し、古い計算結果と混同しない。
- AIの推薦理由は施設情報の事実と区別する。AIが返した施設IDは検索結果と照合する。
- 施設名の重複を許容し、施設ID・位置情報で同一性を確認する。
- 時刻は日本国内の活動時刻を基本とする。運行時刻の扱い（深夜便・日跨ぎ）は経路設計で詳細化する。
- 施設原本データとユーザーデータを分離し、POI DBを将来分離できるようにする。
- 公開スキーマのテーブルはRLSを有効化し、必要な操作だけ付与する。サービスキーをフロントへ公開しない。
- 初回のDB設計時にローカルSupabase CLIで生成・検証する。現時点で本番DBへの変更は行わない。
