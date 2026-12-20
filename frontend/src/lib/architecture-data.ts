/**
 * Azure アーキテクチャモーダルの表示データ。
 *
 * - 「現在の稼働構成（デモ）」は infra/ の Bicep と実装の実態に合わせ、閉域化していない箇所も正直に書く
 * - 「本番推奨構成（Japan East・閉域）」は企業 IT / セキュリティ設計者が確認する差分を明示する
 * - 見出し・タブなど主要ラベルだけ日英中に対応し、サービス詳細の本文は日本語で持つ
 */
import type { EvidenceSourceRecord, ReviewCase } from './workbench-client'

export type ArchLocale = 'ja' | 'en' | 'zh'
export type LocalizedText = string | { ja: string; en: string; zh: string }

export function localize(text: LocalizedText, locale: ArchLocale): string {
  return typeof text === 'string' ? text : text[locale] || text.ja
}

export type ArchitectureView = 'demo' | 'production'
export type FlowId = 'review' | 'assist' | 'governance' | 'pipeline'
export type FlowSelection = 'all' | FlowId
export type LiveStatus = 'used' | 'reference' | 'idle'
export type ServiceIconName =
  | 'user'
  | 'entra'
  | 'webiq'
  | 'models'
  | 'foundryIq'
  | 'fabric'
  | 'apim'
  | 'containerApps'
  | 'cosmos'
  | 'keyVault'
  | 'monitor'
  | 'blob'
  | 'logicApps'
  | 'network'

/** バックエンドが返す構成サマリ（いずれも任意。未取得時は静的な既定値で描画する） */
export interface ArchitectureSummary {
  environment?: string
  storage_backend?: string
  binary_storage_backend?: string
  max_binary_bytes?: number
  max_cosmos_binary_bytes?: number
  foundry_configured?: boolean
  search_configured?: boolean
  fabric_configured?: boolean
  speech_configured?: boolean
  logic_apps_configured?: boolean
  require_authenticated_owner?: boolean
  default_model?: string
  review_models?: Array<{ id: string; role: string; is_default: string }>
  domain_count?: number
  web_iq_dpa_boundary?: string
}

export interface ArchBand {
  id: string
  title: LocalizedText
  /** Azure リージョン枠の内側に置く帯か */
  inRegion: boolean
}

export interface ArchService {
  id: string
  name: LocalizedText
  /** カード 2 行目の短い説明 */
  caption: string
  /** 詳細パネルに出す正式な Azure 製品名 */
  product: string
  icon: ServiceIconName
  band?: string
  /** グリッド座標。列 1 はリージョン外、列 2 以降がリージョン内 */
  cell: [column: number, row: number]
  role: string
  points: string[]
  /** デモ表示時: 本番推奨での変更点 */
  production?: string
  /** 本番表示時: デモ環境との違い */
  demo?: string
  /** 本番推奨で強化した点をカード上に示す短いバッジ */
  upgrade?: string
  /** 任意機能（点線で描く） */
  optional?: boolean
  /** 既定無効（本番の Web IQ など） */
  disabled?: boolean
}

export interface ArchLink {
  id: string
  from: string
  to: string
  optional?: boolean
}

export interface FlowStep {
  text: string
  /** この手順で使う接続 */
  links?: string[]
  /** 接続では表せない、この手順で処理が起きるサービス */
  services?: string[]
  /** 手順を押したときに詳細を開くサービス */
  target?: string
}

export interface ArchFlow {
  id: FlowId
  steps: FlowStep[]
}

export interface Architecture {
  id: ArchitectureView
  regionTitle: LocalizedText
  /** リージョン内のサービス列数 */
  columns: number
  bands: ArchBand[]
  services: ArchService[]
  links: ArchLink[]
  flows: ArchFlow[]
}

export const FLOW_IDS: FlowId[] = ['review', 'assist', 'governance', 'pipeline']

export function defaultFlowFor(appMode: 'pipeline' | 'workbench'): FlowSelection {
  return appMode === 'workbench' ? 'review' : 'pipeline'
}

// ---------------------------------------------------------------------------
// 画面ラベル（日英中）
// ---------------------------------------------------------------------------

export interface ArchUiText {
  kicker: string
  title: string
  subtitle: string
  closeModal: string
  close: string
  viewGroup: string
  views: Record<ArchitectureView, string>
  flowGroup: string
  flows: Record<FlowSelection, string>
  mapTitle: string
  connectsTo: string
  liveTitle: string
  liveLegend: string
  liveCase: (title: string, revision: number) => string
  liveStatus: Record<LiveStatus, string>
  liveOnNode: string
  popoverNote: Record<ArchitectureView, string>
  upgradeBadge: string
  optionalBadge: string
  disabledBadge: string
  legend: string
  boundaryTitle: string
  boundaryCols: [string, string, string, string]
  differencesTitle: string
  differencesCols: [string, string, string]
  settingsTitle: string
  settingsLabels: Record<SettingKey, string>
  configured: string
  notConfigured: string
  required: string
  optionalAuth: string
  costTitle: string
  costCols: [string, string, string]
  costTotal: string
  costNote: string
  currentStage: string
  monthly: (usd: number) => string
}

export type SettingKey =
  | 'environment'
  | 'storage'
  | 'binaryLimit'
  | 'foundry'
  | 'search'
  | 'fabric'
  | 'speech'
  | 'logicApps'
  | 'auth'
  | 'defaultModel'
  | 'reviewModels'
  | 'domains'
  | 'webIq'

const usd = (value: number) => `$${value.toLocaleString('en-US')}`

