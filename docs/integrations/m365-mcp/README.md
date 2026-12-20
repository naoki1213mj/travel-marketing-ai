# 審査ワークベンチ × M365（SharePoint / Power Automate / Teams / M365 Copilot）連携キット

審査ワークベンチの 4 つの審査ツールを Azure API Management（APIM）の REST API と MCP サーバーとして公開し、次の 2 つの使い方を提供します。

| 使い方 | 呼び出し元 | 経路 | 認証 | 会議合意（Work IQ） |
| --- | --- | --- | --- | --- |
| **無人フロー**（公開前チェックの自動一次審査） | Power Automate（SharePoint フォルダ監視 → Teams 承認） | APIM `/workbench-mcp-api`（REST） | アプリ専用トークン（クライアント資格情報） | **使わない**（OBO の Work IQ は利用者の委任トークンが必要なため）。会議メモが必要ならフローが明示的に `meeting_context_text` として渡し、`work_iq_demo_note`（添付会議メモ）として扱う |
| **対話審査**（担当者が Copilot に依頼） | M365 Copilot の宣言型エージェント | APIM `/workbench-mcp`（MCP サーバー） | 利用者の委任トークン（OAuth） | M365 Copilot 標準の Work IQ（メール・会議・Teams）で利用者本人の権限の範囲で取得し、必要な合意だけを `reconcile_master` の `meeting_context_text` へ渡す |

> 本リポジトリは公開リポジトリです。本番のホスト名・テナント ID・クライアント ID・シークレットは一切記載していません。`<...>` のプレースホルダーを各環境の値に置き換え、シークレットは Key Vault・Power Automate の環境変数（Key Vault 参照）・Copilot のプラグイン資格情報（OAuth Plugin Vault）で管理してください。

## 構成

```text
SharePoint「公開前チェック」フォルダ ─(ファイル作成)─▶ Power Automate ─┐
                                                                       │ HTTP + Entra ID（アプリ専用）
M365 Copilot 宣言型エージェント ─(MCP tools/call・委任 OAuth)─▶ APIM ─┤
                                                                       ▼
          APIM: validate-azure-ad-token → 呼び出し元単位のレート制限 → X-Apim-Trusted（Named Value の secret）注入
                                                                       ▼
          Container Apps: /api/mcp/workbench/{extract-structured | reconcile-master | fetch-law-article | apply-redline}
          （ステートレス・原稿とファイルは保存しない・信頼ヘッダーを hmac.compare_digest で照合）
```

## 4 つのツール

| ツール（operation_id） | 入力 | 出力 | 外部送信 |
| --- | --- | --- | --- |
| `extract_structured` | `filename` + `content_base64`（.docx / .pptx / .xlsx / .pdf / .png / .jpg / .txt / .md、10MB 以内） | `[表 N]` 付き本文・構造化した表・審査カバレッジ・Content Understanding OCR の実行状況 | 画像 PDF・画像は Content Understanding GA（`2025-11-01`・`prebuilt-layout`）へ送信（自組織の Azure リソース） |
| `reconcile_master` | `document_text` + `master_base64`（.xlsx / .csv、5MB 以内）+ 任意の `domain_id` / `preferred_sheet` / `meeting_context_text` / `iq_layer_mode` | 決定論的なセル突合・計算・おとり広告・会議合意との矛盾の指摘（`decision_bucket`: 公開阻止 / 要確認 / 参考、優先度順）と `summary.overall_decision` | なし |
| `fetch_law_article` | `law_name` または `law_id` + `article` | 現行本則条文・施行日・公式 URL・検証ステータス | e-Gov 法令 API v2 へ法令 ID だけ（原稿本文は受け取らない） |
| `apply_redline` | `docx_base64` + `original_document` + 採用済みの `findings` + 任意の `author` | 書式維持の変更履歴（`w:del` / `w:ins`）+ 根拠コメント付き .docx（Base64）と `audit` | なし |

