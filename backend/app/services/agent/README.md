# AI agent

recommendations.py は検索済み施設を入力し、Ollama /api/chat の構造化出力で推薦する初期実装。
推薦IDは入力カタログと照合し、存在しないIDや重複を結果から除外する。施設情報はLLMの出力ではなくカタログから返す。
推薦理由の事実性は別途検証が必要で、AIの説明を営業情報・旅程の実現可能性とみなさない。
利用者が明示的に候補へ追加するまで採用しない。現在は候補検索、会話、API/UI、実モデル検証が未接続。
https://docs.ollama.com/capabilities/structured-outputs