export const ARCH_TEXT: Record<ArchLocale, ArchUiText> = {
  ja: {
    kicker: 'Azure Architecture',
    title: 'Azure 構成と処理の流れ',
    subtitle:
      '今動いているデモ環境と、本番で推奨する閉域構成を同じ図で比べられます。サービスを押すと役割と守り方を表示します。',
    closeModal: 'アーキテクチャ図を閉じる',
    close: '閉じる',
    viewGroup: '表示する構成',
    views: { demo: '現在の稼働構成（デモ）', production: '本番推奨構成（Japan East・閉域）' },
    flowGroup: '図に重ねる処理の流れ',
    flows: {
      all: '全体',
      review: '審査・原本修正',
      assist: 'AI 文脈補助・Web IQ',
      governance: '承認・ハッシュ監査',
      pipeline: '生成パイプライン (4IQ)',
    },
    mapTitle: '構成図と処理の流れ',
    connectsTo: 'つながる先',
    liveTitle: '今回の審査で実際に使った経路',
    liveLegend: '● 判定に使用　◐ 参照のみ　○ 未使用・OFF',
    liveCase: (title, revision) => `案件「${title}」 rev.${revision}`,
    liveStatus: { used: '判定使用', reference: '参照のみ', idle: '未使用' },
    liveOnNode: '今回の案件',
    popoverNote: { demo: '本番推奨での変更点', production: 'デモ環境との違い' },
    upgradeBadge: '本番強化',
    optionalBadge: '任意',
    disabledBadge: '既定無効',
    legend: '点線は任意機能・既定無効の経路。丸印は今回の案件で実際に使った状態。',
    boundaryTitle: 'データ境界と守り方',
    boundaryCols: ['データ', '送信先', '現在のデモ', '本番推奨'],
    differencesTitle: '本番推奨構成との違い',
    differencesCols: ['項目', '現在のデモ', '本番推奨'],
    settingsTitle: 'このデモの構成状態',
    settingsLabels: {
      environment: '実行環境',
      storage: '案件の保存先',
      binaryLimit: '原本の保存上限',
      foundry: 'Microsoft Foundry',
      search: 'Foundry IQ（4IQ ショーケース用）',
      fabric: 'Microsoft Fabric',
      speech: 'Azure AI Speech',
      logicApps: 'Logic Apps 通知',
      auth: '本人認証',
      defaultModel: '既定の審査モデル',
      reviewModels: '選べる審査モデル',
      domains: 'Domain Pack 数',
      webIq: 'Web IQ のデータ境界',
    },
    configured: '構成済み',
    notConfigured: '未構成',
    required: '必須（匿名利用不可）',
    optionalAuth: '任意（匿名デモ利用可）',
    costTitle: '進め方と月額費用の目安',
    costCols: ['サービス', '月額（目安）', '数え方'],
    costTotal: '合計',
    costNote:
      'Azure 小売価格（East US 2・USD）をもとにした月額の目安です。Japan East は単価が異なります。税・ExpressRoute などの回線費・サポート・開発と構築の費用は含みません。Fabric F64 は従量課金で、常時稼働は約 $8,410／月、必要なときだけ起動（月 30 時間）なら約 $346／月です。',
    currentStage: '現在の段階',
    monthly: (value) => `約 ${usd(value)} / 月`,
  },
  en: {
    kicker: 'Azure Architecture',
    title: 'Azure architecture & data flow',
    subtitle:
      'Compare the live demo deployment with the recommended private production design. Select a service to see its role and safeguards.',
    closeModal: 'Close architecture diagram',
    close: 'Close',
    viewGroup: 'Architecture to show',
    views: { demo: 'Live demo deployment', production: 'Recommended production (Japan East, private)' },
    flowGroup: 'Flow to overlay',
    flows: {
      all: 'Overview',
      review: 'Evidence-based review & source patch',
      assist: 'AI context assist & Web IQ',
      governance: 'Approval & hash audit',
      pipeline: 'Generation pipeline (4IQ)',
    },
    mapTitle: 'Diagram and flows',
    connectsTo: 'Connects to',
    liveTitle: 'Paths actually used in this review',
    liveLegend: '● Used in verdict　◐ Reference only　○ Not used / OFF',
    liveCase: (title, revision) => `Case “${title}” rev.${revision}`,
    liveStatus: { used: 'used in verdict', reference: 'reference only', idle: 'not used' },
    liveOnNode: 'This case',
    popoverNote: { demo: 'Change in production', production: 'Difference from demo' },
    upgradeBadge: 'Hardened',
    optionalBadge: 'Optional',
    disabledBadge: 'Off by default',
    legend: 'Dashed lines are optional or disabled paths. Dots show what this case actually used.',
    boundaryTitle: 'Data boundaries & safeguards',
    boundaryCols: ['Data', 'Destination', 'Live demo', 'Production'],
    differencesTitle: 'Differences from production',
    differencesCols: ['Item', 'Live demo', 'Production'],
    settingsTitle: 'Current demo configuration',
    settingsLabels: {
      environment: 'Environment',
      storage: 'Case storage',
      binaryLimit: 'Source file limit',
      foundry: 'Microsoft Foundry',
      search: 'Foundry IQ (4IQ Showcase only)',
      fabric: 'Microsoft Fabric',
      speech: 'Azure AI Speech',
      logicApps: 'Logic Apps notifications',
      auth: 'Sign-in',
      defaultModel: 'Default review model',
      reviewModels: 'Review models',
      domains: 'Domain packs',
      webIq: 'Web IQ data boundary',
    },
    configured: 'Configured',
    notConfigured: 'Not configured',
    required: 'Required (no anonymous use)',
    optionalAuth: 'Optional (anonymous demo allowed)',
    costTitle: 'Rollout path & monthly cost',
    costCols: ['Service', 'Monthly (est.)', 'Basis'],
    costTotal: 'Total',
    costNote:
      'Estimates use Azure retail prices (East US 2, USD); Japan East prices differ. Excludes tax, network circuits such as ExpressRoute, support, and build costs. Fabric F64 pay-as-you-go is about $8,410/mo always-on, or about $346/mo when started only as needed (30 h/mo).',
    currentStage: 'Current stage',
    monthly: (value) => `≈ ${usd(value)} / mo`,
  },
  zh: {
    kicker: 'Azure Architecture',
    title: 'Azure 架构与处理流程',
    subtitle: '在同一张图中对比当前运行的演示环境与推荐的封闭生产架构。点击服务可查看其职责与防护措施。',
    closeModal: '关闭架构图',
    close: '关闭',
    viewGroup: '显示的架构',
    views: { demo: '当前运行架构（演示）', production: '推荐生产架构（Japan East・封闭）' },
    flowGroup: '叠加显示的处理流程',
    flows: {
      all: '全部',
      review: '有据审查・原件修订',
      assist: 'AI 上下文辅助・Web IQ',
      governance: '审批・哈希审计',
      pipeline: '生成流水线 (4IQ)',
    },
    mapTitle: '架构图与处理流程',
    connectsTo: '连接到',
    liveTitle: '本次审查实际使用的路径',
    liveLegend: '● 用于判定　◐ 仅参考　○ 未使用・关闭',
    liveCase: (title, revision) => `案件「${title}」 rev.${revision}`,
    liveStatus: { used: '用于判定', reference: '仅参考', idle: '未使用' },
    liveOnNode: '本次案件',
    popoverNote: { demo: '生产推荐中的变更', production: '与演示环境的差异' },
    upgradeBadge: '生产加固',
    optionalBadge: '可选',
    disabledBadge: '默认禁用',
    legend: '虚线表示可选或默认禁用的路径。圆点表示本次案件实际使用的状态。',
    boundaryTitle: '数据边界与防护',
    boundaryCols: ['数据', '发送目标', '当前演示', '生产推荐'],
    differencesTitle: '与生产推荐架构的差异',
    differencesCols: ['项目', '当前演示', '生产推荐'],
    settingsTitle: '当前演示的配置状态',
    settingsLabels: {
      environment: '运行环境',
      storage: '案件存储',
      binaryLimit: '原件存储上限',
      foundry: 'Microsoft Foundry',
      search: 'Foundry IQ（仅 4IQ 演示用）',
      fabric: 'Microsoft Fabric',
      speech: 'Azure AI Speech',
      logicApps: 'Logic Apps 通知',
      auth: '身份验证',
      defaultModel: '默认审查模型',
      reviewModels: '可选审查模型',
      domains: 'Domain Pack 数',
      webIq: 'Web IQ 数据边界',
    },
    configured: '已配置',
    notConfigured: '未配置',
    required: '必需（禁止匿名）',
    optionalAuth: '可选（允许匿名演示）',
    costTitle: '推进步骤与每月费用估算',
    costCols: ['服务', '每月（估算）', '计算方式'],
    costTotal: '合计',
    costNote:
      '基于 Azure 零售价（East US 2・USD）的每月估算，Japan East 单价不同。不含税、ExpressRoute 等线路费、支持及开发构建费用。Fabric F64 按量计费，常时运行约 $8,410／月，按需启动（每月 30 小时）约 $346／月。',
    currentStage: '当前阶段',
    monthly: (value) => `约 ${usd(value)} / 月`,
  },
}

// ---------------------------------------------------------------------------
// 現在の稼働構成（デモ）
// ---------------------------------------------------------------------------

const USER_NAME: LocalizedText = { ja: '企画・審査担当者', en: 'Planner / reviewer', zh: '策划・审查人员' }

