// Workbench MCP (Phase 8 Step 2): 4 つの審査ツールを APIM の REST API として公開し、MCP サーバー（type: mcp）の tools へエクスポートする
//
//   M365 Copilot (Declarative Agent / MCP client) ─┐
//   Power Automate (無人フロー / HTTP + Entra ID) ─┼─▶ APIM  /workbench-mcp      (MCP server: streamable HTTP, tools = 4 operations)
//                                                   └─▶ APIM  /workbench-mcp-api  (REST API: validate-azure-ad-token → X-Apim-Trusted 注入)
//                                                         └─▶ Container App  /api/mcp/workbench/*
//
// - 認証: Entra ID のアクセストークン（tid・aud・署名・有効期限・許可クライアントアプリ）を validate-azure-ad-token で検証する
// - 信頼境界: 検証後に backend の TRUSTED_AUTH_HEADER_NAME と同じヘッダーへ Named Value の secret を注入する
//   （backend は hmac.compare_digest で照合し、APIM を経由しない呼び出しを 401 で拒否する）
// - レート制限: 呼び出し元（トークンの oid、なければ appid）単位で毎分 callsPerMinute 回
// - ツールは extract_structured / reconcile_master / fetch_law_article / apply_redline（backend の operation_id と同名）
// - MCP サーバー管理は API Management REST API 2025-09-01-preview 以降が必要（createMcpServer=false で REST API だけを作成できる）
//
// このモジュールは既存の APIM（api-management.bicep）と信頼ヘッダーの Named Value（api-management-spa.bicep の
// trusted-auth-header-secret）を前提にする。テナント ID・クライアント ID・secret はパラメーターで渡し、リポジトリに書かない。

@description('既存の API Management サービス名（このモジュールは API・操作・MCP サーバーを追加するだけ）')
param apimName string

@description('Container App の FQDN（ingress）。https://{fqdn}/api/mcp/workbench を backend にする')
param containerAppFqdn string

@description('Entra テナント ID（トークンの tid・issuer の検証に使う）')
param tenantId string

@description('トークンの audience（MCP クライアント・Power Automate が取得するトークンの aud。例: api://<workbench-mcp-app-client-id>）')
param expectedJwtAudience string

@description('呼び出しを許可するクライアントアプリ ID（M365 Copilot のプラグイン登録・Power Automate のコネクタ等。1 件以上必須）')
@minLength(1)
param allowedClientAppIds array

@description('backend へ注入する信頼ヘッダー名（Container App の TRUSTED_AUTH_HEADER_NAME と一致させる）')
param trustedAuthHeaderName string = 'X-Apim-Trusted'

@description('信頼ヘッダーの値を保持する既存の Named Value 名（secret。api-management-spa.bicep が作成する）')
param trustedHeaderNamedValue string = 'trusted-auth-header-secret'

@description('REST API の APIM 上のパス')
param restApiPath string = 'workbench-mcp-api'

@description('MCP サーバーの APIM 上のパス')
param mcpServerPath string = 'workbench-mcp'

@description('呼び出し元ごとの毎分呼び出し上限')
@minValue(1)
@maxValue(600)
param callsPerMinute int = 60

@description('backend の応答待ちの上限秒数（Content Understanding の OCR を含むため長めにする）')
@minValue(30)
@maxValue(240)
param backendTimeoutSeconds int = 180

@description('MCP サーバー（type: mcp）と tools を作成する（API Management REST API 2025-09-01-preview 以降に対応した SKU のみ）')
param createMcpServer bool = true

@description('MCP サーバーを関連付ける既存の製品 ID（空なら関連付けない）')
param productId string = ''

resource apim 'Microsoft.ApiManagement/service@2024-06-01-preview' existing = {
  name: apimName
}

// ---------------------------------------------------------------------------
// REST API（workbench-mcp-api）と 4 つの操作
// ---------------------------------------------------------------------------

