import { BarChart3, Check, ChevronDown, FileText, Palette, Scale, Video } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { AgentProgress, ErrorData, ImageContent, PipelineMetrics, PipelineStatus, TextContent, ToolEvent } from '../hooks/useSSE'
import type { ChartSpec, DebugEvent, EvidenceItem, TraceEvent } from '../lib/event-schemas'
import { collapseToolEvents, isFoundryWorkIqToolEvent, resolveToolProvider, resolveToolStepKey } from '../lib/tool-events'
import { extractVideoStatusMessage, extractVideoUrl } from '../lib/video-status'
import { AnalysisView } from './AnalysisView'
import { DebugConsole } from './DebugConsole'
import { EvidenceChartPanel } from './EvidenceChartPanel'
import { ErrorRetry } from './ErrorRetry'
import { IQBadge, IQStatusStrip } from './IQBadge'
import { collectActiveIQBrands, hasIQAttempted, type IQBrand } from '../lib/iq-brand'
import { MarkdownView } from './MarkdownView'
import { MetricsBar } from './MetricsBar'
import { RegulationResults } from './RegulationResults'
import { ToolEventBadges } from './ToolEventBadges'
import { TraceViewer } from './TraceViewer'

const STEP_ICONS: Record<string, React.ReactNode> = {
  'data-search-agent': <BarChart3 className="h-4 w-4" />,
  'marketing-plan-agent': <FileText className="h-4 w-4" />,
  'regulation-check-agent': <Scale className="h-4 w-4" />,
  'brochure-gen-agent': <Palette className="h-4 w-4" />,
  'video-gen-agent': <Video className="h-4 w-4" />,
}

/** 全ステップ（Round 1 用） */
const ALL_STEPS = [
  { key: 'data-search-agent', labelKey: 'step.data_search', step: 1 },
  { key: 'marketing-plan-agent', labelKey: 'step.marketing_plan', step: 2 },
  { key: 'regulation-check-agent', labelKey: 'step.regulation', step: 4 },
  { key: 'brochure-gen-agent', labelKey: 'step.brochure', step: 5 },
  { key: 'video-gen-agent', labelKey: 'step.video', step: 5 },
]

/** Round 2+ 用（データ分析は Round 1 を継承） */
const IMPROVEMENT_STEPS = ALL_STEPS.filter(s => s.key !== 'data-search-agent')

/**
 * 各ステップに紐付けられた「想定 IQ プロバイダ」マップ。
 *
 * 実行が成功 / 失敗 / fallback したかに関わらず、phase header に
 * このフェーズが本来使う IQ をバッジ表示するためのもの。
 * 実際に IQ が使われたかどうかは IQStatusStrip (上部) の
 * 「Used / Fallback / Not yet used」ラベルで明示される。
 *
 * Bug 3 fix 2026-05-02: フォールバック時にバッジが消えるとデモで
 * "そもそもこのフェーズは Fabric IQ を使うつもりだった" という
 * 設計意図が伝わらないため、想定プロバイダは常に表示する。
 */
// Web IQ は実際に成功したときだけ collectActiveIQBrands 経由で表示し、失敗/未完了/モック試行で誤点灯させない
const EXPECTED_IQ_BY_STEP: Record<string, IQBrand[]> = {
  'data-search-agent': ['fabric_iq'],
  'marketing-plan-agent': ['work_iq'],
  'regulation-check-agent': ['foundry_iq'],
}

interface Round {
  number: number
  contents: TextContent[]
}

function getCollapsedSummary(stepKey: string, content: TextContent | undefined, t: (key: string) => string): string {
  if (!content) return ''
  if (stepKey === 'video-gen-agent') {
    const videoStatusMessage = extractVideoStatusMessage([content])
    if (videoStatusMessage) return videoStatusMessage
    if (extractVideoUrl([content])) return t('workflow.video.ready')
  }
  if (stepKey === 'brochure-gen-agent' || content.content_type === 'html') {
    return t('workflow.brochure.ready')
  }
  return `${content.content.replace(/[#*_]/g, '').slice(0, 120)}…`
}

