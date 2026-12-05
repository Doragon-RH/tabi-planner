# 技術構成

2026-12-05決定: 今後の公開構成・費用判断は[長期低コスト運用方針](low-cost-operation.md)を優先する。既存のCloud Run / Gurobi向け実装・検証は保持し、目標構成へ段階的に移行する。

## 概要

README.mdの事業構想を実現するため、モノレポで開発する。
AIによる候補発見と、専用プログラムによる制約付き旅程最適化を分離する。

| 領域 | 方針 |
| --- | --- |
| フロントエンド | Next.js App Router / TypeScript / Tailwind CSS |
| UI・状態管理・地図 | shadcn/ui、TanStack Query、Zustand、MapLibre GL JS（導入は必要時） |
| API | Python 3.12 / FastAPI / Uvicorn / Pydantic |
| データ・認証 | Supabase PostgreSQL / PostGIS / Auth / 必要に応じてRealtime |
| 数理最適化 | Pythonの独立モジュール。既存定式化を維持し、商用利用可能なHiGHSを本番用に追加する方針（未実装） |
| AI推薦 | Pythonエージェント + OllamaでローカルLLMを検証 |
| 自動車 | OSRM + OSM |
| 公共交通 | OpenTripPlanner + OSM / GTFS（網羅性は未検証） |
| POI | Overture Maps / OpenStreetMap |
| 開発 | Docker Compose / npm / uv |
| CI | GitHub Actions |
| 本番目標 | Cloudflare Workers Static Assets / Supabase Free / OCI Always Free。API・計算ワーカー・経路エンジンは無料Arm環境での集約を検証。Cloud Runは代替候補 |

## システム境界

- frontend: AI対話、候補登録、優先度設定、地図、旅程比較。公開API URLだけをクライアントへ渡す。
- backend: 認証・権限制御、施設検索、AIのオーケストレーション、経路プロバイダー、旅程の計算・保存。
- optimization: HTTPや画面から独立した数理最適化モジュール。入力と出力の契約を担当者間で合意する。
- routing: 交通手段と出発時刻に対応するアダプター。経路情報の取得不能を正常結果と区別する。
- data-pipeline: 施設・交通データの取得と更新。ライセンスと出典を管理する。
- supabase: 利用者・旅行・訪問候補・旅程・対話履歴などの永続化と認証。

## デプロイ方針

developは検証用、mainは本番用とする。
PRおよびpushでCIを実行する。Cloudflareは既存のNext.js静的出力を使用し、実環境の配信を確認する。
Pythonは既存Dockerイメージを活用し、OCI無料Arm環境でAPIと独立計算ワーカー、経路エンジンを検証する。Cloud Run向けの既存検証は移行・代替のために保持する。
長時間の最適化はAPIプロセスから分離し、共有キュー・権限・障害復旧の境界を維持する。
デプロイの認証には短期資格情報を優先し、環境ごとの権限・秘密情報を分離する。
CIではDockerビルドの検証のみ行い、クラウドへのpushやdeployはまだ有効にしない。

## コストとセキュリティ

恒常無料枠と商用利用可能なOSSを中心に、学生特典終了後も維持できる構成を目指す。全国データや追加の常時稼働サーバー、GPUサービスは実測と費用確認・承認後に検討する。
計算時間・同時実行・利用回数と全体の資源消費を制限する。予算通知は上限保証ではない。無料枠の上限接近時は縮退・停止できるようにする。
Supabaseの無料枠・DB容量・転送量を監視する。施設DBの分離可能性を確保する。
本番と検証のDB、認証情報、ユーザーデータを混在させない。秘密情報はGitに登録しない。
公開APIはJWT認証と所有権確認、リクエスト上限を設計する。Supabase RLSは公開テーブルに必須。

## 未確定事項

HiGHSの適合性・性能、OCI Arm上の稼働・容量と無料枠、LLMモデルの公開可否、GTFSカバレッジ、施設データ容量、実認証連携、課金、具体的な経路検索とLLMの配置。目標構成は決定済みだが、実環境の設定・契約・商用利用条件・公開は未検証。

参考:
- https://developers.cloudflare.com/workers/framework-guides/web-apps/nextjs/
- https://cloud.google.com/run/docs/container-contract
- https://supabase.com/docs/guides/local-development