`reconcile_master` の `findings` は `apply_redline` の `findings` にそのまま渡せます（余分な項目は無視）。会議合意と正本の矛盾（`WORKIQ-MASTER-CONFLICT`）は置換案を持たないため、変更履歴ではなく要確認のコメントとして書き込まれます。

## セットアップ手順

### 1. Entra ID アプリ登録

1. **ワークベンチ MCP API**（リソース）: 「API の公開」で Application ID URI `api://<workbench-mcp-app-client-id>` を設定し、委任スコープ `Workbench.Review`（対話審査用）とアプリロール `Workbench.Mcp.Invoke`（無人フロー用）を作成します。
2. **Power Automate 用クライアント**: アプリロール `Workbench.Mcp.Invoke` を付与し、管理者の同意を実施します。クライアントシークレットは Key Vault に保存し、フローでは Key Vault から取得します（証明書資格情報を推奨）。
3. **M365 Copilot プラグイン用クライアント**: 委任スコープ `api://<workbench-mcp-app-client-id>/Workbench.Review` を許可し、Teams 開発者ポータルの OAuth クライアント登録（OAuth Plugin Vault）へ登録して `reference_id` を取得します。

### 2. Container Apps の信頼境界

Container App の環境変数（シークレットは Key Vault 参照）を設定します。

| 環境変数 | 値 |
| --- | --- |
| `TRUSTED_AUTH_HEADER_NAME` | `X-Apim-Trusted` |
| `TRUSTED_AUTH_HEADER_VALUE` | APIM の Named Value `trusted-auth-header-secret` と同じ 32 バイト以上のランダム値（Key Vault 参照） |
| `CONTENT_UNDERSTANDING_ENDPOINT` | `https://<ai-services-name>.services.ai.azure.com/`（画像 PDF・画像の OCR を使う場合。Managed Identity に `Cognitive Services User`） |

本番相当環境（`ENVIRONMENT=production` 等）で信頼ヘッダーが未構成の場合、MCP ツールは `503` で拒否します（開発環境で同じ挙動にするには `WORKBENCH_MCP_REQUIRE_APIM=true`）。APIM を経由しない要求（信頼ヘッダー不一致）は `401` です。

### 3. APIM へのデプロイ

```bash
az deployment group create \
  --resource-group <resource-group> \
  --template-file infra/modules/apim-workbench-mcp.bicep \
  --parameters apimName=<apim-name> \
               containerAppFqdn=<container-app-fqdn> \
               tenantId=<tenant-id> \
               expectedJwtAudience=api://<workbench-mcp-app-client-id> \
               allowedClientAppIds='["<power-automate-client-id>","<copilot-plugin-client-id>"]'
```

- REST API: `https://<apim-name>.azure-api.net/workbench-mcp-api/{extract-structured | reconcile-master | fetch-law-article | apply-redline}`
- MCP サーバー（streamable HTTP）: `https://<apim-name>.azure-api.net/workbench-mcp/mcp`
- MCP サーバーの管理には API Management REST API `2025-09-01-preview` 以降に対応した SKU が必要です。未対応の場合は `createMcpServer=false` で REST API だけを作成し、ポータルの **MCP Servers → Expose an API as an MCP server** から 4 操作を tools として公開してください。

デプロイ後、MCP Inspector 等で `tools/list` が 4 ツールを返すこと、`tools/call`（`fetch_law_article` に `{"law_name": "宅地建物取引業法", "article": "32"}`）が成功することを確認します。APIM は受信ヘッダーを tools の呼び出しへ転送しますが、転送対象は APIM の仕様に依存するため、REST API 側で `401` になる場合は MCP サーバーのポリシー（`Authorization` の引き継ぎ）を確認してください。

### 4. 無人フロー（SharePoint → Power Automate → Teams）

`power-automate-sharepoint-review-flow.json` はクラウドフローの定義（Workflow Definition Language）のテンプレートです。ソリューション内のクラウドフローとして取り込むか、内容を参考にデザイナーで作成し、`parameters` の既定値（プレースホルダー）を環境変数に置き換えてください。変数の初期化（`InitializeVariable`）はすべて最上位に置き、条件分岐の中では `SetVariable` だけを使っています（条件分岐内の変数初期化は保存時に拒否されるため）。