const demo: Architecture = {
  id: 'demo',
  regionTitle: { ja: 'Azure East US 2（デモ環境）', en: 'Azure East US 2 (demo)', zh: 'Azure East US 2（演示环境）' },
  columns: 3,
  bands: [
    { id: 'foundry', title: 'Microsoft Foundry', inRegion: true },
    {
      id: 'apps',
      title: {
        ja: 'VNet 統合 Container Apps 環境',
        en: 'VNet-integrated Container Apps environment',
        zh: 'VNet 集成 Container Apps 环境',
      },
      inRegion: true,
    },
    {
      id: 'data',
      title: {
        ja: 'データ層 — Private Endpoint 閉域接続',
        en: 'Data tier — Private Endpoint access',
        zh: '数据层 — 专用终结点封闭连接',
      },
      inRegion: true,
    },
  ],
  services: [
    {
      id: 'user',
      name: USER_NAME,
      caption: 'ブラウザ',
      product: 'React SPA（ブラウザ）',
      icon: 'user',
      cell: [1, 2],
      role: '資料と独自規程を投入し、指摘を 1 件ずつ採否判断して承認する。生成パイプラインでは企画書を人間承認ゲートで確認する。',
      points: [
        'SPA と API はどちらも APIM の公開エンドポイント経由で届く',
        'サインイン時は MSAL の委任トークンを付与。未サインインはデモ用の匿名セッション Cookie で案件を分離する',
        '審査ワークベンチの承認は本人情報・リビジョン（expected_revision / ETag）・SHA-256 ハッシュ連鎖 v3 で保護する（生成パイプラインは会話別 approval_token）',
      ],
      production: '社内ネットワークから ExpressRoute 経由の閉域でのみ到達し、匿名利用は禁止する（REQUIRE_AUTHENTICATED_OWNER=true）。',
    },
    {
      id: 'entra',
      name: 'Microsoft Entra ID',
      caption: '本人認証 / OBO',
      product: 'Microsoft Entra ID',
      icon: 'entra',
      cell: [1, 3],
      role: '担当者のサインインと、Fabric・Work IQ・Foundry への委任（On-Behalf-Of）アクセスを担う。',
      points: [
        'API の Bearer トークンは APIM とバックエンドの両方で検証する',
        'Fabric Data Agent と Work IQ は本人の委任トークンで呼び、監査ログに実ユーザーが残る',
        'アプリから Azure への接続は Managed Identity（キーをコードに持たない）',
      ],
      production: '条件付きアクセスと MFA を必須にし、管理端末・社内ネットワークからのサインインに限定する。',
    },
    {
      id: 'webiq',
      name: 'Web IQ',
      caption: '外部検索 / DPA対象外・原稿非送信',
      product: 'Foundry Agent Service の Web 検索ツール',
      icon: 'webiq',
      cell: [1, 1],
      optional: true,
      role: '最新の法令・ガイドライン動向を外部 Web 検索で確かめる任意機能。審査ごとに担当者が ON / OFF を選ぶ。',
      points: [
        '送るのは Pack 名と規制カテゴリ名だけ。原稿本文・独自規程・採否は送らない',
        'Microsoft DPA の対象外。クエリは Azure の地理境界の外で処理されうる',
        '検索実行の証跡（ツール呼び出し・URL 引用）がない応答は根拠として採用しない',
        '応答は指示上書きガードで検査し、疑いがあれば破棄する',
      ],
      production: '既定無効。社内規程で外部検索が許可された部署だけ有効にする。',
    },
    {
      id: 'models',
      name: 'Foundry Models',
      caption: 'GPT-5.4 mini / GPT-6.1 Sol / GPT-6 Luna / Model Router',
      product: 'Microsoft Foundry Models（Global Standard 配備）',
      icon: 'models',
      band: 'foundry',
      cell: [2, 1],
      role: '生成パイプラインの各エージェントと、審査の AI 文脈補助（任意）に使う推論モデル。合否の判定と計算には使わない。',
      points: [
        'East US 2 の Global Standard 配備。推論処理は Azure のグローバル基盤で行われうる',
        'AI 文脈補助は ON のときだけ呼び、送信前に Prompt Shield で検査する',
        'AI の指摘は「要根拠確認」として扱い、判定は決定的ルールが優先する',
      ],
      production: '国内処理が必須なら Japan East の Standard / Regional Provisioned（対応モデル）、APAC 域内許容なら DataZone を選択する。',
    },
    {
      id: 'foundryIq',
      name: 'Foundry IQ',
      caption: 'AI Search 規程KB',
      product: 'Foundry IQ ナレッジベース（Azure AI Search）',
      icon: 'foundryIq',
      band: 'foundry',
      cell: [3, 1],
      role: '4IQ ショーケース（旅行企画パイプライン）で規程ナレッジベースを検索する。',
      points: [
        '審査ワークベンチでは判定に使わない事前照会を廃止し、原稿本文を Foundry IQ へ送信しない',
        '4IQ ショーケース（/?mode=showcase）の規制チェック工程で Managed Identity 優先（API キーフォールバック）で照会する',
        '応答なし・照会失敗のときはローカル規程へフォールバックし、その旨を記録する',
      ],
      production: 'AI Search を Private Endpoint 化して Japan East に置き、Managed Identity（RBAC）で接続する。',
    },
    {
      id: 'fabric',
      name: 'Microsoft Fabric',
      caption: 'Data Agent v2・任意',
      product: 'Fabric Data Agent v2 + Lakehouse（lh_travel_marketing_v2）',
      icon: 'fabric',
      band: 'foundry',
      cell: [4, 1],
      optional: true,
      role: '生成パイプラインの Agent1 が売上・顧客レビューの実績を分析する。審査ワークベンチでは使わない。',
      points: [
        'Foundry の Fabric ツールを本人の委任トークン（OBO）で呼ぶ',
        '失敗時は SQL エンドポイント → CSV の順にフォールバックする',
        'F64 容量は必要なときだけ起動し、使わない間は一時停止して費用を抑える',
      ],
      production: 'Japan East の容量に置き、ワークスペース権限で部門ごとにデータを分ける。',
    },
    {
      id: 'apim',
      name: 'Azure API Management',
      caption: 'Basic v2・SPA / MCP 中継',
      product: 'Azure API Management（Basic v2）',
      icon: 'apim',
      band: 'apps',
      cell: [2, 2],
      role: 'SPA の配信と、API / MCP の中継を担う入口。',
      points: [
        '公開エンドポイント。Basic v2 は VNet に注入しないため、図では入口として同じ帯に置いている',
        'JWT を検証し、バックエンドへ信頼済みヘッダーを付けて転送する',
        'バックエンドの Container Apps も外部 Ingress のため、ネットワーク上は直接到達できる',
      ],
      production: '受信を Private Endpoint / 内部 VNet に限定し、ExpressRoute と Azure Firewall 経由でのみ到達させる。',
    },
    {
      id: 'aca',
      name: 'Container Apps',
      caption: 'FastAPI・審査エンジン / Office 局所パッチ',
      product: 'Azure Container Apps（VNet 統合 CAE）',
      icon: 'containerApps',
      band: 'apps',
      cell: [3, 2],
      role: 'FastAPI バックエンド。決定的ルール審査・計算検証・Office 原本の局所パッチ・承認ハッシュ連鎖・生成パイプラインのオーケストレーションを動かす。',
      points: [
        'VNet 統合 CAE から、データ層へ Private Endpoint で接続する',
        'Managed Identity で Foundry・Cosmos DB に接続する',
        'Ingress は外部公開・1 レプリカ（1 vCPU / 2 GiB）。APIM の信頼済みヘッダーで経路を識別する',
        '未サインインの利用はデモ用の匿名 Cookie で所有者を分離する',
      ],
      production: '内部 Ingress のみ・最小 2 レプリカ・Entra ID 認証必須（REQUIRE_AUTHENTICATED_OWNER=true）。',
    },
    {
      id: 'cosmos',
      name: 'Azure Cosmos DB',
      caption: 'workbench_cases・ETag CAS・原本≦1.2MB',
      product: 'Azure Cosmos DB for NoSQL（サーバーレス）',
      icon: 'cosmos',
      band: 'data',
      cell: [2, 3],
      role: '審査案件（原稿・指摘・採否・承認履歴）と会話履歴を一元管理するデータベース。',
      points: [
        'デモ本番環境では公開ネットワークアクセスを無効化し、Private Endpoint 経由で接続する構成（Bicep では環境設定で切替可）',
        '更新は ETag による楽観的排他（CAS）で、同時編集の上書きを防ぐ',
        'Office 原本は同一コンテナ内の別項目（コンパニオン項目・≦1.2MB）として所有者パーティションへ保存する',
        '承認後に案件が変わると、ハッシュ連鎖の検証で承認を自動失効する',
      ],
      production: '原本は Blob Storage（WORM）に分け、Cosmos DB にはメタデータとハッシュだけを残す。ゾーン冗長と継続バックアップを有効にする。',
    },
    {
      id: 'kv',
      name: 'Azure Key Vault',
      caption: 'シークレット管理・PE 閉域',
      product: 'Azure Key Vault（Standard）',
      icon: 'keyVault',
      band: 'data',
      cell: [3, 3],
      role: 'シークレットと鍵を保管する。',
      points: [
        '公開ネットワークアクセスは無効。Private Endpoint 経由のみ',
        'デモでは一部の値（AI Search キー・Logic Apps URL など）を Container Apps シークレットとして直接注入している',
      ],
      production: 'すべてのシークレットを Key Vault 参照に統一し、Managed Identity で取得する。',
    },
    {
      id: 'monitor',
      name: 'Log Analytics / App Insights',
      caption: '監査トレース',
      product: 'Azure Monitor（Log Analytics・Application Insights）',
      icon: 'monitor',
      band: 'data',
      cell: [4, 3],
      role: 'アプリのログと OpenTelemetry トレースを集め、どのツール・モデルを呼んだかを追跡する。',
      points: [
        '取り込みはパブリックエンドポイント経由（Azure Monitor Private Link Scope は未構成）',
        'Log Analytics の保持期間は 30 日',
        '承認・採否の記録は Cosmos DB のハッシュ連鎖で一元管理。ログは補助的な監査証跡',
      ],
      production: 'Azure Monitor Private Link Scope で閉域取り込みにし、保持期間を社内規程に合わせて延ばす。',
    },
  ],
  links: [
    { id: 'user-apim', from: 'user', to: 'apim' },
    { id: 'user-entra', from: 'user', to: 'entra' },
    { id: 'apim-aca', from: 'apim', to: 'aca' },
    { id: 'aca-models', from: 'aca', to: 'models' },
    { id: 'aca-foundryIq', from: 'aca', to: 'foundryIq' },
    { id: 'aca-fabric', from: 'aca', to: 'fabric', optional: true },
    { id: 'models-webiq', from: 'models', to: 'webiq', optional: true },
    { id: 'aca-cosmos', from: 'aca', to: 'cosmos' },
    { id: 'aca-kv', from: 'aca', to: 'kv' },
    { id: 'aca-monitor', from: 'aca', to: 'monitor' },
  ],
  flows: [
    {
      id: 'review',
      steps: [
        { text: '資料・規程を投入（.docx / .pptx / .xlsx / PDF と独自規程メモ）', links: ['user-apim', 'apim-aca'], target: 'aca' },
        { text: '決定的ルールと計算で検証（審査基準・判定はコードで確定、外部 AI へ原稿非送信）', services: ['aca'] },
        { text: '1 件ずつ採否を決め、原本へ修正を反映（ETag CAS で保存）', links: ['aca-cosmos'], target: 'cosmos' },
        { text: 'Word 変更履歴付き出力／Excel 指摘対応表をダウンロード', links: ['user-apim', 'apim-aca'], target: 'aca' },
      ],
    },
    {
      id: 'assist',
      steps: [
        { text: 'Prompt Shield で原稿・持ち込み規程を検査（疑いがあれば AI を止める）', services: ['aca'] },
        { text: 'Web IQ はカテゴリ名だけを照会（原稿・独自規程は送らない）', links: ['aca-models', 'models-webiq'], target: 'webiq' },
        { text: 'Foundry モデルが文脈を抽出（判定は決定的ルールが優先）', links: ['aca-models'], target: 'models' },
        { text: '「要根拠確認」として提示し、担当者が一次資料で検証', services: ['user'] },
      ],
    },
    {
      id: 'governance',
      steps: [
        { text: 'Entra ID で本人確認（委任トークンを APIM と API で検証）', links: ['user-entra'], services: ['apim'], target: 'entra' },
        { text: 'Office 反映の監査を確認（数式保護・位置不明・競合を明示）', services: ['aca'] },
        { text: 'SHA-256 ハッシュ連鎖 v3 で承認を記録（監査トレースも送信）', links: ['aca-monitor'], services: ['aca'], target: 'aca' },
        { text: 'Cosmos DB（PE 閉域）に保存し、案件が変われば承認を自動失効', links: ['aca-cosmos'], target: 'cosmos' },
      ],
    },
    {
      id: 'pipeline',
      steps: [
        { text: 'Fabric IQ で売上・レビュー実績を分析（Data Agent v2・本人 OBO）', links: ['aca-fabric'], target: 'fabric' },
        { text: 'Work IQ の社内知見を加えて施策を生成（Foundry モデル）', links: ['aca-models'], services: ['entra'], target: 'models' },
        { text: '人間承認ゲート（担当者が企画書を承認・修正）', links: ['user-apim', 'apim-aca'], target: 'user' },
        { text: 'Foundry IQ で規制チェックし、企画書を修正', links: ['aca-foundryIq'], target: 'foundryIq' },
        { text: '販促物・バナー画像・動画を生成し、会話を Cosmos DB に保存', links: ['aca-models', 'aca-cosmos'], target: 'models' },
      ],
    },
  ],
}

