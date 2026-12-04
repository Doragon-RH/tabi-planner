# Supabase

PostgreSQL + PostGIS、Auth、必要に応じてRealtimeを使用する。
開発・CIではCLI 3.5.0による使い捨てローカルDBで旅行下書きの初期スキーマとRLSを検証する。Hosted projectは作成・linkしない。
config.jsoncと初回migrationはCLI 3.5.0で生成し、実際のローカルDBでRLSテストを実行してコミットした。今後の変更もCLIで新しいmigrationを生成する。

```sh
supabase db start
supabase test db
supabase db lint --schema public --level error
supabase stop
```

旅行下書きはJSONBで保存し、auth.uid()の所有権・非匿名の確認、列単位の書き込み権限、revisionの自動更新を使う。
更新・削除のrevision条件は現段階ではFastAPIで強制する。直接Data APIへの書き込みにも競合条件を強制するには、後続でRPC等を設計する。
施設のPostGIS格納・ライセンス別原本管理、実Auth/PostgRESTの統合試験は別途行う。
クライアントはpublishable keyのみ。サービスキー・DBパスワードを公開しない。
参考: https://supabase.com/docs/guides/local-development
