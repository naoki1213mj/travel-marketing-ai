/**
 * 4IQ ブランド分類: SSE evidence / tool events を Work IQ / Fabric IQ / Foundry IQ / Web IQ に分類する。
 *
 * バックエンド (`src/agents/*.py` / `src/api/chat.py`) が emit する `source` / `provider` / `tool` / `agent`
 * の値から、ユーザーに見せる「どの IQ が使われたか」を導出する。
 * ブランドごとに色 + アイコン名を返し、`IQBadge` / `IQStatusStrip` から共通利用する。
 *
 * デザイン原則:
 * - **azure-grounded のときだけ IQ ブランドを表示する**。`source=local` / `local-check` / `fallback` 等や
 *   プロバイダ未証明のモック `source=web` は IQ ブランドを返さない (silent fallback の signal を消さないため)。
 * - tool 名 / agent 名 / source / provider / metadata.provider を順に見て分類する。
 * - 不明な source は `null` を返す (= IQ チップは出さず、既存の uppercase ラベルを使う)。
 */

import type { EvidenceItem } from './event-schemas'
import {
  isFoundryWebIqToolEvent,
  isSuccessfulToolStatus,
  isToolAttentionStatus,
  pickLatestToolEvent,
  type ToolEvent,
} from './tool-events'

export type IQBrand = 'work_iq' | 'fabric_iq' | 'foundry_iq' | 'web_iq'

/**
 * IQStatusStrip のタイル状態。
 * - `active`: Azure 由来の根拠で成功完了した (= `collectActiveIQBrands` に含まれる)
 * - `fallback`: 該当 IQ の tool は終了したが、ローカル代替 / 失敗 / 未証明ソースで終わった
 * - `idle`: まだ実行されていない、または実行中
 */
export type IQBrandStatus = 'active' | 'fallback' | 'idle'

export const IQ_BRAND_ORDER: readonly IQBrand[] = ['work_iq', 'fabric_iq', 'foundry_iq', 'web_iq']

export interface IQBrandMeta {
  brand: IQBrand
  /** UI で表示するブランド名 (i18n 経由で上書き可) */
  defaultLabel: string
  /** Tailwind class — 小さい inline chip 用 (EvidencePanel カードなど) */
  chipClass: string
  /** Tailwind class — IQStatusStrip の大きいタイル用 (より強いコントラスト) */
  tileClass: string
  /** 凡例で使う 1 行の説明 (i18n key, fallback あり) */
  descriptionKey: string
  /** lucide-react のアイコン名 (component import 側で resolve) */
  iconName: 'Sparkles' | 'Database' | 'BookOpen' | 'Globe'
}

export const IQ_BRANDS: Record<IQBrand, IQBrandMeta> = {
  work_iq: {
    brand: 'work_iq',
    defaultLabel: 'Work IQ',
    chipClass:
      'border-sky-300/70 bg-sky-100/80 text-sky-800 dark:border-sky-700/60 dark:bg-sky-950/40 dark:text-sky-200',
    tileClass:
      'border-sky-400 bg-sky-100 text-sky-900 dark:border-sky-700/60 dark:bg-sky-950/40 dark:text-sky-100',
    descriptionKey: 'iq.work_iq.description',
    iconName: 'Sparkles',
  },
  fabric_iq: {
    brand: 'fabric_iq',
    defaultLabel: 'Fabric IQ',
    chipClass:
      'border-emerald-300/70 bg-emerald-100/80 text-emerald-800 dark:border-emerald-700/60 dark:bg-emerald-950/40 dark:text-emerald-200',
    tileClass:
      'border-emerald-400 bg-emerald-100 text-emerald-900 dark:border-emerald-700/60 dark:bg-emerald-950/40 dark:text-emerald-100',
    descriptionKey: 'iq.fabric_iq.description',
    iconName: 'Database',
  },
  foundry_iq: {
    brand: 'foundry_iq',
    defaultLabel: 'Foundry IQ',
    chipClass:
      'border-violet-300/70 bg-violet-100/80 text-violet-800 dark:border-violet-700/60 dark:bg-violet-950/40 dark:text-violet-200',
    tileClass:
      'border-violet-400 bg-violet-100 text-violet-900 dark:border-violet-700/60 dark:bg-violet-950/40 dark:text-violet-100',
    descriptionKey: 'iq.foundry_iq.description',
    iconName: 'BookOpen',
  },
  web_iq: {
    brand: 'web_iq',
    defaultLabel: 'Web IQ',
    chipClass:
      'border-orange-300/70 bg-orange-100/80 text-orange-800 dark:border-orange-700/60 dark:bg-orange-950/40 dark:text-orange-200',
    tileClass:
      'border-orange-400 bg-orange-100 text-orange-900 dark:border-orange-700/60 dark:bg-orange-950/40 dark:text-orange-100',
    descriptionKey: 'iq.web_iq.description',
    iconName: 'Globe',
  },
}