// ---------------------------------------------------------------------------
// 本番推奨構成（Japan East・閉域）
// ---------------------------------------------------------------------------

const production: Architecture = {
  id: 'production',
  regionTitle: {
    ja: 'Azure Japan East（国内リージョン・閉域推奨構成）',
    en: 'Azure Japan East (regional private production architecture)',
    zh: 'Azure Japan East（日本区域封闭生产架构）',
  },
  columns: 4,
  bands: [
    {
      id: 'foundry',
      title: {
        ja: 'Microsoft Foundry（Regional Standard / Provisioned）',
        en: 'Microsoft Foundry (Regional Standard / Provisioned)',
        zh: 'Microsoft Foundry（Regional Standard / Provisioned）',
      },
      inRegion: true,
    },
    {
      id: 'apps',
      title: {
        ja: '閉域アプリ層 — 内部 Ingress・ExpressRoute 経由のみ',
        en: 'Private app tier — internal ingress via ExpressRoute only',
        zh: '封闭应用层 — 仅内部入口・经 ExpressRoute',
      },
      inRegion: true,
    },
    {
      id: 'data',
      title: {
        ja: 'データ層 — Private Endpoint・WORM 保管',
        en: 'Data tier — Private Endpoint & WORM storage',
        zh: '数据层 — 专用终结点・WORM 存储',
      },
      inRegion: true,
    },
  ],
  services: [
    {
      id: 'user',
      name: USER_NAME,
      caption: '社内ネットワーク',
      product: 'React SPA（社内ネットワークのブラウザ）',
      icon: 'user',
      cell: [1, 2],
      role: '作成者・審査者・承認者がロールを分けて使う。',
      points: [
        '社内ネットワーク（ExpressRoute）経由でのみ到達する',
        'サインイン必須。匿名利用はできない',
        '作成者・審査者・承認者をロールで分け、自分の案件は承認できない',
      ],
      demo: 'デモはインターネットから APIM 経由で到達し、未サインインの匿名デモ利用もできる。',
    },
    {
      id: 'entra',
      name: 'Microsoft Entra ID',
      caption: '条件付きアクセス / OBO',
      product: 'Microsoft Entra ID（条件付きアクセス）',
      icon: 'entra',
      cell: [1, 3],
      role: 'サインインと端末・場所の条件を確かめ、委任アクセスを本人の権限に限る。',
      points: [
        '条件付きアクセスと MFA を必須にする',
        'Fabric・Work IQ は本人 OBO のまま（監査ログに実ユーザー）',
        'アプリは Managed Identity だけで Azure に接続する（キーレス）',
      ],
      demo: 'デモは条件付きアクセスを前提にしていない。',
    },
    {
      id: 'webiq',
      name: 'Web IQ',
      caption: '既定無効・規程許可時のみ',
      product: 'Foundry Agent Service の Web 検索ツール',
      icon: 'webiq',
      cell: [1, 1],
      optional: true,
      disabled: true,
      role: '外部 Web 検索。社内規程で許可された部署だけが使う。',
      points: [
        '既定無効。有効化は部署単位の申請制',
        '送るのは Pack 名と規制カテゴリ名だけ。原稿本文・独自規程は送らない',
        'Microsoft DPA の対象外であることを利用規程に明記する',
      ],
      demo: 'デモでは審査ごとに担当者が ON / OFF を選べる。',
    },
    {
      id: 'models',
      name: 'Foundry Models',
      caption: 'Japan East Standard / Regional Provisioned',
      product: 'Microsoft Foundry Models（Regional Standard / Provisioned）',
      icon: 'models',
      band: 'foundry',
      cell: [3, 1],
      upgrade: '国内リージョン固定',
      role: '推論処理を日本国内リージョンに限定したい場合は Standard / Regional Provisioned を使う（DataZone は APAC 複数リージョン処理）。',
      points: [
        '日本国内完結が必須の場合はモデル対応状況を確認のうえ Standard / Regional Provisioned を選択する',
        'APAC 域内の複数リージョン処理を許容できる場合は DataZone Standard を選択できる',
        'AI 文脈補助は申請制・既定 OFF。Prompt Shield 検査は続ける',
      ],
      demo: 'デモは East US 2 の Global Standard 配備。',
    },
    {
      id: 'foundryIq',
      name: 'Foundry IQ',
      caption: 'AI Search 規程KB・PE',
      product: 'Foundry IQ ナレッジベース（Azure AI Search）',
      icon: 'foundryIq',
      band: 'foundry',
      cell: [4, 1],
      role: '4IQ ショーケースおよび検索連携で規程ナレッジベースを閉域照会する。',
      points: [
        'AI Search は Private Endpoint・Managed Identity（RBAC）で接続する',
        '審査ワークベンチでは判定に使わない事前照会を行わず、原稿本文を送らない',
        '判定はローカルの審査基準（Domain Pack）と明示有効化した審査経路で確定する',
      ],
      demo: 'デモでは AI Search を API キーで接続している。',
    },
    {
      id: 'fabric',
      name: 'Microsoft Fabric',
      caption: 'Data Agent v2・任意',
      product: 'Fabric Data Agent v2 + Lakehouse',
      icon: 'fabric',
      band: 'foundry',
      cell: [5, 1],
      optional: true,
      role: '生成パイプラインで実績データを分析する任意機能。',
      points: [
        'Japan East の Fabric 容量に置く',
        '本人 OBO とワークスペース権限で部門ごとにデータを分ける',
        'F64 を常時稼働すると約 $8,410／月。必要なときだけ起動すれば大きく下がる',
      ],
      demo: 'デモの容量は East US 2（F64）で、使わない間は一時停止している。',
    },
    {
      id: 'network',
      name: { ja: 'ネットワーク境界', en: 'Network boundary', zh: '网络边界' },
      caption: 'ExpressRoute / Private DNS / Azure Firewall',
      product: 'Azure ExpressRoute・Azure Firewall・Azure Private DNS',
      icon: 'network',
      band: 'apps',
      cell: [2, 2],
      upgrade: '庁内・社内閉域',
      role: '庁内・社内ネットワークと Azure を閉域で結び、出入りの通信を検査する。',
      points: [
        'インターネットからの直接到達をなくし、ExpressRoute（または VPN）経由に限る',
        'Azure Firewall で送信先を許可リストにする（Web IQ を使わない部署は外部宛てを遮断）',
        'Private DNS で Private Endpoint の名前解決を閉域に固定する',
      ],
      demo: 'デモは APIM と Container Apps の公開エンドポイントにインターネットから到達できる。',
    },
    {
      id: 'apim',
      name: 'Azure API Management',
      caption: '内部 VNet・JWT 検証',
      product: 'Azure API Management（Standard v2 / Premium v2）',
      icon: 'apim',
      band: 'apps',
      cell: [3, 2],
      role: '閉域の入口として API / MCP を中継し、認証とレート制限を一元化する。',
      points: [
        '受信は Private Endpoint / 内部 VNet だけ',
        'JWT 検証・レート制限・監査ログを一元化する',
        'バックエンドは内部 Ingress の Container Apps だけ',
      ],
      demo: 'デモは Basic v2 の公開エンドポイント。',
    },
    {
      id: 'aca',
      name: 'Container Apps',
      caption: '内部 Ingress・最小 2 レプリカ・Entra 認証必須',
      product: 'Azure Container Apps（内部 Ingress の VNet 統合 CAE）',
      icon: 'containerApps',
      band: 'apps',
      cell: [4, 2],
      upgrade: '最小 2 レプリカ',
      role: '審査エンジンと生成パイプラインを閉域で冗長に動かす。',
      points: [
        '内部 Ingress のみ。APIM 以外からは到達できない',
        '最小 2 レプリカ（ゾーン冗長の環境）で冗長化する',
        'REQUIRE_AUTHENTICATED_OWNER=true で Entra ID 認証を必須にする',
        '原本は Blob（WORM）から読み、局所パッチの結果も Blob に保管する',
      ],
      demo: 'デモは外部 Ingress・1 レプリカで、匿名デモ利用もできる。',
    },
    {
      id: 'logicApps',
      name: { ja: '承認ワークフロー', en: 'Approval workflow', zh: '审批工作流' },
      caption: 'Logic Apps + Microsoft Teams',
      product: 'Azure Logic Apps（Standard）+ Microsoft Teams',
      icon: 'logicApps',
      band: 'apps',
      cell: [5, 2],
      upgrade: '職務分離',
      role: '承認依頼を Teams に送り、作成者・審査者・承認者の職務分離を強制する。',
      points: [
        '作成者は自分の案件を承認できない（ロールで分ける）',
        '承認結果はハッシュ連鎖 v3 に記録し、変更されたら自動失効する',
        'Logic Apps Standard は VNet 統合で閉域から呼び出す',
      ],
      demo: 'デモの審査承認はアプリ内（本人情報＋expected_revision＋ハッシュ連鎖 v3）。Logic Apps は生成パイプラインの承認後通知に使う。',
    },
    {
      id: 'monitor',
      name: 'Log Analytics / App Insights',
      caption: '監査ログ・AMPLS 閉域取り込み',
      product: 'Azure Monitor（Log Analytics・Application Insights・AMPLS）',
      icon: 'monitor',
      band: 'data',
      cell: [2, 3],
      role: '全リソースの診断ログとアプリのトレースを閉域で集め、監査保管する。',
      points: [
        '全リソースの診断設定を Log Analytics に集める',
        'Azure Monitor Private Link Scope で閉域取り込みにする',
        '保持期間を社内の文書管理規程に合わせる',
      ],
      demo: 'デモの取り込みはパブリックエンドポイントで、保持は 30 日。',
    },
    {
      id: 'cosmos',
      name: 'Azure Cosmos DB',
      caption: 'workbench_cases・ETag CAS・メタデータ＋ハッシュ',
      product: 'Azure Cosmos DB for NoSQL（ゾーン冗長）',
      icon: 'cosmos',
      band: 'data',
      cell: [3, 3],
      role: '案件・指摘・採否・承認履歴を一元管理するデータベース。原本そのものは置かない。',
      points: [
        'Private Endpoint 経由のみ・ゾーン冗長・継続バックアップ',
        '原本はここに置かず、Blob のパスと SHA-256 だけを持つ',
        'ETag CAS とハッシュ連鎖 v3 は現行と同じ',
      ],
      demo: 'デモは原本（≦1.2MB）を Cosmos DB 内の別項目（コンパニオン項目）に保存している。',
    },
    {
      id: 'blob',
      name: 'Azure Blob Storage',
      caption: 'Private Endpoint / WORM 不変ポリシー・最大 50MB',
      product: 'Azure Blob Storage（不変ストレージ）',
      icon: 'blob',
      band: 'data',
      cell: [4, 3],
      upgrade: 'WORM 保管',
      role: 'Office 原本と出力物を、改ざんできない形で保管する。',
      points: [
        '時間ベースの保持ポリシー（WORM）で原本の上書き・削除を防ぐ',
        '共有キーは無効。Managed Identity（RBAC）と Private Endpoint だけで接続する',
        '最大 50MB の Office 原本を扱える（現行は約 1.2MB まで）',
      ],
      demo: 'デモには Blob Storage がなく、原本は Cosmos DB 内のコンパニオン項目（≦1.2MB）にある。',
    },
    {
      id: 'kv',
      name: 'Azure Key Vault',
      caption: 'Key Vault 参照に統一',
      product: 'Azure Key Vault（Standard）',
      icon: 'keyVault',
      band: 'data',
      cell: [5, 3],
      role: 'すべてのシークレットと鍵を一元管理する。',
      points: ['すべてのシークレットを Key Vault 参照で注入する', 'Private Endpoint 経由のみ・RBAC・論理削除と消去保護を有効にする'],
      demo: 'デモは一部の値を Container Apps シークレットへ直接注入している。',
    },
  ],
  links: [
    { id: 'user-network', from: 'user', to: 'network' },
    { id: 'user-entra', from: 'user', to: 'entra' },
    { id: 'network-apim', from: 'network', to: 'apim' },
    { id: 'apim-aca', from: 'apim', to: 'aca' },
    { id: 'aca-models', from: 'aca', to: 'models' },
    { id: 'aca-foundryIq', from: 'aca', to: 'foundryIq' },
    { id: 'aca-fabric', from: 'aca', to: 'fabric', optional: true },
    { id: 'models-webiq', from: 'models', to: 'webiq', optional: true },
    { id: 'aca-logicApps', from: 'aca', to: 'logicApps' },
    { id: 'aca-cosmos', from: 'aca', to: 'cosmos' },
    { id: 'aca-blob', from: 'aca', to: 'blob' },
    { id: 'aca-kv', from: 'aca', to: 'kv' },
  ],
  flows: [
    {
      id: 'review',
      steps: [
        { text: '社内閉域（ExpressRoute）から資料・規程を投入', links: ['user-network', 'network-apim', 'apim-aca'], target: 'network' },
        { text: '決定的ルールと計算で検証（最小 2 レプリカで冗長化・外部送信なし）', services: ['aca'] },
        { text: '1 件ずつ採否を決めて修正を反映。採否は Cosmos DB に ETag CAS で保存', links: ['aca-cosmos'], target: 'cosmos' },
        { text: '原本を Blob（WORM）から読み、Word 変更履歴付き出力／Excel 指摘対応表を作成', links: ['aca-blob'], target: 'blob' },
      ],
    },
    {
      id: 'assist',
      steps: [
        { text: 'Prompt Shield で検査（AI 文脈補助は申請制・既定 OFF）', services: ['aca'] },
        { text: 'Web IQ は既定無効。規程で許可されたときだけカテゴリ名を照会', links: ['aca-models', 'models-webiq'], target: 'webiq' },
        { text: 'Japan East の Regional Standard / Provisioned モデルで文脈を抽出', links: ['aca-models'], target: 'models' },
        { text: '「要根拠確認」として提示し、担当者が検証', services: ['user'] },
      ],
    },
    {
      id: 'governance',
      steps: [
        { text: 'Entra ID で本人確認（条件付きアクセス・MFA・匿名利用禁止）', links: ['user-entra'], target: 'entra' },
        { text: 'Office 反映の監査を確認（原本ハッシュを Blob の WORM 原本と照合）', links: ['aca-blob'], target: 'blob' },
        { text: 'SHA-256 ハッシュ連鎖 v3 を Cosmos DB に記録し、変更時は自動失効', links: ['aca-cosmos'], target: 'cosmos' },
        { text: 'Logic Apps + Teams で作成者・審査者・承認者を分けて承認', links: ['aca-logicApps'], target: 'logicApps' },
        { text: '全リソースの診断ログを Log Analytics に集めて監査保管', services: ['monitor'] },
      ],
    },
    {
      id: 'pipeline',
      steps: [
        { text: 'Fabric IQ で実績を分析（本人 OBO・Fabric の権限に従う）', links: ['aca-fabric'], target: 'fabric' },
        { text: 'Work IQ の社内知見を加えて施策を生成（Japan East リージョン配備モデル）', links: ['aca-models'], services: ['entra'], target: 'models' },
        { text: '人間承認ゲート（Logic Apps + Teams で承認を依頼）', links: ['aca-logicApps'], target: 'logicApps' },
        { text: 'Foundry IQ で規制チェック', links: ['aca-foundryIq'], target: 'foundryIq' },
        { text: '販促物・動画を生成し、Blob に保管', links: ['aca-models', 'aca-blob'], target: 'models' },
      ],
    },
  ],
}

