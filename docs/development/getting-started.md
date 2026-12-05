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
uv sync --locked
uv run uvicorn app.main:app --reload --port 8080
```

## 2. フロントエンド

別ターミナルで:

```sh
cd frontend
cp .env.example .env.local
npm ci
npm run dev
```

http://localhost:3000 で旅行計画の開発画面を開き、候補や旅行条件を入力して「旅行条件を確認」を押す。画面下部の開発者向けメニューからAPIの疎通も確認できる。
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

CIで生成したpackage-lock.jsonとuv.lockをコミット済み。通常の開発ではnpm ci / uv sync --lockedを使用し、依存関係を変更する場合のみlockfileを更新する。

## 4. ローカル施設データ・任意のLLM

```sh
docker compose --profile ai up -d ollama
docker compose exec ollama ollama list
```

モデルはライセンス・日本語品質を確認して別途選定し、明示的に取得する。ルートの .env に OLLAMA_BASE_URL=http://ollama:11434 と OLLAMA_MODEL を設定する。
承認済みの正規化済み地域カタログを data/catalog.json に保存し、PLACE_CATALOG_PATH=/app/data/catalog.json を設定する。data はDockerに読み取り専用でマウントされ、Gitには登録しない。
設定変更時はバックエンドを再起動する。モデル取得とデータ取り込みは自動で行わない。

## 5. DB・経路検索

Supabase CLIでのローカル初期化はsupabase/README.mdを参照。DockerバックエンドはSUPABASE_URL・SUPABASE_PUBLISHABLE_KEYを設定可能。ローカルSupabaseのHTTPループバックにはネイティブ起動のFastAPIを使う。実クラウド接続は承認済みの検証環境に限定する。
OSRM・OTPはデータ検証後に起動設定を追加する。現在のAPI疎通には不要。
クラウド契約・認証情報・課金は不要な段階。

ローカルLLMとカタログを設定し、推薦機能を試す場合だけ frontend/.env.local に NEXT_PUBLIC_LOCAL_RECOMMENDATIONS=1 を設定してフロントエンドを再起動する。既定および公開用ビルドでは推薦UIを表示しない。手動候補検索・追加・旅行計画は引き続き利用可能。公開設定検査ではこの値を0に限定し、バックエンド側の公開環境での推薦拒否も維持する。
