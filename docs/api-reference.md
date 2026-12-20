# API リファレンス

REST API と SSE イベントの仕様です。

## ベース URL

- ローカル: `http://localhost:8000`
- Azure: `https://<container-app-fqdn>`

## 実行モード

| モード | 条件 | 挙動 |
| --- | --- | --- |
| Azure 本番 / Azure 接続モード | `AZURE_AI_PROJECT_ENDPOINT` が設定済み | FastAPI オーケストレーションで主フローを実行。最終承認後はブローシャ生成完了時点で `done` を返し、動画・品質レビュー・承認後アクションは background update として後続追記されることがある |
| モック / デモモード | `AZURE_AI_PROJECT_ENDPOINT` 未設定 | ハードコード済みの SSE イベントを返す |
| 修正 / 改善モード | `POST /api/chat` に `conversation_id` を指定 | 承認待ち中や評価フィードバックでは `marketing-plan-agent` を再実行して新しい `approval_request` を返す。`IMPROVEMENT_MCP_ENDPOINT` が有効なら評価フィードバック時に `generate_improvement_brief` を先に呼び、失敗時は従来ロジックへフォールバックする。通常の修正指示はキーワードに応じて `marketing-plan-agent` / `regulation-check-agent` / `brochure-gen-agent` を再実行 |
| 承認継続モード | `POST /api/chat/{thread_id}/approve` | 承認なら Agent3a→Agent3b→Agent4→Agent5、非承認なら企画書を再生成して再度 `approval_request` を返す |

## エンドポイント一覧

| メソッド | パス | 説明 |
| --- | --- | --- |
| `GET` | `/api/health` | ライブネスプローブ |
| `GET` | `/api/ready` | 本番必須設定の readiness チェック |
| `GET` | `/api/capabilities` | feature flag / 接続状態から算出した安全な機能可用性 |
| `POST` | `/api/chat` | メインチャット SSE |
| `POST` | `/api/chat/{thread_id}/approve` | 承認継続または修正継続 |
| `GET` | `/api/chat/{thread_id}/manager-approval-request` | 上司承認ページ用の企画書取得 |
| `POST` | `/api/chat/{thread_id}/manager-approval-callback` | 上司承認 workflow からの承認結果コールバック |
| `GET` | `/api/conversations` | 会話一覧取得 |
| `GET` | `/api/conversations/{conversation_id}` | 会話詳細取得（履歴復元用） |
| `GET` | `/api/replay/{conversation_id}` | 保存済み SSE リプレイ |
| `GET` | `/api/sources/limits` | source ingestion の有効状態と運用上限 |
| `POST` | `/api/sources/text` | ユーザー提供テキストをレビュー待ち source として登録 |
| `POST` | `/api/sources/pdf` | PDF を Content Understanding で解析しレビュー待ち source として登録 |
| `POST` | `/api/sources/audio` | 短命 `audio_url` を MAI Transcribe で文字起こししレビュー待ち source として登録 |
| `GET` | `/api/sources` | owner scope 内の source 一覧 |
| `GET` | `/api/sources/{source_id}` | owner scope 内の source 詳細 |
| `POST` | `/api/sources/{source_id}/review` | source summary の承認 / 却下 |
| `DELETE` | `/api/sources/{source_id}` | owner scope 内の source 削除 |
| `GET` | `/api/voice-token` | 廃止済み endpoint（常に `410 Gone`） |
| `GET` | `/api/voice-config` | Work IQ delegated 認証用の MSAL 設定（`client_id` / `tenant_id`）取得 |
| `GET` | `/api/speech-config` | 音声入力モード（`azure_speech` / `web_speech`）取得 |
| `GET` | `/api/speech-token` | Azure Speech STT の短命 authorization token（keyless / MI、IP レート制限） |
| `POST` | `/api/evaluate` | 品質評価の実行 |
| `POST` | `/api/upload-pdf` | 旧 PDF アップロード互換 route（source draft を返す） |

## ヘルスチェック

### `GET /api/health`

常に `200 OK` を返すライブネスチェックです。

```json
{"status": "ok"}
```

### `GET /api/ready`

本番相当環境 (`ENVIRONMENT=production|prod|staging`) で必須設定が揃っているかを返します。

正常時:

```json
{"status": "ready", "missing": []}
```

不足時:

```json
{
  "status": "degraded",
  "missing": ["AZURE_AI_PROJECT_ENDPOINT"]
}
```

## `GET /api/capabilities`

ロードアウト中の機能を UI が安全に表示するため、secret や endpoint 値を含めず `available` / `configured` だけを返します。`available=true` は「必要な feature flag と必須接続が揃った」ことを表し、production-ready や利用承認済みを保証するものではありません。

主な feature key:

| Key | `available=true` の条件 |
| --- | --- |
| `model_router` | `ENABLE_MODEL_ROUTER=true` と project endpoint / router deployment が設定済み |
| `gpt_55` | `ENABLE_GPT_55=true` と project endpoint が設定済み（実 deployment/quota は Azure 側で別途確認） |
| `foundry_tracing` | `ENABLE_FOUNDRY_TRACING=true` と App Insights 関連付けが有効 |
| `evaluation_logging` | `ENABLE_EVALUATION_LOGGING=true` と `AZURE_AI_PROJECT_ENDPOINT` が設定済み |
| `continuous_monitoring` | `ENABLE_CONTINUOUS_MONITORING=true`、評価ログ opt-in、project endpoint、`CONTINUOUS_MONITORING_SAMPLE_RATE > 0` |
| `cost_metrics` | `ENABLE_COST_METRICS=true` と `APPLICATIONINSIGHTS_CONNECTION_STRING` が設定済み。token usage からの概算で、請求データではありません |
| `source_ingestion` | `ENABLE_SOURCE_INGESTION=true` |
| `voice_live` | `SPEECH_SERVICE_ENDPOINT` と `SPEECH_SERVICE_REGION` が設定済み（Azure Speech STT が keyless で利用可能） |
| `voice_talk_to_start` | `ENABLE_VOICE_TALK_TO_START=true` かつ Azure Speech STT が利用可能 |
| `mai_transcribe_1` | `ENABLE_MAI_TRANSCRIBE_1=true`、endpoint、deployment、確認済み API path が設定済み |
| `work_iq` | Entra SPA client id と `MARKETING_PLAN_RUNTIME=foundry_preprovisioned`、`WORKIQ_RUNTIME=foundry_tool` + project endpoint、または明示 rollback の `graph_prefetch` |

レスポンス例:

```json
{
  "version": 1,
  "features": {
    "source_ingestion": {"available": false, "configured": false},
    "mai_transcribe_1": {"available": false, "configured": false},
    "continuous_monitoring": {"available": false, "configured": false}
  }
}
```

## `POST /api/chat`

ユーザーメッセージを受け取り、SSE ストリームを返します。

- レート制限: 10 リクエスト / 分
- 入力は制御文字除去と軽量な注入ガードを通過したものだけが実行されます

### `/api/chat` リクエストボディ

```json
{
  "message": "沖縄のファミリー向け春キャンペーンを企画してください",
  "conversation_id": null,
  "user_settings": {
    "model": "gpt-5-4-mini",
    "temperature": 0.2,
    "max_tokens": 1200,
    "top_p": 1.0,
    "iq_search_results": 5,
    "iq_score_threshold": 0.0,
    "image_settings": {
      "image_model": "gpt-image-2",
      "image_quality": "medium",
      "image_width": 1024,
      "image_height": 1024
    }
  },
  "conversation_settings": {
    "work_iq_enabled": true,
    "source_scope": ["emails", "teams_chats"]
  },
  "workflow_settings": {
    "manager_approval_enabled": true,
    "manager_email": "manager@example.com",
    "marketing_plan_runtime": "foundry_preprovisioned",
    "work_iq_runtime": "foundry_tool"
  }
}
```

| フィールド | 型 | 必須 | 説明 |
| --- | --- | --- | --- |
| `message` | `string` | 必須 | 1 文字以上 |
| `conversation_id` | `string \| null` | 任意 | 既存会話 ID を指定すると修正モード |
| `user_settings` | `object \| null` | 任意 | 会話途中でも変更可能なモデル設定。`model`（`gpt-5-4-mini`、`gpt-5.5`、`gpt-5.4`、`gpt-4-1-mini`、`gpt-4.1`。`gpt-5.5` は対象 Foundry account の deployment/quota が必要）、`temperature`、`max_tokens`、`top_p`、`iq_search_results`、`iq_score_threshold`、`image_settings` を送信できる |
| `user_settings.image_settings` | `object \| null` | 任意 | 画像生成設定。`image_model`（`gpt-image-1.5` / `gpt-image-2` / `MAI-Image-2`）、`image_quality`（`low`/`medium`/`high`、GPT 系のみ）、`image_width`/`image_height`（MAI のみ、最小 768、w×h ≤ 1,048,576） |
| `conversation_settings` | `object \| null` | 任意 | 新規会話時だけ受理する固定設定。現状は `work_iq_enabled` と `source_scope` を含む |
| `settings` | `object \| null` | 任意 | 旧互換。`user_settings` / `conversation_settings` へ段階移行中 |
| `workflow_settings` | `object \| null` | 任意 | 承認フローと runtime override。`manager_approval_enabled=true` の場合は `manager_email` が必須。加えて `marketing_plan_runtime`（`legacy` / `foundry_preprovisioned`。後方互換で `foundry_prompt` も受理）と `work_iq_runtime`（`graph_prefetch` / `foundry_tool`）を会話ごとに上書きできます。`work_iq_runtime=foundry_tool` は `marketing_plan_runtime=foundry_preprovisioned` が前提です。`MANAGER_APPROVAL_TRIGGER_URL` は通知 workflow を使う場合だけ設定します |

### `/api/chat` 追加ヘッダ

| ヘッダ | 必須 | 用途 |
| --- | --- | --- |
| `Authorization: Bearer <token>` | 任意 | Work IQ を有効化した **新規会話** で使う本人の delegated token。`work_iq_runtime=foundry_tool` では **Foundry data-plane (`https://ai.azure.com/user_impersonation`) token**、`graph_prefetch` では Graph delegated token を送ります。`foundry_tool` はこのヘッダの有無で fail-closed 判定し、同意や接続不備は Foundry の `oauth_consent_request` / tool error として返します |
| `X-Work-IQ-MCP-Authorization: Bearer <WorkIQMCP token>` | 任意 | `ENABLE_WORKIQ_MCP=true` のときだけ使う `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask` token。存在すれば Foundry `WorkIQMCP` connection (`https://workiq.svc.cloud.microsoft/mcp`, server label `WorkIQMCP`) を primary として呼び、未取得 / auth failure 時は legacy `WorkIQCopilot` / `mcp_M365Copilot` fallback に戻ります。ただし 2026-06-22 時点で request-level `WorkIQMCP` は `500 server_error` のため既定無効で、legacy `WorkIQCopilot` (OBO) が主経路です |
| `X-Work-IQ-Graph-Authorization: Bearer <Graph token>` | 任意 | `graph_prefetch` rollback を明示利用するときの Graph delegated token。`foundry_tool` の通常経路では不要です |
| `X-Work-IQ-Auth-Status` | 任意 | フロントエンド preflight の結果。`authenticated` / `auth_required` / `consent_required` / `redirecting` / `failed` を backend の session 復元と UI 状態整合に使います |
| `X-User-Timezone` | 任意 | rollback の `graph_prefetch` で Work IQ brief を取得するときの `locationHint.timeZone` に使用（未指定時は `UTC`） |