/** textContents を marketing-plan-agent の出現回数でラウンドに分割する */
function splitIntoRounds(textContents: TextContent[]): Round[] {
  if (textContents.length === 0) return []

  const rounds: Round[] = []
  let currentRoundContents: TextContent[] = []
  let marketingPlanCount = 0

  for (const tc of textContents) {
    if (tc.agent === 'marketing-plan-agent') {
      marketingPlanCount++
      if (marketingPlanCount > 1) {
        // 新しいラウンドの境界
        rounds.push({ number: rounds.length + 1, contents: currentRoundContents })
        currentRoundContents = []
      }
    }
    currentRoundContents.push(tc)
  }

  // 最後のラウンド（または唯一のラウンド）
  if (currentRoundContents.length > 0) {
    rounds.push({ number: rounds.length + 1, contents: currentRoundContents })
  }

  return rounds
}

function isStepToolEvent(event: ToolEvent, agentKey: string, roundNumber: number): boolean {
  if (event.version !== roundNumber) {
    return false
  }
  return resolveToolStepKey(event.agent, event.step_key) === agentKey
}

function isMcpToolEvent(event: ToolEvent): boolean {
  return resolveToolProvider(event) === 'mcp'
}

interface GroundedPayload {
  evidence: EvidenceItem[]
  charts: ChartSpec[]
  traceEvents: TraceEvent[]
  debugEvents: DebugEvent[]
}