const FABRIC_IQ_SOURCES = new Set([
  'fabric',
  'fabric_lakehouse',
  'fabric_data_agent',
  'fabric_sql',
])

const FOUNDRY_IQ_SOURCES = new Set([
  'foundry',
  'foundry_iq',
  'azure_ai_search',
])

const WORK_IQ_SOURCES = new Set([
  'workiq',
  'work_iq',
])

const WEB_IQ_SOURCES = new Set([
  'web_iq',
  'webiq',
  'foundry_web_search',
])

const FABRIC_IQ_TOOLS = new Set([
  'query_data_agent',
])

const FOUNDRY_IQ_TOOLS = new Set([
  'search_knowledge_base',
  'foundry_iq_search',
])

// `foundry_prompt_agent` は Work IQ OFF でも marketing-plan-agent の Prompt Agent 経路で emit されるため含めない
const WORK_IQ_TOOLS = new Set([
  'workiq_foundry_tool',
  'workiq_graph_prefetch',
  'generate_workplace_context_brief',
])

const WEB_IQ_TOOLS = new Set([
  'web_search',
])

/** `fallback` 判定に使う IQ ごとの tool ファミリー (Azure 経路 + ローカル代替経路の両方を含む) */
const IQ_TOOL_FAMILIES: Record<IQBrand, ReadonlySet<string>> = {
  fabric_iq: new Set(['query_data_agent', 'search_sales_history', 'search_customer_reviews']),
  foundry_iq: new Set(['foundry_iq_search', 'search_knowledge_base']),
  work_iq: WORK_IQ_TOOLS,
  web_iq: new Set(['web_search', 'search_market_trends', 'search_safety_info']),
}

/**
 * `hasIQAttempted` で明示的な fallback 付きローカル代替を「試行済み」とみなす tool ファミリー。
 * Web IQ はレガシー静的ツール (search_market_trends / search_safety_info) を含めず `web_search` のみ。
 */
const IQ_ATTEMPT_TOOLS: Record<IQBrand, ReadonlySet<string>> = {
  fabric_iq: IQ_TOOL_FAMILIES.fabric_iq,
  foundry_iq: IQ_TOOL_FAMILIES.foundry_iq,
  work_iq: IQ_TOOL_FAMILIES.work_iq,
  web_iq: WEB_IQ_TOOLS,
}

/** evidence item から IQ brand を推定する。azure-grounded でないなら null。 */
export function classifyEvidence(item: EvidenceItem): IQBrand | null {
  const source = (item.source || '').trim().toLowerCase()
  if (FABRIC_IQ_SOURCES.has(source)) return 'fabric_iq'
  if (FOUNDRY_IQ_SOURCES.has(source)) return 'foundry_iq'
  if (WORK_IQ_SOURCES.has(source)) return 'work_iq'
  if (WEB_IQ_SOURCES.has(source)) return 'web_iq'
  const metaProvider = String(item.metadata?.provider ?? '').trim().toLowerCase()
  if (source === 'web' && (metaProvider === 'foundry_web_search' || metaProvider === 'web_iq')) {
    return 'web_iq'
  }
  // local / local-check / fallback / provider 未証明の web はあえて IQ ブランドを付けない (silent fallback 保護)
  return null
}