> フロントエンドは Work IQ 有効化時に認証 preflight を行い、`auth_required` / `consent_required` / `redirecting` を UI へ先に反映します。`redirecting` の場合は Entra サインインへ遷移するため、この `/api/chat` リクエスト自体は送信されません。

### `/api/chat` 現行挙動

| 条件 | SSE の主な流れ |
| --- | --- |
| 新規 + Azure 接続あり | `agent_progress` → `text` → `approval_request` → （承認後）`text` → `done`。`background_updates_pending=true` の場合は、その後に `video-gen-agent` や `quality-review-agent` の `text` が同じ会話へ追記される |
| 新規 + Azure 接続なし | モックの各エージェント進捗と `approval_request` |
| `conversation_id` + 承認待ち中 | `marketing-plan-agent` で企画書を再生成し、新しい `approval_request` を返す |
| `conversation_id` + 完了済み + 評価フィードバック | `marketing-plan-agent` で企画書を改善し、新しい `approval_request` を返す |
| `conversation_id` + 完了済み + 通常の修正指示 | キーワードに応じて `marketing-plan-agent` / `regulation-check-agent` / `brochure-gen-agent` を再実行 |

### `/api/chat` 注意

- Azure モードの主フローは Agent2（施策生成）完了後に担当者向け `approval_request` を返します。
- 既定値は `marketing_plan_runtime=foundry_preprovisioned` + `work_iq_runtime=foundry_tool` です。Agent2 は Work IQ の有無にかかわらず `postprovision.py` で同期した事前作成済み Foundry Prompt Agent を `agent_reference` で実行し、Work IQ 有効時は **ユーザーの Foundry delegated token** で Responses API を呼びつつ、agent definition に含まれる Work IQ connection を使います。Foundry UI には `WorkIQMCP` connection を作成済みですが、primary 化は `ENABLE_WORKIQ_MCP=true` + `X-Work-IQ-MCP-Authorization` が揃った場合だけです。ただし 2026-06-22 時点で request-level `WorkIQMCP` は `500 server_error` のため既定無効で、legacy `WorkIQCopilot` (OBO) が主経路です。live Prompt Agents は code deploy + env opt-in まで legacy `WorkIQCopilot` のみに同期済みです。
- `work_iq_runtime=graph_prefetch` は **明示 rollback 専用** の経路で、この場合だけ Agent1 と Agent2 の間で Microsoft Graph Copilot Chat API（`POST /beta/copilot/conversations` → `POST /beta/copilot/conversations/{id}/chatOverStream`、必要時 `/chat` へフォールバック）から短い workplace brief を取得し、Agent2 prompt にだけ注入します。`WORK_IQ_TIMEOUT_SECONDS` の既定は `180` 秒（コード側 cap `200` 秒）で、Foundry Work IQ tool 呼び出しと `graph_prefetch` の両方に適用されます。`foundry_tool` 失敗時に自動で silent fallback することはありません。
- `work_iq_runtime=foundry_tool` を `marketing_plan_runtime=legacy` と組み合わせた request はバリデーションエラーになります。
- `work_iq_runtime=foundry_tool` は fail-closed です。Foundry delegated token の認証不足・同意不足・接続不備・`WORKIQ_NOT_USED` はエラーとして会話を止めます。`ENABLE_WORKIQ_MCP=true` で WorkIQMCP token が未取得 / auth failure の場合だけ legacy `WorkIQCopilot` / `mcp_M365Copilot` に戻せます。**brief なしで継続** するのは `graph_prefetch` rollback 経路だけで、その場合は `tool_event.source="workiq"` の status を返します。
- 担当者承認後は Agent3a → Agent3b を実行し、`workflow_settings.manager_approval_enabled=true` の場合は manager approval 用の `approval_request` を返して待機します。
- manager approval の `approval_request` には `approval_scope=manager`、`manager_email` が含まれます。`manager_approval_url` は `manager_delivery_mode="manual"` のときだけ含まれ、workflow 配信時は employee 側へ token を露出しないため省略されます。`MANAGER_APPROVAL_TRIGGER_URL` が未設定または送信失敗時は共有リンク運用にフォールバックします。
- `conversation_id` を指定した修正モードでも、評価フィードバック（`品質評価` または `evaluation` を含む文）は特別扱いで、企画書再生成 → 再承認フローに戻ります。
- `IMPROVEMENT_MCP_ENDPOINT` が設定されている場合、評価フィードバックでは保存済み評価結果・規制要約・差し戻し履歴をまとめて APIM 配下の MCP `generate_improvement_brief` に渡し、成功時は `tool_event` を 1 件返します。
- Work IQ の raw context は SSE や会話履歴には保存されず、`tool_event.source="workiq"` の status と brief summary / source metadata だけが保存されます。バックエンドは `metadata.work_iq_session` の status を継続保存するため、`restoreConversation()` 後も Work IQ の UI 表示は同じ状態に戻ります。
- Foundry / Web Search 由来の citation placeholder（例: `citeturn0search0`）は、Agent2 の結果抽出時点で除去されます。SSE、承認待ち payload、会話履歴、下流 Agent3/4 には正規化済みの企画書 Markdown だけが渡ります。
- Foundry が返す Work IQ 認可リンクは、フロントエンドで `https://login.microsoftonline.com` または `https://login.microsoft.com` の HTTPS URL に限定してから遷移します。それ以外の URL は `WORKIQ_AUTH_REDIRECT_BLOCKED` として停止します。
- フロントエンドは各 `done` イベントのたびに成果物スナップショットを保持し、v1 / v2 / ... を切り替えます。
- 2 回目以降の上司承認待ちでは、`GET /api/conversations/{id}` のイベント列から未確定ラウンドを復元し、直前の確定版を `pendingVersion` として保持します。

### cURL 例

```bash
curl -N -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"沖縄のファミリー向け春キャンペーンを企画してください"}'
```

## `POST /api/chat/{thread_id}/approve`

承認継続または修正継続のための SSE エンドポイントです。

- レート制限: 10 リクエスト / 分
- `response` も軽量な注入ガード対象です
- パスの `thread_id` が実際に使われる会話 ID です

### `/api/chat/{thread_id}/approve` リクエストボディ

```json
{
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "response": "承認",
  "approval_token": "ee_6D5JuLZ_4JZG0-KPq..."
}
```

| フィールド | 型 | 必須 | 説明 |
| --- | --- | --- | --- |
| `conversation_id` | `string` | 必須 | バリデーション用に受け取る互換フィールド。実体は path の `{thread_id}` を使う |
| `response` | `string` | 必須 | 承認キーワードまたは修正指示 |
| `approval_token` | `string` | 匿名 lookup で必須 | `chat()` が `approval_request` SSE イベントで配布した per-conversation の bearer token (32 byte urlsafe)。`_refine_events()` で revision 毎に rotation する。Entra Bearer 認証済の実ユーザー (`user-*`) は owner_id 一致で代替可、匿名 (`anon-*`) は token 必須 |

### 承認判定キーワード

以下のいずれかを部分一致で含むと承認扱いになります。

- `承認`
- `了承`
- `進めて`
- `approve`
- `approved`
- `go`
- `ok`
- `yes`
- `批准`
- `同意`

### `/api/chat/{thread_id}/approve` 現行挙動

| 条件 | 挙動 |
| --- | --- |
| 承認 + 有効な `approval_token` (or 認証済ユーザーの owner 一致) | `regulation-check-agent` → `plan-revision-agent` を実行し、上司承認オフなら `brochure-gen-agent` → `video-gen-agent` を続行。上司承認オンなら manager approval の `approval_request` で待機し、通知 workflow があれば併せて呼び出す |
| 承認 + 匿名 + token 不在 / 不一致 | `error` イベント `code: APPROVAL_CONTEXT_NOT_FOUND` を返却。pipeline 後段は実行されない |
| 承認 + Azure 接続なし | モックの Agent3a → Agent3b → Agent4 → Agent5 イベントを返す |
| 非承認 | 修正テキストとして扱い、`_refine_events()` で再調整。新しい `approval_token` が発行されるので client 側は次回 approve でその新 token を echo すること |

### 主な error code

- `APPROVAL_CONTEXT_NOT_FOUND`: 該当する pending approval が in-memory にも Cosmos にも見つからない、または匿名 lookup で `approval_token` が無い / 不一致 / Cosmos doc の `metadata.pending_approval_token` と不一致
- `INPUT_GUARD_BLOCKED`: response 文字列が prompt shield 軽量ガードに弾かれた

## `GET /api/chat/{thread_id}/manager-approval-request`

上司承認ページが企画書本文を取得するための JSON API です。`X-Manager-Approval-Token` ヘッダ、または body の `manager_approval_token` で token を渡します。

> **Security note**: クエリ文字列 (`?token=...`) からの token 受け取りは Application Insights のリクエストログ・referer ヘッダー・ブラウザ履歴に平文 token が漏洩するリスクがあるため受け入れません (SEC-H4)。

レスポンス例:

```json
{
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "current_version": 2,
  "plan_title": "春の沖縄ファミリーキャンペーン",
  "plan_markdown": "# 春の沖縄ファミリーキャンペーン\n...",
  "manager_email": "manager@example.com",
  "previous_versions": [
    {
      "version": 1,
      "plan_title": "初版企画書",
      "plan_markdown": "# 初版企画書\n..."
    }
  ]
}
```

- `current_version` は今回承認対象の版番号です。
- `previous_versions` は上司承認ポータルで比較表示するための確定済み企画書一覧です。
- 永続ストア反映前のタイミングでも、バックエンドは pending approval context に保存した `previous_versions` をフォールバックとして返します。

## `POST /api/chat/{thread_id}/manager-approval-callback`

Teams 対応の上司承認 workflow から承認結果を受け取る JSON API です。

### `manager-approval-callback` リクエストボディ

```json
{
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "approved": false,
  "comment": "価格表現をもう少し抑えてください",
  "approver_email": "manager@example.com",
  "callback_token": "<manager-callback-token>"
}
```

### `manager-approval-callback` 現行挙動

| 条件 | 挙動 |
| --- | --- |
| `approved=true` | バックグラウンドで Agent4 → Agent5 と post approval actions を再開し、HTTP レスポンスは `{"status":"accepted","conversation_id":"..."}` を返す |
| `approved=false` | 担当者向け `approval_request` を会話履歴へ追記し、差し戻しコメントを UI に戻す。HTTP レスポンスは `{"status":"reopened","conversation_id":"..."}` を返す |

### `manager-approval-callback` 注意

- `callback_token` は manager approval workflow へ最初に渡した `manager_callback_token` をそのまま返してください。
- 代わりに `X-Manager-Approval-Token` ヘッダで送っても受け付けます。
- 組み込みの上司承認ページもこの endpoint をそのまま利用します。
- token がない、または一致しない callback は `403 invalid manager approval token` で拒否されます。
- callback に Bearer token を付ける場合、会話 owner と一致しない呼び出しは `403 conversation owner mismatch` で拒否されます。

