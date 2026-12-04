# 技術構成（初期方針）

## 概要

README.mdの事業構想を実現するため、モノレポで開発する。
AIによる候補発見と、専用プログラムによる制約付き旅程最適化を分離する。

| 領域 | 方針 |
| --- | --- |
| フロントエンド | Next.js App Router / TypeScript / Tailwind CSS |
| UI・状態管理・地図 | shadcn/ui、TanStack Query、Zustand、MapLibre GL JS（導入は必要時） |
| API | Python 3.12 / FastAPI / Uvicorn / Pydantic |
| データ・認証 | Supabase PostgreSQL / PostGIS / Auth / 必要に応じてRealtime |
| 数理最適化 | Pythonの独立モジュール。ソルバー・定式化は別途合意 |
| AI推薦 | Pythonエージェント + OllamaでローカルLLMを検証 |
| 自動車 | OSRM + OSM |
| 公共交通 | OpenTripPlanner + OSM / GTFS（網羅性は未検証） |
| POI | Overture Maps / OpenStreetMap |
| 開発 | Docker Compose / npm / uv |
| CI | GitHub Actions |
| 本番候補 | Cloudflare Workers / Cloud Run / Supabase。経路検索とLLMは独立基盤 |

## システム境界

- frontend: AI対話、候補登録、優先度設定、地図、旅程比較。公開API URLだけをクライアントへ渡す。
- backend: 認証・権限制御、施設検索、AIのオーケストレーション、経路プロバイダー、旅程の計算・保存。
- optimization: HTTPや画面から独立した数理最適化モジュール。入力と出力の契約を担当者間で合意する。
- routing: 交通手段と出発時刻に対応するアダプター。経路情報の取得不能を正常結果と区別する。
- data-pipeline: 施設・交通データの取得と更新。ライセンスと出典を管理する。
- supabase: 利用者・旅行・訪問候補・旅程・対話履歴などの永続化と認証。

## デプロイ方針

developは検証用、mainは本番用とする。
PRおよびpushでCIを実行する。Cloudflareへのデプロイアダプターは実際のWorkers上での互換性を確認して設定する（公式推奨のvinextを第一候補、必要時OpenNextを比較）。
PythonはDockerイメージをArtifact Registry等へ登録しCloud Runへデプロイすることを想定する。Cloud RunはPORT環境変数を使用する。
長時間の最適化はAPIプロセスから分離できるようにし、実測の上でCloud Run Jobsや独立ワーカーを選ぶ。
デプロイの認証には短期資格情報（GCPのWorkload Identity Federation等）を優先する。
CIではDockerビルドの検証のみ行い、クラウドへのpushやdeployはまだ有効にしない。

## コストとセキュリティ

ローカル検証を基本とし、全国データや常時稼働サーバー、GPUサービスの契約は実測後に決める。
Cloud Runの最小インスタンス数は0、最大数や計算時間、利用回数を制限する。予算通知は上限保証ではない。
Supabaseの無料枠・DB容量・転送量を監視する。施設DBの分離可能性を確保する。
本番と検証のDB、認証情報、ユーザーデータを混在させない。秘密情報はGitに登録しない。
公開APIはJWT認証と所有権確認、リクエスト上限を設計する。Supabase RLSは公開テーブルに必須。

## 未確定事項

LLMモデル、最適化ソルバー、全国GTFSカバレッジ、施設データ容量、認証連携、課金、具体的な経路検索とLLMのホスティング先。
初期段階ではこれらを強制的に選定しない。

参考:
- https://developers.cloudflare.com/workers/framework-guides/web-apps/nextjs/
- https://cloud.google.com/run/docs/container-contract
- https://supabase.com/docs/guides/local-development
