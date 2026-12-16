// Container App (FastAPI + React)

param name string
param location string
param tags object = {}
param containerAppsEnvironmentId string
param containerRegistryName string
param imageName string
param keyVaultName string
param appInsightsConnectionString string
param modelName string = 'gpt-5-4-mini'
param projectEndpoint string = ''
param imageProjectEndpointMai string = ''
param cosmosDbEndpoint string = ''
@minValue(1)
@maxValue(10)
param maxReplicas int = 1

param contentUnderstandingEndpoint string = ''
param speechServiceEndpoint string = ''
param speechServiceRegion string = ''
param voiceSpaClientId string = ''
param tenantId string = ''
param improvementMcpEndpoint string = ''
@secure()
param logicAppCallbackUrl string = ''
@secure()
param managerApprovalTriggerUrl string = ''

// Foundry IQ / Fabric / Work IQ 用 env
param searchEndpoint string = ''
@secure()
param searchApiKey string = ''
param fabricSqlEndpoint string = ''
param fabricLakehouseDatabase string = ''
param fabricSalesTable string = ''
param fabricReviewsTable string = ''
param fabricDataAgentUrl string = ''
param fabricDataAgentUrlV2 string = ''
param fabricDataAgentRuntime string = ''
param fabricDataAgentRuntimeVersion string = ''
param workIqTimeoutSeconds string = ''

// APIM cutover (D2) 用 env
@description('APIM が "信頼済みリクエスト" を識別するために注入する HTTP ヘッダ名 (例: X-Apim-Trusted)。空なら trust boundary 無効。')
param trustedAuthHeaderName string = ''

@secure()
@description('APIM が trust header に注入する secret 値。backend は hmac.compare_digest で照合する。空かつ name 設定済の場合は ANY non-empty value が trust 通過するため必ずペアで設定すること。')
param trustedAuthHeaderValue string = ''

@description('TRUST_AUTH_HEADER_CLAIMS env の値 ("true" で trusted header 経由の delegated 信頼を許可、空 / "false" で従来動作)。')
param trustAuthHeaderClaims string = ''

@description('SPA を APIM 経由で配信する公開 URL (例: https://apim.azure-api.net/app)。設定時は CA 直 URL の `/` リクエストを 302 redirect する。')
param publicAppBaseUrl string = ''

@description('審査ワークベンチの原本 Office（最大 50MB）を保管する Blob Storage の URL（例: https://<account>.blob.core.windows.net）。空なら Cosmos DB / SQLite に保管する。')
param workbenchBlobStorageAccountUrl string = ''

@description('審査ワークベンチの原本保管コンテナ名（workbench-storage.bicep の containerName と一致させる）')
param workbenchBlobContainer string = 'workbench-originals'

var containerSecrets = concat(!empty(logicAppCallbackUrl) ? [
  {
    name: 'logic-app-callback-url'
    value: logicAppCallbackUrl
  }
] : [], !empty(managerApprovalTriggerUrl) ? [
  {
    name: 'manager-approval-trigger-url'
    value: managerApprovalTriggerUrl
  }
] : [], !empty(searchApiKey) ? [
  {
    name: 'search-api-key'
    value: searchApiKey
  }
] : [], !empty(trustedAuthHeaderValue) ? [
  {
    name: 'trusted-auth-header-value'
    value: trustedAuthHeaderValue
  }
] : [])