export const ARCHITECTURES: Record<ArchitectureView, Architecture> = { demo, production }

function formatMegabytes(bytes: number): string {
  const value = Math.round((bytes / 1_000_000) * 10) / 10
  return `${value}MB`
}

/** 構成サマリの実値（原本上限・審査モデル）をデモ図へ反映する */
export function resolveArchitecture(view: ArchitectureView, summary?: ArchitectureSummary | null): Architecture {
  const base = ARCHITECTURES[view]
  if (view !== 'demo' || !summary) return base
  const limitBytes = summary.max_cosmos_binary_bytes
  const models = summary.review_models ?? []
  return {
    ...base,
    services: base.services.map((service) => {
      if (service.id === 'cosmos' && typeof limitBytes === 'number' && limitBytes > 0) {
        return { ...service, caption: `workbench_cases・ETag CAS・原本≦${formatMegabytes(limitBytes)}` }
      }
      if (service.id === 'models' && (models.length > 0 || summary.default_model)) {
        const list = models.map((model) => (model.is_default === 'true' ? `${model.id}（既定）` : model.id)).join('・')
        const extra = list
          ? `審査で選べるモデル（サーバー側 allowlist）: ${list}`
          : `既定モデル: ${summary.default_model}`
        return { ...service, points: [...service.points, extra] }
      }
      return service
    }),
  }
}

