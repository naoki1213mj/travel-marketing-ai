---
name: 'Python FastAPI ルール'
description: 'バックエンド Python コードの規約'
applyTo: 'src/**/*.py, tests/**/*.py'
---

## Python / FastAPI 規約

### Agent Framework（GA core 1.27.x / foundry 2.0.x 準拠）

- クライアント: `FoundryChatClient(project_endpoint=..., model=..., credential=DefaultAzureCredential())`
- エージェント作成: `client.as_agent(name=..., tools=..., middleware=...)`
- ツール定義: `@tool` デコレータ（`@ai_function` は削除済み）
- 実行: `await agent.run("文字列")`（Message オブジェクト不要）
- Workflow: `SequentialBuilder(participants=[...]).build()` は存在するが、HITL（承認中断）はサポートしない
- 承認フローが必要な場合は FastAPI 側で Agent1→Agent2→承認→Agent3→Agent4 を明示実行する
- エンドポイント環境変数: `AZURE_AI_PROJECT_ENDPOINT`（公式の `FOUNDRY_PROJECT_ENDPOINT` も許容）
- モデル環境変数: `MODEL_NAME`（公式の `FOUNDRY_MODEL` も許容）
- middleware の `call_next` は引数なし: `await call_next()`
- 設定は `TypedDict + load_settings()`（Pydantic Settings は廃止）
- `agent_framework.azure` の `AzureOpenAI*` 互換 surface は削除済み。Foundry は `agent_framework.foundry` を使う

### Foundry SDK 注意点

- `AIProjectClient.connections.get_default()` が返すオブジェクトの `credentials` は `ApiKeyCredentials` 型で `isinstance(creds, dict)` は False。`hasattr(creds, "get")` で判定すること
- Foundry project endpoint そのものではなく AI Services account endpoint を使う。GPT 系画像生成は `AZURE_AI_PROJECT_ENDPOINT` から account endpoint を導出し、Azure OpenAI Images API (`AzureOpenAI.images.generate`) を Managed Identity で呼ぶ
- 画像 deployment 名は `GPT_IMAGE_2_DEPLOYMENT_NAME` / `GPT_IMAGE_15_DEPLOYMENT_NAME` で上書きできる
- 画像の base64 をツール出力に含めるとコンテキストウインドウを超過する。side-channel パターンで別途保存する
- Azure AD トークンの audience は `https://ai.azure.com/.default`（`https://cognitiveservices.azure.com/.default` ではない）

### FastAPI

- ルーターは `src/api/` 配下に配置。`main.py` で `include_router` する
- SSE ストリーミングは `StreamingResponse(media_type="text/event-stream")`
- SSE イベント形式: `event: {type}\ndata: {json}\n\n`
- イベント種別: `agent_progress`, `tool_event`, `text`, `image`, `approval_request`, `error`, `done`
- エラーハンドリング: 具体的な例外型で catch。bare except 禁止
- 入力ガード: `/api/chat` と `/api/chat/{thread_id}/approve` で明らかな指示上書き / プロンプト窃取パターンをブロックする
- ツール応答ガード: 外部データをモデルへ渡す前に同種パターンを軽量チェックする
- exception は `(ImportError, ValueError, OSError)` など具体的な型で catch し、最後に `Exception` で未知のエラーを捕捉する

### パッケージ管理

- `uv add <package>` で追加。pip install は使わない
- Agent Framework 本体: `uv add "agent-framework-core>=1.27.0,<2.0.0" "agent-framework-foundry>=2.0.0,<3.0.0"`
- ベータ connector: `uv add <package> --prerelease=allow`
- テスト実行: `uv run pytest`
- リント: `uv run ruff check .`

### 型ヒント

- 必須。`str | None` 形式
- Pydantic モデルでリクエスト/レスポンスを定義する
- TypeVar より具体的な型を使う
