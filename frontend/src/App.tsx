import { ChevronDown, Download, Network, PlusCircle, Presentation, SendHorizontal, SlidersHorizontal } from 'lucide-react'
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent,
} from 'react'
import { ApprovalBanner } from './components/ApprovalBanner'
import { ArtifactTabs } from './components/ArtifactTabs'
import { AzureArchitectureModal, type ArchitectureSummary } from './components/AzureArchitectureModal'
import { BrochurePreview } from './components/BrochurePreview'
import { ConversationHistory } from './components/ConversationHistory'
import { EvaluationPanel } from './components/EvaluationPanel'
import { ImageGallery } from './components/ImageGallery'
import { InputForm } from './components/InputForm'
import { LanguageSwitcher } from './components/LanguageSwitcher'
import { ManagerApprovalPage } from './components/ManagerApprovalPage'
import { ManagerApprovalStatus } from './components/ManagerApprovalStatus'
import { MarkdownView } from './components/MarkdownView'
import { PdfUpload } from './components/PdfUpload'
import { PipelineStepper } from './components/PipelineStepper'
import { PlanVersionTabs } from './components/PlanVersionTabs'
import { RefineChat } from './components/RefineChat'
import { ReviewWorkbench } from './components/ReviewWorkbench'
import { SettingsPanel } from './components/SettingsPanel'
import { ThemeToggle } from './components/ThemeToggle'
import { VersionSelector } from './components/VersionSelector'
import { VideoPreview } from './components/VideoPreview'
import { VoiceInput } from './components/VoiceInput'
import { WorkflowAccordion } from './components/WorkflowAccordion'
import { useElapsedTime } from './hooks/useElapsedTime'
import { useI18n } from './hooks/useI18n'
import { useSSE } from './hooks/useSSE'
import { useTheme } from './hooks/useTheme'
import { isApprovalResponseText, shouldHidePlanDuringPostApprovalRevision } from './lib/approval-flow'
import { buildEvaluationQuery } from './lib/evaluation'
import { fetchCapabilities, isCapabilityAvailable } from './lib/capabilities'
import { exportAllAsJson, exportBrochureHtml, exportPlanMarkdown } from './lib/export'
import { buildPlanVersions } from './lib/plan-versions'
import { classifyVideoWorkflowStatus, extractVideoStatusMessage, extractVideoUrl } from './lib/video-status'
import { fetchArchitectureSummary, type ReviewCase } from './lib/workbench-client'
import type { PendingHandoffDocument } from './lib/workbench-handoff'


const AGENT_STEP_KEY: Record<string, string> = {
  'data-search-agent': 'step.data_search',
  'marketing-plan-agent': 'step.marketing_plan',
  'approval': 'step.approval',
  'regulation-check-agent': 'step.regulation',
  'plan-revision-agent': 'step.plan_revision',
  'brochure-gen-agent': 'step.brochure',
  'video-gen-agent': 'step.video',
}

function extractPlanMarkdown(snapshot: { textContents: Array<{ agent?: string; content?: string }> } | null): string {
  if (!snapshot) return ''
  return snapshot.textContents.findLast(c => c.agent === 'plan-revision-agent' && c.content)?.content
    || snapshot.textContents.findLast(c => c.agent === 'marketing-plan-agent' && c.content)?.content
    || ''
}

// 審査案件タイトルの上限（backend の title max_length=120 に合わせる）
const HANDOFF_TITLE_MAX_LENGTH = 120