// ---------------------------------------------------------------------------
// 今回の審査で実際に使った経路（activeCase の provenance）
// ---------------------------------------------------------------------------

export interface LiveProvenanceItem {
  id: string
  status: LiveStatus
  label: string
  /** 根拠レコードのタイトル（ツールチップ用） */
  detail: string
  warning?: boolean
}

export interface LiveProvenance {
  items: LiveProvenanceItem[]
  /** 図のノードに付ける状態（data-live-status） */
  nodes: Partial<Record<string, LiveStatus>>
}

interface LiveText {
  pack: (version: string) => string
  packPending: (version: string) => string
  custom: string
  iq: Record<LiveStatus | 'none', string>
  llm: { used: string; fallback: string; off: string }
  web: Record<LiveStatus | 'none', string>
  egov: Record<LiveStatus, string>
  cosmos: string
  sqlite: string
  binary: (ext: string) => string
  noBinary: string
  chainValid: string
  chainInvalid: string
  chainNone: string
}

const LIVE_TEXT: Record<ArchLocale, LiveText> = {
  ja: {
    pack: (version) => `Domain Pack v${version}（判定使用）`,
    packPending: (version) => `Domain Pack v${version}（未審査）`,
    custom: '持ち込み規程（判定使用）',
    iq: {
      used: 'Foundry IQ（判定使用）',
      reference: 'Foundry IQ（参照のみ）',
      idle: 'Foundry IQ（未接続・ローカル規程）',
      none: 'Foundry IQ（照会なし）',
    },
    llm: { used: 'AI 文脈補助（使用）', fallback: 'AI 文脈補助（フォールバック）', off: 'AI 文脈補助（OFF）' },
    web: {
      used: 'Web IQ（判定使用・原稿非送信）',
      reference: 'Web IQ（参照のみ・原稿非送信）',
      idle: 'Web IQ（フォールバック・原稿非送信）',
      none: 'Web IQ（OFF・外部送信なし）',
    },
    egov: {
      used: 'e-Gov 公式法令（照合済・Pack 引用の法令 ID のみ送信）',
      reference: 'e-Gov 公式法令（参照のみ・Pack 引用の法令 ID のみ送信）',
      idle: 'e-Gov 公式法令（未取得・Pack 引用で判定）',
    },
    cosmos: 'Cosmos DB（ランタイム保存先）',
    sqlite: 'ローカル SQLite（Cosmos DB 未構成）',
    binary: (ext) => `原本 .${ext} 保管済`,
    noBinary: '原本バイナリなし（テキスト審査）',
    chainValid: '承認ハッシュ連鎖 v3（有効）',
    chainInvalid: '承認ハッシュ連鎖（失効・要再承認）',
    chainNone: '承認（未実施）',
  },
  en: {
    pack: (version) => `Domain Pack v${version} (used in verdict)`,
    packPending: (version) => `Domain Pack v${version} (not reviewed yet)`,
    custom: 'Custom policy (used in verdict)',
    iq: {
      used: 'Foundry IQ (used in verdict)',
      reference: 'Foundry IQ (reference only)',
      idle: 'Foundry IQ (not connected, local policy)',
      none: 'Foundry IQ (no query)',
    },
    llm: { used: 'AI context assist (used)', fallback: 'AI context assist (fallback)', off: 'AI context assist (OFF)' },
    web: {
      used: 'Web IQ (used, no draft sent)',
      reference: 'Web IQ (reference only, no draft sent)',
      idle: 'Web IQ (fallback, no draft sent)',
      none: 'Web IQ (OFF, nothing sent externally)',
    },
    egov: {
      used: 'e-Gov official statutes (checked, Pack-rule law IDs only)',
      reference: 'e-Gov official statutes (reference only, Pack-rule law IDs only)',
      idle: 'e-Gov official statutes (not fetched, pack citation used)',
    },
    cosmos: 'Cosmos DB (private endpoint)',
    sqlite: 'Local SQLite (Cosmos DB not configured)',
    binary: (ext) => `Source .${ext} preserved`,
    noBinary: 'No source binary (text review)',
    chainValid: 'Approval hash chain v3 (valid)',
    chainInvalid: 'Approval hash chain (invalidated)',
    chainNone: 'Approval (not yet)',
  },
  zh: {
    pack: (version) => `Domain Pack v${version}（用于判定）`,
    packPending: (version) => `Domain Pack v${version}（未审查）`,
    custom: '自带规程（用于判定）',
    iq: {
      used: 'Foundry IQ（用于判定）',
      reference: 'Foundry IQ（仅参考）',
      idle: 'Foundry IQ（未连接・本地规程）',
      none: 'Foundry IQ（未查询）',
    },
    llm: { used: 'AI 上下文辅助（已使用）', fallback: 'AI 上下文辅助（回退）', off: 'AI 上下文辅助（关闭）' },
    web: {
      used: 'Web IQ（用于判定・不发送原稿）',
      reference: 'Web IQ（仅参考・不发送原稿）',
      idle: 'Web IQ（回退・不发送原稿）',
      none: 'Web IQ（关闭・无外部发送）',
    },
    egov: {
      used: 'e-Gov 官方法令（已核对・仅发送 Pack 规则引用的法令 ID）',
      reference: 'e-Gov 官方法令（仅参考・仅发送 Pack 规则引用的法令 ID）',
      idle: 'e-Gov 官方法令（未获取・按 Pack 引用判定）',
    },
    cosmos: 'Cosmos DB（专用终结点保存）',
    sqlite: '本地 SQLite（未配置 Cosmos DB）',
    binary: (ext) => `原件 .${ext} 已保存`,
    noBinary: '无原件二进制（文本审查）',
    chainValid: '审批哈希链 v3（有效）',
    chainInvalid: '审批哈希链（已失效・需重新审批）',
    chainNone: '审批（未进行）',
  },
}

function evidenceStatus(record: EvidenceSourceRecord | undefined): LiveStatus {
  if (!record || record.state === 'fallback') return 'idle'
  return record.used_in_verdict === false ? 'reference' : 'used'
}

export function deriveLiveProvenance(
  activeCase: ReviewCase,
  summary: ArchitectureSummary | null | undefined,
  locale: ArchLocale,
): LiveProvenance {
  const text = LIVE_TEXT[locale]
  const sources = activeCase.evidence_sources ?? []
  const find = (source: string) => sources.find((record) => record.source === source)
  const items: LiveProvenanceItem[] = []
  const nodes: Partial<Record<string, LiveStatus>> = { aca: 'used', fabric: 'idle' }

  const pack = find('pack_rule')
  items.push({
    id: 'pack',
    status: pack ? 'used' : 'idle',
    label: pack ? text.pack(activeCase.pack_version) : text.packPending(activeCase.pack_version),
    detail: pack?.title ?? '',
  })

  const custom = find('custom_regulation')
  if (custom) items.push({ id: 'custom', status: 'used', label: text.custom, detail: custom.title })

  const iq = find('foundry_iq')
  const iqStatus = evidenceStatus(iq)
  items.push({ id: 'foundryIq', status: iqStatus, label: iq ? text.iq[iqStatus] : text.iq.none, detail: iq?.title ?? '' })
  nodes.foundryIq = iqStatus

  const llm = find('foundry_llm')
  const llmUsed = llm?.state === 'llm_contextual' && llm.used_in_verdict !== false
  items.push({
    id: 'assist',
    status: llmUsed ? 'used' : 'idle',
    label: llmUsed ? text.llm.used : llm ? text.llm.fallback : text.llm.off,
    detail: llm?.title ?? '',
  })

  const web = find('web_iq')
  const webStatus = evidenceStatus(web)
  items.push({ id: 'webiq', status: webStatus, label: web ? text.web[webStatus] : text.web.none, detail: web?.title ?? '' })
  nodes.webiq = webStatus
  nodes.models = llmUsed ? 'used' : webStatus !== 'idle' ? 'reference' : 'idle'

  // e-Gov 法令 API v2 は該当法令を引用する指摘があるときだけ照会されるため、記録がある案件だけ表示する
  const egov = find('egov_law')
  if (egov) {
    const egovStatus = evidenceStatus(egov)
    items.push({ id: 'egov', status: egovStatus, label: text.egov[egovStatus], detail: egov.title })
  }

  const storage = activeCase.storage_backend ?? summary?.storage_backend
  if (storage === 'cosmos') {
    items.push({ id: 'storage', status: 'used', label: text.cosmos, detail: 'workbench_cases' })
    nodes.cosmos = 'used'
  } else if (storage) {
    items.push({ id: 'storage', status: 'used', label: text.sqlite, detail: storage })
    nodes.cosmos = 'idle'
  }

  const ext = activeCase.source_binary_ext ? activeCase.source_binary_ext.toUpperCase() : 'OFFICE'
  items.push(
    activeCase.has_preserved_source_binary
      ? { id: 'binary', status: 'used', label: text.binary(ext), detail: activeCase.source_binary_sha256 ?? '' }
      : { id: 'binary', status: 'idle', label: text.noBinary, detail: activeCase.source_binary_note ?? '' },
  )

  const history = activeCase.approval_history ?? []
  const activeApproval = [...history].reverse().find((record) => record.valid)
  if (history.length === 0) {
    items.push({ id: 'approval', status: 'idle', label: text.chainNone, detail: '' })
  } else if (activeCase.approval_chain_valid === false) {
    items.push({
      id: 'approval',
      status: 'idle',
      label: text.chainInvalid,
      detail: activeCase.approval_chain_message ?? '',
      warning: true,
    })
  } else if (!activeApproval) {
    // 履歴のハッシュ連鎖自体は健全でも、変更により有効な承認が失効済みの場合は「要再承認」として区別する (N8)
    items.push({
      id: 'approval',
      status: 'reference',
      label: text.chainInvalid,
      detail: activeCase.approval_chain_message ?? '',
      warning: true,
    })
  } else {
    items.push({ id: 'approval', status: 'used', label: text.chainValid, detail: activeCase.approval_chain_message ?? '' })
  }
  if (
    history.some(
      (record) =>
        record.approver_auth_mode === 'delegated' ||
        record.approver_auth_mode === 'reviewer_link_delegated' ||
        record.approver_auth_mode === 'self_exception',
    )
  ) {
    nodes.entra = 'used'
  }

  return { items, nodes }
}

