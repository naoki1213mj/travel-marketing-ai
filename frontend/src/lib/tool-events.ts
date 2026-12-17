import type { WorkIqSourceScope } from '../components/SettingsPanel'
import {
  normalizeChartSpecs,
  normalizeDebugEvents,
  normalizeEvidenceItems,
  normalizeSourceIngestionStates,
  normalizeTraceEvents,
  normalizeWorkIqSourceMetadata,
  type ChartSpec,
  type DebugEvent,
  type EvidenceItem,
  type SourceIngestionState,
  type TraceEvent,
  type WorkIqSourceMetadata,
} from './event-schemas'

export interface ToolEvent {
  event_id?: string
  /** 同一ツール呼び出しの running / 終了 event を束ねる ID。source / provider が確定値に変わっても同一視する。 */
  invocation_id?: string
  tool: string
  status: string
  agent: string
  source?: string
  provider?: string
  display_name?: string
  fallback?: string
  version?: number
  round?: number
  step?: number
  step_key?: string
  phase?: string
  inferred?: boolean
  background_update?: boolean
  started_at?: string
  finished_at?: string
  duration_ms?: number
  error_code?: string
  error_message?: string
  source_scope?: WorkIqSourceScope[]
  evidence?: EvidenceItem[]
  charts?: ChartSpec[]
  trace_events?: TraceEvent[]
  debug_events?: DebugEvent[]
  source_metadata?: WorkIqSourceMetadata[]
  source_ingestion?: SourceIngestionState[]
}

const TOOL_ALIASES: Record<string, string> = {
  search_knowledge_base: 'foundry_iq_search',
}

const AGENT_STEP_KEYS: Record<string, string> = {
  'data-search-agent': 'data-search-agent',
  'marketing-plan-agent': 'marketing-plan-agent',
  'regulation-check-agent': 'regulation-check-agent',
  'plan-revision-agent': 'regulation-check-agent',
  'brochure-gen-agent': 'brochure-gen-agent',
  'video-gen-agent': 'video-gen-agent',
  'quality-review-agent': 'quality-review-agent',
  'improvement-mcp': 'marketing-plan-agent',
}

function toPositiveNumber(value: unknown): number | undefined {
  const parsed = Number(value || 0)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

function toBoolean(value: unknown): boolean | undefined {
  if (typeof value === 'boolean') return value
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase()
    if (normalized === 'true') return true
    if (normalized === 'false') return false
  }
  return undefined
}

export function normalizeToolName(tool: string): string {
  const normalized = tool.trim()
  return TOOL_ALIASES[normalized] ?? normalized
}

export function resolveToolStepKey(agent: string, stepKey?: string): string {
  const normalizedStepKey = String(stepKey || '').trim()
  if (normalizedStepKey) return normalizedStepKey
  const normalizedAgent = String(agent || '').trim()
  return AGENT_STEP_KEYS[normalizedAgent] ?? normalizedAgent
}

export function resolveToolProvider(event: Pick<ToolEvent, 'provider' | 'source' | 'tool' | 'agent'>): string {
  const normalizedProvider = String(event.provider || '').trim()
  if (normalizedProvider) return normalizedProvider

  const normalizedSource = String(event.source || '').trim()
  if (normalizedSource) return normalizedSource

  if (event.agent === 'improvement-mcp') return 'mcp'
  if (['web_search', 'code_interpreter', 'foundry_iq_search'].includes(event.tool)) return 'foundry'
  return 'local'
}

export function isFoundryWorkIqToolEvent(
  event: Pick<ToolEvent, 'tool' | 'provider' | 'source' | 'agent'>,
): boolean {
  const normalizedTool = normalizeToolName(String(event.tool || ''))
  const normalizedSource = String(event.source || '').trim()
  const normalizedProvider = resolveToolProvider(event)

  return normalizedTool === 'workiq_foundry_tool'
    || (normalizedSource === 'workiq' && normalizedProvider === 'foundry')
}

export function isSuccessfulToolStatus(status?: string): boolean {
  const normalized = String(status || '').trim().toLowerCase()
  return normalized === 'completed' || normalized === 'ok' || normalized === 'succeeded'
}

export function isFoundryWebIqToolEvent(
  event: Pick<ToolEvent, 'tool' | 'provider' | 'source' | 'agent' | 'status' | 'fallback'>,
): boolean {
  if (!isSuccessfulToolStatus(event.status) || event.fallback) return false
  const normalizedTool = normalizeToolName(String(event.tool || ''))
  const normalizedSource = String(event.source || '').trim().toLowerCase()
  const normalizedProvider = String(event.provider || '').trim().toLowerCase()
  if (normalizedSource === 'local' || normalizedProvider === 'local') return false
  if (normalizedSource === 'web_iq') return normalizedProvider === '' || normalizedProvider === 'foundry' || normalizedProvider === 'web_iq'
  return normalizedTool === 'web_search' && (normalizedSource === 'foundry' || normalizedProvider === 'foundry')
}

export function isToolAttentionStatus(status: string): boolean {
  return new Set([
    'failed',
    'auth_required',
    'consent_required',
    'identity_mismatch',
    'timeout',
    'unavailable',
    'error',
  ]).has(status)
}

