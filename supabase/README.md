# Supabase

PostgreSQL + PostGIS、Auth、必要に応じてRealtimeを使用する。
開発・CIではCLI 3.5.0による使い捨てローカルDBで旅行下書きの初期スキーマとRLSを検証する。Hosted projectは作成・linkしない。
config.jsoncと初回migrationはCLI 3.5.0で生成し、実際のローカルDBでRLSテストを実行してコミットした。共有キューの `20261204110720_optimization_queue.sql` もCLI 3.5.0が生成した正式migrationとして追跡する。Database CIは一時migrationを作らず、2件の追跡済みmigrationを新規ローカルDBに適用して、権限・並行実行・lease・revision・削除を検証する。クラウド適用、実行ロールの本番付与、API/worker接続は別途レビューする。今後の変更もCLIで新しいmigrationを生成する。

```sh
supabase db start
supabase test db
supabase db lint --schema public --level error
supabase db lint --schema tabi_queue --level error
supabase db advisors
supabase migration list
supabase stop
```

旅行下書きはJSONBで保存し、auth.uid()の所有権・非匿名の確認、列単位の書き込み権限、revisionの自動更新を使う。
更新・削除のrevision条件は現段階ではFastAPIで強制する。直接Data APIへの書き込みにも競合条件を強制するには、後続でRPC等を設計する。
施設のPostGIS格納・ライセンス別原本管理、実Auth/PostgRESTの統合試験は別途行う。
クライアントはpublishable keyのみ。サービスキー・DBパスワードを公開しない。
参考: https://supabase.com/docs/guides/local-development