function isLocalToolEvent(event: Pick<ToolEvent, 'source' | 'provider'>): boolean {
  const source = (event.source || '').trim().toLowerCase()
  const provider = (event.provider || '').trim().toLowerCase()
  return source === 'local' || provider === 'local'
}

/** tool event 全体から IQ brand を推定する。成功完了かつ Azure 由来と確認できる場合のみ認定する。 */
export function classifyToolEvent(event: ToolEvent): IQBrand | null {
  if (!isSuccessfulToolStatus(event.status) || event.fallback || isLocalToolEvent(event)) {
    return null
  }
  const tool = (event.tool || '').trim().toLowerCase()
  const agent = (event.agent || '').trim().toLowerCase()

  if (WORK_IQ_TOOLS.has(tool)) {
    return 'work_iq'
  }
  if (FABRIC_IQ_TOOLS.has(tool)) {
    return 'fabric_iq'
  }
  if (FOUNDRY_IQ_TOOLS.has(tool)) {
    return 'foundry_iq'
  }
  if (WEB_IQ_TOOLS.has(tool)) {
    if (isFoundryWebIqToolEvent(event)) {
      return 'web_iq'
    }
    const hasWebIqEvidence = (event.evidence ?? []).some(item => classifyEvidence(item) === 'web_iq')
    return hasWebIqEvidence ? 'web_iq' : null
  }

  // search_sales_history / search_customer_reviews は source ベースで分類する
  // (Fabric SQL から取れたら Fabric IQ、CSV fallback なら null)
  if (tool === 'search_sales_history' || tool === 'search_customer_reviews') {
    const evidenceBrands = (event.evidence ?? [])
      .map(item => classifyEvidence(item))
      .filter((b): b is IQBrand => b !== null)
    if (evidenceBrands.includes('fabric_iq')) return 'fabric_iq'
    return null
  }

  // レガシー経路の search_market_trends / search_safety_info は Web IQ 実根拠があるときだけ認定（静的フォールバックは null）
  if (tool === 'search_market_trends' || tool === 'search_safety_info') {
    const hasWebIqEvidence = (event.evidence ?? []).some(item => classifyEvidence(item) === 'web_iq')
    return hasWebIqEvidence ? 'web_iq' : null
  }

  // marketing-plan-agent + work_iq 関連 evidence
  if (agent === 'marketing-plan-agent') {
    const hasWorkIqEvidence = (event.evidence ?? []).some(
      item => (item.source || '').toLowerCase().includes('workiq') ||
              (item.source || '').toLowerCase().includes('m365_copilot') ||
              (item.source || '').toLowerCase().includes('graph')
    )
    if (hasWorkIqEvidence) return 'work_iq'
  }

  return null
}

const IN_PROGRESS_TOOL_STATUSES = new Set(['running', 'pending', 'queued', 'in_progress', 'started'])
const SETTLED_NON_SUCCESS_TOOL_STATUSES = new Set(['skipped', 'partial'])

/** tool が終了 (成功 / 失敗 / 代替 / skipped / partial) したかを返す。実行中の event は fallback 判定に使わない。 */
function hasToolSettled(event: ToolEvent): boolean {
  const status = (event.status || '').trim().toLowerCase()
  if (IN_PROGRESS_TOOL_STATUSES.has(status)) return false
  return (
    Boolean(event.fallback)
    || isSuccessfulToolStatus(status)
    || isToolAttentionStatus(status)
    || SETTLED_NON_SUCCESS_TOOL_STATUSES.has(status)
  )
}

/** 終了済み (成功 / 失敗 / 代替) の Work IQ tool event のうち最新のものを返す。 */
export function pickLatestSettledWorkIqToolEvent(events: ToolEvent[]): ToolEvent | undefined {
  return pickLatestToolEvent(
    events.filter(event => WORK_IQ_TOOLS.has((event.tool || '').trim().toLowerCase()) && hasToolSettled(event)),
  )
}

