// Azure Storage Account（審査ワークベンチの原本 Office ファイル 最大 50MB 保管）
// - 共有キー / 匿名アクセス無効・TLS 1.2 以上・HTTPS のみ（認証は Entra ID / Managed Identity のみ）
// - enablePrivateEndpoint=true かつ privateEndpointsSubnetId 指定時: Private Endpoint + Private DNS Zone を作成し、
//   公開ネットワークアクセスを無効化する（Container Apps の VNet 統合 CAE 前提）
// - enablePrivateEndpoint=false: VNet 非統合の CAE から到達できるよう公開エンドポイントを有効にする
//   （共有キー無効のため Entra ID 認証必須。本番は VNet 統合 + Private Endpoint を推奨）
// - Container App の System Assigned Managed Identity にコンテナ単位で Storage Blob Data Contributor を付与
// - バージョニング・論理削除・時間ベース不変（WORM）保持ポリシーはパラメータで切り替え可能

@description('Storage Account 名（3〜24 文字の英小文字・数字）')
@minLength(3)
@maxLength(24)
param name string
param location string
param tags object = {}

@description('原本保管コンテナ名（アプリの WORKBENCH_BLOB_CONTAINER と一致させる）')
param containerName string = 'workbench-originals'

@description('Container App の System Assigned Managed Identity の principalId（空の場合は RBAC 割り当てをスキップ）')
param containerAppPrincipalId string = ''

@description('冗長性 SKU（本番はゾーン冗長 ZRS 以上を推奨）')
@allowed([
  'Standard_LRS'
  'Standard_ZRS'
  'Standard_GRS'
  'Standard_GZRS'
  'Standard_RAGRS'
  'Standard_RAGZRS'
])
param skuName string = 'Standard_ZRS'

@description('Blob バージョニングを有効化するか（上書き・削除前の版を保持）')
param enableVersioning bool = true

@description('Blob / コンテナの論理削除の保持日数（0 で無効）')
@minValue(0)
@maxValue(365)
param softDeleteRetentionDays int = 14

@description('コンテナ単位の時間ベース不変（WORM）保持ポリシーを有効化するか（保持期間中は Blob の削除・上書き不可。案件削除・作成失敗時の補償削除も保持期間経過まで失敗する）')
param enableImmutabilityPolicy bool = false

@description('不変（WORM）保持ポリシーの保持日数')
@minValue(1)
@maxValue(146000)
param immutabilityPeriodDays int = 365

@description('Private Endpoint を作成し公開ネットワークアクセスを無効化するか（privateEndpointsSubnetId の指定も必要）')
param enablePrivateEndpoint bool = false

@description('Private Endpoint を作成するサブネット ID（enablePrivateEndpoint=true の場合のみ使用）')
param privateEndpointsSubnetId string = ''

@description('Private DNS Zone をリンクする VNet ID')
param vnetId string = ''

var storageBlobDataContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var blobPrivateDnsZoneName = 'privatelink.blob.${environment().suffixes.storage}'
var usePrivateEndpoint = enablePrivateEndpoint && !empty(privateEndpointsSubnetId)

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: name
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: skuName
  }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: usePrivateEndpoint ? 'Disabled' : 'Enabled'
    supportsHttpsTrafficOnly: true
    networkAcls: usePrivateEndpoint
      ? {
          defaultAction: 'Deny'
          bypass: 'None'
        }
      : {
          defaultAction: 'Allow'
          bypass: 'AzureServices'
        }
    encryption: {
      keySource: 'Microsoft.Storage'
      requireInfrastructureEncryption: true
      services: {
        blob: {
          enabled: true
          keyType: 'Account'
        }
      }
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storageAccount
  name: 'default'
  properties: {
    isVersioningEnabled: enableVersioning
    deleteRetentionPolicy: softDeleteRetentionDays > 0
      ? {
          enabled: true
          days: max(softDeleteRetentionDays, 1)
        }
      : {
          enabled: false
        }
    containerDeleteRetentionPolicy: softDeleteRetentionDays > 0
      ? {
          enabled: true
          days: max(softDeleteRetentionDays, 1)
        }
      : {
          enabled: false
        }
  }
}

// 原本保管コンテナ（匿名アクセスなし。Blob 名は {所有者ハッシュ}/{案件ID}{拡張子}）
resource originalsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: containerName
  properties: {
    publicAccess: 'None'
  }
}

// 時間ベース不変（WORM）保持ポリシー（ロックは監査要件確定後に運用手順で実施する）
resource immutabilityPolicy 'Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2023-05-01' = if (enableImmutabilityPolicy) {
  parent: originalsContainer
  name: 'default'
  properties: {
    immutabilityPeriodSinceCreationInDays: immutabilityPeriodDays
    allowProtectedAppendWrites: false
  }
}

// Storage Blob Data Contributor（コンテナ単位の最小権限・キーレス Managed Identity）
resource storageBlobDataContributorRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' existing = {
  name: storageBlobDataContributorRoleId
  scope: subscription()
}

resource containerAppBlobAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(containerAppPrincipalId)) {
  name: guid(originalsContainer.id, storageBlobDataContributorRole.id, containerAppPrincipalId)
  scope: originalsContainer
  properties: {
    principalId: containerAppPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: storageBlobDataContributorRole.id
  }
}

// Private Endpoint（Blob）
resource privateEndpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (usePrivateEndpoint) {
  name: 'pep-${name}-blob'
  location: location
  tags: tags
  properties: {
    subnet: { id: privateEndpointsSubnetId }
    privateLinkServiceConnections: [
      {
        name: '${name}-blob-connection'
        properties: {
          privateLinkServiceId: storageAccount.id
          groupIds: ['blob']
        }
      }
    ]
  }
}

resource privateDnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = if (usePrivateEndpoint) {
  name: blobPrivateDnsZoneName
  location: 'global'
  tags: tags
}

resource vnetLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = if (usePrivateEndpoint && !empty(vnetId)) {
  parent: privateDnsZone
  name: '${name}-blob-vnet-link'
  location: 'global'
  properties: {
    virtualNetwork: { id: vnetId }
    registrationEnabled: false
  }
}

resource dnsZoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (usePrivateEndpoint) {
  parent: privateEndpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'blob-config'
        properties: {
          privateDnsZoneId: privateDnsZone.id
        }
      }
    ]
  }
}

output storageAccountName string = storageAccount.name
output blobEndpoint string = storageAccount.properties.primaryEndpoints.blob
output containerName string = originalsContainer.name
output privateEndpointEnabled bool = usePrivateEndpoint
