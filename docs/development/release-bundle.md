# 初期公開の設定生成とリリース手順

> **2026-12-05 方針更新:** 今後の公開先・費用判断は[長期低コスト運用方針](../architecture/low-cost-operation.md)に従う。以下のCloud Run / Gurobi前提の手順は既存実装・開発時の検証記録として保持する。OCI / HiGHS向けに移行・再検証するまで、そのまま新規契約・本番稼働を行わない。

コードの準備と外部サービスでの設定を分離する。release-config.example.json は架空値・すべての公開機能を無効にした例。実際の検証/本番環境の値を非コミットファイルへコピーし、両環境のorigin・公開キー・承認フラグを確認してから以下を実行する。

```sh
cd backend
uv run --locked python -m scripts.release_bundle ../infrastructure/release-config.example.json \
  --environment preview --output ../.release-bundle/preview
```

フロント用のsource可能なfrontend.env.sh、API用のapi.env、必要時のみ独立worker.env、plan.jsonを新規ディレクトリに生成する。既存ファイルは上書きしない。公開用キーと非秘密設定だけを含み、秘密値は含めない。設定を実際に有効にする場合は別途ライセンス・出典を審査し、--catalog-sha256 と --catalog-reviewed、両経路サービスの --osrm-origin / --otp-origin を指定する。実際のレビューなしに承認フラグを設定しない。previewでもソルバー審査を要求する。アカウント登録が含まれる場合は公開設定のメールレビューからフロントビルド用の値を生成する。

plan.jsonのapi_dockerfileとworker_dockerfileは既存のイメージから選択する。workerの資格情報はAPIと共有しない。公開側の環境変数にDB資格情報を追加する際はSecret Managerと専用ログイン・CA/ライセンスの独立マウントを使用する。planのsecret settingsは設定名の一覧であって値ではない。APIの暫定設定は最小0、最大2、同時8（変更可能）。最大インスタンス数は厳密な費用上限ではない。

## ローカルでビルドする

```sh
cd frontend
. ../.release-bundle/preview/frontend.env.sh
npm ci
npm run build:hosted
```

生成されるoutを既存CIで検証する。APIとworkerもplan.jsonで指定したDockerfileからビルドし、既存CIとローカルロールバック試験を通す。クラウドへpush/deployする前に、正しい環境、Git commit、immutable image digest、DB migration、ロールバック方法を確認する。

## 次の段階（実環境が必要）

1. 検証用のクラウド・DB・Auth/メール、経路エンジン、商用ソルバーの許諾を準備し、環境を分離する。
2. 審査済みの施設/道路/GTFSを取り込み、正式なread-only digestとカバレッジを設定する。
3. API・workerの別々の資格情報とSecret Managerを用意し、予算通知とインスタンス制限を実設定する。
4. 検証環境へ不変イメージと静的フロントを配信し、実メール・ログイン・保存・旅程・利用制限・障害復旧をE2E確認する。
5. 費用と利用規約・プライバシーを確認して本番の承認値と公開範囲を設定する。mainへの昇格は別途判断する。

生成CLIはクラウド接続やデプロイをしない。Cloud Runの環境変数ファイルは既存設定の置換に注意し、Secret Manager等の秘密設定を削除しないように確認する。CIは架空値で検査し、実環境の可否・商用利用は保証しない。

公式: https://docs.cloud.google.com/run/docs/configuring/services/environment-variables 、https://docs.cloud.google.com/run/docs/configuring/max-instances