resource restApi 'Microsoft.ApiManagement/service/apis@2024-06-01-preview' = {
  parent: apim
  name: 'workbench-mcp-api'
  properties: {
    displayName: 'Review Workbench MCP Tools (REST)'
    description: '根拠付き審査ワークベンチの 4 ツール（構造化抽出・正本突合・法令条文・Word 赤入れ）。ステートレスで原稿・ファイルを保存しない。'
    path: restApiPath
    serviceUrl: 'https://${containerAppFqdn}/api/mcp/workbench'
    protocols: [
      'https'
    ]
    subscriptionRequired: false
    apiType: 'http'
  }
}

resource requestSchemas 'Microsoft.ApiManagement/service/apis/schemas@2024-06-01-preview' = {
  parent: restApi
  name: 'workbench-mcp-requests'
  properties: {
    contentType: 'application/vnd.oai.openapi.components+json'
    document: {
      components: {
        schemas: {
          ExtractStructuredRequest: {
            type: 'object'
            required: [
              'filename'
              'content_base64'
            ]
            properties: {
              filename: {
                type: 'string'
                maxLength: 200
                description: '拡張子付きファイル名（.docx / .pptx / .xlsx / .pdf / .png / .jpg / .txt / .md）'
              }
              content_base64: {
                type: 'string'
                description: 'ファイル本体の Base64（10MB 以内）'
              }
              force_ocr: {
                type: 'boolean'
                default: false
                description: 'PDF でも Content Understanding GA の OCR を必ず実行する'
              }
            }
          }
          ReconcileMasterRequest: {
            type: 'object'
            required: [
              'document_text'
              'master_base64'
              'master_filename'
            ]
            properties: {
              document_text: {
                type: 'string'
                maxLength: 100000
                description: 'extract_structured の text（[表 N] 付きの本文）'
              }
              master_base64: {
                type: 'string'
                description: '正本 .xlsx / .csv の Base64（5MB 以内）'
              }
              master_filename: {
                type: 'string'
                maxLength: 200
              }
              domain_id: {
                type: 'string'
                default: 'real_estate'
                description: '組み込み Domain Pack の ID'
              }
              preferred_sheet: {
                type: 'string'
                maxLength: 60
                description: '主テーブルとして突合するシート（未指定は自動選択）'
              }
              selected_master_row_index: {
                type: 'integer'
                minimum: 1
              }
              meeting_context_text: {
                type: 'string'
                maxLength: 8000
                description: '会議・メールの合意メモ（添付会議メモとして扱い、矛盾は置換案なしの公開保留にする）'
              }
              iq_layer_mode: {
                type: 'string'
                description: '正本突合を含むモードだけ（foundry_only は backend が 400 で拒否する）'
                enum: [
                  'foundry_fabric'
                  'foundry_fabric_work'
                  'full_4iq'
                ]
                default: 'foundry_fabric_work'
              }
            }
          }
          FetchLawArticleRequest: {
            type: 'object'
            required: [
              'article'
            ]
            additionalProperties: false
            properties: {
              law_name: {
                type: 'string'
                maxLength: 60
                description: '法令名・略称（例: 宅地建物取引業法・景品表示法）'
              }
              law_id: {
                type: 'string'
                maxLength: 20
                description: 'e-Gov 法令 ID'
              }
              article: {
                type: 'string'
                maxLength: 30
                description: '条番号（例: 第32条・32・第47条の2）'
              }
            }
          }
          ApplyRedlineRequest: {
            type: 'object'
            required: [
              'docx_base64'
              'findings'
            ]
            properties: {
              docx_base64: {
                type: 'string'
                description: 'Word 原本 .docx の Base64（10MB 以内）'
              }
              filename: {
                type: 'string'
                default: 'document.docx'
              }
              original_document: {
                type: 'string'
                maxLength: 100000
                description: '指摘の行番号の基準になった本文（extract_structured の text）。空なら原本から抽出する'
              }
              findings: {
                type: 'array'
                maxItems: 500
                description: '採用済みの指摘（reconcile_master の findings をそのまま渡せる）'
                items: {
                  type: 'object'
                }
              }
              author: {
                type: 'string'
                maxLength: 80
                description: '変更履歴・コメントの作成者名'
              }
            }
          }
        }
      }
    }
  }
}