/**
 * Work IQ connector は marketing-plan の生成 / 修正ごとに 1 回だけ実行されるため、
 * 最新の終了 Work IQ event だけを権威とする (前 revision の成功で後続の失敗 / 退避を上書きしない)。
 */
function isLatestWorkIqOutcomeGrounded(events: ToolEvent[]): boolean | null {
  const latest = pickLatestSettledWorkIqToolEvent(events)
  if (!latest) return null
  return classifyToolEvent(latest) === 'work_iq'
}

/** 配列から使われた IQ ブランド集合を返す (重複排除)。未完了・失敗・fallback・local の event は無視する。 */
export function collectActiveIQBrands(events: ToolEvent[]): Set<IQBrand> {
  const brands = new Set<IQBrand>()
  for (const event of events) {
    if (!isSuccessfulToolStatus(event.status) || Boolean(event.fallback) || isLocalToolEvent(event)) {
      continue
    }
    const fromTool = classifyToolEvent(event)
    if (fromTool) brands.add(fromTool)
    for (const item of event.evidence ?? []) {
      const fromEvidence = classifyEvidence(item)
      if (fromEvidence) brands.add(fromEvidence)
    }
  }
  if (isLatestWorkIqOutcomeGrounded(events) === false) {
    brands.delete('work_iq')
  }
  return brands
}

/**
 * 4IQ それぞれの状態 (`active` / `fallback` / `idle`) を返す。
 *
 * `active` は `collectActiveIQBrands` と完全に一致させ (Azure 由来と確認できたものだけ)、
 * それ以外で同じ IQ ファミリーの tool が終了していれば `fallback` (ローカル代替 / 失敗 / 未証明ソース) とする。
 */
export function collectIQBrandStates(events: ToolEvent[]): Record<IQBrand, IQBrandStatus> {
  const activeBrands = collectActiveIQBrands(events)
  const states = {} as Record<IQBrand, IQBrandStatus>
  for (const brand of IQ_BRAND_ORDER) {
    if (activeBrands.has(brand)) {
      states[brand] = 'active'
      continue
    }
    const family = IQ_TOOL_FAMILIES[brand]
    const settledWithoutGrounding = events.some(
      event => family.has((event.tool || '').trim().toLowerCase()) && hasToolSettled(event),
    )
    states[brand] = settledWithoutGrounding ? 'fallback' : 'idle'
  }
  return states
}

function hasExplicitFallback(event: Pick<ToolEvent, 'fallback'>): boolean {
  return typeof event.fallback === 'string' && event.fallback.trim().length > 0
}

/**
 * 指定 IQ ブランドの tool が attempted されたかを返す。
 * local ソースは、該当 IQ ファミリーの tool が明示的な `fallback` 理由
 * (例: `local-csv` / `local-regulation-rules`) を伴う場合だけ試行済みとみなし、
 * fallback 理由のない純粋なローカルモックは除外する。
 */
export function hasIQAttempted(events: ToolEvent[], brand: IQBrand): boolean {
  for (const event of events) {
    const tool = (event.tool || '').trim().toLowerCase()
    if (isLocalToolEvent(event)) {
      if (hasExplicitFallback(event) && IQ_ATTEMPT_TOOLS[brand].has(tool)) return true
      continue
    }
    const source = (event.source || '').trim().toLowerCase()
    const provider = (event.provider || '').trim().toLowerCase()
    if (brand === 'fabric_iq') {
      if (FABRIC_IQ_TOOLS.has(tool)) return true
      if (tool === 'search_sales_history' || tool === 'search_customer_reviews') return true
    } else if (brand === 'foundry_iq') {
      if (FOUNDRY_IQ_TOOLS.has(tool)) return true
    } else if (brand === 'work_iq') {
      if (WORK_IQ_TOOLS.has(tool)) return true
    } else if (brand === 'web_iq') {
      if (WEB_IQ_SOURCES.has(source)) return true
      if (WEB_IQ_TOOLS.has(tool) && (source === 'foundry' || provider === 'foundry')) return true
    }
  }
  return false
}