// ---------------------------------------------------------------------------
// データ境界・本番との違い・構成状態
// ---------------------------------------------------------------------------

export interface BoundaryRow {
  data: string
  destination: string
  demo: string
  production: string
  /** Azure / Microsoft 365 の境界の外へ出る行 */
  external?: boolean
}

export const DATA_BOUNDARY_ROWS: BoundaryRow[] = [
  {
    data: 'Office 原本',
    destination: 'Azure Cosmos DB（workbench_cases）',
    demo: '同一コンテナ内の別項目（コンパニオン項目・≦1.2MB）として保存。ETag CAS で更新する。',
    production: 'Blob Storage（Private Endpoint・WORM 不変ポリシー・最大 50MB）に分ける。Cosmos DB にはパスと SHA-256 だけを置く。',
  },
  {
    data: '原稿・独自規程・採否',
    destination: 'Container Apps → Cosmos DB',
    demo: 'VNet 統合 CAE で審査し、Cosmos DB へ保存する（デモ本番環境は Private Endpoint 接続）。入口の APIM と Ingress は公開。',
    production: '内部 Ingress・最小 2 レプリカ・Entra ID 認証必須。ExpressRoute 経由でのみ到達する。',
  },
  {
    data: '規制検索クエリ（4IQ ショーケースのみ）',
    destination: 'Foundry IQ（Azure AI Search 規程KB）',
    demo: '審査ワークベンチでは事前照会を行わず原稿非送信。4IQ ショーケース（/?mode=showcase）の規制チェック工程のみ利用する。',
    production: 'AI Search を Private Endpoint・Managed Identity（RBAC）化し Japan East に固定する。',
  },
  {
    data: '原稿・規程の一部',
    destination: 'Foundry Models（AI 文脈補助）',
    demo: 'AI 文脈補助を ON にした審査だけ。Prompt Shield で検査してから送る。East US 2 の Global Standard 配備。',
    production: '日本国内完結が必須なら Japan East Standard / Regional Provisioned（APAC 域内許容なら DataZone）。既定 OFF・申請制。',
  },
  {
    data: 'Pack名・規制カテゴリのみ',
    destination: 'Web IQ（外部 Web 検索）',
    demo: 'Web IQ を ON にした審査だけ。Microsoft DPA の対象外。原稿本文・独自規程・採否は送らない。',
    production: '既定無効。社内規程で許可された部署だけ有効にし、Azure Firewall で外部宛てを制御する。',
    external: true,
  },
  {
    data: 'Pack ルールが引用する法令 ID のみ（原稿本文・持ち込み規程・AI 出力・個人情報は一切送信しない）',
    destination: 'e-Gov 法令 API v2（デジタル庁公開）',
    demo: 'Pack ルール由来の指摘に該当法令があるときのみ取得（24時間インメモリキャッシュ）',
    production: '同左（閉域環境では Azure Firewall 許可リストまたは定期バッチ同期で制御可）',
    external: true,
  },
  {
    data: 'M365情報',
    destination: 'Work IQ（Microsoft 365）',
    demo: '生成パイプラインだけ。本人の委任トークン（OBO）で、本人が見られる範囲に限る。審査ワークベンチでは使わない。',
    production: '条件付きアクセスと秘密度ラベルに従い、テナント境界の中で本人の権限のまま使う。',
  },
]

export const BOUNDARY_NOTES: LocalizedText[] = [
  {
    ja: '審査ワークベンチの決定的審査（AI 言い換え・文脈チェック OFF 時）では、原稿本文や持ち込み規程を Foundry IQ や外部 AI へ一切送信しません。',
    en: 'Deterministic workbench review (with AI contextual check OFF) never sends draft text or custom policies to Foundry IQ or external AI services.',
    zh: '审查工作台的确定性审查（关闭 AI 上下文检查时）绝不会向 Foundry IQ 或外部 AI 发送原稿正文或自带规程。',
  },
  {
    ja: 'Web IQ（外部検索）は審査ワークベンチの UI からは無効化されています。API 経由で明示有効化した場合も Microsoft DPA 対象外であり、原稿本文や独自規程は送信しません。',
    en: 'Web IQ (external search) is disabled in the workbench UI. Even if explicitly enabled via API, it is outside the Microsoft DPA and never receives draft text or custom policies.',
    zh: 'Web IQ（外部检索）已在审查工作台 UI 中停用。即使通过 API 显式启用，也不在 Microsoft DPA 范围内且绝不发送原稿正文或自带规程。',
  },
]

export interface DifferenceRow {
  item: string
  demo: string
  production: string
}

export const DIFFERENCE_ROWS: DifferenceRow[] = [
  {
    item: 'リージョン・データ所在地',
    demo: 'East US 2。モデルは Global Standard 配備',
    production: 'Japan East。国内限定なら Standard / Regional Provisioned（DataZone は APAC 複数リージョン処理）',
  },
  {
    item: 'Container Apps',
    demo: 'VNet 統合 CAE・外部 Ingress・1 レプリカ・匿名デモ利用可',
    production: '内部 Ingress・最小 2 レプリカ・Entra ID 認証必須（REQUIRE_AUTHENTICATED_OWNER=true）',
  },
  {
    item: 'Office 原本保管',
    demo: 'Cosmos DB 内のコンパニオン項目（≦1.2MB）',
    production: 'Azure Blob Storage（Private Endpoint / WORM 不変ポリシー・最大 50MB）',
  },
  {
    item: 'Foundry Models・Web IQ',
    demo: 'East US 2 Global Standard。Web IQ は審査ごとに ON 可',
    production: 'Japan East Standard / Regional Provisioned（または APAC DataZone）。Web IQ は既定無効（規程許可時のみ）',
  },
  {
    item: '承認ワークフロー',
    demo: 'アプリ内承認（本人情報＋expected_revision＋SHA-256 ハッシュ連鎖 v3）',
    production: 'Logic Apps + Microsoft Teams（作成者・審査者・承認者の職務分離）',
  },
  {
    item: 'ネットワーク境界',
    demo: 'APIM（Basic v2）と Container Apps は公開。データ層だけ Private Endpoint',
    production: 'ExpressRoute / Private DNS / Azure Firewall による庁内・社内閉域接続',
  },
  {
    item: 'シークレット・監視',
    demo: '一部を Container Apps シークレットへ直接注入。監視の取り込みはパブリック',
    production: 'Key Vault 参照に統一。Azure Monitor Private Link Scope で閉域取り込み',
  },
]

export interface SettingEntry {
  key: SettingKey
  label: string
  value: string
}