var operations = [
  {
    name: 'extract_structured'
    displayName: 'extract_structured'
    urlTemplate: '/extract-structured'
    typeName: 'ExtractStructuredRequest'
    description: 'Office（.docx/.pptx/.xlsx）・PDF・画像（.png/.jpg）・テキストを [表 N] 付きの本文と構造化した表へ抽出する。画像 PDF・画像は Content Understanding GA（prebuilt-layout）で OCR する。'
  }
  {
    name: 'reconcile_master'
    displayName: 'reconcile_master'
    urlTemplate: '/reconcile-master'
    typeName: 'ReconcileMasterRequest'
    description: '原稿と正本台帳（.xlsx/.csv）をセル単位で決定論的に突合し、価格・面積・徒歩・おとり広告・属性・会議合意との矛盾を公開阻止 / 要確認 / 参考の優先度順に返す。'
  }
  {
    name: 'fetch_law_article'
    displayName: 'fetch_law_article'
    urlTemplate: '/fetch-law-article'
    typeName: 'FetchLawArticleRequest'
    description: 'e-Gov 法令 API v2 から許可リストの法令の現行本則条文・施行日・公式 URL を取得する（送信するのは法令 ID だけ）。'
  }
  {
    name: 'apply_redline'
    displayName: 'apply_redline'
    urlTemplate: '/apply-redline'
    typeName: 'ApplyRedlineRequest'
    description: 'Word 原本へ採用済みの指摘を書式維持の変更履歴（w:del / w:ins）と根拠コメントで書き込んだ .docx（Base64）と監査情報を返す。'
  }
]

resource restOperations 'Microsoft.ApiManagement/service/apis/operations@2024-06-01-preview' = [
  for op in operations: {
    parent: restApi
    name: op.name
    properties: {
      displayName: op.displayName
      description: op.description
      method: 'POST'
      urlTemplate: op.urlTemplate
      request: {
        description: op.description
        representations: [
          {
            contentType: 'application/json'
            schemaId: requestSchemas.name
            typeName: op.typeName
          }
        ]
      }
      responses: [
        {
          statusCode: 200
          description: '成功'
          representations: [
            {
              contentType: 'application/json'
            }
          ]
        }
        {
          statusCode: 400
          description: '入力が不正（形式・Base64・対応外の法令・数式インジェクション等）'
        }
        {
          statusCode: 401
          description: 'Entra ID のトークンが無効、または APIM を経由していない'
        }
        {
          statusCode: 413
          description: 'ファイルがサイズ上限を超過'
        }
        {
          statusCode: 429
          description: 'レート制限'
        }
      ]
    }
  }
]

// ---------------------------------------------------------------------------
// ポリシー: Entra ID トークン検証（validate-azure-ad-token）→ 呼び出し元単位のレート制限 → 信頼ヘッダー注入
// ---------------------------------------------------------------------------

var clientApplicationIdsXml = join(map(allowedClientAppIds, appId => '<application-id>${appId}</application-id>'), '')

// MCP サーバー・REST API で共通の受信検証（tid・aud・署名・有効期限・許可クライアントアプリ）
var inboundAuthTemplate = '''<validate-azure-ad-token tenant-id="__TENANT_ID__" header-name="Authorization" failed-validation-httpcode="401" failed-validation-error-message="Unauthorized: invalid or missing token." output-token-variable-name="jwt">
      <client-application-ids>__CLIENT_APP_IDS__</client-application-ids>
      <audiences>
        <audience>__AUDIENCE__</audience>
      </audiences>
    </validate-azure-ad-token>
    <rate-limit-by-key calls="__CALLS__" renewal-period="60" counter-key="@(((Jwt)context.Variables[&quot;jwt&quot;]).Claims.GetValueOrDefault(&quot;oid&quot;, ((Jwt)context.Variables[&quot;jwt&quot;]).Claims.GetValueOrDefault(&quot;appid&quot;, context.Request.IpAddress)))" />'''

var inboundAuth = replace(
  replace(
    replace(replace(inboundAuthTemplate, '__TENANT_ID__', tenantId), '__CLIENT_APP_IDS__', clientApplicationIdsXml),
    '__AUDIENCE__',
    expectedJwtAudience
  ),
  '__CALLS__',
  string(callsPerMinute)
)