1. SharePoint コネクタの「ファイルが作成されたとき（プロパティのみ）」（`GetOnNewFileItems`、ライブラリ `ReviewLibraryName`・フォルダ `ReviewFolderPath`）で「公開前チェック」フォルダのファイル（.docx / .pdf / .png / .jpg）作成をトリガーし、「ファイル コンテンツの取得」（`GetFileContent`、トリガーの `{Identifier}`）で本体を取得
2. `extract_structured` で本文・表を抽出（画像マイソクは Content Understanding GA で OCR）
3. 正本台帳（SharePoint 上の .xlsx）を取得して `reconcile_master` で突合（`iq_layer_mode` は正本突合を含む `foundry_fabric` 以上。`foundry_only` は `400`）
4. 置換案のある指摘を赤入れ候補として `apply_redline` へ渡し、Word 原本の場合は変更履歴付き .docx を「赤入れ」フォルダへ保存（会議合意との矛盾＝公開保留と同じ対象の正本突合は置換案が無効化されるため赤入れ候補にならない）
5. Teams のアダプティブカードで承認者へ判定サマリ（公開阻止 / 要確認 / 参考の件数と赤入れファイルへのリンク）を送り、承認 / 差し戻しを待機
6. 承認ならファイルを「公開可」フォルダへコピー、差し戻しなら作成者へ通知

無人フローは利用者の委任トークンを持たないため、OBO の Work IQ（会議・メール）は使いません。会議合意を突合に含める場合は、フロー内で議事録ファイル等から取得したテキストを `meeting_context_text` に明示的に渡してください（ライブ Work IQ ではなく添付会議メモとして記録されます）。

### 5. 対話審査（M365 Copilot 宣言型エージェント）

- `copilot-declarative-agent.json`: 宣言型エージェントのマニフェスト雛形（schema v1.6）。SharePoint の対象フォルダ・標準 Work IQ（メール・会議・Teams）・Foundry IQ（社内規程・過去差し戻しのナレッジ接続）・Fabric IQ（Fabric データエージェントをワーカーエージェントとして参照）を指定します
- `workbench-mcp-plugin.json`: APIM の MCP サーバーを `RemoteMCPServer` ランタイムとして参照するプラグインマニフェスト（schema v2.4）。`auth.reference_id` には OAuth Plugin Vault の登録 ID を設定します

Microsoft 365 Agents Toolkit 等でアプリパッケージ（`manifest.json` + 上記 2 ファイル + アイコン）を作成し、組織のアプリカタログへ公開します。

## 責務分離とガードレール

- **判定の正本はワークベンチの決定論的突合**です。Copilot の回答は `reconcile_master` の `decision_bucket` と `master_citation`（ファイル・シート・セル）を根拠として示し、AI が独自に「問題なし」と判定しないよう宣言型エージェントの指示で求めています
- **原稿本文は外部の Web 検索へ送信しません**。`fetch_law_article` は法令名・条番号だけを受け取り（未知の項目は `422`）、e-Gov へは法令 ID だけを送ります
- **ステートレス**: MCP ツールは案件・原稿・ファイルを保存しません。承認ハッシュチェーン・2 人承認が必要な正式審査はワークベンチ本体（`/api/workbench/cases/*`）で行ってください
- **サイズ・レート制限**: ファイル 10MB・正本 5MB・指摘 500 件。APIM で呼び出し元（`oid` / `appid`）ごとに毎分 60 回（パラメーターで変更可）、backend でもエンドポイントごとにレート制限します
- **Work IQ の誠実な帰属**: ライブ Work IQ（`work_iq`）はワークベンチ本体で Entra サインイン済み利用者が `X-Work-IQ-Graph-Authorization` を送った場合だけ使います。MCP ツールに渡された会議メモは常に `work_iq_demo_note`（添付会議メモ）として扱い、ライブ Work IQ と偽装しません