function uniqueByKey<T>(items: T[], getKey: (item: T, index: number) => string): T[] {
  const seen = new Set<string>()
  return items.filter((item, index) => {
    const key = getKey(item, index)
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function collectGroundedPayload(params: {
  textContents?: TextContent[]
  images?: ImageContent[]
  toolEvents?: ToolEvent[]
  metrics?: PipelineMetrics | null
}): GroundedPayload {
  const textContents = params.textContents ?? []
  const images = params.images ?? []
  const toolEvents = params.toolEvents ?? []
  const metrics = params.metrics
  const unscoped = (items: EvidenceItem[] | undefined) => (items ?? []).map(item => ({ item, scope: '' }))
  // tool event の evidence は invocation 単位で scope し、別 invocation が同じ id を再利用しても潰さない
  const evidence = [
    ...textContents.flatMap(item => unscoped(item.evidence)),
    ...images.flatMap(item => unscoped(item.evidence)),
    ...toolEvents.flatMap(event => (event.evidence ?? []).map(item => ({ item, scope: event.invocation_id ?? '' }))),
    ...unscoped(metrics?.evidence),
  ]
  const charts = [
    ...textContents.flatMap(item => item.charts ?? []),
    ...images.flatMap(item => item.charts ?? []),
    ...toolEvents.flatMap(item => item.charts ?? []),
    ...(metrics?.charts ?? []),
  ]
  const traceEvents = [
    ...textContents.flatMap(item => item.trace_events ?? []),
    ...images.flatMap(item => item.trace_events ?? []),
    ...toolEvents.flatMap(item => item.trace_events ?? []),
    ...(metrics?.trace_events ?? []),
  ]
  const debugEvents = [
    ...textContents.flatMap(item => item.debug_events ?? []),
    ...images.flatMap(item => item.debug_events ?? []),
    ...toolEvents.flatMap(item => item.debug_events ?? []),
    ...(metrics?.debug_events ?? []),
  ]

  return {
    evidence: uniqueByKey(
      evidence,
      ({ item, scope }, index) => `${scope}::${item.id ?? `${item.source}:${item.title ?? ''}:${item.url ?? ''}:${index}`}`,
    ).map(({ item }) => item),
    charts: uniqueByKey(charts, (item, index) => `${item.chart_type}:${item.title ?? ''}:${index}`),
    traceEvents: uniqueByKey(traceEvents, (item, index) => item.event_id ?? `${item.name}:${item.timestamp ?? ''}:${index}`),
    debugEvents: uniqueByKey(debugEvents, (item, index) => item.event_id ?? `${item.level}:${item.message}:${index}`),
  }
}

interface Props {
  agentProgress: AgentProgress | null
  textContents: TextContent[]
  images?: ImageContent[]
  toolEvents: ToolEvent[]
  metrics: PipelineMetrics | null
  error: ErrorData | null
  onRetry: () => void
  t: (key: string) => string
  locale: string
  conversationKey?: string
  pipelineStatus?: PipelineStatus
}

export function WorkflowAccordion({
  agentProgress,
  textContents,
  images = [],
  toolEvents,
  metrics,
  error,
  onRetry,
  t,
  locale,
  conversationKey = 'default',
  pipelineStatus,
}: Props) {
  const activeRef = useRef<HTMLDivElement>(null)

  const currentStep = agentProgress?.step ?? 0
  const currentAgent = agentProgress?.agent ?? ''
  const activeStepKey = currentAgent === 'plan-revision-agent'
    ? 'regulation-check-agent'
    : currentAgent

  const rounds = useMemo(() => splitIntoRounds(textContents), [textContents])
  const totalRounds = rounds.length || 1
  const isMultiRound = totalRounds > 1
  const latestRoundContents = useMemo(
    () => rounds[rounds.length - 1]?.contents ?? [],
    [rounds],
  )

  // 折りたたみ状態をステップから導出（最新ラウンドのみ適用）
  const autoCollapsed = useMemo(() => {
    const result: Record<string, boolean> = {}

    ALL_STEPS.forEach((step) => {
      const hasContentInLatest = latestRoundContents.some(c => c.agent === step.key)

      if (!agentProgress) {
        // agentProgress がない（改善開始直後 or 初期状態）: 結果があれば折りたたむ、なければ閉じる
        result[step.key] = hasContentInLatest
        return
      }

      if (step.step < currentStep) {
        result[step.key] = true
      } else if (step.key === activeStepKey) {
        result[step.key] = false
      } else if (currentAgent === 'approval' && step.step > currentStep) {
        result[step.key] = true
      } else if (hasContentInLatest) {
        // 結果があるが active でもない → 折りたたむ
        result[step.key] = true
      } else {
        result[step.key] = false
      }
    })
    return result
  }, [activeStepKey, currentStep, currentAgent, agentProgress, latestRoundContents])

  // 手動トグル用の state（ユーザー操作のみ）
  const [toggleState, setToggleState] = useState<{
    conversationKey: string
    values: Record<string, boolean>
  }>({
    conversationKey,
    values: {},
  })

  const userToggled = toggleState.conversationKey === conversationKey
    ? toggleState.values
    : {}

  const isSectionCollapsed = (sectionKey: string, fallback: boolean): boolean => {
    if (sectionKey in userToggled) return userToggled[sectionKey]
    return fallback
  }

  const toggle = (sectionKey: string, fallback: boolean) => setToggleState(prev => {
    const currentValues = prev.conversationKey === conversationKey ? prev.values : {}
    const currentCollapsed = sectionKey in currentValues ? currentValues[sectionKey] : fallback

    return {
      conversationKey,
      values: {
        ...currentValues,
        [sectionKey]: !currentCollapsed,
      },
    }
  })

  // アクティブセクションにスクロール
  useEffect(() => {
    activeRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [currentAgent])

  const getStatusForRound = (
    stepKey: string,
    stepNum: number,
    isPastRound: boolean,
    roundContents: TextContent[],
    stepHasNonTextContent: boolean = false,
  ) => {
    if (isPastRound) return 'completed'
    const hasContent = stepHasNonTextContent || roundContents.some(c => c.agent === stepKey)
    // Defensive safety net (Bug 3): if the pipeline reached terminal completion
    // but the backend missed emitting a terminal `agent_progress completed` for
    // this step, the step would otherwise stay 'pending' or 'active' forever.
    // Trust the pipeline-level completion signal as long as we have content
    // (text, image, or any other artifact for this step).
    if (pipelineStatus === 'completed' && hasContent) return 'completed'
    if (!agentProgress) return 'pending'

    if (stepKey === 'regulation-check-agent' && agentProgress.agent === 'plan-revision-agent') {
      return agentProgress.status === 'running' ? 'active' : 'completed'
    }

    if (hasContent && agentProgress.agent !== stepKey) return 'completed'
    if (stepNum < agentProgress.step) return 'completed'
    if (agentProgress.agent === stepKey && agentProgress.status === 'running') return 'active'
    if (agentProgress.agent === stepKey && agentProgress.status === 'completed') return 'completed'
    return 'pending'
  }

  const getToolEvents = (agentKey: string, roundNumber: number) => collapseToolEvents(toolEvents.filter(
    event => isStepToolEvent(event, agentKey, roundNumber),
  ))

  const diagnostics = useMemo(() => collectGroundedPayload({
    textContents,
    images,
    toolEvents,
    metrics,
  }), [images, metrics, textContents, toolEvents])
  const metricsPayload = useMemo(() => collectGroundedPayload({ metrics }), [metrics])

  /** 1 つのステップ（アコーディオン項目）を描画する */
  const renderStep = (
    step: { key: string; labelKey: string; step: number },
    roundNumber: number,
    roundContents: TextContent[],
    isPastRound: boolean,
  ) => {
    const stepImages = images.filter(image => resolveToolStepKey(image.agent) === step.key)
    const stepHasNonTextContent = stepImages.length > 0
    const status = getStatusForRound(step.key, step.step, isPastRound, roundContents, stepHasNonTextContent)
    const content = roundContents.findLast(c => c.agent === step.key)
    const sectionKey = `${roundNumber}:${step.key}`
    const fallbackCollapsed = isPastRound ? true : (autoCollapsed[step.key] ?? false)
    const sectionCollapsed = isSectionCollapsed(sectionKey, fallbackCollapsed)
    const isActive = status === 'active'
    const stepTools = getToolEvents(step.key, roundNumber)
    const stepPayload = collectGroundedPayload({
      textContents: roundContents.filter(item => item.agent === step.key),
      images: stepImages,
      toolEvents: stepTools,
    })
    const hasFoundryWorkIqTool = stepTools.some(isFoundryWorkIqToolEvent)
    const hasMcpTool = stepTools.some(isMcpToolEvent)
    // Per-step IQ badges. Honest semantics:
    //   1) collectActiveIQBrands → IQ tools that fired AND succeeded
    //   2) EXPECTED_IQ_BY_STEP supplements with the phase's primary IQ provider
    //      ONLY when a tool from that IQ family was actually attempted on this
    //      step (succeeded OR failed/fallback) — never as a static design label.
    // This way the chip honestly reflects "this phase tried this IQ" while
    // the IQStatusStrip at the top tracks "Used / Fallback / Not yet used" outcome.
    // Bug 3 fix 2026-05-02 (rubber-duck pr1-impl-critique non-blocking #3).
    const stepActiveIQBrands = collectActiveIQBrands(stepTools)
    for (const expectedIQ of EXPECTED_IQ_BY_STEP[step.key] ?? []) {
      if (hasIQAttempted(stepTools, expectedIQ)) {
        stepActiveIQBrands.add(expectedIQ)
      }
    }
    // Drop work_iq from per-step badges when the existing hasFoundryWorkIqTool
    // chip already covers it (avoid double display on the marketing-plan step)
    const stepIQBadges = Array.from(stepActiveIQBrands).filter(
      brand => !(brand === 'work_iq' && hasFoundryWorkIqTool),
    )
    const collapsedSummary = getCollapsedSummary(step.key, content, t)

    return (
      <div
        key={step.key}
        ref={isActive ? activeRef : undefined}
        data-step-key={step.key}
        data-step-status={status}
        className={`rounded-2xl border transition-all duration-300 ${
          isActive
            ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-md'
            : status === 'completed'
            ? 'border-green-200 dark:border-green-800/30 bg-green-50/50 dark:bg-green-950/10'
            : 'border-[var(--panel-border)] bg-[var(--surface)]'
        }`}
      >
        {/* セクションヘッダー */}
        <button
          onClick={() => toggle(sectionKey, fallbackCollapsed)}
          className="flex w-full items-center justify-between px-4 py-3 text-left"
        >
          <div className="flex items-center gap-3">
            <span className="text-lg">{STEP_ICONS[step.key]}</span>
            <span className="text-sm font-medium">{t(step.labelKey)}</span>
            {status === 'completed' && (
              <span className="rounded-full bg-green-100 dark:bg-green-900/60 px-2 py-0.5 text-xs font-medium text-green-700 dark:text-green-200">
                <Check className="h-3 w-3" />
              </span>
            )}
            {isActive && (
              <span className="flex items-center gap-1.5">
                <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--accent)]" />
                <span className="text-xs text-[var(--accent-strong)]">{t('status.running')}</span>
              </span>
            )}
            {stepTools.length > 0 && (
              <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                {t('workflow.tool_count').replace('{n}', String(stepTools.length))}
              </span>
            )}
            {stepPayload.evidence.length > 0 && (
              <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                {t('trace.evidence_count').replace('{n}', String(stepPayload.evidence.length))}
              </span>
            )}
            {stepPayload.charts.length > 0 && (
              <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                {t('trace.chart_count').replace('{n}', String(stepPayload.charts.length))}
              </span>
            )}
            {hasFoundryWorkIqTool && (
              <span
                data-step-source="workiq-foundry"
                className="rounded-full border border-sky-400 bg-sky-100 px-2 py-0.5 text-[10px] font-semibold text-sky-900 dark:border-sky-700/60 dark:bg-sky-950/40 dark:text-sky-100"
              >
                {t('tool.source.foundry')} {t('tool.source.workiq')}
              </span>
            )}
            {stepIQBadges.map(brand => (
              <IQBadge key={`step-iq-${brand}`} brand={brand} t={t} size="sm" />
            ))}
            {hasMcpTool && (
              <span
                data-step-source="mcp"
                className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--accent-strong)]"
              >
                {t('tool.source.mcp')}
              </span>
            )}
          </div>
          <svg
            className={`h-4 w-4 text-[var(--text-muted)] transition-transform duration-200 ${sectionCollapsed ? '' : 'rotate-180'}`}
            fill="none" viewBox="0 0 24 24" stroke="currentColor"
          >
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
          </svg>
        </button>

        {/* 折りたたみ時のサマリー */}
        {sectionCollapsed && collapsedSummary && (
          <p className="px-4 pb-3 text-xs text-[var(--text-muted)] line-clamp-1">
            {collapsedSummary}
          </p>
        )}

        {/* 展開時のコンテンツ */}
        {!sectionCollapsed && (
          <div className="px-4 pb-4">
            {stepTools.length > 0 && <ToolEventBadges events={stepTools} t={t} />}
            <EvidenceChartPanel evidence={stepPayload.evidence} charts={stepPayload.charts} t={t} />
            {stepTools.length === 0 && content && (
              <p className="py-2 text-xs text-[var(--text-muted)]">{t('workflow.tool_none')}</p>
            )}
              {content ? (
                step.key === 'data-search-agent' ? (
                  <AnalysisView contents={roundContents} images={images} toolEvents={stepTools} t={t} />
                ) : step.key === 'regulation-check-agent' ? (
                  <RegulationResults contents={roundContents} toolEvents={stepTools} t={t} />
                ) : step.key === 'brochure-gen-agent' ? (
                <div className="py-3 space-y-2">
                  <p className="text-sm text-[var(--text-secondary)]">{t('workflow.brochure.ready')}</p>
                  <p className="text-xs text-[var(--text-muted)]">{t('workflow.brochure.preview_hint')}</p>
                </div>
              ) : step.key === 'video-gen-agent' ? (
                <div className="py-3 space-y-2">
                  {(() => {
                    const videoContent = extractVideoUrl(roundContents)
                    const videoStatusMessage = extractVideoStatusMessage(roundContents)
                    if (videoContent) {
                      return <p className="text-sm text-[var(--text-secondary)]">{t('workflow.video.ready')}</p>
                    }
                    if (videoStatusMessage) {
                      const isIssueMessage = videoStatusMessage.startsWith('⚠️') || videoStatusMessage.startsWith('❌')
                      return <p className={`text-sm ${isIssueMessage ? 'text-[var(--warning-text)]' : 'text-[var(--text-muted)]'}`}>{videoStatusMessage}</p>
                    }
                    return <p className="text-sm text-[var(--text-muted)]">{t('workflow.video.pending')}</p>
                  })()}
                </div>
              ) : (
                <MarkdownView content={content.content} />
              )
            ) : isActive ? (
              <div className="space-y-3 py-4">
                <div className="h-3 w-3/4 animate-pulse rounded-full bg-[var(--panel-border)]" />
                <div className="h-3 w-1/2 animate-pulse rounded-full bg-[var(--panel-border)]" />
                <div className="h-3 w-2/3 animate-pulse rounded-full bg-[var(--panel-border)]" />
              </div>
            ) : null}
          </div>
        )}
      </div>
    )
  }

  /** 1 つのラウンドを描画する */
  const renderRound = (round: Round, isLatest: boolean) => {
    const isPastRound = !isLatest
    const steps = round.number === 1 ? ALL_STEPS : IMPROVEMENT_STEPS

    const roundAccordion = (
      <div className="space-y-2">
        {steps.map((step) => renderStep(step, round.number, round.contents, isPastRound))}
      </div>
    )

    if (isPastRound) {
      return (
        <details key={`round-${round.number}`} className="group">
          <summary className="flex cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-xs text-[var(--text-muted)] hover:bg-[var(--surface)] hover:text-[var(--text-primary)]">
            <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-180" />
            <span className="font-medium">
              {round.number === 1 ? t('round.initial') : `${t('workflow.round').replace('{n}', String(round.number))} · ${t('round.improvement')}`}
            </span>
            <span className="rounded-full bg-green-100 dark:bg-green-900/60 px-2 py-0.5 text-[10px] font-medium text-green-700 dark:text-green-200">
              <Check className="inline h-3 w-3" />
            </span>
          </summary>
          <div className="mt-2">
            {roundAccordion}
          </div>
        </details>
      )
    }

    return <div key={`round-${round.number}`}>{roundAccordion}</div>
  }

  return (
    <div className="space-y-2">
      {toolEvents.length > 0 && <IQStatusStrip toolEvents={toolEvents} t={t} />}

      {/* 単一ラウンドの場合 — ラウンド表示なし */}
      {!isMultiRound && (
        <div className="space-y-2">
          {ALL_STEPS.map((step) => {
            const roundContents = rounds[0]?.contents ?? textContents
            return renderStep(step, 1, roundContents, false)
          })}
        </div>
      )}

      {/* 複数ラウンドの場合 */}
      {isMultiRound && rounds.map((round, idx) => {
        const isLatest = idx === rounds.length - 1

        return (
          <div key={`round-wrapper-${round.number}`}>
            {/* ラウンド 2+ にはディバイダーを表示 */}
            {round.number > 1 && (
              <div className="flex items-center gap-3 py-2">
                <div className="h-px flex-1 bg-[var(--panel-border)]" />
                <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  {t('workflow.round').replace('{n}', String(round.number))} · {t('round.improvement')}
                </span>
                <div className="h-px flex-1 bg-[var(--panel-border)]" />
              </div>
            )}
            {renderRound(round, isLatest)}
          </div>
        )
      })}

      {(() => {
        const renderedStepKeys = new Set(ALL_STEPS.map(step => step.key))
        const extraToolEvents = collapseToolEvents(toolEvents.filter(
          event => !renderedStepKeys.has(resolveToolStepKey(event.agent, event.step_key)),
        ))
        if (extraToolEvents.length === 0) return null

        return (
          <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--surface)] px-4 py-3">
            <div className="mb-2 flex items-center justify-between gap-3">
              <span className="text-sm font-medium">{t('workflow.tool_additional')}</span>
              <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                {t('workflow.tool_count').replace('{n}', String(extraToolEvents.length))}
              </span>
            </div>
            <ToolEventBadges events={extraToolEvents} t={t} />
          </div>
        )
      })()}

      {/* エラー表示 */}
      {error && <ErrorRetry error={error} onRetry={onRetry} retryLabel={t('error.retry')} t={t} />}

      <EvidenceChartPanel evidence={metricsPayload.evidence} charts={metricsPayload.charts} t={t} />

      {(diagnostics.traceEvents.length > 0 || diagnostics.debugEvents.length > 0) && (
        <div className="grid gap-2">
          <TraceViewer events={diagnostics.traceEvents} t={t} />
          <DebugConsole events={diagnostics.debugEvents} t={t} />
        </div>
      )}

      {/* メトリクス表示 */}
      {metrics && <MetricsBar metrics={metrics} t={t} locale={locale} />}
    </div>
  )
}
