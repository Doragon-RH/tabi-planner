# 開発環境の起動

必要なもの: Node.js 22、npm、Python 3.12、uv、Docker Compose。

## 1. バックエンド

リポジトリのルートで:

```sh
docker compose up --build backend
curl http://localhost:8080/health
```

Dockerを使用しない場合:

```sh
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8080
```

## 2. フロントエンド

別ターミナルで:

```sh
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

http://localhost:3000 で開発画面を開き、「API接続を確認」を押す。
APIのOpenAPI UIはローカル環境のみ http://localhost:8080/docs に公開する。
ヘルスチェックはAPIの稼働確認であり、DBやLLM・経路検索の動作を保証しない。

## 3. テスト

```sh
cd frontend
npm run lint
npm run typecheck
npm run build
```

別途、ルートから:

```sh
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest
```

初期コミットでは依存解決済みlockfileが未生成。初回の依存インストール・CIで検証したpackage-lock.jsonとuv.lockをコミットし、それ以降npm ci / uv sync --lockedを使用する。ダミーのlockfileは置かない。

## 4. 任意のローカルLLM

```sh
docker compose --profile ai up -d ollama
docker compose exec ollama ollama list
```

モデルはライセンス・日本語品質を確認して別途選定し、明示的に取得する。
OllamaへのAPI連携はまだ未実装。

## 5. DB・経路検索

Supabase CLIでのローカル初期化はsupabase/README.mdを参照。
OSRM・OTPはデータ検証後に起動設定を追加する。現在のAPI疎通には不要。
クラウド契約・認証情報・課金は不要な段階。