/** 成功ではないが実行が終わった (spinner を止めるべき) status。`docs/sse-event-schema.md` §2.2 参照。 */
export function isSettledNonSuccessToolStatus(status: string): boolean {
  return status === 'skipped' || status === 'partial'
}

function toolStatusRank(status: string): number {
  if (isToolAttentionStatus(status)) return 4
  if (status === 'completed' || status === 'ok' || isSettledNonSuccessToolStatus(status)) return 3
  if (status === 'running') return 2
  if (status === 'pending' || status === 'queued') return 1
  return 0
}

function isTerminalToolStatus(status: string): boolean {
  return toolStatusRank(status) >= 3
}

function hasToolFallback(event: Pick<ToolEvent, 'fallback'>): boolean {
  return Boolean(event.fallback?.trim())
}

function hasToolEvidence(event: Pick<ToolEvent, 'evidence'>): boolean {
  return (event.evidence?.length ?? 0) > 0
}

function hasSameToolAttribution(a: ToolEvent, b: ToolEvent): boolean {
  return resolveToolProvider(a) === resolveToolProvider(b)
    && (a.source || '') === (b.source || '')
    && (a.fallback || '') === (b.fallback || '')
}

interface IndexedToolEvent {
  event: ToolEvent
  /** 受信順 (配列 index)。大きいほど新しい。 */
  index: number
}

function compareValidTimestampsDesc(a?: string, b?: string): number {
  const parsedA = Date.parse(a || '')
  const parsedB = Date.parse(b || '')
  if (Number.isFinite(parsedA) && Number.isFinite(parsedB) && parsedA !== parsedB) {
    return parsedB - parsedA
  }
  return 0
}

/** finished_at → started_at の順で新しい event を先に並べる。どちらも決まらなければ 0。 */
function compareToolEventTimestamps(a: ToolEvent, b: ToolEvent): number {
  return compareValidTimestampsDesc(a.finished_at, b.finished_at)
    || compareValidTimestampsDesc(a.started_at, b.started_at)
}

/** 終了 event (completed / unavailable / failed 等) は同順位とみなし、running / pending 等は status rank で比較する。 */
function toolStatusTier(status: string): number {
  return Math.min(toolStatusRank(status), 3)
}

/** finished_at → started_at → 受信順で新しい event を先に並べる。 */
function compareToolEventRecency(a: IndexedToolEvent, b: IndexedToolEvent): number {
  return compareToolEventTimestamps(a.event, b.event) || b.index - a.index
}

/**
 * collapse group を winner 優先順に並べる。
 * 終了 event 同士は rank で優劣を付けず、最新 event の status を group の確定状態とする
 * (completed → unavailable も unavailable → completed も最後に届いた状態へ収束させる)。
 * 同じ status の重複 (同一 phase で複数回呼ばれた tool 等) の中では grounded な結果を優先する。
 */
function sortToolEventGroup(group: ToolEvent[]): ToolEvent[] {
  const indexed = group.map((event, index) => ({ event, index }))
  const byTier = (a: IndexedToolEvent, b: IndexedToolEvent) => toolStatusTier(b.event.status) - toolStatusTier(a.event.status)
  const settledStatus = [...indexed].sort((a, b) => byTier(a, b) || compareToolEventRecency(a, b))[0]?.event.status
  return indexed
    .sort((a, b) => (
      byTier(a, b)
      || Number(b.event.status === settledStatus) - Number(a.event.status === settledStatus)
      || compareToolEventTimestamps(a.event, b.event)
      || Number(hasToolFallback(a.event)) - Number(hasToolFallback(b.event))
      || Number(hasToolEvidence(b.event)) - Number(hasToolEvidence(a.event))
      || b.index - a.index
    ))
    .map(({ event }) => event)
}

/**
 * 配列中で最も新しい event を返す (finished_at → started_at → 受信順)。
 * 1 回の生成 / 修正ごとに結果が上書きされる tool (Work IQ 等) の最新状態判定に使う。
 */
export function pickLatestToolEvent(events: ToolEvent[]): ToolEvent | undefined {
  let latest: IndexedToolEvent | undefined
  events.forEach((event, index) => {
    const candidate = { event, index }
    if (!latest || compareToolEventRecency(candidate, latest) < 0) {
      latest = candidate
    }
  })
  return latest?.event
}

function buildToolEventKey(event: ToolEvent): string {
  // source / provider は running (暫定) → 終了 (確定) で変わり得るため key に含めない。
  // 含めると running と終了 event が別グループになり、spinner badge が残り続ける。
  const invocationId = event.invocation_id?.trim()
  const lifecycleKey = invocationId ? `invocation:${invocationId}` : `phase:${event.phase || ''}`
  return [
    event.version || '',
    event.round || '',
    event.step_key || '',
    event.agent || '',
    event.tool || '',
    lifecycleKey,
    event.background_update ? 'background' : 'foreground',
  ].join('::')
}