## 会話 API

### `GET /api/conversations`

会話一覧を返します。Cosmos DB が未設定ならインメモリから返します。

- `/api/conversations`、`/api/conversations/{id}`、`/api/replay/{id}` はすべて owner-bound です。delegated Bearer token がある場合はその owner に属する会話だけが返り、トークンがない場合は匿名/fallback owner の会話だけが見えることがあります。

クエリ:

| パラメータ | 型 | デフォルト | 説明 |
| --- | --- | --- | --- |
| `limit` | `int` | `20` | 最大件数 |

レスポンス例:

```json
{
  "conversations": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "input": "沖縄のファミリー向け春キャンペーン",
      "status": "completed",
      "created_at": "2026-03-20T10:30:00+00:00"
    }
  ]
}
```

### `GET /api/conversations/{conversation_id}`

会話ドキュメント全体を返します。フロントエンドの `restoreConversation()` はこのエンドポイントから保存済みイベントを取得し、再推論なしで会話状態を復元します。

レスポンス例:

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "created_at": "2026-03-20T10:30:00+00:00",
  "updated_at": "2026-03-20T10:31:10+00:00",
  "status": "completed",
  "input": "沖縄のファミリー向け春キャンペーン",
  "messages": [],
  "artifacts": [
    {
      "version": 1,
      "created_at": "2026-03-20T10:31:05+00:00"
    }
  ],
  "metadata": {
    "background_updates_pending": false,
    "conversation_settings": {
      "work_iq_enabled": true,
      "source_scope": ["emails"]
    },
    "work_iq_session": {
      "enabled": true,
      "source_scope": ["emails"],
      "auth_mode": "delegated",
      "brief_summary": "営業メールでは家族向け訴求が重視されていました。",
      "status": "completed"
    }
  }
}
```

- `metadata.background_updates_pending=true` の場合、ユーザー向けの `done` 後も動画 URL や品質レビューが後続で追記される可能性があります。
- `manager_approval_callback_token` のような機密 metadata はこの API では自動的に除去されます。
- `metadata.work_iq_session` には raw workplace context は含まれず、brief summary / source metadata / status だけが返ります。brief が無い `foundry_tool` 経路でも `status` / `source_scope` は保持され、復元後の UI 一貫性に使われます。Prompt Agent 不在で Work IQ connector の無い legacy marketing-plan に退避した revision では、以前の turn で保存した Graph brief があっても前 revision の `connector_used` source metadata と `completed` を破棄して `status="unavailable"` + `fallback_reason="legacy_marketing_plan"` を記録します (Graph brief 本文は保持。この状態では承認前の修正を止めず、Foundry 経路を再試行します)。token 欠落による一時的な `auth_required` 拒否では保存済み `work_iq_session` を書き換えないため、次に token 付きで修正すれば通常どおり進みます。

未存在時:

```json
{"error": "conversation not found"}
```

### `GET /api/replay/{conversation_id}`

保存済み SSE を `speed` 倍速でリプレイします。

- Work IQ 会話でも replay には raw workplace context は含まれません。

| パラメータ | 型 | デフォルト | 説明 |
| --- | --- | --- | --- |
| `speed` | `float` | `5.0` | リプレイ倍率 |

データがない場合は `error` イベントで以下を返します。

```json
{
  "message": "リプレイデータが見つかりません",
  "code": "REPLAY_NOT_FOUND"
}
```

## `POST /api/evaluate`

企画書とブローシャを評価し、Built-in 指標、カスタム指標、LLM ジャッジ結果をまとめて返します。

- レート制限: 5 リクエスト / 分
- フロントエンドでは専用の Evaluation タブから呼ばれます
- `AZURE_AI_PROJECT_ENDPOINT` が未設定でも呼び出せますが、Built-in 評価と prompt-based 評価はエラー / 低機能モードになります
- Work IQ を有効化した会話の評価保存では、同じ delegated Bearer token を付与して owner-bound conversation に紐づけます
- Foundry への評価ログ送信は `ENABLE_EVALUATION_LOGGING=true` の明示 opt-in 時のみバックグラウンド実行します。送信 payload は raw prompt / raw Work IQ content / transcript / bearer token / brochure HTML を含めず、スコア・件数・finding/evidence ID に最小化します
- 継続監視は `ENABLE_CONTINUOUS_MONITORING=true` かつ評価ログ opt-in 時のみ、`CONTINUOUS_MONITORING_SAMPLE_RATE` で決定的サンプリングし、応答をブロックせずに最小 payload を非同期送信します
- 評価ログの保持目安は `EVALUATION_LOG_RETENTION_DAYS`（既定 30 日）で文書化し、Foundry project 側の保持/削除運用と合わせて管理します

### フロントエンドでの表示ルール

- ラウンド比較は API ではなくフロントエンド側の責務です。保存済みバージョンごとの評価結果を比較して差分 UI を構成します。
- 評価パネルの比較対象を切り替えても、右側の成果物プレビュー自体は切り替わりません。成果物全体の切替は `VersionSelector` が担当します。
- 比較 UI は「現在の版」と「比較対象版」を上部の要約カードで並べて表示し、その下に改善 / 悪化 / 変化なしの集計と指標差分を出します。
- `builtin` に `task_adherence` が返ってくる場合でも、現行フロントエンドでは比較・総合スコア・改善フィードバック生成には使いません。

### `/api/evaluate` リクエストボディ

```json
{
  "query": "沖縄のファミリー向け春キャンペーンを企画してください",
  "response": "# 春の沖縄ファミリープラン\n\n...",
  "html": "<!DOCTYPE html><html lang=\"ja\">...</html>",
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "artifact_version": 2
}
```

| フィールド | 型 | 必須 | 説明 |
| --- | --- | --- | --- |
| `query` | `string` | 必須 | 元のユーザー依頼 |
| `response` | `string` | 必須 | 企画書 Markdown |
| `html` | `string` | 任意 | ブローシャ HTML。空文字可 |
| `conversation_id` | `string \| null` | 任意 | 評価結果を保存する会話 ID。指定すると owner-bound conversation に `evaluation_result` イベントとして追記される |
| `artifact_version` | `int \| null` | 任意 | 評価対象の成果物バージョン。`conversation_id` と併用した場合に評価履歴と悪化検知の比較対象を決める |
| `evidence` | `array` | 任意 | 評価 UI / findings に使う根拠ソース。`id`、`title`、`source`、`url`、`quote`、`relevance`、`metadata` を安全 schema に正規化する |
| `charts` | `array` | 任意 | 評価 UI / findings に使うチャート仕様。`chart_type`、`title`、`series`、`data`、`metadata` を安全 schema に正規化する |

### レスポンス例

```json
{
  "custom": {
    "travel_law_compliance": {
      "score": 0.8,
      "details": {
        "旅行業登録番号": true,
        "取引条件": true,
        "取消料": false,
        "旅程": true,
        "価格表示": true
      },
      "reason": "5 項目中 4 項目が記載されています"
    },
    "conversion_potential": {
      "score": 0.6,
      "details": {
        "CTA（予約導線）": true,
        "価格表示の明確さ": true,
        "限定感の訴求": false,
        "特典・付加価値": true,
        "安心感の提供": false
      },
      "reason": "5 項目中 3 項目が含まれています"
    }
  },
  "builtin": {
    "relevance": { "score": 4.0, "reason": "依頼に沿っています" },
    "coherence": { "score": 4.5, "reason": "構成が自然です" },
    "fluency": { "score": 4.2, "reason": "日本語表現が滑らかです" }
  },
  "marketing_quality": {
    "appeal": 4,
    "differentiation": 3,
    "kpi_validity": 4,
    "brand_tone": 5,
    "overall": 4,
    "reason": "訴求は強いが差別化の具体性に改善余地があります"
  },
  "plan_quality": {
    "overall": 4.05,
    "summary": "優先補強ポイント: 差別化、KPI 根拠の明確さ",
    "focus_areas": ["差別化", "KPI 根拠の明確さ"],
    "metrics": {
      "relevance": { "label": "依頼適合性", "score": 4.0, "reason": "依頼に沿っています" }
    }
  },
  "asset_quality": {
    "overall": 3.8,
    "summary": "優先補強ポイント: 予約導線の明確さ",
    "focus_areas": ["予約導線の明確さ"],
    "metrics": {
      "cta_visibility": { "label": "予約導線の明確さ", "score": 3.5, "reason": "CTA の配置が弱いです" }
    }
  },
  "regression_guard": {
    "summary": "前 version と比較して大きな悪化はありません。",
    "has_regressions": false,
    "degraded_metrics": [],
    "improved_metrics": [],
    "plan_overall_delta": 0.0,
    "asset_overall_delta": 0.0
  },
  "legacy_overall": 3.93,
  "evaluation_meta": {
    "version": 2,
    "round": 1,
    "created_at": "2026-03-20T10:40:00+00:00"
  }
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `custom` | `object` | code-based カスタム評価。`plan_structure_readiness` / `target_fit_readiness` / `kpi_evidence_readiness` / `offer_specificity` / `travel_law_compliance` / `cta_visibility` / `value_visibility` / `trust_signal_presence` / `disclosure_completeness` / `accessibility_readiness` と、旧 UI 互換の `conversion_potential` alias を返す |
| `builtin` | `object` | `azure-ai-evaluation` による Built-in 指標。現行フロントエンドの主要表示対象は `relevance` / `coherence` / `fluency` で、`task_adherence` が含まれていても UI 比較と総合集計からは除外される |
| `marketing_quality` | `object` | prompt-based LLM ジャッジ。`appeal` / `differentiation` / `kpi_validity` / `brand_tone` / `overall` |
| `plan_quality` | `object` | 企画書向けの集約カテゴリ。`overall` / `summary` / `focus_areas` / `metrics` を返す |
| `asset_quality` | `object` | ブローシャ/成果物向けの集約カテゴリ。`overall` / `summary` / `focus_areas` / `metrics` を返す |
| `evidence_quality` | `object` | 根拠・チャート・finding 紐づきの集約カテゴリ |
| `findings` | `array` | `status`、`confidence`、`evidence_ids` を含む評価指摘。raw evidence 本文ではなく正規化済み ID / 短い summary を使う |
| `evidence` | `array` | リクエストまたは会話履歴から復元した安全な根拠 source。secret query、token、raw transcript、brochure HTML は正規化時に除去される |
| `charts` | `array` | 評価に使った安全な chart spec |
| `regression_guard` | `object` | 前 version 比の悪化/改善検知。`has_regressions`、`degraded_metrics`、`improved_metrics`、overall delta を返す |
| `legacy_overall` | `number` | 旧 UI 互換の総合スコア |
| `evaluation_meta` | `object \| null` | 保存成功時の version / round / created_at。`conversation_id` と `artifact_version` を送らない場合は `null` |

## Source ingestion API

ユーザー提供ソースをチャット文脈へ追加するための default-off API 群です。`ENABLE_SOURCE_INGESTION=true` を明示した環境だけ有効で、未設定時は `503 SOURCE_INGESTION_DISABLED` を返します。source は owner scope、TTL、件数上限で管理し、API payload には raw text / raw transcript / raw audio URI を含めません。レビュー承認済み summary だけが `/api/chat` の追加入力に使われます。

owner boundary:

- `REQUIRE_AUTHENTICATED_OWNER=true` では認証済み Bearer token が必要です。本番相当環境でも、このフラグが未設定なら Work IQ off の通常チャットは匿名 owner として開始できます。
- JWT claim は `TRUST_AUTH_HEADER_CLAIMS=true` または `TRUSTED_AUTH_HEADER_NAME` / `TRUSTED_AUTH_HEADER_VALUE` で検証済み境界がある場合だけ信頼します。
- tenant が `ENTRA_TENANT_ID` と一致しない場合は `IDENTITY_MISMATCH`、未検証 token は `AUTH_HEADER_UNTRUSTED` です。

### `GET /api/sources/limits`

secret を含まない有効状態と運用上限を返します。

```json
{
  "enabled": false,
  "limits": {
    "max_items_per_owner": 20,
    "ttl_seconds": 604800,
    "max_text_chars": 20000,
    "max_pdf_bytes": 10485760,
    "max_audio_seconds": 1800,
    "max_audio_bytes": 26214400
  }
}
```

### `POST /api/sources/text`

```json
{
  "conversation_id": "conv-123",
  "title": "顧客ヒアリング",
  "text": "春休みは沖縄で自然体験を重視したい。",
  "metadata": {"channel": "interview"}
}
```

レスポンスは `201` で `source.status="pending_review"` を返します。本文は軽量入力ガード対象で、注入疑いは `400 SOURCE_GUARD_BLOCKED` です。

### `POST /api/sources/pdf`

`multipart/form-data` の `file` と任意の `conversation_id` を受け取ります。拡張子、content type、PDF magic (`%PDF-`) と `SOURCE_MAX_PDF_BYTES` を検証し、`CONTENT_UNDERSTANDING_ENDPOINT` が設定済みなら Content Understanding GA（`api-version=2025-11-01`）の `prebuilt-layout:analyzeBinary` で解析し、`Operation-Location` をポーリングして抽出したテキストを source draft にします（`src/content_understanding.py`）。表は `[表 N]` 見出し行と `セル | セル` 行へ正規化し、`Operation-Location` は設定済み endpoint と同一ホストの https URL だけを追跡します（リダイレクトは追跡しません）。`metadata` には `parse_status`（`completed` / `empty` / `unavailable` / `failed`）、`page_count`、`table_count`、`extracted_unit_count`、失敗時の `parse_error`（短いエラーコード）を含みます。未設定または解析失敗時も、解析不可であることを示す summary をレビュー待ち source として返します。

主なエラー:

- `400 INVALID_PDF_TYPE`
- `400 INVALID_PDF_CONTENT`
- `413 PDF_TOO_LARGE`

### `POST /api/sources/audio`

raw audio はアップロードしません。短命 HTTPS `audio_url` を MAI Transcribe adapter に渡し、返った transcript だけをレビュー待ち source として保存します。`ENABLE_MAI_TRANSCRIBE_1=true`、`MAI_TRANSCRIBE_1_ENDPOINT`、`MAI_TRANSCRIBE_1_DEPLOYMENT_NAME`、`MAI_TRANSCRIBE_1_API_PATH` が揃うまで `503 AUDIO_TRANSCRIBE_UNAVAILABLE` または `501 AUDIO_TRANSCRIBE_ADAPTER_NOT_IMPLEMENTED` を返します。

```json
{
  "conversation_id": "conv-123",
  "audio_url": "https://storage.example/audio.wav?<short-lived-sas>",
  "filename": "memo.wav",
  "content_type": "audio/wav",
  "duration_seconds": 120,
  "size_bytes": 1024000,
  "language": "ja-JP"
}
```

`audio_url` は公開 payload / metadata から除去されます。`SOURCE_MAX_AUDIO_SECONDS` と `SOURCE_MAX_AUDIO_BYTES` を超える場合は transcribe 呼び出し前に `413 AUDIO_TOO_LONG` / `AUDIO_TOO_LARGE` で拒否します。

### `GET /api/sources` / `GET /api/sources/{source_id}` / `DELETE /api/sources/{source_id}`

owner scope 内の source だけを対象にします。`conversation_id` クエリで一覧を絞り込めます。別 owner の source は存在しないものとして `404 SOURCE_NOT_FOUND` を返します。

### `POST /api/sources/{source_id}/review`

```json
{
  "approved": true,
  "summary": "家族向けに自然体験と価格訴求を重視する。"
}
```

`approved=true` の場合のみレビュー済み summary がチャット文脈へ注入されます。承認後も raw text は保持しません。

## `POST /api/upload-pdf`

旧 PDF アップロード UX 互換 route です。現行実装では `data/` 配下へ保存せず、`/api/sources/pdf` と同じ source draft を返します。`ENABLE_SOURCE_INGESTION=true` が必要です。

- レート制限: 5 リクエスト / 分
- リクエストは `multipart/form-data`
- サイズ上限: `SOURCE_MAX_PDF_BYTES`（既定 10MiB、最大 25MiB）
- 拡張子と PDF ヘッダ（`%PDF-`）の両方を検証します

### リクエスト

| フィールド | 型 | 必須 | 説明 |
| --- | --- | --- | --- |
| `file` | `UploadFile` | 必須 | `.pdf` ファイル |

### レスポンス例

```json
{
  "source": {
    "id": "source-id",
    "conversation_id": "conversation-id",
    "kind": "pdf",
    "title": "existing-brochure.pdf",
    "summary": "PDF「existing-brochure.pdf」を受け取りました...",
    "status": "pending_review"
  }
}
```

### 主なエラー

- `503` `SOURCE_INGESTION_DISABLED`
- `400` `INVALID_PDF_TYPE`
- `400` `INVALID_PDF_CONTENT`
- `413` `PDF_TOO_LARGE`

## SSE 形式

全ストリームは次の形式です。

```text
event: <event-name>
data: <json>

```

## SSE イベント一覧

### `agent_progress`

```json
{
  "agent": "pipeline",
  "status": "running",
  "step": 1,
  "total_steps": 5
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `agent` | `string` | `pipeline`、`data-search-agent`、`marketing-plan-agent`、`regulation-check-agent`、`plan-revision-agent`、`brochure-gen-agent`、`video-gen-agent` のいずれか |
| `status` | `string` | `running` または `completed` |
| `step` | `int` | 現在の段階 |
| `total_steps` | `int` | 現状は 5（7 エージェントが 5 ユーザー向けステップに対応: Agent3a+3b がステップ 4、Agent4+5 がステップ 5 を共有） |

注: Azure の主フローでは `pipeline` 名で出るのが基本です。個別エージェント名はモックや修正モードで多く出ます。

### `tool_event`

```json
{
  "tool": "generate_hero_image",
  "status": "completed",
  "agent": "brochure-gen-agent"
}
```

Work IQ を有効化した新規会話では、次のような status イベントも返ります。

```json
{
  "tool": "workiq_foundry_tool",
  "status": "consent_required",
  "agent": "marketing-plan-agent",
  "source": "workiq",
  "source_scope": ["emails", "teams_chats"]
}
```

既定の `foundry_tool` 経路では `tool="workiq_foundry_tool"`、rollback の `graph_prefetch` 経路では `tool="generate_workplace_context_brief"` が使われます。フロントエンドの auth preflight では、SSE 開始前に `auth_required` / `consent_required` / `redirecting` が先に出ることがあります。`redirecting` はクライアント側でのみ発生し、ブラウザが Entra サインインへ遷移するため backend の SSE には現れません。

`foundry_tool` 経路で MCP コネクタが成功した場合、`tool_event` には次のような `source_metadata` が付きます。

```json
{
  "tool": "workiq_foundry_tool",
  "status": "completed",
  "agent": "marketing-plan-agent",
  "source": "workiq",
  "source_scope": ["meeting_notes", "emails", "teams_chats", "documents_notes"],
  "source_metadata": [
    { "source": "meeting_notes", "status": "connector_used" },
    { "source": "emails", "status": "connector_used" },
    { "source": "teams_chats", "status": "connector_used" },
    { "source": "documents_notes", "status": "connector_used" }
  ]
}
```

`status="connector_used"` は **「コネクタは正常実行されたが、Foundry MCP は per-source attribution（どのソースから何件取れたか）を expose しないため、個別の使用量は不明」** という honest なセマンティクスです。`graph_prefetch` 経路では従来通り `status="completed"` + `count` + `preview` が付きます。詳細は [`docs/sse-event-schema.md` §2.2.1](sse-event-schema.md#221-work-iq-tool_event-拡張) を参照。

改善ブリーフ MCP が設定済みで失敗した場合は、次のような fallback イベントも返ります。

```json
{
  "tool": "generate_improvement_brief",
  "status": "failed",
  "agent": "improvement-mcp",
  "source": "mcp",
  "fallback": "legacy_prompt"
}
```

主な `tool` 値:

- `generate_improvement_brief`
- `workiq_foundry_tool`
- `generate_workplace_context_brief`
- `query_data_agent`
- `search_sales_history`
- `search_customer_reviews`
- `code_interpreter`
- `web_search`
- `search_knowledge_base`
- `check_ng_expressions`
- `check_travel_law_compliance`
- `analyze_existing_brochure`
- `generate_hero_image`
- `generate_banner_image`
- `generate_promo_video`
- `source_ingestion`

Work IQ の主な `status` 値:

- `running`
- `completed`
- `auth_required`
- `identity_mismatch`
- `consent_required`
- `redirecting`（フロントエンド preflight のみ）
- `timeout`
- `unavailable`

注: Azure の主フローでも `_TOOL_EVENT_HINTS` に基づく `tool_event` が送出されます。実際に呼ばれた外部サービス数と 1:1 ではなく、UI 表示用の補助イベントです。

### `text`

```json
{
  "content": "## データ分析サマリ\n\n沖縄エリアの春季売上は前年比 **+12%** で推移。",
  "agent": "data-search-agent"
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `content` | `string` | Markdown または HTML |
| `agent` | `string` | 出力元エージェント |
| `content_type` | `string?` | HTML の場合は `html`、動画の場合は `video` |

品質レビューは `quality-review-agent` 名の追加 `text` イベントとして返ります。動画は `video-gen-agent` 名の `text` イベントで `content_type: "video"` として返ります。background update の場合は payload に `background_update: true` が付与されることがあります。

### `image`

```json
{
  "url": "data:image/png;base64,iVBORw0KGgo...",
  "alt": "沖縄の美ら海をイメージしたヒーロー画像",
  "agent": "brochure-gen-agent"
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `url` | `string` | `data:image/png;base64,...` または `data:image/svg+xml,...`。GPT 系 / MAI 画像生成失敗時は **可視 SVG プレースホルダー**（透明 PNG ではない）を返す |
| `alt` | `string` | 代替テキスト |
| `agent` | `string` | 出力元エージェント |

### `approval_request`

```json
{
  "prompt": "上記の企画書を確認してください。承認する場合は「承認」、修正したい場合は修正内容を入力してください。",
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "plan_markdown": "# 春の沖縄ファミリープラン 企画書\n\n...",
  "approval_token": "ee_6D5JuLZ_4JZG0-KPq...",
  "approval_scope": "user",
  "model_settings": {"text_model": "gpt-5-4-mini", "image_model": "gpt-image-2"},
  "workflow_settings": {"manager_email": "manager@example.com", "manager_delivery_mode": "manual"},
  "manager_approval_url": "https://app.example.com/?manager_conversation_id=...#manager_approval_token=...",
  "manager_delivery_mode": "manual",
  "manager_comment": "上司から差し戻しされました。内容を確認して修正してください。"
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `prompt` | `string` | 承認 UI の説明文 |
| `conversation_id` | `string` | server-issued UUID4 |
| `plan_markdown` | `string` | 表示する企画書本文 |
| `approval_token` | `string` | server-issued bearer token (32 byte urlsafe)。次の `/api/chat/{id}/approve` POST で必ず echo する。`_refine_events()` で修正版を出すたびに rotation するので client は **常に最新の event の token を使う** |
| `approval_scope` | `"user"` \| `"manager"` | `manager` の場合は上司承認待ち |
| `model_settings` | `object` (optional) | client 側で記録しておく現 model 設定 |
| `workflow_settings` | `object` (optional) | manager_email / manager_delivery_mode 等 |
| `manager_approval_url` | `string` (optional) | scope=manager かつ `manager_delivery_mode="manual"` のときだけ含む上司承認 URL。fragment 部に `manager_approval_token` を含む。workflow 配信では employee transcript からも read-time redaction される |
| `manager_delivery_mode` | `"workflow"` \| `"manual"` (optional) | Logic Apps 自動配信 vs 手動共有 |
| `manager_comment` | `string` (optional) | manager から差し戻しされた場合のコメント |

注: このイベントは Azure モードの主フローでも Agent2 完了後に送信されます。モック / デモ経路でも同様に使われます。承認 token のセキュリティモデルは [`docs/approval-security.md`](approval-security.md) を参照。

### `error`

```json
{
  "message": "パイプライン実行中にエラーが発生しました（RuntimeError）。再試行してください。",
  "code": "WORKFLOW_RUNTIME_ERROR"
}
```

主な `code` 値:

- `INPUT_GUARD_BLOCKED`
- `WORKFLOW_BUILD_ERROR`
- `WORKFLOW_RUNTIME_ERROR`
- `AGENT_RUNTIME_ERROR`
- `TOOL_RESPONSE_BLOCKED`
- `REPLAY_NOT_FOUND`

### `done`

```json
{
  "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
  "background_updates_pending": true,
  "metrics": {
    "latency_seconds": 4.8,
    "tool_calls": 0,
    "total_tokens": 0
  }
}
```

`tool_calls` と `total_tokens` は承認後フローで集計され、モック経路や一部フォールバック経路では 0 のことがあります。`background_updates_pending=true` の場合、フロントエンドは会話詳細 API をポーリングし、動画・品質レビュー・承認後アクションの後続結果を同じ会話にマージします。

`ENABLE_COST_METRICS=true` かつ App Insights が設定済みの場合、`metrics.estimated_cost_usd` と `metrics.agent_estimated_costs_usd` が追加されることがあります。これは token usage からの概算で、Azure Cost Management の実課金値ではありません。`metrics.evidence` / `metrics.charts` / `metrics.source_ingestion` は安全 schema へ正規化された根拠・チャート・source ingestion 状態です。

### `evaluation_result`

> **注**: `evaluation_result` はライブ SSE ストリームでは送信されません。`done` 後にバックグラウンドで非同期に生成され、会話ドキュメント (`/api/conversations/{id}`) へ保存されます。フロントエンドは `done.background_updates_pending=true` を受けてポーリングし、`evaluation_result` を会話ドキュメントから取得します。

```json
{
  "version": 1,
  "round": 1,
  "created_at": "2026-05-04T12:34:56Z",
  "result": {
    "overall_score": 0.87,
    "criteria": {
      "plan_quality": 0.90,
      "regulation_compliance": 0.95,
      "brochure_accessibility": 0.80,
      "tone_consistency": 0.83
    },
    "comments": "キャッチコピーの語調が他セクションと微差あり"
  },
  "background_update": true
}
```

| フィールド | 型 | 説明 |
| --- | --- | --- |
| `version` | `integer` | 企画書バージョン（承認・修正ごとに increment） |
| `round` | `integer` | 評価ラウンド（同バージョンで再評価した場合 increment） |
| `created_at` | `string (ISO 8601)` | 評価完了時刻 |
| `result` | `object` | 評価スコアと各観点の詳細 |
| `background_update` | `boolean` | 常に `true`（ポーリング経由の update を示す） |

フロントエンドでは `EvaluationPanel` コンポーネントが `evaluation_result` を表示します。バージョンセレクター切替時は対応バージョンの `evaluation_result` を表示します。



### Azure モードの新規会話

```text
1. agent_progress (data-search-agent, running)
2. tool_event     (0..n)
3. text           (data-search-agent)
4. image          (0..n, Code Interpreter グラフなど)
5. agent_progress (data-search-agent, completed)
6. agent_progress (marketing-plan-agent, running)
7. tool_event     (0..n)
8. text           (marketing-plan-agent)
9. agent_progress (marketing-plan-agent, completed)
10. agent_progress (approval, running)
11. approval_request
   — user approves via POST /api/chat/{thread_id}/approve —
12. agent_progress (approval, completed)
13. agent_progress (regulation-check-agent, running)
14. tool_event / text
15. agent_progress (plan-revision-agent, running)
16. text
17. agent_progress (brochure-gen-agent, running)
18. tool_event / text(html) / image
19. agent_progress (video-gen-agent, running)
20. text           (進捗メッセージ or video URL)
21. text           (quality-review-agent, optional)
22. done
```

### モック / デモモードの新規会話

```text
1. agent_progress (data-search-agent)
2. tool_event
3. text
4. agent_progress (marketing-plan-agent)
5. tool_event
6. text
7. approval_request
```

### 承認継続

```text
1. agent_progress (regulation-check-agent)
2. text
3. agent_progress (plan-revision-agent)
4. text
5. agent_progress (brochure-gen-agent)
6. text
7. agent_progress (video-gen-agent)
8. text
9. done
```

### 評価起点の改善

```text
1. POST /api/evaluate で評価結果を取得
2. フロントエンドが改善フィードバック文を生成
3. POST /api/chat (conversation_id 付き) で改善フィードバックを送信
4. agent_progress (marketing-plan-agent, running)
5. text           (改善後の企画書)
6. agent_progress (approval, running)
7. approval_request
9. 承認後は通常の承認継続フローで下流成果物を再生成
```

補足:

- フロントエンドが生成する改善フィードバック文は、表示対象にしている評価指標だけを使います。`task_adherence` がレスポンスに存在しても、現状は改善指示へ反映しません。

## Input Guard

- 入力: `check_prompt_shield()` で明らかな指示上書きやプロンプト窃取パターンをブロックします
- ツール応答: `check_tool_response()` で外部データ中の同種パターンをブロックします

本番相当環境で `/api/ready` が `503` を返すのは、`AZURE_AI_PROJECT_ENDPOINT` が不足している場合です。

## レート制限

| エンドポイント | 制限 |
| --- | --- |
| `POST /api/chat` | 10 リクエスト / 分 |
| `POST /api/chat/{thread_id}/approve` | 10 リクエスト / 分 |
| `POST /api/evaluate` | 5 リクエスト / 分 |

## 音声入力（Azure Speech Speech-to-Text）

ブラウザの音声入力は Azure AI Speech の Speech-to-Text を **keyless（Managed Identity）** で利用します。FastAPI が Cognitive Services の AAD トークンを取得して短命の Speech authorization token を発行し、ブラウザの Speech SDK が継続認識で発話を入力欄へ文字起こしします。リアルタイム音声会話（旧 Voice Live API）や MSAL ユーザーログイン、voice agent は不要です。

### `GET /api/voice-token`

この endpoint は **廃止済み** で、常に `410 Gone` を返します。

```json
{
  "error": "Voice token endpoint disabled",
  "code": "VOICE_TOKEN_ENDPOINT_DISABLED",
  "message": "Use /api/speech-token for keyless Azure Speech Speech-to-Text authorization tokens."
}
```

### `GET /api/voice-config`

Work IQ の delegated 認証（`frontend/src/lib/api-auth.ts`）が使う MSAL クライアント設定を返します（機密値は含みません）。音声入力固有の情報は含めず、`/api/speech-config` と責務を分離しています。

```json
{
  "client_id": "<entra-spa-client-id>",
  "tenant_id": "<entra-tenant-id>"
}
```

### `GET /api/speech-config`

音声入力モードの可用性を返します（機密値は含みません）。`SPEECH_SERVICE_ENDPOINT` と `SPEECH_SERVICE_REGION` が設定済みなら `azure_speech`、未設定ならブラウザの Web Speech API へフォールバックする `web_speech` を返します。

```json
{
  "mode": "azure_speech",
  "region": "eastus2",
  "language": "ja-JP",
  "available": true
}
```

### `GET /api/speech-token`

Azure Speech STT 用の短命 authorization token を Managed Identity で発行します。バックエンドは `DefaultAzureCredential` で `https://cognitiveservices.azure.com/.default` の AAD トークンを取得し、`{SPEECH_SERVICE_ENDPOINT}/sts/v1.0/issueToken` を `Authorization: Bearer <aad>` で呼んで service token を取得します。AAD トークン自体はブラウザへ返さず、派生した Speech service token のみを返します（`Cache-Control: no-store`）。Speech リソースの quota 濫用を防ぐため送信元 IP ごとに `30/分` のレート制限を課します。

```json
{
  "token": "<speech-authorization-token>",
  "region": "eastus2",
  "language": "ja-JP",
  "expires_at": 1750000000
}
```

`SPEECH_SERVICE_ENDPOINT` / `SPEECH_SERVICE_REGION` 未設定時は `503 SPEECH_STT_NOT_CONFIGURED`、トークン発行失敗時は `503 SPEECH_TOKEN_UNAVAILABLE` を返します。Managed Identity には AIServices アカウントの `Cognitive Services User` ロールが必要です。

フロントエンドの `VoiceInput` コンポーネントは以下のフローで動作します:

1. `/api/speech-config` で音声入力モードを確認（`available` が true なら Azure Speech）
2. マイク開始時に `/api/speech-token` から authorization token を取得
3. Speech SDK（`microsoft-cognitiveservices-speech-sdk`、動的 import で遅延ロード）の `SpeechConfig.fromAuthorizationToken(token, region)` で継続認識
4. token は失効前に自動更新（`recognizer.authorizationToken` を差し替え）
5. Azure Speech が利用不可・接続失敗の場合はブラウザの Web Speech API にフォールバック

## Grounded Review Workbench API（Rule Pack Studio / PoC 評価センター）

既存の企画書・提案書・社内文書（`.docx` / `.pptx` / `.xlsx` / `.pdf` / `.md` / `.txt`）を規程・法令に基づいて審査し、局所差分パッチ・Word 変更履歴（Track Changes）・原本書式維持 Office 出力・本人確認付き承認チェーンを提供するワークベンチ API です（実装: `src/api/workbench.py`）。

### 主要エンドポイント

| メソッド & パス | 用途 |
| --- | --- |
| `GET /api/domains` | 内蔵 7 業界 Pack + Entra ID 認証済み利用者には組織共有 Pack（`org-*`、`pack_tier="organization"`）+ 呼び出し元所有者専用カスタム Pack 一覧。`can_manage_org_packs` は組織共有 Pack の管理者かを示す（匿名 Cookie の利用者には組織共有 Pack を返さない） |
| `GET /api/architecture/summary` | 非機密ランタイム構成（`storage_backend` / `binary_storage_backend` / `max_binary_bytes` 等） |
| `POST /api/workbench/cases` / `POST /api/workbench/cases/upload` | テキストまたは Office / PDF / 画像（`.png` / `.jpg` / `.jpeg`）取り込みによる案件作成（`WORKBENCH_BLOB_STORAGE_ACCOUNT_URL` 構成時は Office 原本最大 50MB、非構成時は 10MB）。upload は任意で正本 `master_file`（`.xlsx` / `.csv`）と `selected_master_row_index` を受け付ける。正本の添付に失敗した場合は、この要求で作成した下書き（作成直後の revision）だけを巻き戻し、並行要求が既に更新した案件は削除しない。`.pdf` は pypdf の抽出文字数が 40 文字未満・画像のみのページがある場合、画像は常に Content Understanding GA（`2025-11-01`・`prebuilt-layout`）で OCR・表構造抽出し（`[表 N]` + `セル \| セル` 形式。結合セル `rowspan` / `colspan` は論理グリッドへ展開し、縦に結合した物件ID 等は後続行の同じ列へ引き継ぐ）、`coverage.ocr_engine="content_understanding_ga"` と出力形式の制約を `coverage.exclusions` に記録する（`coverage.extracted_units` は実際に文字を抽出できたページ数で、空ページは数えない。トークン取得・解析要求・ポーリングは共通の期限で打ち切る）（`CONTENT_UNDERSTANDING_ENDPOINT` 未設定・失敗時の PDF は pypdf の結果へフォールバック、画像は理由付き `400`）。多段の列見出し（「販売条件」の下に「販売価格」「販売状況」が並ぶ HTML の `<thead>` / `<th>` 行・`cells[]` の `kind=columnHeader` 行）は列ごとに末端の見出しへ統合した 1 行の列見出しにする。両方とも `iq_layer_mode`（`foundry_only` / `foundry_fabric` / `foundry_fabric_work` / `full_4iq`、既定 `full_4iq`）と `meeting_context_text`（Work IQ 検証用の添付会議メモ・8,000 文字以内）、upload は `master_sheet_name`（正本の主テーブルとして突合するシート、空は自動選択）を受け付ける。両方とも初回の自動審査（`auto_review`）で、Entra サインイン済みの利用者が `X-Work-IQ-Graph-Authorization: Bearer …` を送った場合だけライブ Work IQ（OBO）を使う（トークンは保存しない） |
| `POST /api/workbench/cases/sample` | 「サンプルで体験」1 クリック作成（`{domain_id, enable_llm_review?, enable_web_iq?, review_model?, sample_variant?: "docx" \| "pdf_image", iq_layer_mode?, include_demo_meeting_note?}` → `201 {case, used_office_sample, used_master_sample, sample_variant, used_demo_meeting_note}`）。`real_estate` / `legal_regulatory` は同梱の Word 原本（`data/workbench_samples/`、不動産は物件台帳 `.xlsx` も）を upload と同じ経路で取り込み、原本書式維持・正本セル引用まで完走。`real_estate` の `sample_variant="pdf_image"` は同梱の画像マイソク PDF を Content Understanding GA で OCR して複数住戸を突合し、`include_demo_meeting_note=true` はデモ検証用の販売戦略定例メモ（502 号室の価格見直し・管理費改定、台帳は 12/25 反映予定）を添付会議メモ（`work_iq_demo_note`・ライブ Work IQ ではない）として渡して公開保留（`WORKIQ-MASTER-CONFLICT`）を実演する（他の Pack では `400`）。その他の Pack は Pack のサンプル原稿で作成。審査（正本添付を含む）が失敗した場合（指摘上限超過 `400`・保管ストア障害 `503` 等）は、この要求で作成した下書き（作成直後の revision）を巻き戻してからエラーを返す。初回保存中に要求がキャンセルされた場合も保存スレッドの完了を待ち、保存済みの下書きを補償削除してからキャンセルを伝播する |
| `POST /api/workbench/cases/{case_id}/review` | 二層審査（Layer 1: 決定的ルール + 構造化正本突合 / Layer 2: 全文チャンク AI 確認候補、`enable_llm_review` 既定 `true`・Foundry 未接続時は `foundry_llm` を `fallback` として記録）と 4IQ の積み上げ、および修正版非破壊再検査（`target_source="revised"`）。案件作成時の `pack_snapshot` 版で固定検査し、`migrate_to_latest_pack=true` 時のみ最新版へ明示移行。`selected_master_row_index` で正本の対象行を手動指定（`0` で解除）。`iq_layer_mode` / `master_sheet_name`（空文字で自動選択へ戻す）/ `meeting_context_text` は指定時だけ案件の設定を更新する。Entra サインイン済みの利用者が `X-Work-IQ-Graph-Authorization: Bearer …` を送った場合だけライブ Work IQ（OBO）で会議合意と正本の矛盾を検知する（トークンは保存しない） |
| `PATCH /api/workbench/cases/{case_id}/findings/{finding_id}` | 指摘単位の採否更新（`expected_revision` 楽観ロック必須） |
| `POST /api/workbench/cases/{case_id}/apply` / `/approve` | 採用指摘の局所適用およびハッシュ連鎖承認（`/approve` は単独承認。回付中は職務分掌判定より先に `409 CASE_LOCKED_PENDING_REVIEW`、`WORKBENCH_REQUIRE_DUAL_APPROVAL=true` では Entra ID 案件を `403 DUAL_APPROVAL_REQUIRED` で拒否、Entra 利用者の単独承認は `self_exception` として記録。承認コメントは 500 文字以内） |
| `POST /api/workbench/cases/{case_id}/master-data` | 正本（物件台帳・価格表・商品マスター、5MB・2,000 行・保管ストア上限）の添付・差し替えと再審査（`enable_llm_review` / `review_model` / `master_sheet_name` / `iq_layer_mode` / `meeting_context_text` を受け付ける）。正本は添付操作ごとに一意なスロット（`master:{SHA-256 先頭 16 桁}:{nonce}`）へ段階保存し、正本メタデータと二層審査の結果を 1 回の CAS で確定（失敗時は案件を変更しない）。指摘には `detection_tier="master_data"` とセル座標付き `master_citation` を付与。`master_dataset.available_sheets`（各 `{name, role, row_count, selected, note}`）で全シートと主テーブルとして突合したシートを返す。案件の Pack の正本列突合ルールの `key_column`（エイリアス辞書にない列名: `管理No` 等）も識別キー列として扱い、キー列がそれだけの正本（`管理No,販売価格(万円)`）も受け付ける（upload の同時添付・再審査や 2 稿目取込時の正本の再読込も同じ基準） |
| `PATCH /api/workbench/cases/{case_id}/master-cell` | 添付済み正本 Excel の 1 セルのライブ編集と即時再審査（`{sheet_name, cell_ref, new_value, expected_revision, iq_layer_mode?, enable_llm_review?, enable_web_iq?, review_model?}`。例: `住戸価格!F2` を `8780` へ書き換えると 301 号室の 200 万円誤記の指摘が即時に解消する）。数式として解釈されうる値（先頭 `=` `+` `-` `@`）・数式セル・結合セル・不正なセル座標・存在しないシート・CSV 正本、数値セルへの単位や説明文付きの値（指摘の整形表示値「道路距離 640m → 徒歩 8分」「66.0㎡（19.97坪）」等。数値は `8780` / `8,780` / `66.0` だけ）・日付の表示形式のセルへの日付以外の値・パーセント書式のセル（内部値 0.2 を「20%」と表示するセル。入力単位の取り違えで 100 倍の誤変換になるため一律に拒否）は `400`、回付中は `409 CASE_LOCKED_PENDING_REVIEW`、`expected_revision` 不一致は `409`。既存値と同一の値（`8,980` と 8980 等）は何も変更せず現在の案件を返す（リビジョン・編集履歴・承認はそのまま）。書き換えた正本は新しいスロットへ段階保存して 1 回の CAS で確定し、`master_cell_edit_history`（シート・セル・旧値・新値・正本 SHA-256・編集者・日時、直近 50 件）へ記録、適用済みの修正版と有効な承認は失効させる |
| `POST /api/workbench/cases/{case_id}/request-approval` | 承認前提条件を検証して承認者リンク（`review_portal_url`、トークンは URL フラグメントで 1 回だけ返却・DB には SHA-256 のみ）を発行し、案件を `pending_review`（変更ロック）へ遷移。`WORKBENCH_APPROVAL_TRIGGER_URL` 構成時は `pending_review` の確定後にだけ通知し、成功時は `delivery_mode="workflow"`（失敗時は `manual` のまま共有リンクを返す） |
| `POST /api/workbench/cases/{case_id}/withdraw-approval` | 回付の取下げ（承認者リンクを即時失効し `applied` へ復帰） |
| `GET /api/workbench/cases/{case_id}/review-portal` | 承認者の閲覧（`X-Reviewer-Token` ヘッダー必須・7 日で `410 REVIEW_TOKEN_EXPIRED`・Entra ID 作成案件は同一テナントの Entra 認証必須） |
| `POST /api/workbench/cases/{case_id}/review-portal/decision` | 承認者の承認 / 差し戻し（作成者本人は `403 SELF_APPROVAL_FORBIDDEN`、差し戻しはコメント必須・500 文字以内、未解決 High / Office 未反映は承認者自身の確認とコメント必須）。提出用成果物を承認確定より前に承認操作ごとに一意なスロット（`approved_artifact:{SHA-256 先頭 16 桁}:{nonce}`）へ不変保存し、保存に失敗した場合は承認せず `503`（承認者リンクは有効なまま） |
| `POST /api/workbench/cases/{case_id}/upload-revision` | 2 稿目の取込（未承諾の変更履歴を含む `.docx` は `400 UNACCEPTED_TRACK_CHANGES`、直近 5 世代保持、`enable_llm_review` / `review_model` を受け付ける）。保管ストア上限（Blob 50MB / Cosmos DB 1.2MB / SQLite 10MB）を超える Office ファイルは案件を変更せず `413`。2 稿目を `rev-{世代}-{SHA-256 先頭 8 桁}:{nonce}` へ段階保存し、`revision_diff`・再審査結果と合わせて 1 回の CAS で確定 |
| `POST /api/workbench/cases/{case_id}/verify-artifact` | 提出ファイルと不変承認版の SHA-256 照合（`status`: `matched` / `mismatch` / `invalid_approval` / `not_approved`、`matched` / `uploaded_sha256` / `approved_artifact_sha256` / `approved_artifact_filename` / `message`） |
| `GET /api/workbench/cases/{case_id}/export` | `format=xlsx \| docx \| pptx \| md \| original \| docx_redline`（`expected_revision` 検証付き）。承認済み案件の `original` は承認時に不変保存した提出用成果物をそのまま返し、`X-Workbench-Approved-Artifact: true` / `X-Workbench-Artifact-Sha256` と（Office 原本の場合）承認時の反映検証件数 `X-Workbench-Office-Patched-Count` / `-Skipped-Formula-Count` / `-Unmapped-Count` を付与 |
| `DELETE /api/workbench/cases/{case_id}` | 案件本体と保管済み原本・正本・承認版・2 稿目以降の原本の所有者チェック付き削除。案件は状態確認時の revision / ETag を条件に削除し、回付中（読込後の遷移を含む）は `409 CASE_LOCKED_PENDING_REVIEW`、並行更新は `409`（いずれもバイナリは削除しない） |

保管ストア（Cosmos DB / Blob / SQLite のロック競合 `database is locked` 等）の障害はいずれの操作でも `503` を返し、案件・承認者リンクは変更しません。回付中（`pending_review`）の案件に対する採否変更・適用・再審査・正本添付・正本セル編集・2 稿目取込・単独承認・削除はすべて `409`（`{"error": "CASE_LOCKED_PENDING_REVIEW: …", "code": "CASE_LOCKED_PENDING_REVIEW"}`）で拒否されます。`WORKBENCH_AUDIT_HMAC_KEY` を構成すると承認レコードのチェーンハッシュに HMAC-SHA256 署名を付与し、検証時に署名を必須とします。承認者リンクのベース URL は `WORKBENCH_PUBLIC_BASE_URL` → `PUBLIC_APP_BASE_URL` → リクエストのベース URL の順に解決し、APIM 等のパス（例: `https://gateway.example/app`）を保持します。

### 4IQ の積み上げと意思決定バケット

案件の `iq_layer_mode` に応じて根拠レイヤーを積み上げ、`iq_layer_statuses`（各 `{layer, label, enabled, state, source, used_in_verdict, note, sent_queries, details}`）に実際に使ったかを正直に記録します。Work IQ の `details` はライブ Work IQ と添付会議メモの矛盾件数（`live_conflicts` / `demo_note_conflicts`）で、添付会議メモだけの評価は `state="demo_note"`・`used_in_verdict=false`（ライブ Work IQ を使ったとは表示しない）。ライブ Work IQ を正常に照会して該当する会議メモ・メールが 0 件だった場合は `state="no_match"`（未実行の `unused`・取得失敗の `unavailable` と区別し、根拠ソースも「Work IQ（関連する会議メモ・メールなし）」と記録）。Web IQ / e-Gov は外部へ実際に送信したクエリが 0 件なら `unused` です。

| モード | 実行するレイヤー |
| --- | --- |
| `foundry_only` | Layer 1（Pack 規程・持ち込み規程）+ Layer 2（AI 確認候補）+ Foundry IQ（`SEARCH_ENDPOINT` の `regulations-index` を指摘カテゴリ・キーワードだけで実検索し、本文と出典（`source_file` 等または `id`）を持つチャンクの引用を指摘と結び付けられた場合だけ `evidence_sources` に `foundry_iq` / `grounded` と `citations`（各引用に裏付けた指摘 ID `finding_ids`）を記録。検索は決定的ルールで判定した後の補助根拠のため参考引用として `used_in_verdict=false`。タイトルだけで本文・出典が空のチャンクは引用しない） |
| `foundry_fabric` | + 正本突合（添付正本 Excel は `master_data` / `deterministic`。添付がなく `WORKBENCH_FABRIC_MASTER_TABLE`（主テーブル。例: `re_property`）・`WORKBENCH_FABRIC_MASTER_DETAIL_TABLES`（明細テーブル、カンマ区切り。例: `re_unit`）構成時に Fabric Lakehouse から取得できた場合だけ `fabric_iq` / `grounded`。英語の物理列名は `src/fabric_master_columns.py` で単位付きの列見出し（`price_man` → `販売価格(万円)` 等）へ対応付ける） |
| `foundry_fabric_work` | + Work IQ（会議合意と正本の矛盾を置換案なしの `WORKIQ-MASTER-CONFLICT`・要確認＝公開保留として追加。ライブ OBO は `work_iq`、添付会議メモは `work_iq_demo_note`。会議メモは物件ID・住戸番号・項目の組ごとの発言に分け（「502号室を9,480万円、301号室を9,680万円に変更」は 2 件）、読点のない「…9,480万円とし管理費を19,000円に変更」のような接続語（とし・および・かつ・ならびに 等）で並べた 2 項目も項目ごとに分ける。別物件（`P-004` 等）の合意を原稿の物件へ帰属させず、原稿の位置も合意の物件の行（表の行の物件ID・物件名、表・記載が属するブロック）だけから選ぶ。公開保留と同じ正本セル（シート・セル座標）、または同じ（物件ID・住戸番号・業務項目カテゴリ: 販売価格 / 管理費 / 修繕積立金 / 販売状況 / 引渡日 等）の正本突合の自動置換案は原稿内の全掲載箇所で無効化し（`suggested_replacement=null`・要確認・一括採用の対象外）、住戸の販売価格と値が一致する同じ物件の親テーブルの代表価格（`物件マスタ!C2` 等）も連動して保留する。原稿の行番号・文字範囲の一致だけでは保留しない（704 号室の引渡日の合意で同じ行のおとり広告 `MASTER-SOLD-OUT-BAIT` の公開阻止を解除しない・`P-004` の 502 号室の合意を `P-001` の 502 号室へ波及させない）。Fabric 正本では合意の引用ファイル名に住戸明細テーブル（`Fabric:re_unit`）を使う。ライブ Work IQ の応答が要約・配列とも空の構造化 JSON の場合は根拠に使わない（`grounded` にしない）。変更を打ち消す・見送る発言（「販売再開しない」「再販は見送り」「値下げは却下」「案は否決」「販売再開は認めない」「継続審議」）と現状維持の発言（「販売中を継続」）は販売状況の変更の合意にせず、発言自身の決議結果の括弧書き（「…に変更（却下）」「（延期）」「（否決）」「（不承認）」「（保留）」「（未定）」等）も括弧を除く前に判定して打ち消しとする（文末の主題のない打ち消し・この提案を指す主題の打ち消し（「（本件は否決）」「（本案は却下）」「（上記は見送り）」「（変更案は延期）」）は同じ文の全発言に適用し、名詞化した提案全体の打ち消し（「…に変更し…に変更する案は否決」「…する提案は不承認」「…することは認めない」）は項目ごとに分けた同じ提案（主語の住戸・物件を明記した発言から打ち消しの発言まで）の全項目に適用する。別の住戸を主語とする前の発言・項目だけの打ち消し（「価格改定は認めない」）は他の発言へ波及させない。「（台帳未反映）」「（台帳反映は延期）」「（金額は未決定）」のような反映作業・詳細の補足は打ち消しにしない）。「再販価格」「販売再開時期」「販売再開時の管理費」のような価格・費用・日付の複合名詞の「再販」「販売再開」も販売状況の変更と読まない。「（P-001は変更なし）」「（P-001は変更無し）」「（P-001は据置）」等の別の物件・住戸・項目を補足する変更しない・対象外の括弧書き（表記揺れを含む）の物件・住戸・金額は合意の対象から除き、帰属先の物件を 1 つに特定できない合意（正本にない物件ID の併記「P-004とP-999」を含む）はどの物件の指摘も保留しない。同じ住戸の販売状況と販売価格の同時変更は順序・接続語（読点のない「…に変更し」「…に改定して」を含む。「変更しない」は分けない）によらず両方を合意として保留し、全角の数字・桁区切り（`８，６８０万円`）は半角と同じ金額として読む。代表住戸の列が空欄の行は代表住戸の列がない正本と同じく金額の一致で代表価格を連動させる。修正版の再検査（`target_source="revised"`）でも、前回保留した正本セルと添付会議メモの再評価で同じ対象の置換案を無効化する |
| `full_4iq`（既定） | + e-Gov 法令 API v2 + Web IQ（`enable_web_iq=true` 時）。実際に外部へ送信したクエリ（法令 ID・一般規制カテゴリ名のみ。原稿本文は送信しない）を各根拠の `sent_queries` に開示 |

正本突合の指摘の `master_citation` は、整形した表示値 `expected_value`（「徒歩8分（正本の道路距離 640m ÷ 80m/分…）」等）とは別に、正本セルの実際の値 `raw_cell_value`（`640` / `8980` / `成約済`）・種類 `cell_kind`（`number` / `date` / `text` / `empty`、パーセント書式の数値セルは表示値「20%」とは別に生値 `0.2`・`percent`）・正本の取得元 `source`（`master_data` / `fabric_iq`）を持ちます（ライブ編集の初期値には `raw_cell_value` を使う）。住戸番号の列を持つ原稿の表は住戸明細シート（`住戸価格` 等）とだけ突合し、正本にない住戸（`999` 号室 等）が混在しても物件マスタへ切り替えず、その行だけを `MASTER-ROW-NOT-FOUND`（要確認・置換案なし）として返します。正本に住戸明細（住戸番号の列を持つ表）がない場合は親の表（物件単位の代表価格等）を各住戸へ当てはめず、表ごとに 1 件の `MASTER-UNIT-DETAIL-MISSING`（要確認・置換案なし）を返します。住戸番号等の列（住戸番号・号室・部屋番号・住戸・ルーム 等）を持つ表は、住戸の値の書式（`704` / `A`）や正本との一致によらず常に住戸の表として扱い、表の全行（備考セルの「販売価格: …」等の散文を含む）を散文の突合から除きます（住戸明細にない住戸は `MASTER-ROW-NOT-FOUND`）。表マーカーのない 2 列の表（Excel 原稿の `住戸番号 | 備考` 等）も、列見出しが住戸番号等の列か 2 つの認識できる見出し語で、続く行も 2 セルに分かれる場合は表として扱います（散文中の `|`・項目と値の組の行は表にしません）。Excel 原稿は表のブロックの空セル（空欄の備考・途中の空セル）も詰めずに `704 | 販売中 | ` のように全列を抽出し、列ずれでおとり広告・価格の突合を見逃しません（原本 Excel への書き戻しは空セルを詰めていた旧抽出形式の案件にも対応します）。住戸表の直前に空行なしで並ぶ項目と値の組の行（`物件ID | P-001`・`物件名 | パークテラス中原`）は表の列数へ広げず列見出し行にもせず、表の帰属（物件）の手掛かりにします。表の途中の空行の後のデータ行（`301` と `704` の間の空行）も同じ列見出し・列数で抽出・突合し、原本 Excel の該当セルへ書き戻します。同じシートで空行の後に新しい列見出し行（列の並びが違う `住戸番号 | 備考 | 販売状況` 等）の表が続く場合は、抽出テキストにも区切りの空行を 1 行残して別の表として突合し、空行なしで縦に並べた表・区切りの空行のない旧抽出形式で保存済みの案件でも、データ行の後の列見出し行から新しい表として読みます（原本 Excel へは 2 つ目の表の該当セルだけを書き戻します）。表の行は前後が空白・行頭・行末の `|` で区切るため、最終列が空欄の行（`… | 販売中 |`）も列数を保って突合します（Markdown の枠付きの表は外側の `|` を 1 回だけ除く）。数字や日付に見える文字列セル（`0%` 書式の `"0.2"` 等）の `cell_kind` は実際の値の型どおり `text` です（ライブ編集も文字列として受け付けます）。原稿の表の列見出しが二段（結合した親見出し + 末端の見出し）の場合は、データ値（数字）を含まない見出し語の行を下位の見出しとして列ごとに末端の見出しへ統合して突合します。

全指摘は `decision_bucket`（`block_publish` 公開阻止 / `needs_review` 要確認 / `reference` 参考）を持ち、公開阻止 → 要確認 → 参考（同じバケット内は正本セル出典 → 法令・規約 → Work IQ → AI 候補 → 行番号）の順に並べて `REV-001` から振り直します。採否更新後のバケットは応答時に導出し直し、`decision_bucket_counts` で件数を返します（バケットは承認ハッシュに含めません）。修正版の再検査（`target_source="revised"`）では、会議合意との矛盾や再検査時に正本を参照できない正本突合の指摘は原稿の修正だけでは判定できないため突合から除き、`recheck_summary.excluded_unrecheckable_finding_count` に件数を記録します（「解消」とは報告しません）。

### MCP ツール（APIM の REST → MCP エクスポート用・ステートレス）

実装: `src/api/workbench_mcp.py`。APIM の構成は `infra/modules/apim-workbench-mcp.bicep`、M365 連携手順は `docs/integrations/m365-mcp/README.md` を参照してください。`TRUSTED_AUTH_HEADER_NAME` / `TRUSTED_AUTH_HEADER_VALUE` を構成した環境では APIM が注入する信頼ヘッダーが必須（不一致は `401`）、本番相当環境で未構成なら `503` です。案件・ファイルは保存しません。

| メソッド & パス（operation_id） | 用途 |
| --- | --- |
| `POST /api/mcp/workbench/extract-structured`（`extract_structured`） | `{filename, content_base64, force_ocr?}`（10MB 以内）→ `{text, tables[{index, start_line, header, rows}], coverage, content_understanding{attempted, used, status, error, page_count, table_count}}`。`.docx` / `.pptx` / `.xlsx` / `.pdf` / `.png` / `.jpg` / `.txt` / `.md` |
| `POST /api/mcp/workbench/reconcile-master`（`reconcile_master`） | `{document_text, master_base64, master_filename, domain_id?, preferred_sheet?, selected_master_row_index?, meeting_context_text?, iq_layer_mode?}`（正本 5MB 以内）→ 決定的ルール・計算・正本突合（おとり広告・複数住戸の表）・会議メモとの矛盾の指摘（`decision_bucket` 付き・優先度順）と `summary{decision_bucket_counts, overall_decision, master, held_master_finding_count}`。`iq_layer_mode` は正本突合を含む `foundry_fabric` / `foundry_fabric_work` / `full_4iq` だけ（`foundry_only` は `400`）。会議合意（公開保留）と同じ対象の正本突合は置換案を無効化し、その件数を `held_master_finding_count` で返す |
| `POST /api/mcp/workbench/fetch-law-article`（`fetch_law_article`） | `{law_name \| law_id, article}` → 許可リストの法令の現行本則条文・施行日・公式 URL・`verification_status`。原稿本文は受け取らない（未知の項目は `422`） |
| `POST /api/mcp/workbench/apply-redline`（`apply_redline`） | `{docx_base64, filename?, original_document?, findings[], author?}` → 書式維持の変更履歴（`w:del` / `w:ins`）+ 根拠コメント付き `.docx` の Base64 と `audit{patched / conflicted / unmapped ID, SHA-256}`。データ行をまたいで縦結合（`vMerge`）した物理セルは、共有する全行がまったく同じ置換を採用した場合だけ 1 回書き込み、それ以外は `conflicted` として物理セルを書き換えない |

### Rule Pack Studio（所有者分離カスタム Pack・Entra ID 限定の組織共有 Pack）

| メソッド & パス | 用途 |
| --- | --- |
| `POST /api/workbench/pack-studio/draft` / `draft-upload` | 規程テキストまたは PDF/Office から編集可能な Pack 下書きを生成（選言「または」・否定「必須としない」・ReDoS 静的検査対応） |
| `POST /api/workbench/pack-studio/compile-rule` | フォーム型ルール（`rule_type`: `prohibited_phrases` / `required_disclosure` / `numeric_limit` / `master_column_check` / `ai_context_guideline`）を正規表現なしの入力から決定的に変換。`200 {kind: "domain_rule" \| "required_item" \| "master_column_rule" \| "guideline", domain_rule?, required_item?, master_column_rule?, guideline_text?}`。語句は NFKC 正規化 + `re.escape`、除外語句は固定幅の後読み/先読みへ変換し、生成した正規表現はすべて ReDoS 検証済み。`numeric_limit` は単位付きの非負数値を捕捉する正規表現と `domain_rule.numeric_limit`（`unit` / `max_value` / `allow_negative`）を返し、上限超過は審査エンジンが `Decimal` で判定（`-25%` 等の負の値は対象外。`-1,025%,20.00001%` のように単位の後の区切りのカンマに続く正の値は判定し、`-9,999円` の桁区切りの途中からは読み直さない）。`master_column_check` は `master_column_rule`（`rule_id` / `title` / `category` / `severity` / `citation` / `key_column` / `target_column` / `tolerance_percent`（0〜50）/ `guidance`）を返し、Pack の `master_column_rules` として正本突合（Layer 1）でセル座標付きに決定的実行される（金額は円単位の `Decimal` で丸めずに比較し、列ラベル直後の括弧書きの補足 `販売価格（税込）:` も読む。比較列が組み込みの価格・面積列の場合、ルールのラベルで拾えない記載（`価格: …` 等）は組み込みの突合がルールの許容誤差で判定）。AI 文脈観点の指示上書き表現は `400` |
| `POST /api/workbench/pack-studio/preview` | 保存前下書きのサンプル原稿ライブテスト |
| `GET /api/workbench/pack-studio/packs` | 所有者のカスタム Pack と（Entra ID 認証済みなら）組織共有 Pack の一覧（各項目に `summary` / `draft` / `scope`、組織共有は `published_by` / `published_at` / `changelog`）と `can_manage_org_packs` |
| `POST /api/workbench/pack-studio/packs` | 原子的 CAS 保存。新規作成は `expected_version: null`（衝突時 `409 Conflict`）、更新は取得済み版を `expected_version` に指定（不一致時 `409 Conflict`）。`scope="organization"` は `org-` 付き ID 必須（違反は `400`）かつ Pack 管理者のみ（それ以外は `403 ORG_PACK_ADMIN_REQUIRED`）で、公開者・公開日時・`changelog`（変更履歴 最新 20 件）を記録。個人 Pack に `org-` 付き ID は `400` |
| `GET /api/workbench/pack-studio/packs/{pack_id}/export` | `DOMAIN_PACKS_PATH` overlay 互換 JSON 書き出し（`org-*` は Entra ID 認証済み利用者のみ） |
| `DELETE /api/workbench/pack-studio/packs/{pack_id}` | 所有するカスタム Pack の削除（既存案件の `pack_snapshot` には影響しない）。`org-*` は Pack 管理者のみ。`?scope=` を明示した場合は ID の名前空間と一致しなければ `400`（`scope=private` の `org-*`・`scope=organization` の非 `org-*`） |

Pack 管理者は次のすべてを満たす呼び出し元です（前提を構成・検証できない場合は fail-closed で拒否）: (1) Entra ID 認証済み（`auth_mode="delegated"`）で `oid` / `tid` を持ち、`exp` claim が有効（`exp` のないトークンは管理者にしない。不正な型・期限切れの `exp`、`ENTRA_TENANT_ID` と異なる `tid`、正規の Entra 発行者 URL（`https://login.microsoftonline.com/{tid}/v2.0` / `https://sts.windows.net/{tid}/`）と完全一致しない `iss`、信頼境界外のトークンは匿名扱い）、(2) `ENTRA_TENANT_ID` が構成済みで `tid` が一致（未構成なら誰も管理者にならない）、(3) `WORKBENCH_PACK_ADMIN_OIDS`（カンマ区切りの oid）に含まれる、またはアプリロール `Workbench.PackAdmin` を持つ（ロールは `ENTRA_CLIENT_ID` が構成済みでトークンの `aud` が `<client_id>` / `api://<client_id>` の場合だけ信頼。`roles` が文字列だけの配列でない場合はロールなしとして扱う）。`org-` 接頭辞は組織共有ストア専用の予約名前空間で、内蔵・`DOMAIN_PACKS_PATH` overlay・個人 Pack では使用できず（overlay の `org-*` は読み込まずに警告）、組織共有 Pack は `owner_id="__org__"` に保存し、案件作成・ベンチマーク・ギャップ診断でも匿名利用者には解決しません（`400`）。

### PoC 評価センター（過去案件一括評価 & 稟議レポート）

| メソッド & パス | 用途 |
| --- | --- |
| `POST /api/workbench/benchmark` | ゴールデン回帰または顧客過去案件の再現率・適合率・誤指摘率・処理時間を計測し、`evaluation_run_id` と `poc_gate_status`（`pass \| fail \| insufficient_evidence \| not_applicable`）を返却 |
| `GET /api/workbench/benchmark/template?domain_id=...` | 顧客入力用 Excel テンプレート（`PoC_Cases` 空欄入力シート + 非取込の `記入例_Reference` + 計算ルール含む `Rule_Reference`） |
| `POST /api/workbench/benchmark/import` | 記入済み Excel からの一括取り込み＆評価（未記入テンプレート・矛盾ラベルは `400` 拒否） |
| `POST /api/workbench/benchmark/report` | サーバー権威 `evaluation_run_id`（または `custom_cases` 再計算）に基づく 16:9 経営報告 `.pptx` / 稟議書 `.docx` 生成 |
| `POST /api/workbench/benchmarks/extract-docx-ground-truth` | 法務の赤入れ済み `.docx`（multipart `file`、10MB 以内）から赤入れ前の原本（通常 + `w:del` テキスト、`w:ins` と挿入された表の行 `w:trPr/w:ins` は除外、入れ子の表は 1 回だけ読む）と正解スパン（`w:del` / `word/comments.xml` のコメント範囲、同一箇所は `deletion_and_comment` に統合、複数段落にまたがるコメントは `line_number`〜`end_line_number` の範囲と範囲内の削除を統合、最大 100 件）を抽出。`200 {filename, original_document, total_lines, spans, warnings}`。拡張子違い・壊れた ZIP・ZIP 爆弾・Word 以外の Office は `400`（保存しない） |
| `POST /api/workbench/benchmarks/docx-gap-analysis` | 実 Word 赤入れギャップ診断（`evaluation_mode="docx_redline_gap"`、customer_poc の合否ゲートとは独立）。`{domain_id, filename?, original_document, spans, include_llm?, review_model?}` を受け、Layer 1（`include_llm=true` で Layer 2 も）の指摘の原文抜粋（説明文は使わない）と ±2 行または抜粋 4 文字以上の重複で 1 対 1 に突合し（4 文字未満の抜粋は近接位置だけ、文書全体の指摘は対応ルール ID が一致する場合だけ）、`location_recall` / `layer1_location_recall` / `high_severity_missed` / `unknown_severity_count` / `matched_items` / `uncovered_backlog`（推奨フォーム型ルール種別付き）と `llm_status`（`not_requested` / `completed` / `partial` / `fallback`）・`llm_notice`（AI 確認候補で覆えなかった行範囲）を返す |