export function summaryEntries(summary: ArchitectureSummary, locale: ArchLocale): SettingEntry[] {
  const text = ARCH_TEXT[locale]
  const entries: SettingEntry[] = []
  const add = (key: SettingKey, value: string | undefined) => {
    if (value) entries.push({ key, label: text.settingsLabels[key], value })
  }
  const flag = (value: boolean | undefined) =>
    value === undefined ? undefined : value ? text.configured : text.notConfigured
  add('environment', summary.environment)
  add(
    'storage',
    summary.storage_backend === 'cosmos'
      ? 'Azure Cosmos DB（構成済）'
      : summary.storage_backend === 'sqlite'
        ? 'ローカル SQLite'
        : summary.storage_backend,
  )
  const maxBytes = summary.max_binary_bytes ?? summary.max_cosmos_binary_bytes
  if (typeof maxBytes === 'number' && maxBytes > 0) {
    const backendLabel =
      summary.binary_storage_backend === 'blob'
        ? 'Azure Blob Storage · '
        : summary.binary_storage_backend === 'cosmos'
          ? 'Cosmos DB · '
          : ''
    add('binaryLimit', `${backendLabel}${formatMegabytes(maxBytes)}`)
  }
  add('foundry', flag(summary.foundry_configured))
  add('search', flag(summary.search_configured))
  add('fabric', flag(summary.fabric_configured))
  add('speech', flag(summary.speech_configured))
  add('logicApps', flag(summary.logic_apps_configured))
  if (summary.require_authenticated_owner !== undefined) {
    add('auth', summary.require_authenticated_owner ? text.required : text.optionalAuth)
  }
  add('defaultModel', summary.default_model)
  if (summary.review_models && summary.review_models.length > 0) {
    add('reviewModels', summary.review_models.map((model) => model.id).join(' / '))
  }
  if (typeof summary.domain_count === 'number') add('domains', String(summary.domain_count))
  add('webIq', summary.web_iq_dpa_boundary)
  return entries
}

// ---------------------------------------------------------------------------
// 進め方と月額費用の目安
// ---------------------------------------------------------------------------

export interface CostLine {
  service: string
  usd: number
  basis: string
  icon: ServiceIconName
}

export interface CostExample {
  id: string
  label: string
  lines: CostLine[]
}

export interface Phase {
  id: 'demo' | 'poc' | 'production'
  title: LocalizedText
  text: string
  examples: CostExample[]
}

const FABRIC_ON_DEMAND: CostLine = {
  service: 'Microsoft Fabric F64',
  usd: 346,
  basis: '必要なときだけ起動（月 30 時間 × 約 $11.52/時）。他は一時停止',
  icon: 'fabric',
}

const DEMO_CORE: CostLine[] = [
  { service: 'Azure API Management', usd: 150, basis: 'Basic v2・1 ユニット（SPA / MCP 中継）', icon: 'apim' },
  { service: 'Azure AI Search', usd: 74, basis: 'Basic・1 SU（Foundry IQ 規程 KB）', icon: 'foundryIq' },
  { service: 'Azure Container Apps', usd: 45, basis: '1 vCPU / 2 GiB × 1 レプリカ常時。アイドル時は割安単価・無料枠控除後', icon: 'containerApps' },
  { service: 'Foundry Models', usd: 20, basis: 'gpt-5.4-mini Global Standard・トークン従量（デモ利用量）', icon: 'models' },
  { service: 'Private Endpoint × 2', usd: 15, basis: 'Cosmos DB / Key Vault（時間課金＋データ処理）', icon: 'network' },
  { service: 'Log Analytics / App Insights', usd: 15, basis: '取り込み量の従量（数 GB／月）', icon: 'monitor' },
  { service: 'Azure Cosmos DB', usd: 5, basis: 'サーバーレス・RU 従量＋ストレージ（従量）', icon: 'cosmos' },
  { service: 'Azure Container Registry', usd: 5, basis: 'Basic・イメージ保管', icon: 'containerApps' },
  { service: 'Azure Key Vault', usd: 1, basis: 'Standard・操作回数の従量', icon: 'keyVault' },
]

const POC_CORE: CostLine[] = [
  { service: 'Azure API Management', usd: 150, basis: 'Basic v2・1 ユニット', icon: 'apim' },
  { service: 'Foundry Models', usd: 80, basis: 'AI 文脈補助を含む 20〜50 件 × 複数回の審査（トークン従量）', icon: 'models' },
  { service: 'Azure Container Apps', usd: 75, basis: '1 vCPU / 2 GiB・実案件の処理で稼働時間が増える', icon: 'containerApps' },
  { service: 'Azure AI Search', usd: 74, basis: 'Basic・1 SU', icon: 'foundryIq' },
  { service: 'Log Analytics / App Insights', usd: 30, basis: '取り込み量の従量', icon: 'monitor' },
  { service: 'Private Endpoint × 2', usd: 15, basis: 'Cosmos DB / Key Vault', icon: 'network' },
  { service: 'Azure Cosmos DB', usd: 10, basis: 'サーバーレス（実案件 20〜50 件）', icon: 'cosmos' },
  { service: 'Azure Container Registry', usd: 5, basis: 'Basic', icon: 'containerApps' },
  { service: 'Azure Key Vault', usd: 2, basis: 'Standard', icon: 'keyVault' },
]

const PRODUCTION_CORE: CostLine[] = [
  { service: 'Azure Firewall', usd: 912, basis: 'Standard・1 デプロイの時間課金（データ処理料は別）。既存ハブがあれば共用', icon: 'network' },
  { service: 'Azure API Management', usd: 700, basis: 'Standard v2・VNet 統合（受信を閉域にする要件次第で Premium v2）', icon: 'apim' },
  { service: 'Azure AI Search', usd: 245, basis: 'Standard S1・Private Endpoint（読み取り SLA には 2 レプリカで約 2 倍）', icon: 'foundryIq' },
  { service: 'Foundry Models', usd: 200, basis: 'Regional Standard / APAC DataZone のトークン従量目安（Provisioned / PTU は別見積り）', icon: 'models' },
  { service: 'Azure Container Apps', usd: 150, basis: '1 vCPU / 2 GiB × 最小 2 レプリカ・内部 Ingress', icon: 'containerApps' },
  { service: 'Log Analytics / App Insights', usd: 60, basis: '全リソースの診断ログ・監査保管を含む取り込み量', icon: 'monitor' },
  { service: 'Azure Container Registry', usd: 50, basis: 'Premium（Private Endpoint に対応）', icon: 'containerApps' },
  { service: 'Private Endpoint × 5', usd: 37, basis: 'Cosmos DB / Key Vault / Blob / AI Search / Foundry', icon: 'network' },
  { service: 'Azure Cosmos DB', usd: 25, basis: 'サーバーレスまたは自動スケール（部門の利用量）', icon: 'cosmos' },
  { service: 'Azure Blob Storage', usd: 10, basis: 'Hot・不変（WORM）ポリシー・数十 GB', icon: 'blob' },
  { service: 'Private DNS / ExpressRoute', usd: 5, basis: 'Private DNS ゾーン。ExpressRoute 回線は既存を共用（新設は別見積り）', icon: 'network' },
  { service: 'Logic Apps + Teams', usd: 5, basis: '承認通知の実行回数の従量', icon: 'logicApps' },
  { service: 'Azure Key Vault', usd: 3, basis: 'Standard・論理削除と消去保護', icon: 'keyVault' },
]

export const PHASES: Phase[] = [
  {
    id: 'demo',
    title: { ja: '① デモ・初回体験', en: '① Demo & first look', zh: '① 演示・首次体验' },
    text: '今動いている East US 2 の構成。サンプル資料で審査・赤入れ・承認の流れを確かめる。',
    examples: [
      { id: 'demo-core', label: 'デモ構成（Fabric なし）', lines: DEMO_CORE },
      { id: 'demo-fabric', label: 'Fabric F64 を必要なときだけ起動', lines: [...DEMO_CORE, FABRIC_ON_DEMAND] },
    ],
  },
  {
    id: 'poc',
    title: { ja: '② 4週間 PoC（実案件 20〜50件）', en: '② 4-week PoC (20–50 real cases)', zh: '② 4 周 PoC（真实案件 20〜50 件）' },
    text: '実案件で検出率と工数削減を測る。構成はデモと同じで、利用量だけが増える。',
    examples: [
      { id: 'poc-core', label: 'PoC（Fabric なし）', lines: POC_CORE },
      { id: 'poc-fabric', label: 'PoC（Fabric を必要時に起動）', lines: [...POC_CORE, FABRIC_ON_DEMAND] },
    ],
  },
  {
    id: 'production',
    title: { ja: '③ 部門本番（Japan East 閉域）', en: '③ Department production (Japan East, private)', zh: '③ 部门生产（Japan East・封闭）' },
    text: 'Japan East に閉域構成で置き直し、Blob（WORM）・職務分離承認・ExpressRoute を加える。',
    examples: [
      { id: 'production-core', label: '部門本番（Fabric なし・Firewall 新設）', lines: PRODUCTION_CORE },
      {
        id: 'production-fabric',
        label: 'Fabric F64 を常時稼働',
        lines: [
          ...PRODUCTION_CORE,
          { service: 'Microsoft Fabric F64', usd: 8410, basis: '常時稼働（730 時間 × 約 $11.52/時）。予約購入で割引あり', icon: 'fabric' },
        ],
      },
    ],
  },
]

export const costTotal = (example: CostExample) => example.lines.reduce((sum, line) => sum + line.usd, 0)
export const formatUsd = usd