// 初回 provision は公開イメージを使う場合があるが、後段の azd deploy では ACR イメージへ切り替わる。
// 先に registry 設定を入れておかないと、deploy 時に pull 認証が不足して revision 作成が失敗する。
var containerEnv = concat([
  {
    name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
    value: appInsightsConnectionString
  }
  {
    name: 'SERVE_STATIC'
    value: 'true'
  }
  {
    name: 'MODEL_NAME'
    value: modelName
  }
  {
    name: 'ENVIRONMENT'
    value: 'production'
  }
], !empty(projectEndpoint) ? [
  {
    name: 'AZURE_AI_PROJECT_ENDPOINT'
    value: projectEndpoint
  }
] : [], !empty(imageProjectEndpointMai) ? [
  {
    name: 'IMAGE_PROJECT_ENDPOINT_MAI'
    value: imageProjectEndpointMai
  }
] : [], !empty(cosmosDbEndpoint) ? [
  {
    name: 'COSMOS_DB_ENDPOINT'
    value: cosmosDbEndpoint
  }
] : [], !empty(contentUnderstandingEndpoint)? [
  {
    name: 'CONTENT_UNDERSTANDING_ENDPOINT'
    value: contentUnderstandingEndpoint
  }
] : [], !empty(speechServiceEndpoint) ? [
  {
    name: 'SPEECH_SERVICE_ENDPOINT'
    value: speechServiceEndpoint
  }
] : [], !empty(speechServiceRegion) ? [
  {
    name: 'SPEECH_SERVICE_REGION'
    value: speechServiceRegion
  }
] : [], !empty(logicAppCallbackUrl) ? [
  {
    name: 'LOGIC_APP_CALLBACK_URL'
    secretRef: 'logic-app-callback-url'
  }
] : [], !empty(managerApprovalTriggerUrl) ? [
  {
    name: 'MANAGER_APPROVAL_TRIGGER_URL'
    secretRef: 'manager-approval-trigger-url'
  }
] : [], !empty(voiceSpaClientId) ? [
  {
    name: 'VOICE_SPA_CLIENT_ID'
    value: voiceSpaClientId
  }
] : [], !empty(tenantId) ? [
  {
    name: 'AZURE_TENANT_ID'
    value: tenantId
  }
] : [], !empty(improvementMcpEndpoint) ? [
  {
    name: 'IMPROVEMENT_MCP_ENDPOINT'
    value: improvementMcpEndpoint
  }
] : [], !empty(searchEndpoint) ? [
  {
    name: 'SEARCH_ENDPOINT'
    value: searchEndpoint
  }
] : [], !empty(searchApiKey) ? [
  {
    name: 'SEARCH_API_KEY'
    secretRef: 'search-api-key'
  }
] : [], !empty(fabricSqlEndpoint) ? [
  {
    name: 'FABRIC_SQL_ENDPOINT'
    value: fabricSqlEndpoint
  }
] : [], !empty(fabricLakehouseDatabase) ? [
  {
    name: 'FABRIC_LAKEHOUSE_DATABASE'
    value: fabricLakehouseDatabase
  }
] : [], !empty(fabricSalesTable) ? [
  {
    name: 'FABRIC_SALES_TABLE'
    value: fabricSalesTable
  }
] : [], !empty(fabricReviewsTable) ? [
  {
    name: 'FABRIC_REVIEWS_TABLE'
    value: fabricReviewsTable
  }
] : [], !empty(fabricDataAgentUrl) ? [
  {
    name: 'FABRIC_DATA_AGENT_URL'
    value: fabricDataAgentUrl
  }
] : [], !empty(fabricDataAgentUrlV2) ? [
  {
    name: 'FABRIC_DATA_AGENT_URL_V2'
    value: fabricDataAgentUrlV2
  }
] : [], !empty(fabricDataAgentRuntime) ? [
  {
    name: 'FABRIC_DATA_AGENT_RUNTIME'
    value: fabricDataAgentRuntime
  }
] : [], !empty(fabricDataAgentRuntimeVersion) ? [
  {
    name: 'FABRIC_DATA_AGENT_RUNTIME_VERSION'
    value: fabricDataAgentRuntimeVersion
  }
] : [], !empty(workIqTimeoutSeconds) ? [
  {
    name: 'WORK_IQ_TIMEOUT_SECONDS'
    value: workIqTimeoutSeconds
  }
] : [], !empty(trustedAuthHeaderName) ? [
  {
    name: 'TRUSTED_AUTH_HEADER_NAME'
    value: trustedAuthHeaderName
  }
] : [], !empty(trustedAuthHeaderValue) ? [
  {
    name: 'TRUSTED_AUTH_HEADER_VALUE'
    secretRef: 'trusted-auth-header-value'
  }
] : [], !empty(trustAuthHeaderClaims) ? [
  {
    name: 'TRUST_AUTH_HEADER_CLAIMS'
    value: trustAuthHeaderClaims
  }
] : [], !empty(publicAppBaseUrl) ? [
  {
    name: 'PUBLIC_APP_BASE_URL'
    value: publicAppBaseUrl
  }
] : [], !empty(workbenchBlobStorageAccountUrl) ? [
  {
    name: 'WORKBENCH_BLOB_STORAGE_ACCOUNT_URL'
    value: workbenchBlobStorageAccountUrl
  }
] : [], !empty(workbenchBlobStorageAccountUrl) && !empty(workbenchBlobContainer) ? [
  {
    name: 'WORKBENCH_BLOB_CONTAINER'
    value: workbenchBlobContainer
  }
] : [])

resource acr 'Microsoft.ContainerRegistry/registries@2023-11-01-preview' existing = {
  name: containerRegistryName
}

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: name
  location: location
  tags: union(tags, {
    'azd-service-name': 'web'
  })
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    managedEnvironmentId: containerAppsEnvironmentId
    configuration: {
      secrets: containerSecrets
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: 'system'
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'travel-agents'
          image: imageName
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          env: containerEnv
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/api/health'
                port: 8000
              }
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/api/ready'
                port: 8000
              }
              initialDelaySeconds: 10
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        // Cosmos DB private endpoint 経路の疎通確認後に main.bicep の containerAppMaxReplicas を 2 以上へ引き上げる。
        maxReplicas: maxReplicas
        rules: [
          {
            name: 'http-rule'
            http: {
              metadata: {
                concurrentRequests: '50'
              }
            }
          }
        ]
      }
    }
  }
}

// Key Vault Secrets User ロール割り当て
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource kvRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, containerApp.id, '4633458b-17de-408a-b874-0445c86b69e6')
  scope: keyVault
  properties: {
    principalId: containerApp.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6') // Key Vault Secrets User
  }
}

// ACR Pull ロール割り当て
resource acrPullRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, containerApp.id, '7f951dda-4ed3-4680-a7ca-43fe172d538d')
  scope: acr
  properties: {
    principalId: containerApp.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d') // AcrPull
  }
}

output id string = containerApp.id
output name string = containerApp.name
output uri string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
output fqdn string = containerApp.properties.configuration.ingress.fqdn
output principalId string = containerApp.identity.principalId
