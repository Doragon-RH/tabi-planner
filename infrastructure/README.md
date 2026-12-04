# Infrastructure

- frontend: Cloudflare Workers（Next.js）。アダプター導入と互換性検証はデプロイ準備時に実施。
- backend: FastAPIをDocker化。Cloud Runを第一候補とする。
- database: Supabase。
- routing: OSRM / OpenTripPlanner。開発時は地域限定データでローカル稼働。
- LLM: Ollamaによるローカル実行。本番の推論基盤は未確定。

この初期コミットではCloudflare、GCP、Supabaseのリソースは作成せず、デプロイも実行しない。