export function collapseToolEvents(events: ToolEvent[]): ToolEvent[] {
  const grouped = new Map<string, ToolEvent[]>()

  for (const event of events) {
    const key = buildToolEventKey(event)
    const existing = grouped.get(key)
    if (existing) {
      existing.push(event)
    } else {
      grouped.set(key, [event])
    }
  }

  return Array.from(grouped.values(), (group) => {
    const [winner, ...rest] = sortToolEventGroup(group)
    const winnerIsTerminal = isTerminalToolStatus(winner.status)
    const mergedScopes = Array.from(
      new Set(group.flatMap((event) => event.source_scope ?? [])),
    )

    return {
      ...rest.reduce<ToolEvent>(
        (acc, event) => {
          // 終了 winner の attribution (fallback / evidence 等) は権威的に扱い、
          // running など attribution が異なる event や、別 status で終わった古い終了 event の値で汚染しない。
          const canBackfillPayload = !winnerIsTerminal || (
            hasSameToolAttribution(winner, event)
            && (!isTerminalToolStatus(event.status) || event.status === winner.status)
          )
          return {
            ...acc,
            event_id: acc.event_id ?? event.event_id,
            display_name: acc.display_name ?? event.display_name,
            fallback: winnerIsTerminal ? acc.fallback : acc.fallback ?? event.fallback,
            started_at: acc.started_at ?? event.started_at,
            finished_at: canBackfillPayload ? acc.finished_at ?? event.finished_at : acc.finished_at,
            duration_ms: canBackfillPayload ? acc.duration_ms ?? event.duration_ms : acc.duration_ms,
            error_code: winnerIsTerminal ? acc.error_code : acc.error_code ?? event.error_code,
            error_message: winnerIsTerminal ? acc.error_message : acc.error_message ?? event.error_message,
            evidence: canBackfillPayload ? acc.evidence ?? event.evidence : acc.evidence,
            charts: canBackfillPayload ? acc.charts ?? event.charts : acc.charts,
            trace_events: acc.trace_events ?? event.trace_events,
            debug_events: acc.debug_events ?? event.debug_events,
            source_metadata: canBackfillPayload ? acc.source_metadata ?? event.source_metadata : acc.source_metadata,
            source_ingestion: canBackfillPayload ? acc.source_ingestion ?? event.source_ingestion : acc.source_ingestion,
          }
        },
        { ...winner },
      ),
      source_scope: mergedScopes.length > 0 ? mergedScopes : winner.source_scope,
    }
  })
}

function normalizeLegacyToolStatus(rawStatus: string): string {
  // rubber-duck `bug1-fix-critique` non-blocking #1 反映:
  // 旧バージョンの backend (commit `c97b811` 以前) では `fabric_data_agent_invocation`
  // などの auxiliary telemetry event に `success` / `no_op` / `fallback` という
  // 非 canonical な status を emit していた。replay されると `toolStatusRank` が
  // rank 0 (running 未満) と判定し chip が spinner のまま固定される。
  // restore 時に canonical な terminal status へ正規化する。
  switch (rawStatus) {
    case 'success':
    case 'succeeded':
    case 'ok':
      return 'completed'
    case 'no_op':
    case 'noop':
    case 'fallback':
      return 'failed'
    default:
      return rawStatus
  }
}

export function normalizeToolEventData(
  data: Record<string, unknown>,
  options: {
    fallbackVersion: number
    parseSourceScope: (raw: unknown) => WorkIqSourceScope[] | undefined
  },
): ToolEvent {
  const tool = normalizeToolName(String(data.tool || ''))
  const agent = String(data.agent || '')
  const provider = String(data.provider || '').trim() || undefined
  const source = String(data.source || '').trim() || undefined

  return {
    event_id: String(data.event_id || '').trim() || undefined,
    invocation_id: typeof data.invocation_id === 'string' ? data.invocation_id.trim() || undefined : undefined,
    tool,
    status: normalizeLegacyToolStatus(String(data.status || '')),
    agent,
    source,
    provider,
    display_name: String(data.display_name || '').trim() || undefined,
    fallback: String(data.fallback || '').trim() || undefined,
    version: toPositiveNumber(data.version) ?? options.fallbackVersion,
    round: toPositiveNumber(data.round),
    step: toPositiveNumber(data.step),
    step_key: resolveToolStepKey(agent, String(data.step_key || '')),
    phase: String(data.phase || '').trim() || undefined,
    inferred: toBoolean(data.inferred),
    background_update: toBoolean(data.background_update),
    started_at: String(data.started_at || '').trim() || undefined,
    finished_at: String(data.finished_at || '').trim() || undefined,
    duration_ms: toPositiveNumber(data.duration_ms),
    error_code: String(data.error_code || '').trim() || undefined,
    error_message: String(data.error_message || '').trim() || undefined,
    source_scope: options.parseSourceScope(data.source_scope),
    evidence: normalizeEvidenceItems(data.evidence),
    charts: normalizeChartSpecs(data.charts),
    trace_events: normalizeTraceEvents(data.trace_events),
    debug_events: normalizeDebugEvents(data.debug_events),
    source_metadata: normalizeWorkIqSourceMetadata(data.source_metadata),
    source_ingestion: normalizeSourceIngestionStates(data.source_ingestion),
  }
}
