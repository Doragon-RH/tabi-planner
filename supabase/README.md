# Supabase

PostgreSQL + PostGIS、Auth、必要に応じてRealtimeを使用する。
この段階ではプロジェクトの作成、テーブル定義、認証接続は行わない。

初回のスキーマ設計時にリポジトリルートで公式Supabase CLIを用いて `supabase init`、`supabase start` を実施する。
マイグレーションの生成・検証はCLIで実施し、`migrations/` にコミットする。実クラウドDBへの適用は別途承認後に行う。

- ユーザーの旅行データは所有者を確認し、公開スキーマのテーブルにはRLSを設定する。
- クライアントにはpublishable keyのみ公開可能。secret keyやservice_role key、DBパスワードは公開しない。
- FastAPIでJWTを検証し、所有権と操作権限も検証する。
- OSMとOvertureの出典、利用条件、更新履歴は追跡する。
- 全国施設データの容量・インデックス性能が無料枠を超える場合は施設DBの分離も検討する。
- スキーマ管理をSupabase SQLマイグレーションに統一する方針。Alembicとの二重管理は避ける。

参考: https://supabase.com/docs/guides/local-development
