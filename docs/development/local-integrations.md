# ローカル統合環境

ルートの .env.example を .env にコピーし、必要な機能だけ明示的に設定する。
Docker Composeのbackendは127.0.0.1:8080のみ公開し、dataディレクトリを読み取り専用でマウントする。
施設カタログやLLMモデルの取得・クラウド接続は自動で開始しない。

| 設定 | 役割 |
| --- | --- |
| PLACE_CATALOG_PATH | コンテナ内の正規化済みカタログ。例: /app/data/catalog.json |
| OLLAMA_BASE_URL / OLLAMA_MODEL | ローカル推論。ai profileを起動して選定済みモデルを用意 |
| SUPABASE_URL / SUPABASE_PUBLISHABLE_KEY | 旅行保存用の接続設定。未設定なら未接続 |
| OSRM_BASE_URL / OTP_BASE_URL | 経路プロバイダーの接続設定用。実グラフとAPIの統合は後続 |

CIは通常構成とai profileの構文を検証する。実際のOllama、経路グラフ、Supabase、Cloudflare、Cloud Runの稼働検証は含まない。
秘密キー・利用者データ・元の施設データ・モデルはGitへコミットしない。