var restPolicyTemplate = '''<policies>
  <inbound>
    <base />
    __INBOUND_AUTH__
    <set-header name="__TRUSTED_HEADER__" exists-action="override">
      <value>{{__TRUSTED_NAMED_VALUE__}}</value>
    </set-header>
  </inbound>
  <backend>
    <forward-request timeout="__TIMEOUT__" />
  </backend>
  <outbound>
    <base />
    <set-header name="Cache-Control" exists-action="override">
      <value>no-store</value>
    </set-header>
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>'''

var restPolicy = replace(
  replace(
    replace(
      replace(restPolicyTemplate, '__INBOUND_AUTH__', inboundAuth),
      '__TRUSTED_HEADER__',
      trustedAuthHeaderName
    ),
    '__TRUSTED_NAMED_VALUE__',
    trustedHeaderNamedValue
  ),
  '__TIMEOUT__',
  string(backendTimeoutSeconds)
)

resource restApiPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-06-01-preview' = {
  parent: restApi
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: restPolicy
  }
  dependsOn: [
    restOperations
  ]
}

// ---------------------------------------------------------------------------
// MCP サーバー（type: mcp）: REST API の 4 操作を tools として公開する
// ---------------------------------------------------------------------------

resource mcpServer 'Microsoft.ApiManagement/service/apis@2025-09-01-preview' = if (createMcpServer) {
  parent: apim
  name: 'workbench-mcp'
  properties: {
    type: 'mcp'
    displayName: 'Review Workbench MCP Server'
    description: '根拠付き審査ワークベンチの 4 ツール（extract_structured / reconcile_master / fetch_law_article / apply_redline）を MCP tools として公開する。'
    path: mcpServerPath
    protocols: [
      'https'
    ]
    subscriptionRequired: false
  }
}

resource mcpTools 'Microsoft.ApiManagement/service/apis/tools@2025-09-01-preview' = [
  for (op, index) in operations: if (createMcpServer) {
    parent: mcpServer
    name: op.name
    properties: {
      displayName: op.displayName
      description: op.description
      // 公式の契約: 完全な ARM リソース ID ではなく `/apis/{apiId}/operations/{operationId}` 形式で REST API の操作を指す
      operationId: '/apis/${restApi.name}/operations/${restOperations[index].name}'
    }
    dependsOn: [
      restOperations
    ]
  }
]

// MCP クライアントのトークンを検証し、tools の呼び出し（REST API の操作）へ Authorization を明示的に引き継ぐ
var mcpPolicyTemplate = '''<policies>
  <inbound>
    <base />
    __INBOUND_AUTH__
    <set-header name="Authorization" exists-action="override">
      <value>@(context.Request.Headers.GetValueOrDefault("Authorization"))</value>
    </set-header>
  </inbound>
  <backend>
    <forward-request timeout="__TIMEOUT__" />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>'''

resource mcpServerPolicy 'Microsoft.ApiManagement/service/apis/policies@2025-09-01-preview' = if (createMcpServer) {
  parent: mcpServer
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: replace(replace(mcpPolicyTemplate, '__INBOUND_AUTH__', inboundAuth), '__TIMEOUT__', string(backendTimeoutSeconds))
  }
  dependsOn: [
    mcpTools
  ]
}

resource product 'Microsoft.ApiManagement/service/products@2024-06-01-preview' existing = if (!empty(productId)) {
  parent: apim
  name: empty(productId) ? 'unused' : productId
}

resource productBinding 'Microsoft.ApiManagement/service/products/apis@2025-09-01-preview' = if (createMcpServer && !empty(productId)) {
  parent: product
  name: 'workbench-mcp'
  dependsOn: [
    mcpServer
  ]
}

output restApiId string = restApi.id
output restApiPath string = restApi.properties.path
output mcpServerName string = createMcpServer ? mcpServer.name : ''
output mcpServerPath string = createMcpServer ? mcpServerPath : ''
output toolNames array = [for op in operations: op.name]