function normalizeHandoffTitle(raw: string | null | undefined, fallback: string): string {
  const cleaned = (raw ?? '').replace(/[*_`]/g, '').replace(/\s+/g, ' ').trim()
  return (cleaned || fallback).slice(0, HANDOFF_TITLE_MAX_LENGTH)
}

function extractMarkdownTitle(markdown: string): string | null {
  return markdown.match(/^#\s+(.+?)\s*#*\s*$/m)?.[1] ?? null
}

const BROCHURE_BLOCK_SELECTOR = 'p, div, section, article, header, footer, main, aside, nav, address, li, dl, dt, dd, h1, h2, h3, h4, h5, h6, table, caption, ul, ol, blockquote, figure, figcaption, pre, details, summary'
const BROCHURE_VISUAL_SELECTOR = 'img, svg, picture, canvas, video'

function collapseInlineWhitespace(value: string | null | undefined): string {
  return (value ?? '').replace(/\s+/g, ' ').trim()
}

/**
 * ブローシャ HTML を審査用の読みやすいプレーンテキストへ変換する（DOMParser の文書は不活性でスクリプト・画像を実行/取得しない）。
 * 表のセルは「 | 」、行とブロック要素は改行で区切り、`<td>1</td><td>20% OFF</td>` が「120% OFF」へ連結されないようにする。
 */
function brochureHtmlToHandoff(html: string): { title: string | null; text: string; hasVisualContent: boolean } {
  const parsed = new DOMParser().parseFromString(html, 'text/html')
  parsed.querySelectorAll('script, style, noscript, template').forEach((node) => node.remove())
  const hasVisualContent = parsed.body.querySelector(BROCHURE_VISUAL_SELECTOR) !== null
  // SVG は図形を捨て、<text> の文字だけを 1 行ずつ残す（キャッチコピーを SVG で描くブローシャ向け）
  parsed.body.querySelectorAll('svg').forEach((svg) => {
    const svgText = Array.from(svg.querySelectorAll('text'))
      .map((node) => collapseInlineWhitespace(node.textContent))
      .filter(Boolean)
      .join('\n')
    svg.replaceWith(svgText ? `\n${svgText}\n` : '')
  })
  const title = collapseInlineWhitespace(parsed.querySelector('h1')?.textContent) || parsed.title.trim() || null
  parsed.body.querySelectorAll('br').forEach((node) => node.replaceWith('\n'))
  // 画像のみのリスト項目・表セルに区切り記号（"-" や "|"）だけが残って空判定をすり抜けないよう、実テキストがある場合だけ装飾する
  parsed.body.querySelectorAll('li').forEach((node) => {
    if (collapseInlineWhitespace(node.textContent)) node.prepend('- ')
  })
  parsed.body.querySelectorAll(BROCHURE_BLOCK_SELECTOR).forEach((node) => node.append('\n'))
  // 表は直前の文と連結しないよう改行で始め、入れ子の表は内側の行から確定させて外側のセルでは 1 セル 1 行に畳む
  parsed.body.querySelectorAll('table').forEach((table) => table.prepend('\n'))
  Array.from(parsed.body.querySelectorAll('tr')).reverse().forEach((row) => {
    const cells = Array.from(row.children)
      .filter((cell) => cell.localName === 'td' || cell.localName === 'th')
      .map((cell) => collapseInlineWhitespace(cell.textContent))
      .filter(Boolean)
    row.replaceWith(cells.length > 0 ? `${cells.join(' | ')}\n` : '')
  })
  const lines = (parsed.body.textContent ?? '')
    .split('\n')
    .map((line) => line.replace(/[ \t\u00a0]+/g, ' ').trim())
  const text = lines
    .filter((line, index) => line !== '' || (index > 0 && lines[index - 1] !== ''))
    .join('\n')
    .trim()
  return { title, text, hasVisualContent }
}

function App() {
  const {
    state,
    sendMessage,
    approve,
    reset,
    startNewConversation,
    restoreVersion,
    updateSettings,
    updateConversationSettings,
    restoreConversation,
    saveEvaluation,
  } = useSSE()
  const { theme, setTheme } = useTheme()
  const { locale, setLocale, t } = useI18n()
  const [managerPortalRequest] = useState(() => {
    const searchParams = new URLSearchParams(window.location.search)
    const hashParams = new URLSearchParams(window.location.hash.startsWith('#') ? window.location.hash.slice(1) : window.location.hash)
    const conversationId = searchParams.get('manager_conversation_id')?.trim() || ''
    const approvalToken = hashParams.get('manager_approval_token')?.trim() || ''
    return conversationId && approvalToken
      ? { conversationId, approvalToken }
      : null
  })
  const [initialWorkbenchDomain] = useState(() => {
    const searchParams = new URLSearchParams(window.location.search)
    return searchParams.get('domain')?.trim().toLowerCase() || undefined
  })
  const [focusMode] = useState(
    () => new URLSearchParams(window.location.search).get('focus')?.trim() === '1',
  )
  const [appMode, setAppMode] = useState<'pipeline' | 'workbench'>(() => {
    const searchParams = new URLSearchParams(window.location.search)
    if (searchParams.get('focus')?.trim() === '1' || searchParams.has('domain')) {
      return 'workbench'
    }
    // 日常の主業務は審査。制作（旅行サンプル）は ?mode=pipeline を明示した場合だけ初期表示する
    return searchParams.get('mode')?.trim().toLowerCase() === 'pipeline' ? 'pipeline' : 'workbench'
  })
  // 商談・管理モード: 業界切替・Pack Studio・PoC 評価・Azure 構成などの提案者向け導線。既定は日常業務向けの簡潔な UI
  const [presenterMode, setPresenterMode] = useState(() => {
    const searchParams = new URLSearchParams(window.location.search)
    return searchParams.get('presenter')?.trim() === '1' || searchParams.get('demo')?.trim() === '1'
  })
  const [workbenchMounted, setWorkbenchMounted] = useState(() => appMode === 'workbench')
  const switchAppMode = (nextMode: 'pipeline' | 'workbench') => {
    if (nextMode === 'workbench') setWorkbenchMounted(true)
    setAppMode(nextMode)
  }

  // 制作パイプライン → 正式審査ワークベンチへの原稿引き渡し（id で再送・重複消費を防ぐ）
  const handoffSeqRef = useRef(0)
  const [handoffDocument, setHandoffDocument] = useState<PendingHandoffDocument | null>(null)
  // ワークベンチが取り込み（審査）を終えるまでは次の引き渡しを受け付けない（制作画面へ戻っての二重送信を防ぐ）
  const handoffPending = handoffDocument !== null
  const handleSendToWorkbench = (title: string, documentText: string, sourceLabel: string) => {
    if (handoffDocument !== null) return
    handoffSeqRef.current += 1
    setHandoffDocument({
      id: handoffSeqRef.current,
      title,
      document: documentText,
      domainId: 'travel',
      sourceLabel,
    })
    switchAppMode('workbench')
  }
  const handleHandoffConsumed = useCallback((handoffId: number) => {
    setHandoffDocument((prev) => (prev && prev.id === handoffId ? null : prev))
  }, [])

  // 表示設定（言語・テーマ）は常時並べず、ヘッダーの小さな開閉パネルにまとめる
  const [displaySettingsOpen, setDisplaySettingsOpen] = useState(false)
  const displaySettingsRef = useRef<HTMLDivElement | null>(null)
  const displaySettingsButtonRef = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!displaySettingsOpen) return
    const handlePointerDown = (event: Event) => {
      if (event.target instanceof Node && displaySettingsRef.current?.contains(event.target)) return
      setDisplaySettingsOpen(false)
    }
    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [displaySettingsOpen])
  const handleDisplaySettingsKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Escape' || !displaySettingsOpen) return
    // 完了後の Esc リセット（window リスナー）まで伝播させない
    event.stopPropagation()
    setDisplaySettingsOpen(false)
    displaySettingsButtonRef.current?.focus()
  }

  // Azure 構成図モーダル: ?arch=open で初期表示（デモ・動画共有用）。構成サマリは初回表示時に 1 度だけ取得する
  const [architectureOpen, setArchitectureOpen] = useState(
    () => new URLSearchParams(window.location.search).get('arch')?.trim().toLowerCase() === 'open',
  )
  const [architectureSummary, setArchitectureSummary] = useState<ArchitectureSummary | null>(null)
  const [activeWorkbenchCase, setActiveWorkbenchCase] = useState<ReviewCase | null>(null)
  const architectureSummaryRequestRef = useRef<Promise<void> | null>(null)
  const openArchitecture = useCallback(() => setArchitectureOpen(true), [])
  const closeArchitecture = useCallback(() => setArchitectureOpen(false), [])

  useEffect(() => {
    if (!architectureOpen || managerPortalRequest || architectureSummaryRequestRef.current) return
    architectureSummaryRequestRef.current = fetchArchitectureSummary().then((summary) => {
      setArchitectureSummary(summary)
      // 取得できなかった場合は次回表示時に再試行する
      if (!summary) architectureSummaryRequestRef.current = null
    })
  }, [architectureOpen, managerPortalRequest])

  // SPA のビュー切替・言語切替に合わせてタブタイトルを更新する (WCAG 2.4.2)
  useEffect(() => {
    const viewTitle = managerPortalRequest
      ? t('approval.manager.portal.title')
      : appMode === 'workbench'
        ? t('mode.workbench')
        : t('mode.pipeline')
    document.title = `${viewTitle} | ${t('app.unified_title')}`
  }, [appMode, locale, managerPortalRequest, t])

  // URL ハッシュ（承認ポータルの token を保持）を書き換えずにメイン領域へフォーカスを移す
  const handleSkipToMain = (event: MouseEvent<HTMLAnchorElement>) => {
    const target = document.getElementById('main-content')
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  // 音声入力テキスト — InputForm に挿入して確認後に送信
  const [voiceDraft, setVoiceDraft] = useState({ id: 0, text: '' })
  const [capabilities, setCapabilities] = useState<Awaited<ReturnType<typeof fetchCapabilities>>>(null)
  const [revisionInProgress, setRevisionInProgress] = useState(false)
  const [pendingPreviewSelection, setPendingPreviewSelection] = useState<{
    pendingVersion: number
    committedVersion: number | null
  } | null>(null)
  const [draftSourceConversationId, setDraftSourceConversationId] = useState<string | null>(null)

  // Esc キーでリセット: 制作画面で完了済みの会話だけが対象。
  // ワークベンチ表示中・他の要素が Esc を処理済み・表示設定やモーダルを開いている間は会話を消さない
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (appMode !== 'pipeline' || displaySettingsOpen) return
      if (document.querySelector('dialog[open]')) return
      if (state.status === 'completed') reset()
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [appMode, displaySettingsOpen, state.status, reset])

  useEffect(() => {
    let active = true
    fetchCapabilities().then((snapshot) => {
      if (active) {
        setCapabilities(snapshot)
      }
    })
    return () => {
      active = false
    }
  }, [])

  const isRunning = state.status === 'running'
  const isCompleted = state.status === 'completed'
  const elapsed = useElapsedTime(isRunning, state.agentProgress?.step ?? 0)
  const selectedPendingPreviewVersion = state.pendingVersion
    && pendingPreviewSelection?.pendingVersion === state.pendingVersion.version
    ? pendingPreviewSelection.committedVersion
    : null
  const previewSnapshot = selectedPendingPreviewVersion && state.pendingVersion
    ? state.versions[selectedPendingPreviewVersion - 1] ?? null
    : null
  const isViewingCommittedPreview = Boolean(previewSnapshot)
  const previewVersionNumber = isViewingCommittedPreview
    ? selectedPendingPreviewVersion
    : (state.pendingVersion?.version ?? state.currentVersion)
  const previewTextContents = previewSnapshot
    ? previewSnapshot.textContents
    : state.pendingVersion
      ? state.textContents.slice(state.pendingVersion.textOffset)
      : state.textContents
  const previewImages = previewSnapshot
    ? previewSnapshot.images
    : state.pendingVersion
      ? state.images.slice(state.pendingVersion.imageOffset)
      : state.images
  const previewVideoContents = previewSnapshot && selectedPendingPreviewVersion
    ? (() => {
        const previousTextOffset = selectedPendingPreviewVersion > 1
          ? state.versions[selectedPendingPreviewVersion - 2]?.textContents.length ?? 0
          : 0
        return previewSnapshot.textContents.slice(previousTextOffset)
      })()
    : state.pendingVersion
      ? state.textContents.slice(state.pendingVersion.textOffset)
      : state.currentVersion > 0
        ? (() => {
            const previousTextOffset = state.currentVersion > 1
              ? state.versions[state.currentVersion - 2]?.textContents.length ?? 0
              : 0
            const currentSnapshotForPreview = state.versions[state.currentVersion - 1]
            return currentSnapshotForPreview
              ? currentSnapshotForPreview.textContents.slice(previousTextOffset)
              : previewTextContents
          })()
        : previewTextContents
  // stepperVideoContents は **現在のラウンド** に属する text 出力だけを対象にすることで、
  // refine round (status='approval' or 'running' なのに pendingVersion=null) で
  // 過去 round の動画 URL を参照して PipelineStepper が「動画生成 ✓ 完了」を
  // 誤表示するバグを防ぐ (rubber-duck 監査 2026-05-02)。
  //
  // ルール:
  //   1. pendingVersion がある → そのオフセット以降の textContents
  //   2. pipeline が approval/running 状態 (= 新ラウンド中で artifact 未生成) → 空
  //   3. それ以外 (= 完了済 or 単一ラウンド進行中) →
  //        versions[最終].textContents を使う (確定版動画を表示)
  //        ただし versions が空なら state.textContents
  const stepperVideoContents = state.pendingVersion
    ? state.textContents.slice(state.pendingVersion.textOffset)
    : (state.status === 'approval' || state.status === 'running') && state.versions.length > 0
      ? []
      : state.versions.length > 0
        ? (() => {
            const latestVersion = state.versions.length
            const previousTextOffset = latestVersion > 1
              ? state.versions[latestVersion - 2]?.textContents.length ?? 0
              : 0
            return state.versions[latestVersion - 1].textContents.slice(previousTextOffset)
          })()
        : state.textContents
  const workflowTextContents = previewSnapshot
    ? previewSnapshot.textContents
    : state.textContents
  const workflowImages = previewSnapshot
    ? previewSnapshot.images
    : state.images
  const workflowToolEvents = previewSnapshot
    ? previewSnapshot.toolEvents
    : state.toolEvents
  const workflowMetrics = previewSnapshot
    ? previewSnapshot.metrics
    : state.metrics
  const workflowAgentProgress = previewSnapshot ? null : state.agentProgress
  const workflowError = previewSnapshot ? null : state.error
  const planContent = previewTextContents.findLast(c => c.agent === 'marketing-plan-agent')
  const revisionContent = previewTextContents.findLast(c => c.agent === 'plan-revision-agent')
  const planVersions = buildPlanVersions(previewTextContents)
  const [selectedPlanVersionIndexes, setSelectedPlanVersionIndexes] = useState<Record<string, number>>({})
  const statusLabel = t(`status.${state.status}`)
  const pendingPlanLabel = state.pendingVersion
    ? t('version.generating').replace('{n}', String(state.pendingVersion.version))
    : state.status === 'approval'
    ? t('status.approval')
    : state.agentProgress?.agent === 'plan-revision-agent'
      ? t('step.plan_revision')
      : t('step.regulation')
  const planVersionScope = `${state.conversationId ?? 'draft'}:${previewVersionNumber || 'draft'}`
  const defaultPlanVersionIndex = Math.max(planVersions.length - 1, 0)
  const activePlanVersionIndex = Math.min(
    selectedPlanVersionIndexes[planVersionScope] ?? defaultPlanVersionIndex,
    defaultPlanVersionIndex,
  )
  const activePlanVersion = planVersions[activePlanVersionIndex]
  const currentSnapshot = state.currentVersion > 0
    ? state.versions[state.currentVersion - 1]
    : null
  const previousApprovalPlan = extractPlanMarkdown(currentSnapshot)
  const hasRegulationStageStarted = state.agentProgress?.agent === 'regulation-check-agent'
    || state.agentProgress?.agent === 'plan-revision-agent'
    || previewTextContents.some(c => c.agent === 'regulation-check-agent')
  const shouldHidePlan = shouldHidePlanDuringPostApprovalRevision({
    status: state.status,
    hasApprovalRequest: Boolean(state.approvalRequest),
    hasRevisionContent: Boolean(revisionContent?.content),
    hasRegulationStageStarted,
  })
  const displayedPlan = shouldHidePlan
    ? ''
    : revisionContent?.content
    || activePlanVersion?.content
    || state.approvalRequest?.plan_markdown
    || planContent?.content
    || ''
  const evaluationVersion = displayedPlan
    ? (isViewingCommittedPreview
        ? selectedPendingPreviewVersion ?? undefined
        : !state.pendingVersion
          ? (state.currentVersion || 1)
          : undefined)
    : undefined
  const evaluationQuery = buildEvaluationQuery(state.userMessages, evaluationVersion)
  const evaluationSnapshot = evaluationVersion
    ? state.versions[evaluationVersion - 1] ?? null
    : null
  const latestCommittedVersion = evaluationVersion ? Math.max(state.versions.length, evaluationVersion) : state.versions.length
  const showEvaluationPanel = Boolean(displayedPlan && (isViewingCommittedPreview || !state.pendingVersion))
  const showDraftPlanTabs = !revisionContent && planVersions.length > 1
  const showRevisionNotice = revisionInProgress && state.status === 'running'
  const previewHtml = previewTextContents.findLast(c => c.content_type === 'html')?.content || ''
  const previewVideoUrl = extractVideoUrl(previewVideoContents)
  const previewVideoStatus = extractVideoStatusMessage(previewVideoContents)
  const videoWorkflowStatus = classifyVideoWorkflowStatus(stepperVideoContents, state.backgroundUpdatesPending)
  const previewBackgroundPending = state.backgroundUpdatesPending
    && !state.pendingVersion
    && previewVersionNumber === state.versions.length
  const isManagerApproval = state.approvalRequest?.approval_scope === 'manager'
  const showManagerApprovalPhase = state.hasManagerApprovalPhase
  const isManagerApprovalStepActive = state.status === 'approval' && isManagerApproval
  const modelRouterAvailable = isCapabilityAvailable(capabilities, 'model_router') ?? undefined
  const gpt55Available = isCapabilityAvailable(capabilities, 'gpt_55') ?? undefined
  const workIqAvailable = isCapabilityAvailable(capabilities, 'work_iq') ?? undefined
  const voiceLiveAvailable = isCapabilityAvailable(capabilities, 'voice_live') ?? undefined
  const voiceTalkToStartAvailable = isCapabilityAvailable(capabilities, 'voice_talk_to_start') ?? undefined
  const shouldPollConversationUpdates = Boolean(state.conversationId)
    && (state.managerApprovalPolling || state.backgroundUpdatesPending)
  // 評価タブと JSON 一括出力は、商談・管理モードか評価記録が既にある場合だけ出す
  const hasRecordedEvaluation = state.versions.some((version) => version.evaluations.length > 0)
  const showEvaluationTools = presenterMode || hasRecordedEvaluation
  const handleSendPlanToWorkbench = () => {
    handleSendToWorkbench(
      normalizeHandoffTitle(extractMarkdownTitle(displayedPlan), t('pipeline.handoff.default_plan_title')),
      displayedPlan,
      t('pipeline.handoff.source_plan'),
    )
  }
  // 抽出に失敗したブローシャ HTML（同じ HTML を表示している間だけ警告を出す）
  const [brochureExtractionFailedHtml, setBrochureExtractionFailedHtml] = useState<string | null>(null)
  const brochureExtractionFailed = Boolean(previewHtml) && brochureExtractionFailedHtml === previewHtml
  const handleSendBrochureToWorkbench = () => {
    if (handoffPending) return
    const { title, text, hasVisualContent } = brochureHtmlToHandoff(previewHtml)
    if (!text) {
      // 画像だけのブローシャを空の原稿として審査へ回さない
      setBrochureExtractionFailedHtml(previewHtml)
      return
    }
    setBrochureExtractionFailedHtml(null)
    handleSendToWorkbench(
      normalizeHandoffTitle(title, t('pipeline.handoff.default_brochure_title')),
      text,
      t(hasVisualContent ? 'pipeline.handoff.source_brochure_visual' : 'pipeline.handoff.source_brochure'),
    )
  }
  const hasActiveConversation = state.status !== 'idle'
    || Boolean(state.conversationId)
    || state.userMessages.length > 0
    || state.versions.length > 0
  const workIqLocked = hasActiveConversation
  const requiresNewConversationConfirmation = state.status === 'running'
    || state.status === 'approval'
    || state.managerApprovalPolling
    || state.backgroundUpdatesPending

  useEffect(() => {
    if (managerPortalRequest) return
    if (!shouldPollConversationUpdates || !state.conversationId) return

    const intervalId = window.setInterval(() => {
      void restoreConversation(state.conversationId || '', { passive: true })
    }, 5000)

    return () => window.clearInterval(intervalId)
  }, [managerPortalRequest, restoreConversation, shouldPollConversationUpdates, state.conversationId])

  const pendingVersionNotice = state.pendingVersion ? (
    <div className="mb-3 rounded-2xl border border-[var(--accent)]/20 bg-[var(--accent-soft)] px-4 py-3 text-sm text-[var(--accent-strong)]">
      <div className="flex items-center gap-2 font-medium">
        <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-[var(--accent)]" />
        {isViewingCommittedPreview
          ? t('preview.pending.viewing_previous')
            .replace('{current}', String(selectedPendingPreviewVersion))
            .replace('{pending}', String(state.pendingVersion.version))
          : t('version.generating').replace('{n}', String(state.pendingVersion.version))}
      </div>
      <p className="mt-1 text-xs leading-5 text-[var(--text-secondary)]">
        {isViewingCommittedPreview
          ? t('preview.pending.return_live').replace('{n}', String(state.pendingVersion.version))
          : t('preview.pending.subtitle')}
      </p>
      {state.versions.length > 0 && (
        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
          {t('preview.pending.previous').replace('{n}', String(state.versions.length))}
        </p>
      )}
    </div>
  ) : null
  const handleSendMessage = (message: string, options?: Parameters<typeof sendMessage>[1]) => {
    setRevisionInProgress(false)
    setPendingPreviewSelection(null)
    void sendMessage(message, {
      ...options,
      conversationId: state.conversationId ?? draftSourceConversationId ?? undefined,
    })
  }
  const handleReset = () => {
    setRevisionInProgress(false)
    setPendingPreviewSelection(null)
    setSelectedPlanVersionIndexes({})
    setDraftSourceConversationId(null)
    setVoiceDraft(prev => ({ id: prev.id + 1, text: '' }))
    reset()
  }
  const handleStartNewConversation = () => {
    if (requiresNewConversationConfirmation && !window.confirm(t('action.new_conversation.confirm'))) {
      return
    }
    setRevisionInProgress(false)
    setPendingPreviewSelection(null)
    setSelectedPlanVersionIndexes({})
    setDraftSourceConversationId(null)
    setVoiceDraft(prev => ({ id: prev.id + 1, text: '' }))
    startNewConversation()
  }
  const handleRestoreConversation = (conversationId: string) => {
    setRevisionInProgress(false)
    setPendingPreviewSelection(null)
    setDraftSourceConversationId(null)
    void restoreConversation(conversationId)
  }
  const handleApproval = (response: string) => {
    const trimmed = response.trim()
    setRevisionInProgress(!isApprovalResponseText(trimmed))
    setPendingPreviewSelection(null)
    void approve(trimmed)
  }
  const handleVersionChange = (version: number) => {
    if (state.pendingVersion) {
      setPendingPreviewSelection({
        pendingVersion: state.pendingVersion.version,
        committedVersion: version,
      })
      return
    }

    setPendingPreviewSelection(null)
    restoreVersion(version)
  }
  const handleSelectPendingVersion = () => {
    if (!state.pendingVersion) return
    setPendingPreviewSelection({
      pendingVersion: state.pendingVersion.version,
      committedVersion: null,
    })
  }

  if (managerPortalRequest) {
    return (
      <div className="min-h-screen bg-[var(--app-bg)] text-[var(--text-primary)]">
        <a
          href="#main-content"
          onClick={handleSkipToMain}
          className="visually-hidden fixed left-4 top-3 z-50 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] shadow-lg"
        >
          {t('a11y.skip_to_main')}
        </a>
        <div className="mx-auto flex min-h-screen max-w-[1120px] flex-col px-4 py-4 sm:px-6 lg:px-8">
          <header className="relative z-20 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-6 py-3 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur">
            <div className="flex items-center justify-between gap-4">
              <div className="flex items-center gap-3">
                <h1 className="text-lg font-semibold tracking-tight">{t('approval.manager.portal.title')}</h1>
              </div>
              <div className="flex items-center gap-2">
                <LanguageSwitcher locale={locale} onChange={setLocale} t={t} />
                <ThemeToggle theme={theme} onChange={setTheme} t={t} />
              </div>
            </div>
          </header>
          <main id="main-content" tabIndex={-1} className="mt-4 flex-1 focus:outline-none">
            <ManagerApprovalPage
              conversationId={managerPortalRequest.conversationId}
              approvalToken={managerPortalRequest.approvalToken}
              t={t}
            />
          </main>
        </div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-[var(--app-bg)] text-[var(--text-primary)]">
      <a
        href="#main-content"
        onClick={handleSkipToMain}
        className="visually-hidden fixed left-4 top-3 z-50 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] shadow-lg"
      >
        {t('a11y.skip_to_main')}
      </a>
      <div className="mx-auto flex min-h-screen max-w-[1600px] flex-col px-4 py-4 sm:px-6 lg:px-8">
      <header className="relative z-20 rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] px-4 py-3 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur sm:rounded-full sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-lg font-semibold tracking-tight">
              {t('app.unified_title')}
            </h1>
            {!focusMode && (
              <nav
                aria-label={t('mode.nav_label')}
                className="inline-flex items-center rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] p-0.5 text-xs"
              >
                <button
                  type="button"
                  onClick={() => switchAppMode('workbench')}
                  aria-current={appMode === 'workbench' ? 'page' : undefined}
                  className={`rounded-full px-3 py-1 font-semibold transition ${
                    appMode === 'workbench'
                      ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {t('mode.workbench')}
                </button>
                <button
                  type="button"
                  onClick={() => switchAppMode('pipeline')}
                  aria-current={appMode === 'pipeline' ? 'page' : undefined}
                  className={`rounded-full px-3 py-1 font-semibold transition ${
                    appMode === 'pipeline'
                      ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {t('mode.pipeline')}
                </button>
              </nav>
            )}
            {appMode === 'pipeline' && (
              <span className="rounded-full bg-[var(--accent-soft)] px-2.5 py-0.5 text-[10px] font-medium text-[var(--accent-strong)]">
                {statusLabel}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {appMode === 'pipeline' && hasActiveConversation && (
              <button
                type="button"
                onClick={handleStartNewConversation}
                className="inline-flex items-center gap-2 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]"
              >
                <PlusCircle className="h-4 w-4" />
                <span>{t('action.new_conversation')}</span>
              </button>
            )}
            <button
              type="button"
              aria-pressed={presenterMode}
              onClick={() => setPresenterMode((prev) => !prev)}
              title={t('app.presenter.toggle_hint')}
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-2 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] ${
                presenterMode
                  ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                  : 'border-[var(--panel-border)] bg-[var(--panel-bg)] text-[var(--text-secondary)] hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]'
              }`}
            >
              <Presentation className="h-4 w-4" aria-hidden="true" />
              <span>{t('app.presenter.toggle')}</span>
            </button>
            {presenterMode && (
              <button
                type="button"
                aria-haspopup="dialog"
                onClick={openArchitecture}
                title={t('app.architecture.open_hint')}
                className="inline-flex items-center gap-2 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]"
              >
                <Network className="h-4 w-4" aria-hidden="true" />
                <span>{t('app.architecture.open')}</span>
              </button>
            )}
            <div
              ref={displaySettingsRef}
              className="relative"
              onKeyDown={handleDisplaySettingsKeyDown}
              onBlur={(e) => {
                // Tab 等でフォーカスが表示設定の外へ出たらポップオーバーを閉じる
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDisplaySettingsOpen(false)
              }}
            >
              <button
                ref={displaySettingsButtonRef}
                type="button"
                aria-expanded={displaySettingsOpen}
                aria-controls="display-settings-panel"
                onClick={() => setDisplaySettingsOpen((prev) => !prev)}
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
              >
                <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />
                <span>{t('app.display_settings')}</span>
                <ChevronDown
                  className={`h-3.5 w-3.5 transition-transform ${displaySettingsOpen ? 'rotate-180' : ''}`}
                  aria-hidden="true"
                />
              </button>
              {displaySettingsOpen && (
                <div
                  id="display-settings-panel"
                  role="group"
                  aria-label={t('app.display_settings')}
                  className="absolute right-0 top-full z-30 mt-2 flex w-max flex-col items-stretch gap-2 rounded-[20px] border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3 shadow-[0_18px_45px_rgba(15,23,42,0.16)] backdrop-blur"
                >
                  <LanguageSwitcher locale={locale} onChange={setLocale} t={t} />
                  <ThemeToggle theme={theme} onChange={setTheme} t={t} />
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      <main id="main-content" tabIndex={-1} className="mt-4 flex flex-1 flex-col focus:outline-none">
      {workbenchMounted && (
        <div className={appMode === 'workbench' ? 'flex flex-1 flex-col' : 'hidden'}>
          <ReviewWorkbench
            initialDomainId={initialWorkbenchDomain}
            active={appMode === 'workbench'}
            t={t}
            onActiveCaseChange={setActiveWorkbenchCase}
            onOpenArchitecture={openArchitecture}
            presenterMode={presenterMode}
            handoffDocument={handoffDocument}
            onHandoffConsumed={handleHandoffConsumed}
          />
        </div>
      )}
      <div className={appMode === 'pipeline' ? 'grid flex-1 gap-4 xl:grid-cols-[minmax(0,1.08fr)_minmax(360px,0.92fr)]' : 'hidden'}>
        <section className="flex min-h-[0] flex-col rounded-[28px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_18px_55px_rgba(15,23,42,0.06)] backdrop-blur">
          <div className="border-b border-[var(--panel-border)] px-5 py-4">
            <h2 className="text-sm font-semibold uppercase tracking-[0.2em] text-[var(--text-muted)]">{t('panel.workflow')}</h2>
          </div>

          {/* 会話履歴（インラインパネル） */}
          <div className="px-5 pt-3">
            <ConversationHistory onSelect={handleRestoreConversation} t={t} locale={locale} />
          </div>

          <div className="min-h-[0] flex-1 overflow-y-auto px-5 py-5 space-y-5">
            {/* ユーザーメッセージの会話表示 */}
            {state.userMessages.length > 0 && (
              <div className="space-y-3">
                {state.userMessages.map((msg, i) => (
                  <div key={i} className="flex justify-end">
                    <div className="max-w-[85%] rounded-[20px] rounded-br-md bg-[var(--user-bubble-bg)] px-4 py-3 text-sm text-[var(--user-bubble-text)] shadow-sm">
                      <p className="whitespace-pre-wrap">{msg}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {state.status !== 'idle' && (
              <>
                <PipelineStepper
                  progress={state.agentProgress}
                  t={t}
                  showManagerApprovalPhase={showManagerApprovalPhase}
                  managerApprovalActive={isManagerApprovalStepActive}
                  videoStatus={videoWorkflowStatus}
                />
                {isRunning && (
                  <p className="mt-1 text-xs text-[var(--text-muted)]">
                    {elapsed}s
                    {state.agentProgress && state.agentProgress.agent !== 'approval' && ` · ${t(AGENT_STEP_KEY[state.agentProgress.agent] || '')}`}
                    {state.agentProgress?.agent === 'approval' && ` · ${t('status.approval')}`}
                  </p>
                )}
              </>
            )}

            {/* 処理中のローディング表示 */}
            {isRunning && !state.agentProgress && (
              <div className="flex items-center gap-3 rounded-[20px] border border-[var(--panel-border)] bg-[var(--panel-strong)] px-5 py-4">
                <div className="h-5 w-5 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
                <span className="text-sm text-[var(--text-secondary)]">{t('status.running')}</span>
              </div>
            )}

            {previewSnapshot && selectedPendingPreviewVersion && (
              <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-4 py-3 text-sm text-[var(--text-secondary)]">
                {t('preview.pending.viewing_previous')
                  .replace('{current}', String(selectedPendingPreviewVersion))
                  .replace('{pending}', String(state.pendingVersion?.version ?? ''))}
              </div>
            )}

            <WorkflowAccordion
              agentProgress={workflowAgentProgress}
              textContents={workflowTextContents}
              images={workflowImages}
              toolEvents={workflowToolEvents}
              metrics={workflowMetrics}
              error={workflowError}
              onRetry={handleReset}
              t={t}
              locale={locale}
              conversationKey={state.conversationId ?? 'draft'}
              pipelineStatus={state.status}
            />
          </div>

          {/* 承認バナー（スクロール領域内、スティッキー） */}
          {state.status === 'approval' && state.approvalRequest && (
            <div className="px-5 pb-3">
              {isManagerApproval
                ? <ManagerApprovalStatus request={state.approvalRequest} t={t} />
                : (
                    <ApprovalBanner
                      request={state.approvalRequest}
                      previousPlanMarkdown={previousApprovalPlan}
                      onApprove={handleApproval}
                      t={t}
                    />
                  )}
            </div>
          )}

          <div className="border-t border-[var(--panel-border)] px-5 py-4">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-[var(--text-primary)]">{t('panel.composer')}</h3>
                <p className="mt-1 text-xs text-[var(--text-muted)]">{t('panel.composer.subtitle')}</p>
              </div>
            </div>
            <SettingsPanel
              settings={state.settings}
              conversationSettings={state.conversationSettings}
              workIqStatus={state.workIq.status}
              modelRouterAvailable={modelRouterAvailable}
              gpt55Available={gpt55Available}
              workIqAvailable={workIqAvailable}
              onChange={updateSettings}
              onConversationSettingsChange={updateConversationSettings}
              workIqLocked={workIqLocked}
              t={t}
            />
            {state.status === 'approval' ? (
              <div className="rounded-[20px] border border-[var(--warning-border)] bg-[var(--warning-surface)] px-4 py-3 text-sm text-[var(--warning-text)]">
                {isManagerApproval
                  ? t('approval.manager.awaiting_action').replace('{email}', state.approvalRequest?.manager_email || 'manager')
                  : t('approval.awaiting_action')}
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                <div className="flex-1">
                  {state.status === 'completed' ? (
                    <RefineChat
                      onSubmit={(msg) => handleSendMessage(msg, {
                        refineContext: {
                          source: 'post_completion',
                          artifactVersion: latestCommittedVersion,
                        },
                      })}
                      disabled={isRunning}
                      placeholder={t('refine.placeholder')}
                      sendLabel={t('input.send')}
                      label={t('refine.label')}
                    />
                  ) : (
                    <InputForm
                      key={voiceDraft.id}
                      onSubmit={(msg) => { handleSendMessage(msg); setVoiceDraft(prev => ({ ...prev, text: '' })) }}
                      disabled={isRunning}
                      placeholder={t('input.placeholder')}
                      sendLabel={t('input.send')}
                      label={t('input.label')}
                      initialValue={voiceDraft.text}
                      t={t}
                    />
                  )}
                </div>
                <div className="flex flex-col gap-2 rounded-[22px] border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3 sm:flex-row sm:items-start sm:justify-between">
                  <span className="text-xs font-semibold uppercase tracking-[0.16em] text-[var(--text-muted)]">
                    {t('input.tools.label')}
                  </span>
                  <div className="flex flex-1 flex-wrap items-start gap-3 sm:justify-end">
                    <VoiceInput
                      onTranscript={(text) => setVoiceDraft(prev => ({ id: prev.id + 1, text }))}
                      disabled={isRunning}
                      voiceLiveAvailable={voiceLiveAvailable}
                      voiceTalkToStartAvailable={voiceTalkToStartAvailable}
                      t={t}
                    />
                    <PdfUpload
                      disabled={isRunning}
                      conversationId={state.conversationId ?? draftSourceConversationId}
                      onConversationId={setDraftSourceConversationId}
                      t={t}
                    />
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>

        <section className="flex min-h-[0] flex-col rounded-[28px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_18px_55px_rgba(15,23,42,0.06)] backdrop-blur">
          <div className="border-b border-[var(--panel-border)] px-5 py-4">
            <h2 className="text-sm font-semibold uppercase tracking-[0.2em] text-[var(--text-muted)]">{t('panel.preview')}</h2>
          </div>

          <div className="min-h-[0] flex-1 overflow-y-auto px-5 py-5">
          {state.status === 'idle' ? (
            <div className="flex h-full min-h-80 items-center justify-center rounded-[24px] border border-dashed border-[var(--panel-border)] bg-[var(--panel-strong)] px-8 py-12">
              <div className="max-w-sm text-center">
                <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--accent-soft)]">
                  <div className="h-3 w-3 animate-pulse rounded-full bg-[var(--accent)]" />
                </div>
                <h3 className="text-xl font-semibold tracking-tight">{t('preview.empty.title')}</h3>
                <p className="mt-2 text-sm leading-6 text-[var(--text-secondary)]">{t('preview.empty.subtitle')}</p>
              </div>
            </div>
          ) : (
            <>
            {(state.versions.length > 1 || state.pendingVersion) && (
              <div className="mb-3 flex items-center justify-center">
                <VersionSelector
                  versions={state.versions.map((_, i) => i + 1)}
                  current={selectedPendingPreviewVersion ?? state.currentVersion}
                  onChange={handleVersionChange}
                  t={t}
                  pendingVersion={state.pendingVersion?.version}
                  viewingPending={Boolean(state.pendingVersion) && !selectedPendingPreviewVersion}
                  onSelectPending={handleSelectPendingVersion}
                />
              </div>
            )}
            <ArtifactTabs tabs={[
              {
                key: 'plan',
                label: t('tab.plan'),
                content: displayedPlan ? (
                  <>
                    {pendingVersionNotice}
                    {showRevisionNotice && (
                      <div className="mb-3 rounded-2xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-100">
                        {t('approval.revision_running')}
                      </div>
                    )}
                    {showDraftPlanTabs && (
                      <PlanVersionTabs
                        versions={planVersions}
                        activeIndex={activePlanVersionIndex}
                        onChangeIndex={(index) => {
                          setSelectedPlanVersionIndexes(prev => ({
                            ...prev,
                            [planVersionScope]: index,
                          }))
                        }}
                      />
                    )}
                    <MarkdownView content={displayedPlan} />
                    {!state.pendingVersion && (
                      <div className="mt-4 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={handleSendPlanToWorkbench}
                            disabled={handoffPending}
                            aria-describedby="pipeline-handoff-hint"
                            className="inline-flex items-center gap-2 rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-ink)] shadow-sm transition hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-60"
                          >
                            <SendHorizontal className="h-4 w-4" aria-hidden="true" />
                            {handoffPending ? t('pipeline.handoff.pending') : t('pipeline.handoff.button')}
                          </button>
                          <button
                            type="button"
                            onClick={() => exportPlanMarkdown(state.textContents)}
                            className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] px-4 py-2 text-sm text-[var(--text-secondary)] hover:bg-[var(--accent-soft)] transition-colors"
                          >
                            <Download className="h-3.5 w-3.5" /> {t('export.plan')}
                          </button>
                        </div>
                        <p id="pipeline-handoff-hint" className="text-xs leading-5 text-[var(--text-muted)]">
                          {t('pipeline.handoff.hint')}
                        </p>
                      </div>
                    )}
                  </>
                ) : (
                  <>
                    {pendingVersionNotice}
                    <div className="flex flex-col items-center justify-center py-12 text-[var(--text-muted)]">
                      <div className="mb-3 h-6 w-6 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
                      <p className="text-sm">{pendingPlanLabel}…</p>
                      {shouldHidePlan ? (
                        <p className="mt-2 max-w-sm text-center text-xs leading-5 text-[var(--text-muted)]">
                          {t('plan.awaiting_revision')}
                        </p>
                      ) : state.pendingVersion ? (
                        <p className="mt-2 max-w-sm text-center text-xs leading-5 text-[var(--text-muted)]">
                          {t('preview.pending.waiting').replace('{n}', String(state.pendingVersion.version))}
                        </p>
                      ) : null}
                    </div>
                  </>
                ),
              },
              {
                key: 'evaluation',
                label: t('tab.evaluation'),
                content: !showEvaluationTools ? null : showEvaluationPanel ? (
                  <>
                    {pendingVersionNotice}
                    <EvaluationPanel
                      query={evaluationQuery}
                      response={displayedPlan}
                      html={previewHtml}
                      conversationId={state.conversationId}
                      artifactVersion={evaluationVersion}
                      versions={state.versions}
                      evaluations={evaluationSnapshot?.evaluations ?? currentSnapshot?.evaluations ?? []}
                      isLatestVersion={Boolean(evaluationVersion) && evaluationVersion === latestCommittedVersion}
                      useDelegatedAuth={state.workIq.workIqEnabled}
                      onEvaluationRecorded={saveEvaluation}
                      t={t}
                      onRefine={state.status !== 'approval'
                        ? (feedback, artifactVersion) => {
                            handleSendMessage(feedback, {
                              refineContext: {
                                source: 'evaluation',
                                artifactVersion,
                              },
                            })
                          }
                        : undefined}
                    />
                  </>
                ) : (
                  <div className="rounded-[24px] border border-dashed border-[var(--panel-border)] bg-[var(--panel-strong)] px-6 py-10 text-center">
                    <p className="text-sm font-medium text-[var(--text-primary)]">{t('tab.evaluation')}</p>
                    <p className="mt-2 text-sm text-[var(--text-secondary)]">
                      {state.pendingVersion
                        ? t('eval.pending.latest_only')
                        : t('eval.empty')}
                    </p>
                  </div>
                ),
              },
              { key: 'brochure', label: t('tab.brochure'), content: (
                <>
                  <BrochurePreview contents={previewTextContents} t={t} />
                  {previewHtml && !state.pendingVersion && (
                    <div className="mt-3 space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={handleSendBrochureToWorkbench}
                          disabled={handoffPending}
                          aria-describedby="pipeline-brochure-handoff-hint"
                          className="inline-flex items-center gap-2 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-4 py-2 text-sm font-semibold text-[var(--accent-strong)] transition hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          <SendHorizontal className="h-4 w-4" aria-hidden="true" />
                          {handoffPending ? t('pipeline.handoff.pending') : t('pipeline.handoff.brochure_button')}
                        </button>
                        <p id="pipeline-brochure-handoff-hint" className="text-xs leading-5 text-[var(--text-muted)]">
                          {t('pipeline.handoff.hint')}
                        </p>
                      </div>
                      {brochureExtractionFailed && (
                        <p
                          role="alert"
                          className="rounded-2xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-100"
                        >
                          {t('pipeline.handoff.brochure_empty')}
                        </p>
                      )}
                    </div>
                  )}
                </>
              ) },
              { key: 'images', label: t('tab.images'), content: <ImageGallery images={previewImages} t={t} /> },
              { key: 'video', label: t('tab.video') || '動画', content: (
                <VideoPreview
                  videoUrl={previewVideoUrl}
                  statusMessage={previewVideoStatus}
                  backgroundPending={previewBackgroundPending}
                  t={t}
                />
              )},
            ]} t={t} activeAgent={state.agentProgress?.agent} />

            {isCompleted && (
              <>
              <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--panel-border)] pt-4">
                <div className="ml-auto flex gap-2">
                <button
                  onClick={() => exportPlanMarkdown(state.textContents)}
                  className="rounded-full border border-[var(--panel-border)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)]"
                >
                  {t('export.plan')}
                </button>
                <button
                  onClick={() => exportBrochureHtml(state.textContents)}
                  className="rounded-full border border-[var(--panel-border)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)]"
                >
                  {t('export.brochure')}
                </button>
                {showEvaluationTools && (
                  <button
                    onClick={() => exportAllAsJson(state.textContents, state.images, state.conversationId)}
                    className="rounded-full border border-[var(--panel-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent-strong)] transition-colors hover:opacity-90"
                  >
                    {t('export.bundle')}
                  </button>
                )}
                </div>
              </div>
              </>
            )}
            </>
          )}
          </div>
        </section>
      </div>
      </main>
      </div>
      <AzureArchitectureModal
        open={architectureOpen}
        onClose={closeArchitecture}
        appMode={appMode}
        activeCase={appMode === 'workbench' ? activeWorkbenchCase : null}
        architectureSummary={architectureSummary}
        locale={locale}
      />
    </div>
  )
}

export default App
