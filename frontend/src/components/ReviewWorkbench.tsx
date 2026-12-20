import {
  AlertTriangle,
  BadgeCheck,
  BarChart3,
  Briefcase,
  Calculator,
  Check,
  CheckCheck,
  ChevronDown,
  CircleCheck,
  CircleX,
  Clapperboard,
  Copy,
  Download,
  Ellipsis,
  ExternalLink,
  FileDiff,
  FileImage,
  FilePlus2,
  FileSpreadsheet,
  FileText,
  FileUp,
  Fingerprint,
  Hourglass,
  Info,
  Landmark,
  ListChecks,
  Lock,
  LogIn,
  Pencil,
  Play,
  Presentation,
  RefreshCw,
  RotateCcw,
  ScanSearch,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Upload,
  Wand2,
  Waypoints,
  X,
} from 'lucide-react'
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type DragEvent as ReactDragEvent,
  type FocusEvent as ReactFocusEvent,
} from 'react'
import { useLiveAnnouncer } from '../hooks/useLiveAnnouncer'
import { useToolbarFocus } from '../hooks/useToolbarFocus'
import { useWorkbenchToasts } from '../hooks/useWorkbenchToasts'
import { prefersReducedMotion, scrollElementIntoView } from '../lib/dom-motion'
import {
  applyWorkbenchFindings,
  approveWorkbenchCase,
  attachWorkbenchMasterData,
  bulkUpdateWorkbenchFindings,
  createWorkbenchCase,
  createWorkbenchSampleCase,
  deleteWorkbenchCase,
  downloadWorkbenchExport,
  fetchDomainPacks,
  getLastWorkbenchAuthNeedsSignIn,
  getWorkbenchCase,
  listWorkbenchCases,
  reRunWorkbenchReview,
  requestWorkbenchApproval,
  signInForWorkbench,
  type ArtifactVerifyStatus,
  type DecisionBucket,
  type DomainPacksResponse,
  type DomainPackSummary,
  type EvidenceSourceRecord,
  type EvidenceState,
  type ExportDownloadResult,
  type ExportFormat,
  type FindingDecision,
  type IqLayerMode,
  type ReviewCase,
  type ReviewCaseListItem,
  type ReviewDeliveryMode,
  type ReviewFinding,
  type ReviewModelOption,
  type SampleVariant,
  type SeverityLevel,
  type StatutoryReference,
  type VerifyArtifactResult,
  type WorkbenchSampleCaseResult,
  updateWorkbenchFinding,
  updateWorkbenchMasterCell,
  uploadWorkbenchCase,
  uploadWorkbenchRevision,
  verifyWorkbenchArtifact,
  withdrawWorkbenchApproval,
  WorkbenchApiError,
} from '../lib/workbench-client'
import { formatFindingForCopy, formatReviewSummaryForCopy } from '../lib/workbench-copy'
import { storedReplacement, submittedReplacement } from '../lib/workbench-decision'
import {
  fillTemplate,
  findingDecisionBucket,
  findingTier,
  isLlmCandidate,
  isWorkIqConflict,
  resolvePortalUrl,
  shortDateTime,
  sortFindingsByDecisionBucket,
} from '../lib/workbench-format'
import {
  forgetWebIqCaseId,
  iqLayerLabelKey,
  isPercentCellKind,
  isWorkIqNoMatchRecord,
  loadWebIqCaseIds,
  rememberWebIqCaseId,
  resolveCitationSource,
  resolveIqProvenance,
  resolveMasterSource,
} from '../lib/workbench-iq'
import { DEFAULT_DOMAIN_ID, groupPacksByTier, REAL_ESTATE_DOMAIN_ID } from '../lib/workbench-packs'
import { findingMatchesSearch, searchTerms } from '../lib/workbench-search'
import { PackStudioModal } from './PackStudioModal'
import { SalesDemoGuideModal } from './SalesDemoGuideModal'
import { WorkbenchApprovalDialog, type OfficeExceptionGroups } from './WorkbenchApprovalDialog'
import { WorkbenchBenchmarkPanel } from './WorkbenchBenchmarkPanel'
import { WorkbenchCopyButton } from './WorkbenchCopyButton'
import { WorkbenchDecisionBadge } from './WorkbenchDecisionBadge'
import { WorkbenchDomainTabs } from './WorkbenchDomainTabs'
import { WorkbenchEvidenceDisclosure } from './WorkbenchEvidenceDisclosure'
import { WorkbenchIqLayerBar } from './WorkbenchIqLayerBar'
import { WorkbenchMasterCellEditor } from './WorkbenchMasterCellEditor'
import { WorkbenchMasterCitation } from './WorkbenchMasterCitation'
import { WorkbenchProgressRail } from './WorkbenchProgressRail'
import { WorkbenchRequestApprovalDialog } from './WorkbenchRequestApprovalDialog'
import { WorkbenchRoiDrawer } from './WorkbenchRoiDrawer'
import { WorkbenchShortcutHelp, type WorkbenchShortcutHelpHandle } from './WorkbenchShortcutHelp'
import { WorkbenchTierBadge } from './WorkbenchTierBadge'
import { WorkbenchToastStack } from './WorkbenchToastStack'
import { WorkbenchUnifiedDiff } from './WorkbenchUnifiedDiff'
import { WorkbenchVisualDocument } from './WorkbenchVisualDocument'

interface ReviewWorkbenchProps {
  initialDomainId?: string
  /** 管理・提案モード（?admin=1）。業界切替タブ・Pack Studio・PoC 評価・ROI・AI 詳細設定・デモ台本・構成図を表示する */
  presenterMode?: boolean
  t: (key: string) => string
  /** 表示中の案件が変わるたびに通知する（構成図モーダルで今回の案件の実経路を示すため） */
  onActiveCaseChange?: (activeCase: ReviewCase | null) => void
  /** 根拠ソース欄から Azure 構成図モーダルを開く */
  onOpenArchitecture?: () => void
  /**
   * 管理画面等で Web IQ（DPA 対象外の外部照会）を明示的に有効化したか（既定 false）。有効時だけ新規審査・再審査へ
   * enable_web_iq=true を送る。Web IQ で審査済みの案件は再審査・再読込後も引き継ぐ。4IQ の ④ を「＋法令・Web IQ」と
   * 表示するのは、直近の審査で Web IQ が実際に外部照会を実行したときだけ（有効化の意図だけでは表示しない）
   */
  enableWebIq?: boolean
}

type DrawerKey = 'none' | 'custom_reg' | 'foundry' | 'benchmark' | 'roi'
type SelectionOrigin = 'card' | 'line' | 'keyboard'
type SummarizedExportFormat = Extract<ExportFormat, 'original' | 'docx_redline'>
type DocTab = 'visual' | 'original' | 'revised' | 'diff' | 'revision_diff'
/** 意思決定バケット（公開阻止 / 要確認 / 参考）と、検出層・採否による詳細条件 */
type DetailFindingFilter = 'confirmed' | 'llm_candidate' | 'pending' | 'high' | 'accepted'
type FindingFilter = 'all' | DecisionBucket | DetailFindingFilter
/** 2 人承認回付・2 稿目取込・提出版照合・正本添付・正本セル編集の進行中操作（同時に 1 つだけ） */
type WorkflowAction = 'request' | 'withdraw' | 'revision' | 'verify' | 'master' | 'master_cell'

const DECISION_BUCKETS: readonly DecisionBucket[] = ['block_publish', 'needs_review', 'reference']
const DETAIL_FINDING_FILTERS: readonly DetailFindingFilter[] = ['confirmed', 'llm_candidate', 'pending', 'high', 'accepted']
const BUCKET_FILTER_STYLES: Record<DecisionBucket, { idle: string; active: string }> = {
  block_publish: {
    idle: 'border-rose-500/40 bg-rose-500/10 text-rose-800 hover:bg-rose-500/15 dark:text-rose-200',
    active: 'border-rose-700 bg-rose-600 text-white',
  },
  needs_review: {
    idle: 'border-amber-500/45 bg-amber-400/15 text-amber-900 hover:bg-amber-400/25 dark:text-amber-200',
    active: 'border-amber-600 bg-amber-500 text-amber-950',
  },
  reference: {
    idle: 'border-slate-400/45 bg-slate-500/10 text-slate-700 hover:bg-slate-500/15 dark:text-slate-300',
    active: 'border-slate-600 bg-slate-600 text-white',
  },
}
// 指摘カードの左端に引く意思決定バケットの帯（グループの強調）
const BUCKET_STRIPE: Record<DecisionBucket, string> = {
  block_publish: 'bg-rose-600',
  needs_review: 'bg-amber-500',
  reference: 'bg-slate-400',
}
const BASE_DOC_TABS: readonly DocTab[] = ['visual', 'original', 'revised', 'diff']
const MASTER_EXTENSIONS = ['.xlsx', '.csv']

// サーバーのエラーコードのうち、利用者向けの案内文に置き換えるもの
const KNOWN_ERROR_KEYS: Record<string, string> = {
  CASE_LOCKED_PENDING_REVIEW: 'workbench.error.case_locked',
  UNACCEPTED_TRACK_CHANGES: 'workbench.error.unaccepted_track_changes',
}

const SEVERITY_STYLES: Record<SeverityLevel, string> = {
  high: 'border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300',
  medium: 'border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-300',
  low: 'border-sky-500/35 bg-sky-500/10 text-sky-800 dark:text-sky-300',
}

const EVIDENCE_STATE_KEY: Record<EvidenceState, string> = {
  grounded: 'workbench.evidence.grounded',
  custom_regulation: 'workbench.evidence.custom',
  deterministic: 'workbench.evidence.deterministic',
  llm_contextual: 'workbench.evidence.llm',
  fallback: 'workbench.evidence.fallback',
}

const REVIEW_MODEL_ROLES = new Set([
  'standard',
  'deep_reasoning',
  'decision_specialist',
  'auto_router',
  'flagship',
  'balanced',
  'fast_legacy',
  'custom',
])

const EXPORT_FORMAT_LABEL: Record<ExportFormat, string> = {
  xlsx: 'Excel',
  docx: 'Word',
  pptx: 'PPTX',
  md: 'Markdown',
  original: 'Office',
  docx_redline: 'Word redline',
}

// 審査カバレッジの単位ラベル（source_format 別。未知の形式はバックエンドの unit_label を使う）
const COVERAGE_UNIT_KEY: Record<string, string> = {
  docx: 'workbench.coverage.unit.docx',
  pptx: 'workbench.coverage.unit.pptx',
  xlsx: 'workbench.coverage.unit.xlsx',
  pdf: 'workbench.coverage.unit.pdf',
  md: 'workbench.coverage.unit.line',
  txt: 'workbench.coverage.unit.line',
  text: 'workbench.coverage.unit.line',
}

const MAX_RECHECK_NEW_FINDINGS_SHOWN = 5

const INTAKE_EXTENSIONS = ['.txt', '.md', '.markdown', '.docx', '.pptx', '.xlsx', '.pdf', '.png', '.jpg', '.jpeg']
const DEFERRED_FINDING_INDEX = 6

function pickDefaultReviewModel(models: ReviewModelOption[]): string {
  return models.find((m) => m.is_default === 'true')?.id ?? models[0]?.id ?? ''
}

/** 根拠ラベルは (source, state) の組で決める。Web IQ の外部グラウンディングを Foundry IQ と誤表示しない */
function evidenceLabelKey(source: string | undefined, state: EvidenceState): string {
  if (state === 'grounded' && (source ?? '').trim().toLowerCase() === 'web_iq') {
    return 'workbench.evidence.web_iq_grounded'
  }
  return EVIDENCE_STATE_KEY[state] ?? 'workbench.evidence.fallback'
}

const EGOV_LAW_URL_PREFIX = 'https://laws.e-gov.go.jp/'

/** e-Gov 法令検索の URL だけをリンクにする（javascript: や他ドメインはリンク化しない） */
function safeEgovUrl(ref: StatutoryReference): string | null {
  return typeof ref.egov_url === 'string' && ref.egov_url.startsWith(EGOV_LAW_URL_PREFIX) ? ref.egov_url : null
}

type StatuteVerificationStatus = NonNullable<StatutoryReference['verification_status']>

/**
 * 公式条文の照合状態。`verification_status` を省略した旧ペイロードでも「条文確認済」を
 * 過大表示しないよう、条番号と本則抜粋の両方がそろうときだけ article_verified とみなす。
 */
function statuteVerificationStatus(ref: StatutoryReference): StatuteVerificationStatus {
  if (ref.verification_status) return ref.verification_status
  const articleLabel = (ref.article_label ?? '').trim()
  if (!articleLabel) return 'law_only'
  if (ref.article_verified === false || articleLabel.includes('未確認')) return 'article_not_found'
  if (ref.article_verified === true || (ref.excerpt ?? '').trim()) return 'article_verified'
  return 'article_not_found'
}

/** 旧ペイロードの「第八条（現行本則で未確認）」のような注記を外し、条番号だけを表示する */
function statuteArticleDisplayLabel(ref: StatutoryReference): string {
  return (ref.article_label ?? '').replace(/（[^（）]*未確認[^（）]*）\s*$/, '').trim()
}

function isAcceptedIntakeFile(name: string): boolean {
  const lower = name.toLowerCase()
  return INTAKE_EXTENSIONS.some((ext) => lower.endsWith(ext))
}

function isAcceptedMasterFile(name: string): boolean {
  const lower = name.toLowerCase()
  return MASTER_EXTENSIONS.some((ext) => lower.endsWith(ext))
}

/**
 * 提出前ファイル照合の表示状態。旧サーバーが status を省略しても matched と承認版 SHA から補い、
 * サーバーが照合に使った承認版 SHA-256 が画面の承認記録と食い違う場合は「一致」とは表示しない。
 */
function resolveArtifactVerifyStatus(
  result: VerifyArtifactResult,
  pinnedSha: string,
): { status: ArtifactVerifyStatus; pinnedMismatch: boolean } {
  const approvedSha = (result.approved_artifact_sha256 ?? '').trim().toLowerCase()
  const status: ArtifactVerifyStatus =
    result.status ?? (result.matched ? 'matched' : approvedSha ? 'mismatch' : 'not_approved')
  if ((status === 'matched' || status === 'mismatch') && approvedSha !== pinnedSha.trim().toLowerCase()) {
    return { status: 'invalid_approval', pinnedMismatch: true }
  }
  if (status === 'matched' && !result.matched) return { status: 'mismatch', pinnedMismatch: false }
  return { status, pinnedMismatch: false }
}

const ARTIFACT_STATUS_STYLES: Record<ArtifactVerifyStatus, string> = {
  matched: 'border-emerald-600/45 bg-emerald-500/15 text-emerald-900 dark:text-emerald-100',
  mismatch: 'border-rose-500/45 bg-rose-500/12 text-rose-800 dark:text-rose-200',
  invalid_approval: 'border-amber-500/55 bg-amber-500/15 text-amber-900 dark:text-amber-100',
  not_approved: 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)]',
}

const ARTIFACT_STATUS_TITLE_KEY: Record<ArtifactVerifyStatus, string> = {
  matched: 'workbench.artifact.matched',
  mismatch: 'workbench.artifact.mismatched',
  invalid_approval: 'workbench.artifact.invalid_approval',
  not_approved: 'workbench.artifact.not_approved',
}

function dragHasFiles(event: ReactDragEvent<HTMLElement>): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files')
}

const PILL_BASE =
  'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 motion-safe:active:scale-[0.98]'
const PILL_IDLE =
  'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:border-[var(--accent)]/45 hover:text-[var(--text-primary)]'
const PILL_ACTIVE = 'border-[var(--accent)]/55 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
const PILL_PRIMARY =
  'inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-1.5 text-xs font-semibold text-[var(--accent-ink)] shadow-[0_8px_20px_rgba(14,116,144,0.22)] transition hover:opacity-95 disabled:opacity-45 disabled:shadow-none motion-safe:active:scale-[0.98]'
const PILL_WARNING =
  'inline-flex min-h-0 items-center gap-1 rounded-full border border-amber-500/45 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-amber-800 transition hover:bg-amber-500/20 dark:text-amber-300'
const MENU_PANEL =
  'absolute z-30 flex min-w-[220px] flex-col gap-0.5 rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-bg)] p-1.5 shadow-[0_18px_44px_rgba(15,23,42,0.18)]'
const MENU_ITEM =
  'flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-medium text-[var(--text-primary)] transition hover:bg-[var(--panel-strong)] focus-visible:bg-[var(--panel-strong)] disabled:cursor-not-allowed disabled:opacity-50'

const SEVERITY_LABEL: Record<SeverityLevel, { key: string; fallback: string }> = {
  high: { key: 'workbench.severity.high', fallback: '重大' },
  medium: { key: 'workbench.severity.medium', fallback: '注意' },
  low: { key: 'workbench.severity.low', fallback: '参考' },
}

const HEX_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i
const PRESENTER_ONLY_DRAWERS: ReadonlySet<DrawerKey> = new Set<DrawerKey>(['foundry', 'benchmark', 'roi'])

/** 保存済みの置換案・コメントが既定（修正案そのまま）から変わっているか */
function hasSavedCustomization(finding: ReviewFinding): boolean {
  if ((finding.reviewer_comment ?? '').trim()) return true
  if (finding.delete_match || finding.custom_replacement == null) return false
  return finding.custom_replacement !== (finding.suggested_replacement ?? '')
}

/**
 * 「⋯」「その他の形式」などの小さなポップアップ（disclosure パターン）。
 * 外側の押下・Esc・フォーカス離脱で閉じる。開閉状態は scopeKey（案件 ID）にひも付け、案件を切り替えたら持ち越さない。
 */
function useDisclosureMenu(scopeKey: string | null) {
  const [openKey, setOpenKey] = useState<string | null>(null)
  const open = scopeKey !== null && openKey === scopeKey
  const containerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: PointerEvent) => {
      const container = containerRef.current
      if (container && event.target instanceof Node && !container.contains(event.target)) setOpenKey(null)
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      setOpenKey(null)
      triggerRef.current?.focus()
    }
    document.addEventListener('pointerdown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  const toggle = () => setOpenKey((current) => (scopeKey !== null && current !== scopeKey ? scopeKey : null))

  const close = (restoreFocus = false) => {
    setOpenKey(null)
    if (restoreFocus) triggerRef.current?.focus()
  }

  // Tab でメニュー外へ移動したら閉じる。Safari はボタンのクリックでフォーカスしない（relatedTarget=null）ため、その場合は押下判定に任せる
  const handleBlur = (event: ReactFocusEvent<HTMLDivElement>) => {
    const next = event.relatedTarget
    if (!(next instanceof Node) || event.currentTarget.contains(next)) return
    setOpenKey(null)
  }

  return { open, toggle, close, containerRef, triggerRef, handleBlur }
}

export function ReviewWorkbench({
  initialDomainId,
  presenterMode = false,
  t,
  onActiveCaseChange,
  onOpenArchitecture,
  enableWebIq = false,
}: ReviewWorkbenchProps) {
  const [domains, setDomains] = useState<DomainPackSummary[]>([])
  const [selectedDomainId, setSelectedDomainId] = useState<string>(initialDomainId || DEFAULT_DOMAIN_ID)
  const [title, setTitle] = useState('')
  const [documentText, setDocumentText] = useState('')
  const [customRegulations, setCustomRegulations] = useState('')
  const [regulationFile, setRegulationFile] = useState<File | null>(null)
  // 新規案件で一緒に送る正本（物件台帳・価格表 .xlsx / .csv）
  const [masterFile, setMasterFile] = useState<File | null>(null)
  const [activeDrawer, setActiveDrawer] = useState<DrawerKey>('none')
  // 二層審査（決定的ルール＋全文 AI 確認候補）は既定 ON。Foundry 未接続時はサーバーが決定的審査だけで完走する
  const [enableLlmReview, setEnableLlmReview] = useState(true)
  const [reviewModels, setReviewModels] = useState<ReviewModelOption[]>([])
  const [selectedReviewModel, setSelectedReviewModel] = useState('')
  const [activeCase, setActiveCase] = useState<ReviewCase | null>(null)
  // 審査直後は赤入れビューを開く。原文・修正後・差分は副次的な切替として残す
  const [docTab, setDocTab] = useState<DocTab>('visual')
  const [packStudioOpen, setPackStudioOpen] = useState(false)
  const [findingFilter, setFindingFilter] = useState<FindingFilter>('all')
  const [draftReplacements, setDraftReplacements] = useState<Record<string, string>>({})
  const [draftComments, setDraftComments] = useState<Record<string, string>>({})
  const [approverName, setApproverName] = useState('')
  const [approvalComment, setApprovalComment] = useState('')
  const [ackOpenHigh, setAckOpenHigh] = useState(false)
  const [ackOfficeExceptions, setAckOfficeExceptions] = useState(false)
  const [showAllRecheckNew, setShowAllRecheckNew] = useState(false)
  const [approvalDialogOpen, setApprovalDialogOpen] = useState(false)
  const [requestDialogOpen, setRequestDialogOpen] = useState(false)
  const [reviewerEmail, setReviewerEmail] = useState('')
  const [requestComment, setRequestComment] = useState('')
  // 回付時に 1 回だけ返る承認者ポータルの共有リンク。案件・回付 ID にひも付け、このセッションの間だけ表示する
  const [portalLink, setPortalLink] = useState<
    { caseId: string; requestId: string; url: string; deliveryMode: ReviewDeliveryMode } | null
  >(null)
  const [artifactCheck, setArtifactCheck] = useState<
    { caseId: string; sha: string; result: VerifyArtifactResult } | null
  >(null)
  const [workflowAction, setWorkflowAction] = useState<WorkflowAction | null>(null)
  // 4IQ 積み上げバーで再審査中の切替先（押したボタンだけに進行表示を出す）
  const [pendingIqMode, setPendingIqMode] = useState<IqLayerMode | null>(null)
  // Web IQ 付きの審査を送った案件（Web IQ を使わない段へ切り替えても、ページを再読込しても ④ で Web IQ を引き継ぐ）
  const [webIqCaseIds, setWebIqCaseIds] = useState<ReadonlySet<string>>(loadWebIqCaseIds)
  const [recentCases, setRecentCases] = useState<ReviewCaseListItem[]>([])
  const [loading, setLoading] = useState(false)
  const [mutating, setMutating] = useState(false)
  const [applying, setApplying] = useState(false)
  const [approving, setApproving] = useState(false)
  const [rechecking, setRechecking] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null)
  // 案件 ID とリビジョンにひも付けて保持し、別案件・別リビジョンの古いサマリを表示しない (B8)
  const [exportSummary, setExportSummary] = useState<
    { caseId: string; revision: number; format: SummarizedExportFormat; result: ExportDownloadResult } | null
  >(null)
  const [binaryNoteCaseId, setBinaryNoteCaseId] = useState<string | null>(null)
  const [coverageExpandedCaseId, setCoverageExpandedCaseId] = useState<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [authRequired, setAuthRequired] = useState(false)
  // 401 (要サインイン) で失敗した操作のエラーメッセージ。この表示中だけインラインのサインイン導線を出す
  const [authFailureMessage, setAuthFailureMessage] = useState<string | null>(null)
  const [presenterToolsOpen, setPresenterToolsOpen] = useState(true)
  const [packStudioSession, setPackStudioSession] = useState<{ id: number; openNav: number } | null>(null)
  const [demoGuideOpen, setDemoGuideOpen] = useState(false)
  const [editorOpenIds, setEditorOpenIds] = useState<Record<string, boolean>>({})
  const [statusDetailsCaseId, setStatusDetailsCaseId] = useState<string | null>(null)
  // 削除の受領など、晴眼の利用者にも見せる完了のお知らせ（スクリーンリーダー向けの announce と併用する）
  const [infoBanner, setInfoBanner] = useState<string | null>(null)
  // 管理・提案モードを抜けたら、管理者向けのドロワーとモーダルを閉じ、AI 詳細設定も既定（二層審査 ON）に戻す（描画中に前回値と比べて同期する）
  const [prevPresenterMode, setPrevPresenterMode] = useState(presenterMode)
  if (prevPresenterMode !== presenterMode) {
    setPrevPresenterMode(presenterMode)
    if (!presenterMode) {
      if (PRESENTER_ONLY_DRAWERS.has(activeDrawer)) setActiveDrawer('none')
      setPackStudioOpen(false)
      setPackStudioSession(null)
      setDemoGuideOpen(false)
      setEnableLlmReview(true)
    }
  }
  // 日常ビューは常に既定の二層審査で送り、検証モデルの指定は管理・提案モードの AI 詳細設定でだけ送る
  const llmReviewRequested = enableLlmReview
  const requestedReviewModel = presenterMode && enableLlmReview ? selectedReviewModel || undefined : undefined
  // 候補一覧に無い正本の行を 1 始まりの行番号で指定する入力欄
  const [masterRowInput, setMasterRowInput] = useState('')
  // 指摘のキーワード検索（案件を切り替えたら持ち越さない）
  const [searchQuery, setSearchQuery] = useState('')
  // lg 未満（1 列表示）で見せるペイン。lg 以上は資料と指摘一覧を常に左右に並べる
  const [mobilePane, setMobilePane] = useState<'document' | 'findings'>('document')
  // 「/」で指摘一覧へ切り替えたとき、表示されてから検索欄へフォーカスするための要求番号
  const [searchFocusRequest, setSearchFocusRequest] = useState(0)
  // 表示中の案件が変わったら（切替・新規・サンプル・削除）、前の案件の回付先・申し送り・共有リンク・照合結果を持ち越さない
  const activeCaseKey = activeCase?.case_id ?? null
  const [prevActiveCaseKey, setPrevActiveCaseKey] = useState(activeCaseKey)
  if (prevActiveCaseKey !== activeCaseKey) {
    setPrevActiveCaseKey(activeCaseKey)
    setReviewerEmail('')
    setRequestComment('')
    setPortalLink(null)
    setArtifactCheck(null)
    setMasterRowInput('')
    setSearchQuery('')
  }
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null)
  const [isDragOver, setIsDragOver] = useState(false)
  const [scrollRequest, setScrollRequest] = useState<
    { line: number | null; findingId: string | null; focusFinding: boolean; nonce: number } | null
  >(null)

  const { message: announcement, announce } = useLiveAnnouncer()
  const { toasts, pushToast, dismissToast } = useWorkbenchToasts()

  const fileInputRef = useRef<HTMLInputElement>(null)
  const regFileInputRef = useRef<HTMLInputElement>(null)
  const masterFileInputRef = useRef<HTMLInputElement>(null)
  const caseMasterInputRef = useRef<HTMLInputElement>(null)
  const revisionFileInputRef = useRef<HTMLInputElement>(null)
  const artifactFileInputRef = useRef<HTMLInputElement>(null)
  const portalLinkInputRef = useRef<HTMLInputElement>(null)
  const packStudioButtonRef = useRef<HTMLButtonElement>(null)
  const packStudioWasOpenRef = useRef(false)
  const findingsPaneRef = useRef<HTMLElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const docToolbarRef = useRef<HTMLDivElement>(null)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const shortcutHelpRef = useRef<WorkbenchShortcutHelpHandle>(null)
  const dragDepthRef = useRef(0)
  const requestGenRef = useRef(0)
  const activeCaseIdRef = useRef<string | null>(null)
  activeCaseIdRef.current = activeCase?.case_id ?? null
  const activeCaseDomainIdRef = useRef<string | null>(null)
  activeCaseDomainIdRef.current = activeCase?.domain_id ?? null
  const selectedDomainIdRef = useRef(selectedDomainId)
  selectedDomainIdRef.current = selectedDomainId
  // Domain Pack 一覧の再取得ごとに進める世代番号。古い応答で新しい一覧・選択を上書きしない
  const domainReloadSeqRef = useRef(0)
  // 利用者が明示的に Pack を選ぶ・案件を開くたびに進める。再取得の自動選択で利用者の操作を巻き戻さない
  const userNavigatedRef = useRef(0)
  const presenterModeRef = useRef(presenterMode)
  presenterModeRef.current = presenterMode
  const packStudioOpenRef = useRef(packStudioOpen)
  packStudioOpenRef.current = packStudioOpen
  const packStudioSessionIdRef = useRef(0)
  // サンプル由来の入力欄かどうか（どの Pack のサンプルか）を追跡し、別 Pack へ切替時に漏らさない
  const sampleDraftDomainIdRef = useRef<string | null>(null)
  const prevAuthRequiredRef = useRef(authRequired)
  const reloadDomainsRef = useRef<(selectId?: string, expectedNav?: number) => Promise<void>>(async () => undefined)
  const tRef = useRef(t)
  tRef.current = t
  const onActiveCaseChangeRef = useRef(onActiveCaseChange)
  onActiveCaseChangeRef.current = onActiveCaseChange
  const demoGuideButtonRef = useRef<HTMLButtonElement>(null)
  const demoGuideWasOpenRef = useRef(false)
  const focusRunReviewAfterDemoRef = useRef(false)
  const runReviewButtonRef = useRef<HTMLButtonElement>(null)
  const keyNavRef = useRef<(direction: 1 | -1) => boolean>(() => false)
  // 単一キーのショートカット（a / r / e / / / ?）。最新の案件・選択・ロック状態で判断するため毎回差し替える
  const shortcutRef = useRef<(key: string, target: EventTarget | null) => boolean>(() => false)

  const uid = useId()
  const tabIdFor = (domainId: string) => `${uid}-tab-${domainId}`
  const workbenchPanelId = `${uid}-panel`
  const presenterToolsId = `${uid}-presenter-tools`
  const packSelectId = `${uid}-pack`
  const caseMenuId = `${uid}-case-menu`
  const exportMenuId = `${uid}-export-menu`
  const statusDetailsId = `${uid}-status-details`
  const recentSelectId = `${uid}-recent`
  const customRegId = `${uid}-custom-reg`
  const regFileId = `${uid}-reg-file`
  const inlineModelId = `${uid}-model-inline`
  const drawerModelId = `${uid}-model-drawer`
  const llmSwitchId = `${uid}-llm-switch`
  const llmDescId = `${uid}-llm-desc`
  const binaryNoteId = `${uid}-binary-note`
  const coverageDetailId = `${uid}-coverage-detail`
  const manualChecklistTitleId = `${uid}-manual-checklist`
  const approvalReminderId = `${uid}-approval-reminder`
  const masterIntakeId = `${uid}-master-intake`
  const masterIntakeHintId = `${uid}-master-intake-hint`
  const masterRowSelectId = `${uid}-master-row`
  const masterRowNumberId = `${uid}-master-row-number`
  const portalLinkId = `${uid}-portal-link`
  const revisionHintId = `${uid}-revision-hint`
  const artifactHintId = `${uid}-artifact-hint`
  const detailFilterId = `${uid}-detail-filter`
  const searchInputId = `${uid}-finding-search`
  const documentPaneId = `${uid}-document-pane`
  const findingsPaneId = `${uid}-findings-pane`

  // i18n.ts に未登録の言語では日本語の既定文言で表示する
  const tx = (key: string, fallback: string): string => {
    const value = t(key)
    return value && value !== key ? value : fallback
  }

  // 4IQ 各段で実際に使った入力元（ライブ Fabric / 添付 Excel・ライブ Work IQ / デモ会議メモ・Web IQ の実行実績）。
  // Web IQ を有効にする意図は、Web IQ 付きで審査した案件の記憶（端末に保持）でも引き継ぐ。④ のラベルは実行実績だけで決める
  const rememberedWebIq = Boolean(activeCase && webIqCaseIds.has(activeCase.case_id))
  const iqProvenance = useMemo(
    () => resolveIqProvenance(activeCase, enableWebIq || rememberedWebIq),
    [activeCase, enableWebIq, rememberedWebIq],
  )
  // Web IQ で審査した案件は、再審査・正本の差し替え・2 稿目・foundry_only への切替後・再読込後も Web IQ を黙って外さない
  const webIqForActiveCase = iqProvenance.webIq
  const rememberWebIq = (caseId: string, sent: boolean) => {
    if (!sent || !caseId) return
    rememberWebIqCaseId(caseId)
    setWebIqCaseIds((prev) => (prev.has(caseId) ? prev : new Set(prev).add(caseId)))
  }
  const forgetWebIq = (caseId: string) => {
    forgetWebIqCaseId(caseId)
    setWebIqCaseIds((prev) => {
      if (!prev.has(caseId)) return prev
      const next = new Set(prev)
      next.delete(caseId)
      return next
    })
  }

  // 添付した正本は実際のファイル形式どおりに示す（CSV を Excel と表示しない。4IQ 積み上げバーと同じ判定）
  const masterDataLabel = (): string =>
    iqProvenance.ledger === 'local_csv'
      ? tx('workbench.evidence.master_data_csv', '添付 CSV（Fabric 未接続）')
      : t('workbench.evidence.master_data')

  // 根拠ソースは (source, state) の組で誠実に表示する: 添付正本は Fabric IQ と、添付会議メモはライブ Work IQ と偽らない
  const evidenceLabel = (source: string | undefined, state: EvidenceState): string => {
    const kind = (source ?? '').trim().toLowerCase()
    if (kind === 'egov_law') return tx('workbench.evidence.egov_law', 'e-Gov 公式法令')
    if (kind === 'master_data') return masterDataLabel()
    if (kind === 'work_iq_demo_note') return t('workbench.evidence.work_iq_demo_note')
    if (kind === 'fabric_iq' || kind === 'work_iq') {
      return t(`workbench.evidence.${kind}_${state === 'grounded' ? 'grounded' : 'unused'}`)
    }
    if (kind === 'foundry_iq' && state !== 'grounded') return t('workbench.evidence.foundry_iq_unused')
    return t(evidenceLabelKey(source, state))
  }
  const sourceRecordLabel = (src: EvidenceSourceRecord): string =>
    isWorkIqNoMatchRecord(src, activeCase?.iq_layer_statuses)
      ? t('workbench.evidence.work_iq_no_match')
      : evidenceLabel(src.source, src.state)

  // 個別指摘の根拠ラベル: 正本突合の指摘は、実際の取得元どおり Fabric IQ（構造化正本）と添付した正本（Excel / CSV）を分ける
  const findingEvidenceLabel = (finding: ReviewFinding): string => {
    const masterSource = resolveMasterSource(finding, iqProvenance.ledger)
    if (masterSource === 'fabric_iq') return t('workbench.evidence.fabric_iq_master')
    if (masterSource === 'master_data') return masterDataLabel()
    return evidenceLabel(finding.evidence_source, finding.evidence_state)
  }

  const resetApprovalDraft = () => {
    setApprovalDialogOpen(false)
    setRequestDialogOpen(false)
    setApprovalComment('')
    setRequestComment('')
    setAckOpenHigh(false)
    setAckOfficeExceptions(false)
  }

  const cancelPendingOperations = () => {
    requestGenRef.current += 1
    setLoading(false)
    setMutating(false)
    setApplying(false)
    setApproving(false)
    setRechecking(false)
    setDeleting(false)
    setExportingFormat(null)
    setWorkflowAction(null)
    setPendingIqMode(null)
    // 完了のお知らせは、次の操作を始めた時点で役目を終える
    setInfoBanner(null)
  }

  const handleApiError = (err: unknown, fallbackKey: string) => {
    const knownKey =
      err instanceof WorkbenchApiError && Object.prototype.hasOwnProperty.call(KNOWN_ERROR_KEYS, err.code)
        ? KNOWN_ERROR_KEYS[err.code]
        : undefined
    const message = knownKey
      ? tRef.current(knownKey)
      : err instanceof Error && err.message
        ? err.message
        : tRef.current(fallbackKey)
    const needsSignIn = err instanceof WorkbenchApiError && err.requiresSignIn
    if (needsSignIn) {
      setAuthRequired(true)
    }
    setAuthFailureMessage(needsSignIn ? message : null)
    setErrorMessage(message)
  }

  const refreshRecentCases = () => {
    void listWorkbenchCases()
      .then((items) => {
        setRecentCases(items)
        setAuthRequired(getLastWorkbenchAuthNeedsSignIn())
      })
      .catch((err: unknown) => {
        if (err instanceof WorkbenchApiError && err.requiresSignIn) {
          setAuthRequired(true)
        }
      })
  }

  const handleSignIn = async () => {
    setErrorMessage(null)
    try {
      const ok = await signInForWorkbench()
      // 案件一覧とカスタム Pack の再取得は authRequired の変化を監視する effect が行う
      if (ok) {
        setAuthRequired(false)
        setAuthFailureMessage(null)
      }
    } catch (err: unknown) {
      handleApiError(err, 'workbench.error.load_domains')
    }
  }

  const applyDomainPacks = (res: DomainPacksResponse) => {
    setDomains(res.domains)
    const models = Array.isArray(res.review_models) ? res.review_models : []
    setReviewModels(models)
    setSelectedReviewModel((prev) => (prev && models.some((m) => m.id === prev) ? prev : pickDefaultReviewModel(models)))
  }

  useEffect(() => {
    let alive = true
    const seq = ++domainReloadSeqRef.current
    const navBefore = userNavigatedRef.current
    fetchDomainPacks()
      .then((res) => {
        if (!alive || seq !== domainReloadSeqRef.current) return
        applyDomainPacks(res)
        const has = (domainId: string) => res.domains.some((d) => d.id === domainId)
        const preferred =
          initialDomainId && has(initialDomainId) ? initialDomainId : res.default_domain_id || DEFAULT_DOMAIN_ID
        // 読込中に利用者が選んだ Pack（案件の再開など）は維持し、未操作なら URL 指定または API の既定に合わせる
        setSelectedDomainId((prev) =>
          userNavigatedRef.current !== navBefore && prev && has(prev) ? prev : preferred,
        )
      })
      .catch((err: unknown) => {
        if (alive && seq === domainReloadSeqRef.current) {
          setErrorMessage(err instanceof Error ? err.message : tRef.current('workbench.error.load_domains'))
        }
      })
    refreshRecentCases()
    return () => {
      alive = false
    }
  }, [initialDomainId])

  // サインイン / サインアウトで呼び出し元 identity が変わったら、所有者別の案件一覧とカスタム Pack を取り直す
  useEffect(() => {
    if (prevAuthRequiredRef.current === authRequired) return
    prevAuthRequiredRef.current = authRequired
    refreshRecentCases()
    void reloadDomainsRef.current()
  }, [authRequired])

  useEffect(() => {
    onActiveCaseChangeRef.current?.(activeCase)
  }, [activeCase])

  // 管理・提案モードを抜けたら利用者操作の世代番号を進め、抜ける前に始まった Pack Studio 由来の Pack 再取得が
  // 日常ビューの Pack 選択と表示中の案件を自動選択で上書きしないようにする
  const prevPresenterModeRef = useRef(presenterMode)
  useEffect(() => {
    if (prevPresenterModeRef.current && !presenterMode) userNavigatedRef.current += 1
    prevPresenterModeRef.current = presenterMode
  }, [presenterMode])

  // Pack Studio は閉じるとアンマウントされ、ネイティブ dialog のフォーカス復帰が働かないため起動ボタンへ戻す
  useEffect(() => {
    if (packStudioOpen) {
      packStudioWasOpenRef.current = true
      return
    }
    if (!packStudioWasOpenRef.current) return
    packStudioWasOpenRef.current = false
    packStudioButtonRef.current?.focus()
  }, [packStudioOpen])

  // デモ台本も閉じるとアンマウントするため、起動ボタン（「今すぐ開始」後は「審査を実行」）へフォーカスを戻す
  useEffect(() => {
    if (demoGuideOpen) {
      demoGuideWasOpenRef.current = true
      return
    }
    if (!demoGuideWasOpenRef.current) return
    demoGuideWasOpenRef.current = false
    const focusRun = focusRunReviewAfterDemoRef.current
    focusRunReviewAfterDemoRef.current = false
    const target = focusRun && runReviewButtonRef.current ? runReviewButtonRef.current : demoGuideButtonRef.current
    target?.focus()
  }, [demoGuideOpen])

  // 表示中の案件が参照する Pack が一覧に無い（削除済みカスタム Pack 等）場合は、別の Pack を代わりに表示しない
  const activeCasePackMissing = Boolean(
    activeCase && domains.length > 0 && !domains.some((d) => d.id === activeCase.domain_id),
  )

  const selectedPack = useMemo(
    () => (activeCasePackMissing ? null : (domains.find((d) => d.id === selectedDomainId) ?? domains[0] ?? null)),
    [activeCasePackMissing, domains, selectedDomainId],
  )

  const highlightedLineNumbers = useMemo(() => {
    const map = new Map<number, SeverityLevel>()
    if (!activeCase) return map
    const rank: Record<SeverityLevel, number> = { high: 0, medium: 1, low: 2 }
    for (const f of activeCase.findings) {
      if (f.line_number == null || f.decision === 'rejected') continue
      const existing = map.get(f.line_number)
      if (!existing || rank[f.severity] < rank[existing]) {
        map.set(f.line_number, f.severity)
      }
    }
    return map
  }, [activeCase])

  // 原稿の行 → その行で最初に検出された (却下以外の) 指摘
  const lineFindingMap = useMemo(() => {
    const map = new Map<number, string>()
    for (const f of activeCase?.findings ?? []) {
      if (f.line_number == null || f.decision === 'rejected' || map.has(f.line_number)) continue
      map.set(f.line_number, f.finding_id)
    }
    return map
  }, [activeCase])

  const counts = useMemo(() => {
    const list = activeCase?.findings ?? []
    const llmCandidates = list.filter((f) => isLlmCandidate(f)).length
    return {
      total: list.length,
      high: list.filter((f) => f.severity === 'high').length,
      medium: list.filter((f) => f.severity === 'medium').length,
      accepted: list.filter((f) => f.decision === 'accepted').length,
      rejected: list.filter((f) => f.decision === 'rejected').length,
      pending: list.filter((f) => f.decision === 'pending').length,
      confirmed: list.length - llmCandidates,
      llmCandidates,
    }
  }, [activeCase])

  const syncCaseDrafts = (nextCase: ReviewCase) => {
    const nextRep: Record<string, string> = {}
    const nextCom: Record<string, string> = {}
    for (const f of nextCase.findings) {
      nextRep[f.finding_id] = f.custom_replacement ?? f.suggested_replacement ?? ''
      nextCom[f.finding_id] = f.reviewer_comment ?? ''
    }
    setDraftReplacements(nextRep)
    setDraftComments(nextCom)
    setEditorOpenIds({})
  }

  const toggleDrawer = (key: Exclude<DrawerKey, 'none'>) => {
    setActiveDrawer((current) => (current === key ? 'none' : key))
  }

  // 現在の選択・表示中案件は ref から読み、一覧の再取得完了後に呼ばれても古い描画時点の値で判断しない
  const selectDomain = (domainId: string) => {
    if (domainId === selectedDomainIdRef.current) return
    cancelPendingOperations()
    if (activeCaseIdRef.current && activeCaseDomainIdRef.current !== domainId) {
      setActiveCase(null)
      setSelectedFindingId(null)
      setDocTab('visual')
      resetApprovalDraft()
    }
    if (sampleDraftDomainIdRef.current && sampleDraftDomainIdRef.current !== domainId) {
      setTitle('')
      setDocumentText('')
      setCustomRegulations('')
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      sampleDraftDomainIdRef.current = null
    }
    setSelectedDomainId(domainId)
    setErrorMessage(null)
  }

  const handleSelectDomain = (domainId: string) => {
    userNavigatedRef.current += 1
    selectDomain(domainId)
  }

  // サンプル取り込みの前に、表示中の審査結果と承認下書きを片付ける。
  // 利用者の明示操作として世代番号 (userNavigatedRef) も進め、Pack Studio 公開後などの遅れて届く Pack 再取得が選択中の Pack と案件を巻き戻さないようにする
  const prepareSampleIntake = () => {
    userNavigatedRef.current += 1
    cancelPendingOperations()
    setActiveCase(null)
    setSelectedFindingId(null)
    setDocTab('visual')
    setFindingFilter('all')
    resetApprovalDraft()
    setErrorMessage(null)
  }

  const applySampleDraft = (sample: { domainId: string; title: string; document: string; customRegulations: string }) => {
    sampleDraftDomainIdRef.current = sample.domainId
    setTitle(sample.title)
    setDocumentText(sample.document)
    setCustomRegulations(sample.customRegulations)
    setRegulationFile(null)
    if (regFileInputRef.current) regFileInputRef.current.value = ''
  }

  // 正本は案件へ取り込んだ時点で役目を終えるため、次の案件へ持ち越さない
  const clearMasterFileSelection = () => {
    setMasterFile(null)
    if (masterFileInputRef.current) masterFileInputRef.current.value = ''
  }

  // 3 分デモ台本: 審査は自動実行しないため、サンプル原稿をその場で入力欄へ反映してよい（非同期の競合がない）
  // revealCustomRegulation: デモ台本の段階実演では、サンプルの独自規程を開いて見せる
  const loadSampleFromPack = (pack: DomainPackSummary, revealCustomRegulation: boolean) => {
    prepareSampleIntake()
    applySampleDraft({
      domainId: pack.id,
      title: pack.sample_title,
      document: pack.sample_document,
      customRegulations: pack.sample_custom_regulation || '',
    })
    if (revealCustomRegulation && pack.sample_custom_regulation) {
      setActiveDrawer('custom_reg')
    }
  }

  // 同梱サンプル（Word 原本 / 正本台帳 / 画像マイソク PDF / デモ会議メモ）をどこまで実ファイルで取り込んだかを読み上げる
  const describeSampleIntake = (
    usedOffice: boolean,
    usedMaster: boolean,
    findingCount: number,
    extras?: { variant?: SampleVariant; usedMeetingNote?: boolean },
  ): string => {
    const reviewComplete = t('workbench.announce.review_complete').replace('{n}', String(findingCount))
    const meetingNote = extras?.usedMeetingNote ? ` ${t('workbench.announce.sample_meeting_note')}` : ''
    if (extras?.variant === 'pdf_image') {
      return `${t('workbench.announce.sample_pdf_image')}${meetingNote} ${reviewComplete}`
    }
    if (!usedOffice && !usedMaster) return meetingNote ? `${meetingNote.trim()} ${reviewComplete}` : reviewComplete
    const intake =
      usedOffice && usedMaster
        ? tx('workbench.announce.sample_office_master', 'Word 原本とマスターのサンプルを取り込んで審査しました。')
        : usedOffice
          ? tx('workbench.announce.sample_office', 'Word 原本サンプルを取り込んで審査しました。')
          : tx('workbench.announce.sample_master', 'マスターのサンプルと照合して審査しました。')
    return `${intake}${meetingNote} ${reviewComplete}`
  }

  // 不動産広告（組み込み Pack）だけが、4P 販売図面 Word・画像マイソク PDF・デモ会議メモの本格サンプルを同梱する
  const isRealEstateShowcase = (pack: DomainPackSummary | null): boolean =>
    Boolean(pack && pack.id === REAL_ESTATE_DOMAIN_ID && !pack.is_custom)

  // 「サンプルで体験」: ファイルドロップと同じく 1 クリックで取り込みから審査まで進め、赤入れビューを開く。
  // 入力欄は審査 API の応答が今の世代のものだと確定してから書き換える。応答待ちの間は入力欄をロックし、
  // 連打や直後の Pack 切替では世代番号 (requestGenRef) が進んで古い応答を捨てるため、別 Pack へ原稿や独自規程が漏れない。
  // Word 原本・正本台帳サンプルを同梱する Pack では、サーバーが実アップロード経路と同じコードで .docx / .xlsx を取り込む。
  // 不動産広告では 4P 販売図面 Word（既定）と画像マイソク PDF（Content Understanding で OCR）を選べ、どちらも
  // デモ会議メモ（ライブ Work IQ ではない）付きで ① → ④ を積み上げて審査する。
  // 体験ボタンは常に同梱サンプル専用の API（同梱の原本・物件台帳・デモ会議メモ）で審査し、左フォームで選んだ手元の正本は
  // 使わない（手元のファイルを使うのは「審査を実行」・ファイル取込だけ。サンプル原稿が sample.md へ化けて手元の正本と混ざらない）
  const handleLoadSample = async (variant: SampleVariant = 'docx') => {
    const pack = selectedPack
    if (!pack || !pack.sample_document.trim()) return
    const showcase = isRealEstateShowcase(pack)
    prepareSampleIntake()
    const gen = requestGenRef.current
    const sampleTitle = pack.sample_title
    const sampleDoc = pack.sample_document
    setLoading(true)
    try {
      const result: WorkbenchSampleCaseResult = await createWorkbenchSampleCase({
        domain_id: pack.id,
        enable_llm_review: llmReviewRequested,
        review_model: requestedReviewModel,
        enable_web_iq: enableWebIq || undefined,
        ...(showcase ? { sample_variant: variant, include_demo_meeting_note: true, iq_layer_mode: 'full_4iq' as const } : {}),
      })
      if (gen !== requestGenRef.current) return
      const created = result.case
      // 入力欄はサーバーが実際に審査した案件（Word 原本から抽出した本文・最新の同梱サンプル）を正として反映し、
      // 再編集でキャッシュ済み Pack 概要の古いサンプル原稿へ戻らないようにする
      applySampleDraft({
        domainId: pack.id,
        title: created.title || sampleTitle,
        document: created.original_document || sampleDoc,
        customRegulations: created.custom_regulations,
      })
      commitLoadedCase(created)
      rememberWebIq(created.case_id, enableWebIq)
      setDocTab('visual')
      setActiveDrawer('none')
      announce(
        describeSampleIntake(result.used_office_sample, result.used_master_sample, created.findings.length, {
          variant: result.sample_variant,
          usedMeetingNote: result.used_demo_meeting_note,
        }),
      )
    } catch (err: unknown) {
      if (gen !== requestGenRef.current) return
      handleApiError(err, 'workbench.error.review_failed')
    } finally {
      if (gen === requestGenRef.current) setLoading(false)
    }
  }

  // 3 分デモ台本の「今すぐ開始」: 業種の Pack を選び、サンプル原稿を読み込んで「審査を実行」の 1 クリック手前まで進める
  const handleStartDemo = (domainId: string) => {
    const pack = domains.find((d) => d.id === domainId)
    // Pack の読込前・未公開の業種では、デモを始めないままモーダルを閉じない
    if (!pack) return
    userNavigatedRef.current += 1
    selectDomain(domainId)
    loadSampleFromPack(pack, true)
    focusRunReviewAfterDemoRef.current = true
    announce(`「${pack.short_name}」のデモ原稿を読み込みました。「${t('workbench.action.run_review')}」で審査を開始できます。`, 300)
    setDemoGuideOpen(false)
  }

  const commitLoadedCase = (nextCase: ReviewCase) => {
    setActiveCase(nextCase)
    syncCaseDrafts(nextCase)
    setSelectedFindingId(null)
    setFindingFilter('all')
    setExportSummary(null)
    setArtifactCheck(null)
    resetApprovalDraft()
    setAuthRequired(getLastWorkbenchAuthNeedsSignIn())
    refreshRecentCases()
  }

  const handleRunReview = async () => {
    if (!documentText.trim()) {
      setErrorMessage(t('workbench.error.empty_document'))
      return
    }
    cancelPendingOperations()
    const gen = requestGenRef.current
    setLoading(true)
    setErrorMessage(null)
    try {
      const regFile = regulationFile
      const masterAttachment = masterFile
      // 利用者が入力した原稿に、選択中 Pack のサンプル物件名を案件名として流用しない
      const caseTitle = title.trim() || t('workbench.title.untitled')
      // 規程ファイル・正本はファイル取込 API でだけ送れるため、どちらかがあれば原稿もファイルとして送る
      const created =
        regFile || masterAttachment
          ? await uploadWorkbenchCase({
              domain_id: selectedDomainId,
              title: caseTitle,
              custom_regulations: customRegulations,
              file: new File([documentText], 'draft.md', { type: 'text/markdown' }),
              regulationFile: regFile,
              masterFile: masterAttachment,
              enable_llm_review: llmReviewRequested,
              enable_web_iq: enableWebIq,
              review_model: requestedReviewModel,
            })
          : await createWorkbenchCase({
              domain_id: selectedDomainId,
              title: caseTitle,
              document: documentText,
              custom_regulations: customRegulations,
              auto_review: true,
              enable_llm_review: llmReviewRequested,
              enable_web_iq: enableWebIq,
              review_model: requestedReviewModel,
            })
      if (gen !== requestGenRef.current) return
      setCustomRegulations(created.custom_regulations)
      // 抽出済み規程本文が custom_regulations へ結合されたため、次回再結合を防ぐよう添付選択をクリア
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      if (masterAttachment) clearMasterFileSelection()
      commitLoadedCase(created)
      rememberWebIq(created.case_id, enableWebIq)
      setDocTab('visual')
      setActiveDrawer('none')
      announce(t('workbench.announce.review_complete').replace('{n}', String(created.findings.length)))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current) return
      handleApiError(err, 'workbench.error.review_failed')
    } finally {
      if (gen === requestGenRef.current) setLoading(false)
    }
  }

  // B4: 既存案件は同じ case_id のまま再審査し、取込済み Office 原本 (書式維持出力の元データ) を失わない
  // selectedMasterRowIndex: 正本の対象行が曖昧・未検出のときに利用者が選んだ行で突合し直す
  // iqLayerMode: 4IQ 積み上げバーで切り替えた積み上げ / masterSheetName: 正本の主テーブルとして突合するシート（空は自動選択）
  const handleReRunReview = async (options?: {
    selectedMasterRowIndex?: number
    iqLayerMode?: IqLayerMode
    masterSheetName?: string
  }) => {
    if (!activeCase || loading || mutating || applying || approving || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const expectedRevision = activeCase.revision
    // シートを切り替えるとサーバーが手動選択の行を解除するため、前のシートの行番号を送らない
    const selectedMasterRowIndex =
      options?.selectedMasterRowIndex ??
      (options?.masterSheetName !== undefined ? undefined : (activeCase.selected_master_row_index ?? undefined))
    const iqLayerMode = options?.iqLayerMode
    cancelPendingOperations()
    const gen = requestGenRef.current
    setLoading(true)
    setPendingIqMode(iqLayerMode ?? null)
    setErrorMessage(null)
    try {
      const updated = await reRunWorkbenchReview(targetCaseId, {
        expected_revision: expectedRevision,
        enable_llm_review: llmReviewRequested,
        enable_web_iq: webIqForActiveCase,
        review_model: requestedReviewModel,
        selected_master_row_index: selectedMasterRowIndex,
        iq_layer_mode: iqLayerMode,
        master_sheet_name: options?.masterSheetName,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      commitLoadedCase(updated)
      rememberWebIq(targetCaseId, webIqForActiveCase)
      setDocTab('visual')
      announce(
        iqLayerMode
          ? fillTemplate(t('workbench.iq_layer.announce'), {
              // 読み上げも再審査後の実績（ライブ Fabric / 添付 Excel・ライブ Work IQ / デモ会議メモ）どおりの段名と取得元にする
              layer: (() => {
                const key = iqLayerLabelKey(iqLayerMode, resolveIqProvenance(updated, enableWebIq || webIqForActiveCase))
                const source = t(`${key}_source`)
                return source && source !== `${key}_source` ? `${t(key)} · ${source}` : t(key)
              })(),
              n: updated.findings.length,
            })
          : t('workbench.announce.review_complete').replace('{n}', String(updated.findings.length)),
      )
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.review_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) {
        setLoading(false)
        setPendingIqMode(null)
      }
    }
  }

  // 観客参加ライブデモ: 正本 Excel の 1 セル（例: 住戸価格!F2）をその場で書き換え、即座に再審査して指摘の変化を見せる
  const handleUpdateMasterCell = async (input: {
    sheetName: string
    cellRef: string
    newValue: string
  }): Promise<boolean> => {
    if (!activeCase || loading || mutating || applying || approving || rechecking || deleting || workflowAction) return false
    if (activeCase.status === 'pending_review') return false
    // パーセント書式のセル（内部値 0.05 = 5%）は 100 倍化事故を防ぐため、画面からは書き換えない（Excel 側で編集する）
    const percentCell = activeCase.findings.some((finding) => {
      const citation = finding.master_citation
      return Boolean(
        citation &&
          isPercentCellKind(citation.cell_kind) &&
          (citation.sheet_name ?? '').trim() === input.sheetName &&
          (citation.cell_ref ?? '').trim() === input.cellRef,
      )
    })
    if (percentCell) {
      setErrorMessage(t('workbench.master_cell.percent_locked'))
      return false
    }
    const targetCaseId = activeCase.case_id
    const expectedRevision = activeCase.revision
    const iqLayerMode = activeCase.iq_layer_mode
    cancelPendingOperations()
    const gen = requestGenRef.current
    setWorkflowAction('master_cell')
    setErrorMessage(null)
    try {
      const updated = await updateWorkbenchMasterCell(targetCaseId, {
        sheet_name: input.sheetName,
        cell_ref: input.cellRef,
        new_value: input.newValue,
        expected_revision: expectedRevision,
        iq_layer_mode: iqLayerMode,
        enable_llm_review: llmReviewRequested,
        enable_web_iq: webIqForActiveCase,
        review_model: requestedReviewModel,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return false
      commitLoadedCase(updated)
      rememberWebIq(targetCaseId, webIqForActiveCase)
      setDocTab('visual')
      const receipt = fillTemplate(t('workbench.master_cell.announce'), {
        ref: `${input.sheetName}!${input.cellRef}`,
        value: input.newValue,
        n: updated.findings.length,
      })
      announce(receipt)
      // 観客にも変化が伝わるよう、読み上げに加えて画面にも通知を出す（読み上げは上の announce で済んでいる）
      pushToast(receipt, { announce: false, durationMs: 8000 })
      return true
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return false
      handleApiError(err, 'workbench.error.master_cell_failed')
      await resyncOnConflict(targetCaseId, gen, err)
      return false
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
    }
  }

  const describeRecheck = (nextCase: ReviewCase): string => {
    const summary = nextCase.recheck_summary
    if (!summary) return ''
    return t('workbench.recheck.summary')
      .replace('{resolved}', String(summary.resolved_count))
      .replace('{remaining}', String(summary.remaining_count))
      .replace('{new}', String(summary.new_count))
  }

  // 修正版（2 稿目）の非破壊再チェック: 原文の差分・採否・承認・表示中のタブは保持し、結果だけを受け取る
  const handleRecheckRevised = async () => {
    if (!activeCase || loading || mutating || applying || approving || rechecking || deleting || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setRechecking(true)
    setErrorMessage(null)
    try {
      // 修正版の再チェックは決定的ルールで行う（AI 確認候補は原文の審査でだけ出す）
      const updated = await reRunWorkbenchReview(targetCaseId, {
        expected_revision: activeCase.revision,
        target_source: 'revised',
        enable_llm_review: false,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase((prev) => (!prev || prev.case_id !== targetCaseId || updated.revision >= prev.revision ? updated : prev))
      refreshRecentCases()
      announce(describeRecheck(updated))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.recheck_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setRechecking(false)
    }
  }

  // 案件レコードと保管済み原本バイナリの完全削除（確認ダイアログ必須・復元不可）
  const handleDeleteCase = async () => {
    if (!activeCase || loading || mutating || applying || approving || rechecking || deleting || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const targetTitle = activeCase.title || activeCase.case_id
    if (!window.confirm(t('workbench.delete.confirm').replace('{title}', targetTitle))) return
    const gen = requestGenRef.current
    setDeleting(true)
    setErrorMessage(null)
    try {
      const result = await deleteWorkbenchCase(targetCaseId)
      forgetWebIq(targetCaseId)
      refreshRecentCases()
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      // 削除済み案件の原稿・独自規程を画面に残さない
      handleNewCase()
      const message = t('workbench.announce.case_deleted').replace('{title}', targetTitle)
      const receipt = result.binary_deleted ? `${message} ${t('workbench.announce.case_deleted_binary')}` : message
      announce(receipt)
      // 読み上げだけでなく、画面上にも削除の受領を残す（閉じるまで表示）
      setInfoBanner(receipt)
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.delete_failed')
    } finally {
      if (gen === requestGenRef.current) setDeleting(false)
    }
  }

  const handleFileUpload = async (file: File | undefined) => {
    if (!file) return
    cancelPendingOperations()
    const gen = requestGenRef.current
    setLoading(true)
    setErrorMessage(null)
    try {
      const regFile = regulationFile
      const masterAttachment = masterFile
      const created = await uploadWorkbenchCase({
        domain_id: selectedDomainId,
        title: title.trim() || file.name,
        custom_regulations: customRegulations,
        file,
        regulationFile: regFile,
        masterFile: masterAttachment,
        enable_llm_review: llmReviewRequested,
        enable_web_iq: enableWebIq,
        review_model: requestedReviewModel,
      })
      if (gen !== requestGenRef.current) return
      sampleDraftDomainIdRef.current = null
      setTitle(created.title)
      setDocumentText(created.original_document)
      setCustomRegulations(created.custom_regulations)
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      if (masterAttachment) clearMasterFileSelection()
      commitLoadedCase(created)
      rememberWebIq(created.case_id, enableWebIq)
      setDocTab('visual')
      setActiveDrawer('none')
      announce(t('workbench.announce.review_complete').replace('{n}', String(created.findings.length)))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current) return
      handleApiError(err, 'workbench.error.upload_failed')
    } finally {
      if (gen === requestGenRef.current) setLoading(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleResumeCase = async (caseId: string) => {
    if (!caseId) return
    userNavigatedRef.current += 1
    cancelPendingOperations()
    const gen = requestGenRef.current
    setLoading(true)
    setErrorMessage(null)
    resetApprovalDraft()
    try {
      const loaded = await getWorkbenchCase(caseId)
      if (gen !== requestGenRef.current) return
      sampleDraftDomainIdRef.current = null
      setSelectedDomainId(loaded.domain_id)
      setTitle(loaded.title)
      setDocumentText(loaded.original_document)
      setCustomRegulations(loaded.custom_regulations)
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      setActiveCase(loaded)
      syncCaseDrafts(loaded)
      setSelectedFindingId(null)
      setExportSummary(null)
      setDocTab(loaded.last_diff ? 'diff' : 'visual')
      setActiveDrawer((current) => (current === 'custom_reg' ? 'none' : current))
      setAuthRequired(getLastWorkbenchAuthNeedsSignIn())
    } catch (err: unknown) {
      if (gen !== requestGenRef.current) return
      handleApiError(err, 'workbench.error.load_domains')
    } finally {
      if (gen === requestGenRef.current) setLoading(false)
    }
  }

  const resyncOnConflict = async (caseId: string, gen: number, err: unknown) => {
    if (err instanceof WorkbenchApiError && err.status === 409) {
      try {
        const latest = await getWorkbenchCase(caseId)
        if (gen !== requestGenRef.current || activeCaseIdRef.current !== caseId) return
        setActiveCase(latest)
        syncCaseDrafts(latest)
        // リビジョン競合時は承認確認チェック・コメントを持ち越さず必ず再確認させる (B1-UI)
        resetApprovalDraft()
      } catch {
        // ignore follow-up fetch failure
      }
    }
  }

  const decisionLabel = (decision: FindingDecision, deleteMatch: boolean): string => {
    if (decision === 'accepted') {
      return deleteMatch ? t('workbench.decision.delete_accept') : t('workbench.decision.accept')
    }
    return decision === 'rejected' ? t('workbench.decision.reject') : t('workbench.count.pending')
  }

  const handleDecision = async (finding: ReviewFinding, decision: FindingDecision, deleteMatch = false) => {
    if (!activeCase || mutating || applying || approving || loading || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    const draftAtRequest = draftReplacements[finding.finding_id]
    setMutating(true)
    setErrorMessage(null)
    try {
      const updated = await updateWorkbenchFinding(targetCaseId, finding.finding_id, {
        decision,
        custom_replacement: deleteMatch ? '' : submittedReplacement(finding, draftReplacements),
        delete_match: deleteMatch,
        reviewer_comment: draftComments[finding.finding_id] ?? '',
        expected_revision: activeCase.revision,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase((prev) => (!prev || prev.case_id !== targetCaseId || updated.revision >= prev.revision ? updated : prev))
      const savedFinding = updated.findings.find((f) => f.finding_id === finding.finding_id)
      if (savedFinding) {
        // 下書きを保存結果（削除採用なら空）へ揃え、古い置換案が未保存の変更として残らないようにする。送信後の編集は保持する
        setDraftReplacements((prev) =>
          prev[finding.finding_id] === draftAtRequest
            ? { ...prev, [finding.finding_id]: storedReplacement(savedFinding) }
            : prev,
        )
      }
      setExportSummary(null)
      if (docTab === 'diff' && !updated.last_diff) {
        setDocTab('visual')
      }
      announce(
        t('workbench.announce.finding_updated')
          .replace('{id}', finding.finding_id)
          .replace('{decision}', decisionLabel(decision, deleteMatch)),
      )
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.decision_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setMutating(false)
    }
  }

  const isFindingDraftDirty = (f: ReviewFinding): boolean => {
    const baseRep = f.custom_replacement ?? f.suggested_replacement ?? ''
    const baseCom = f.reviewer_comment ?? ''
    const curRep = draftReplacements[f.finding_id] ?? baseRep
    const curCom = draftComments[f.finding_id] ?? baseCom
    return curRep !== baseRep || curCom !== baseCom
  }

  const handleAcceptAllAutoFixable = async () => {
    if (!activeCase || mutating || applying || approving || loading || workflowAction) return
    if (activeCase.status === 'pending_review') return
    // 事実確認が必須な項目 (requires_evidence=true)・AI確認候補・画面上で個別編集中の項目は一括自動採用から除外
    const candidates = activeCase.findings.filter(
      (f) =>
        f.decision === 'pending' &&
        !f.requires_evidence &&
        !isLlmCandidate(f) &&
        !isFindingDraftDirty(f) &&
        Boolean((f.suggested_replacement ?? '').trim()),
    )
    if (candidates.length === 0) return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setMutating(true)
    setErrorMessage(null)
    try {
      const updated = await bulkUpdateWorkbenchFindings(targetCaseId, {
        finding_ids: candidates.map((c) => c.finding_id),
        decision: 'accepted',
        expected_revision: activeCase.revision,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase(updated)
      setExportSummary(null)
      if (docTab === 'diff' && !updated.last_diff) {
        setDocTab('visual')
      }
      announce(t('workbench.announce.bulk_accepted').replace('{n}', String(candidates.length)))
      pushToast(t('workbench.announce.bulk_accepted').replace('{n}', String(candidates.length)), { announce: false })
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.decision_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setMutating(false)
    }
  }

  const handleApplyAccepted = async () => {
    if (!activeCase || mutating || applying || approving || loading || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setApplying(true)
    setErrorMessage(null)
    try {
      const updated = await applyWorkbenchFindings(targetCaseId, activeCase.revision)
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase((prev) => (!prev || prev.case_id !== targetCaseId || updated.revision >= prev.revision ? updated : prev))
      setExportSummary(null)
      setDocTab('diff')
      setActiveDrawer((current) => (current === 'custom_reg' ? 'none' : current))
      refreshRecentCases()
      const appliedMessage = t('workbench.announce.applied').replace(
        '{changed}',
        String(updated.apply_audit?.changed_lines ?? 0),
      )
      announce(appliedMessage)
      pushToast(appliedMessage, { announce: false })
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.apply_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setApplying(false)
    }
  }

  const openApprovalDialog = () => {
    setErrorMessage(null)
    setApprovalDialogOpen(true)
  }

  const openRequestDialog = () => {
    setErrorMessage(null)
    setRequestDialogOpen(true)
  }

  const handleApproveCase = async () => {
    if (!activeCase || mutating || applying || approving || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setApproving(true)
    setErrorMessage(null)
    try {
      const updated = await approveWorkbenchCase(targetCaseId, {
        approver_name: approverName.trim(),
        approval_comment: approvalComment.trim(),
        acknowledge_open_high: ackOpenHigh,
        acknowledge_office_exceptions: ackOfficeExceptions,
        expected_revision: activeCase.revision,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase(updated)
      setExportSummary(null)
      resetApprovalDraft()
      refreshRecentCases()
      // モーダルが閉じ、背景の inert が解除されてから読み上げる
      announce(t('workbench.announce.approved').replace('{rev}', String(updated.revision)), 300)
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.approve_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setApproving(false)
    }
  }

  // 2 人承認: 承認者へ回付し、承認者専用ポータルの共有リンク（このときだけ返る）を案件にひも付けて保持する
  const handleRequestApproval = async () => {
    if (!activeCase || mutating || applying || approving || loading || workflowAction) return
    if (activeCase.status === 'pending_review') return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setWorkflowAction('request')
    setErrorMessage(null)
    try {
      const result = await requestWorkbenchApproval(targetCaseId, {
        expected_revision: activeCase.revision,
        reviewer_email: reviewerEmail.trim() || undefined,
        request_comment: requestComment.trim() || undefined,
        acknowledge_open_high: ackOpenHigh,
        acknowledge_office_exceptions: ackOfficeExceptions,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase(result.case)
      setPortalLink({
        caseId: targetCaseId,
        requestId: result.case.review_request?.request_id ?? '',
        url: result.review_portal_url,
        deliveryMode: result.delivery_mode,
      })
      setExportSummary(null)
      setArtifactCheck(null)
      resetApprovalDraft()
      setReviewerEmail('')
      refreshRecentCases()
      announce(
        t('workbench.announce.approval_requested').replace(
          '{n}',
          String(result.case.review_request?.round_trip_count ?? 1),
        ),
        300,
      )
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.request_approval_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
    }
  }

  // 回付の取り下げ: 発行済みリンクはサーバー側で即時無効になり、案件は編集可能な状態へ戻る
  const handleWithdrawApproval = async () => {
    if (!activeCase || activeCase.status !== 'pending_review' || workflowAction || loading) return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setWorkflowAction('withdraw')
    setErrorMessage(null)
    try {
      const result = await withdrawWorkbenchApproval(targetCaseId, { expected_revision: activeCase.revision })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase(result.case)
      syncCaseDrafts(result.case)
      setPortalLink(null)
      refreshRecentCases()
      announce(t('workbench.announce.approval_withdrawn'))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.withdraw_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
    }
  }

  const handleCopyPortalLink = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url)
      announce(t('workbench.dual.copied'))
    } catch {
      // クリップボードを使えない環境では、手動コピーできるようリンク欄を選択状態にする
      portalLinkInputRef.current?.focus()
      portalLinkInputRef.current?.select()
    }
  }

  // 差し戻し後・反映後に Word 等で修正した 2 稿目を同じ案件へ取り込み、前稿との差分と再審査結果を受け取る
  const handleRevisionUpload = async (file: File | undefined) => {
    const resetInput = () => {
      if (revisionFileInputRef.current) revisionFileInputRef.current.value = ''
    }
    if (!file || !activeCase || activeCase.status === 'pending_review') {
      resetInput()
      return
    }
    if (!isAcceptedIntakeFile(file.name)) {
      setErrorMessage(t('workbench.error.unsupported_file'))
      resetInput()
      return
    }
    const targetCaseId = activeCase.case_id
    const expectedRevision = activeCase.revision
    cancelPendingOperations()
    const gen = requestGenRef.current
    setWorkflowAction('revision')
    setErrorMessage(null)
    try {
      const result = await uploadWorkbenchRevision(targetCaseId, {
        file,
        expected_revision: expectedRevision,
        enable_llm_review: llmReviewRequested,
        enable_web_iq: webIqForActiveCase,
        review_model: requestedReviewModel,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      sampleDraftDomainIdRef.current = null
      setDocumentText(result.case.original_document)
      setPortalLink(null)
      commitLoadedCase(result.case)
      rememberWebIq(targetCaseId, webIqForActiveCase)
      setDocTab('visual')
      announce(t('workbench.announce.revision_uploaded').replace('{n}', String(result.case.findings.length)))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.revision_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
      resetInput()
    }
  }

  // 提出直前のファイルを、承認時に固定保存した提出版と SHA-256 でバイナリ照合する（案件は変更しない）
  const handleVerifyArtifact = async (file: File | undefined) => {
    const resetInput = () => {
      if (artifactFileInputRef.current) artifactFileInputRef.current.value = ''
    }
    if (!file || !activeCase || workflowAction) {
      resetInput()
      return
    }
    const targetCaseId = activeCase.case_id
    const pinnedSha = activeCase.approved_artifact_sha256 ?? ''
    const gen = requestGenRef.current
    setWorkflowAction('verify')
    setErrorMessage(null)
    setArtifactCheck(null)
    try {
      const result = await verifyWorkbenchArtifact(targetCaseId, file)
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setArtifactCheck({ caseId: targetCaseId, sha: pinnedSha, result })
      announce(t(ARTIFACT_STATUS_TITLE_KEY[resolveArtifactVerifyStatus(result, pinnedSha).status]))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.verify_failed')
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
      resetInput()
    }
  }

  // 表示中の案件へ正本を添付・差し替えし、構造化突合付きの再審査結果を受け取る
  const handleAttachMaster = async (file: File | undefined) => {
    const resetInput = () => {
      if (caseMasterInputRef.current) caseMasterInputRef.current.value = ''
    }
    if (!file || !activeCase || activeCase.status === 'pending_review') {
      resetInput()
      return
    }
    if (!isAcceptedMasterFile(file.name)) {
      setErrorMessage(t('workbench.error.unsupported_file'))
      resetInput()
      return
    }
    const targetCaseId = activeCase.case_id
    const expectedRevision = activeCase.revision
    cancelPendingOperations()
    const gen = requestGenRef.current
    setWorkflowAction('master')
    setErrorMessage(null)
    try {
      const result = await attachWorkbenchMasterData(targetCaseId, {
        masterFile: file,
        expected_revision: expectedRevision,
        enable_llm_review: llmReviewRequested,
        enable_web_iq: webIqForActiveCase,
        review_model: requestedReviewModel,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      commitLoadedCase(result.case)
      rememberWebIq(targetCaseId, webIqForActiveCase)
      setDocTab('visual')
      announce(t('workbench.announce.master_attached').replace('{n}', String(result.case.findings.length)))
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.master_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setWorkflowAction(null)
      resetInput()
    }
  }

  const handleIntakeMasterFile = (file: File | undefined) => {
    if (!file) return
    if (!isAcceptedMasterFile(file.name)) {
      setErrorMessage(t('workbench.error.unsupported_file'))
      clearMasterFileSelection()
      return
    }
    setErrorMessage(null)
    setMasterFile(file)
  }

  const redlineModeLabel = (mode: string | undefined): string =>
    mode === 'preserved_docx' || mode === 'generated_docx' ? t(`workbench.export.redline_mode.${mode}`) : ''

  const shortSha = (sha: string | undefined): string => (sha ? `${sha.slice(0, 16)}…` : '—')

  // 承認済み提出版・反映件数ヘッダーの無い出力では「0 件反映」と偽らず、実際に返った情報だけで要約する
  const exportHeadline = (format: SummarizedExportFormat, result: ExportDownloadResult): string => {
    if (result.isApprovedArtifact) {
      return fillTemplate(t('workbench.export.approved_artifact_summary'), {
        sha: shortSha(result.artifactSha256 || activeCase?.approved_artifact_sha256),
      })
    }
    if (!result.patchCountsReported) return t('workbench.export.no_patch_counts')
    return t(format === 'docx_redline' ? 'workbench.export.redline_summary' : 'workbench.export.original_summary').replace(
      '{n}',
      String(result.patchedCount),
    )
  }

  const describeExport = (format: SummarizedExportFormat, result: ExportDownloadResult): string => {
    const headline = exportHeadline(format, result)
    const qualifier =
      format === 'docx_redline'
        ? redlineModeLabel(result.redlineMode)
        : result.preservedFormat
          ? `.${result.preservedFormat.toUpperCase()}`
          : ''
    const parts = [qualifier ? `${headline} (${qualifier})` : headline]
    if (result.skippedFormulaCount > 0) {
      parts.push(t('workbench.export.skipped_formula').replace('{n}', String(result.skippedFormulaCount)))
    }
    if (result.unmappedCount > 0) parts.push(t('workbench.export.unmapped').replace('{n}', String(result.unmappedCount)))
    if (result.conflictedCount > 0) {
      parts.push(t('workbench.export.conflicted').replace('{n}', String(result.conflictedCount)))
    }
    if (result.appendedNotes > 0) {
      parts.push(t('workbench.export.appended_notes').replace('{n}', String(result.appendedNotes)))
    }
    return parts.join(' / ')
  }

  const handleExport = async (format: ExportFormat) => {
    if (!activeCase || exportingFormat || mutating || applying || approving || loading || rechecking || deleting) return
    const targetCaseId = activeCase.case_id
    const targetRevision = activeCase.revision
    const gen = requestGenRef.current
    setExportingFormat(format)
    setErrorMessage(null)
    try {
      const result = await downloadWorkbenchExport(targetCaseId, format, targetRevision, {
        sourceBinaryExt: activeCase.source_binary_ext,
        approvedArtifactFilename: activeCase.status === 'approved' ? activeCase.approved_artifact_filename : undefined,
        shouldCommit: () => gen === requestGenRef.current && activeCaseIdRef.current === targetCaseId,
      })
      // 出力中に案件が切り替わった場合は古い結果を破棄する
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      if ((format === 'original' || format === 'docx_redline') && result) {
        setExportSummary({ caseId: targetCaseId, revision: targetRevision, format, result })
        const exportMessage = describeExport(format, result)
        announce(exportMessage)
        pushToast(exportMessage, { announce: false })
      } else {
        const exportMessage = t('workbench.announce.exported').replace('{format}', EXPORT_FORMAT_LABEL[format])
        announce(exportMessage)
        pushToast(exportMessage, { announce: false })
      }
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setExportSummary(null)
      handleApiError(err, 'workbench.error.export_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setExportingFormat(null)
    }
  }

  // 原稿を再編集（取込済みテキストは保持したまま案件を閉じる）
  const handleResetCase = () => {
    cancelPendingOperations()
    setActiveCase(null)
    setSelectedFindingId(null)
    setDocTab('visual')
    resetApprovalDraft()
    setExportSummary(null)
    setErrorMessage(null)
  }

  // 新規案件（原稿・タイトル・独自規程・添付規程ファイル・正本の選択もすべてクリア）
  const handleNewCase = () => {
    sampleDraftDomainIdRef.current = null
    handleResetCase()
    setTitle('')
    setDocumentText('')
    setCustomRegulations('')
    setRegulationFile(null)
    if (regFileInputRef.current) regFileInputRef.current.value = ''
    clearMasterFileSelection()
  }

  // 表示順は「公開阻止 → 要確認 → 参考（却下済みを含む）」。却下・取り消しの直後も finding_id を保ったまま並び替える
  const searchTermList = useMemo(() => searchTerms(searchQuery), [searchQuery])
  const searchActive = searchTermList.length > 0
  const filteredFindings = useMemo(() => {
    const sorted = sortFindingsByDecisionBucket(activeCase?.findings ?? [])
    const list = searchTermList.length > 0 ? sorted.filter((f) => findingMatchesSearch(f, searchTermList)) : sorted
    if (findingFilter === 'block_publish' || findingFilter === 'needs_review' || findingFilter === 'reference') {
      return list.filter((f) => findingDecisionBucket(f) === findingFilter)
    }
    if (findingFilter === 'confirmed') return list.filter((f) => !isLlmCandidate(f))
    if (findingFilter === 'llm_candidate') return list.filter((f) => isLlmCandidate(f))
    if (findingFilter === 'pending') return list.filter((f) => f.decision === 'pending')
    if (findingFilter === 'high') return list.filter((f) => f.severity === 'high')
    if (findingFilter === 'accepted') return list.filter((f) => f.decision === 'accepted')
    return list
  }, [activeCase, findingFilter, searchTermList])

  // 採否の変更後も画面上の件数がずれないよう、指摘ごとの意思決定バケットから数え直す
  const bucketCounts = useMemo(() => {
    const tally: Record<DecisionBucket, number> = { block_publish: 0, needs_review: 0, reference: 0 }
    for (const finding of activeCase?.findings ?? []) tally[findingDecisionBucket(finding)] += 1
    return tally
  }, [activeCase])

  const openHighCount = useMemo(() => {
    const baseOpen = (activeCase?.findings ?? []).filter((f) => f.severity === 'high' && f.decision === 'pending').length
    const newIds = new Set(activeCase?.recheck_summary?.new_finding_ids ?? [])
    const recheckNewHigh = (activeCase?.revised_recheck_findings ?? []).filter(
      (f) => newIds.has(f.finding_id) && f.severity === 'high',
    ).length
    return baseOpen + recheckNewHigh
  }, [activeCase])

  const autoFixablePendingCount = useMemo(
    () =>
      (activeCase?.findings ?? []).filter((f) => {
        if (
          f.decision !== 'pending' ||
          f.requires_evidence ||
          isLlmCandidate(f) ||
          !(f.suggested_replacement ?? '').trim()
        ) {
          return false
        }
        const baseRep = f.custom_replacement ?? f.suggested_replacement ?? ''
        const baseCom = f.reviewer_comment ?? ''
        const curRep = draftReplacements[f.finding_id] ?? baseRep
        const curCom = draftComments[f.finding_id] ?? baseCom
        return curRep === baseRep && curCom === baseCom
      }).length,
    [activeCase, draftReplacements, draftComments],
  )

  // 根拠ソース帯で「照合済」と並べて、引用条文を確認できなかった指摘の件数を隠さず示す
  const unverifiedStatuteCount = useMemo(
    () =>
      (activeCase?.findings ?? []).filter(
        (f) => f.statutory_reference && statuteVerificationStatus(f.statutory_reference) === 'article_not_found',
      ).length,
    [activeCase],
  )

  const latestValidApproval = useMemo(
    () => (activeCase?.approval_history ?? []).slice().reverse().find((a) => a.valid) ?? null,
    [activeCase],
  )
  const hasInvalidatedApproval = Boolean(
    !latestValidApproval && (activeCase?.approval_history?.length ?? 0) > 0,
  )

  const workflowStage = useMemo(() => {
    if (!activeCase) return 0
    if (activeCase.status === 'approved' && latestValidApproval && activeCase.approval_chain_valid !== false) return 4
    if (activeCase.status === 'applied' || activeCase.status === 'approved' || activeCase.status === 'pending_review') {
      return 3
    }
    if (activeCase.status === 'reviewed' || activeCase.status === 'returned') return 2
    return 1
  }, [activeCase, latestValidApproval])

  const officeExceptions = useMemo<OfficeExceptionGroups>(() => {
    const audit = activeCase?.office_patch_audit
    return {
      skippedFormula: audit?.skipped_formula_finding_ids ?? [],
      unmapped: audit?.unmapped_finding_ids ?? [],
      conflicted: audit?.conflicted_finding_ids ?? [],
    }
  }, [activeCase])

  const selectedLine = useMemo(() => {
    if (!activeCase || !selectedFindingId) return null
    return activeCase.findings.find((f) => f.finding_id === selectedFindingId)?.line_number ?? null
  }, [activeCase, selectedFindingId])

  const renderedDocumentLines = useMemo(() => {
    const text = docTab === 'revised' ? activeCase?.revised_document || documentText : activeCase?.original_document || documentText
    return text.split('\n')
  }, [activeCase, docTab, documentText])

  // 指摘 ↔ 原稿行の双方向同期: 選択した側と反対側のペインを該当位置までスクロールする
  const selectFinding = (finding: ReviewFinding, origin: SelectionOrigin) => {
    setSelectedFindingId(finding.finding_id)
    if (origin !== 'line' && finding.line_number != null && (docTab === 'diff' || docTab === 'revision_diff')) {
      setDocTab('visual')
    }
    if (origin === 'line' && !filteredFindings.some((f) => f.finding_id === finding.finding_id)) {
      setFindingFilter('all')
      setSearchQuery('')
    }
    // 1 列表示では資料の行やキーボード移動（Alt+↑↓ 等）で選んだ指摘を見せるため、指摘一覧へ切り替える
    const wideLayout = typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 64rem)').matches
    if (origin === 'line' || (origin === 'keyboard' && !wideLayout)) setMobilePane('findings')
    setScrollRequest((prev) => ({
      line: origin === 'line' ? null : finding.line_number,
      findingId: origin === 'card' ? null : finding.finding_id,
      // j / k・Alt+↑↓ で選んだ指摘はカードへフォーカスも移し、選択表示と a / r / e の対象をずらさない
      focusFinding: origin === 'keyboard',
      nonce: (prev?.nonce ?? 0) + 1,
    }))
  }

  const reloadDomains = async (selectId?: string, expectedNav?: number) => {
    const seq = ++domainReloadSeqRef.current
    const navBefore = expectedNav ?? userNavigatedRef.current
    try {
      const res = await fetchDomainPacks()
      if (seq !== domainReloadSeqRef.current) return
      applyDomainPacks(res)
      const has = (domainId: string | null) => Boolean(domainId) && res.domains.some((d) => d.id === domainId)
      const currentId = selectedDomainIdRef.current
      if (selectId && has(selectId) && userNavigatedRef.current === navBefore) {
        selectDomain(selectId)
      } else if (!has(currentId) && activeCaseDomainIdRef.current !== currentId) {
        // 選択中の Pack が消えた（削除・サインアウト）場合は既定 Pack へ戻す。表示中案件の Pack なら案件を参照用に残す
        selectDomain(res.default_domain_id || DEFAULT_DOMAIN_ID)
      }
    } catch (err: unknown) {
      if (seq !== domainReloadSeqRef.current) return
      setErrorMessage(err instanceof Error && err.message ? err.message : tRef.current('workbench.error.load_domains'))
    }
  }
  reloadDomainsRef.current = reloadDomains

  const selectFindingFromLine = (findingId: string) => {
    const finding = activeCase?.findings.find((f) => f.finding_id === findingId)
    if (finding) selectFinding(finding, 'line')
  }

  useEffect(() => {
    if (!scrollRequest) return
    const behavior: ScrollBehavior = prefersReducedMotion() ? 'auto' : 'smooth'
    if (scrollRequest.line != null) {
      const lineEl =
        document.getElementById(`wb-doc-line-${scrollRequest.line}`) ??
        document.getElementById(`wb-visual-line-${scrollRequest.line}`)
      scrollElementIntoView(lineEl, { block: 'center', behavior })
    }
    if (scrollRequest.findingId) {
      const card = document.getElementById(`wb-finding-${scrollRequest.findingId}`)
      scrollElementIntoView(card, { block: 'nearest', behavior })
      if (scrollRequest.focusFinding && card) {
        // スクロールは上で（滑らかに）行うため、フォーカス移動では二重にスクロールさせない
        card.focus({ preventScroll: typeof card.scrollIntoView === 'function' })
      }
    }
  }, [scrollRequest])

  useEffect(() => {
    if (searchFocusRequest === 0) return
    const input = searchInputRef.current
    input?.focus()
    input?.select()
  }, [searchFocusRequest])

  keyNavRef.current = (direction) => {
    if (!activeCase || filteredFindings.length === 0) return false
    const currentIndex = filteredFindings.findIndex((f) => f.finding_id === selectedFindingId)
    const nextIndex =
      currentIndex < 0
        ? direction === 1
          ? 0
          : filteredFindings.length - 1
        : Math.min(Math.max(currentIndex + direction, 0), filteredFindings.length - 1)
    if (nextIndex === currentIndex) {
      const wideLayout = typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 64rem)').matches
      if (!wideLayout && mobilePane !== 'findings') {
        selectFinding(filteredFindings[nextIndex], 'keyboard')
      }
      return true
    }
    const next = filteredFindings[nextIndex]
    selectFinding(next, 'keyboard')
    announce(
      t('workbench.announce.finding_selected')
        .replace('{index}', String(nextIndex + 1))
        .replace('{total}', String(filteredFindings.length))
        .replace('{id}', next.finding_id)
        .replace('{title}', next.title),
    )
    return true
  }

  // WCAG 2.1.4 準拠: 修飾キー付き Alt+ArrowDown/Up はペイン横断、単一文字の j/k/a/r/e は指摘ペイン内、
  // / と ? はワークベンチ内にフォーカスがあるときだけ有効。入力欄での入力中とモーダル表示中は反応しない
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing) return
      const isModifierNav = event.altKey && !event.ctrlKey && !event.metaKey && (event.key === 'ArrowDown' || event.key === 'ArrowUp')
      const plainKey = !event.altKey && !event.ctrlKey && !event.metaKey
      const isSingleKeyNav = plainKey && (event.key === 'j' || event.key === 'k')
      const isPaneShortcut = plainKey && (event.key === 'a' || event.key === 'r' || event.key === 'e')
      const isWorkbenchShortcut = plainKey && (event.key === '/' || event.key === '?')
      if (!isModifierNav && !isSingleKeyNav && !isPaneShortcut && !isWorkbenchShortcut) return
      const target = event.target
      if (
        target instanceof Element &&
        target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')
      ) {
        return
      }
      if (document.querySelector('dialog[open]')) return
      if (isWorkbenchShortcut) {
        const root = rootRef.current
        if (!root || !(target instanceof Node) || !root.contains(target)) return
        if (shortcutRef.current(event.key, target)) event.preventDefault()
        return
      }
      if (isSingleKeyNav || isPaneShortcut) {
        const pane = findingsPaneRef.current
        if (!pane || !(target instanceof Node) || !pane.contains(target)) {
          return
        }
      }
      if (isPaneShortcut) {
        if (shortcutRef.current(event.key, target)) event.preventDefault()
        return
      }
      const dir: 1 | -1 = event.key === 'j' || event.key === 'ArrowDown' ? 1 : -1
      if (keyNavRef.current(dir)) {
        event.preventDefault()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  const canDropFile = !activeCase && !loading

  const handleDragEnter = (event: ReactDragEvent<HTMLElement>) => {
    if (!canDropFile || !dragHasFiles(event)) return
    event.preventDefault()
    dragDepthRef.current += 1
    setIsDragOver(true)
  }

  const handleDragOver = (event: ReactDragEvent<HTMLElement>) => {
    if (!canDropFile || !dragHasFiles(event)) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
  }

  const handleDragLeave = (event: ReactDragEvent<HTMLElement>) => {
    if (!canDropFile || !dragHasFiles(event)) return
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) setIsDragOver(false)
  }

  const handleDrop = (event: ReactDragEvent<HTMLElement>) => {
    // テキストのドラッグ＆ドロップ（原稿欄・タイトル欄への挿入）はブラウザ既定動作に任せる
    if (!canDropFile || !dragHasFiles(event)) return
    event.preventDefault()
    dragDepthRef.current = 0
    setIsDragOver(false)
    const file = event.dataTransfer.files?.[0]
    if (!file) return
    if (!isAcceptedIntakeFile(file.name)) {
      setErrorMessage(t('workbench.error.unsupported_file'))
      return
    }
    void handleFileUpload(file)
  }

  const busy = loading || mutating || applying || approving || rechecking || deleting || workflowAction !== null
  const exportDisabled = exportingFormat !== null || busy
  const caseMenu = useDisclosureMenu(activeCase?.case_id ?? null)
  const exportMenu = useDisclosureMenu(activeCase?.case_id ?? null)
  // 資料の表示切替（赤入れプレビュー / 原稿 / 修正後 / 差分）は focusgroup 非対応ブラウザでも矢印キーで移動できるようにする
  useToolbarFocus(
    docToolbarRef,
    `${activeCase?.case_id ?? ''}:${activeCase?.revision_diff ? 'revision' : 'base'}:${docTab}`,
  )
  // 回付中はサーバーと同じく採否変更・反映・再審査・削除を UI でもロックする（取り下げると再開できる）
  const caseLocked = activeCase?.status === 'pending_review'
  const editDisabled = busy || caseLocked
  const reviewRequest = activeCase?.review_request ?? null
  const latestReturn = useMemo(
    () =>
      (activeCase?.review_decisions ?? [])
        .slice()
        .reverse()
        .find((record) => record.decision === 'returned') ?? null,
    [activeCase],
  )
  // 単独承認は「⋯」メニュー（閉じるとアンマウント）から開くため、ダイアログを閉じたらフォーカスを「⋯」へ戻す
  const approvalDialogWasOpenRef = useRef(false)
  const caseMenuTriggerRef = caseMenu.triggerRef
  useEffect(() => {
    if (approvalDialogOpen) {
      approvalDialogWasOpenRef.current = true
      return
    }
    if (!approvalDialogWasOpenRef.current) return
    approvalDialogWasOpenRef.current = false
    if (!document.activeElement || document.activeElement === document.body) caseMenuTriggerRef.current?.focus()
  }, [approvalDialogOpen, caseMenuTriggerRef])
  const visiblePortalUrl =
    portalLink &&
    activeCase &&
    caseLocked &&
    portalLink.caseId === activeCase.case_id &&
    (!portalLink.requestId || !reviewRequest || portalLink.requestId === reviewRequest.request_id)
      ? resolvePortalUrl(portalLink.url, window.location.origin)
      : null
  const visiblePortalDeliveryMode = visiblePortalUrl ? portalLink?.deliveryMode : undefined
  const approvedArtifactSha =
    activeCase?.status === 'approved' ? (activeCase.approved_artifact_sha256 ?? '').trim() : ''
  const visibleArtifactCheck =
    artifactCheck && activeCase && artifactCheck.caseId === activeCase.case_id && artifactCheck.sha === approvedArtifactSha
      ? artifactCheck.result
      : null
  const visibleArtifactView = visibleArtifactCheck
    ? resolveArtifactVerifyStatus(visibleArtifactCheck, approvedArtifactSha)
    : null
  const requestApprovalDisabled =
    busy || caseLocked || Boolean(activeCase?.status === 'approved' && latestValidApproval)
  const masterDataset = activeCase?.master_dataset ?? null
  const masterRowCount = masterDataset?.row_count ?? 0
  // 正本の対象行が特定できない（曖昧・未検出）ときだけ、折りたたまずに行の選び直しを促す
  const masterNeedsAction = Boolean(
    masterDataset && masterDataset.match_status !== 'matched' && masterDataset.match_status !== 'manual',
  )
  // 正本セルのライブ編集は添付済みの Excel 正本だけ（CSV・Fabric の正本・回付中は対象外）
  const canEditMasterCell = Boolean(masterDataset && /\.xlsx$/i.test(masterDataset.filename.trim()) && !caseLocked)
  const currentIqMode: IqLayerMode = activeCase?.iq_layer_mode ?? 'full_4iq'
  const handleSelectMasterSheet = (sheetName: string) => {
    if (sheetName === (activeCase?.master_sheet_name ?? '')) return
    void handleReRunReview({ masterSheetName: sheetName })
  }
  const submitMasterRowNumber = () => {
    const rowNumber = Number(masterRowInput.trim())
    if (!Number.isInteger(rowNumber) || rowNumber < 1 || rowNumber > masterRowCount) {
      setErrorMessage(fillTemplate(t('workbench.master.row_number_invalid'), { n: masterRowCount }))
      return
    }
    void handleReRunReview({ selectedMasterRowIndex: rowNumber })
  }
  // 正本の対象行の選び直し: 候補行の選択・候補外の行番号指定（1 始まり）・手動選択の解除（0 で自動同定へ戻す）
  const masterRowControls = masterDataset ? (
    <>
      {masterDataset.candidate_rows.length > 0 && (
        <>
          <label htmlFor={masterRowSelectId} className="visually-hidden">
            {t('workbench.master.row_select_label')}
          </label>
          <select
            id={masterRowSelectId}
            value=""
            disabled={editDisabled}
            onChange={(e) => {
              const rowIndex = Number.parseInt(e.target.value, 10)
              if (Number.isInteger(rowIndex)) void handleReRunReview({ selectedMasterRowIndex: rowIndex })
            }}
            className="wb-field-auto-select min-w-0 max-w-full truncate rounded-full border border-amber-500/55 bg-[var(--panel-bg)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
          >
            <option value="">{t('workbench.master.row_placeholder')}</option>
            {masterDataset.candidate_rows.map((row) => (
              <option key={row.row_index} value={String(row.row_index)}>
                {row.preview ? `${row.key} — ${row.preview}` : row.key}
              </option>
            ))}
          </select>
        </>
      )}
      {masterRowCount > masterDataset.candidate_rows.length && (
        <form
          noValidate
          className="inline-flex items-center gap-1"
          onSubmit={(event) => {
            event.preventDefault()
            submitMasterRowNumber()
          }}
        >
          <label htmlFor={masterRowNumberId} className="visually-hidden">
            {fillTemplate(t('workbench.master.row_number_label'), { n: masterRowCount })}
          </label>
          <input
            id={masterRowNumberId}
            type="number"
            inputMode="numeric"
            min={1}
            max={masterRowCount}
            step={1}
            value={masterRowInput}
            disabled={editDisabled}
            placeholder={`1–${masterRowCount}`}
            onChange={(e) => setMasterRowInput(e.target.value)}
            className="w-20 rounded-full border border-[var(--input-border)] bg-[var(--input-bg)] px-2.5 py-1 text-[11px] tabular-nums text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={editDisabled || !masterRowInput.trim()}
            className="inline-flex items-center rounded-full border border-[var(--panel-border)] px-2 py-0.5 font-semibold text-[var(--text-primary)] transition hover:bg-[var(--panel-strong)] disabled:opacity-50"
          >
            {t('workbench.master.row_number_submit')}
          </button>
        </form>
      )}
      {masterDataset.match_status === 'manual' && (
        <button
          type="button"
          onClick={() => void handleReRunReview({ selectedMasterRowIndex: 0 })}
          disabled={editDisabled}
          className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] px-2 py-0.5 font-semibold text-[var(--text-secondary)] transition hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)] disabled:opacity-50"
        >
          <RotateCcw className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>{t('workbench.master.reset_auto')}</span>
        </button>
      )}
    </>
  ) : null
  // 正本の突合状況（添付・差し替え・対象行の選び直し）。行の選び直しが必要なときだけ折りたたみの外に出す
  const masterStatusGroup =
    activeCase && (masterDataset || !caseLocked) ? (
      <div
        role="group"
        aria-label={t('workbench.master.status_label')}
        className="flex flex-wrap items-center gap-x-2 gap-y-1.5 text-[11px]"
      >
        {masterDataset &&
        (masterDataset.match_status === 'matched' || masterDataset.match_status === 'manual') ? (
          <>
            <span className="inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-full border border-teal-600/40 bg-teal-500/10 px-2.5 py-0.5 font-semibold text-teal-800 dark:text-teal-200">
              <FileSpreadsheet className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">
                {fillTemplate(t('workbench.master.matched'), {
                  filename: masterDataset.filename,
                  key: masterDataset.matched_record_key,
                })}
              </span>
              {masterDataset.match_status === 'manual' && (
                <span className="shrink-0 rounded-full border border-teal-600/35 px-1.5 text-[10px] font-medium">
                  {t('workbench.master.manual_suffix')}
                </span>
              )}
            </span>
            {/* 手動選択後も対象行を選び直せ、自動判定へ戻せる */}
            {masterDataset.match_status === 'manual' && masterRowControls}
          </>
        ) : masterDataset ? (
          <div className="flex basis-full flex-wrap items-center gap-2 rounded-xl border border-amber-500/45 bg-amber-500/10 px-2.5 py-1.5 text-amber-900 dark:text-amber-200">
            <p className="flex min-w-0 flex-1 basis-[240px] items-start gap-1.5">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">
                <span className="font-semibold">{masterDataset.filename}</span>{' '}
                {masterDataset.match_status === 'ambiguous'
                  ? t('workbench.master.ambiguous').replace('{n}', String(masterDataset.candidate_rows.length))
                  : t('workbench.master.not_found')}
              </span>
            </p>
            {masterRowControls}
          </div>
        ) : (
          <span className="text-[var(--text-muted)]">{t('workbench.master.none')}</span>
        )}
        {!caseLocked && (
          <button
            type="button"
            onClick={() => caseMasterInputRef.current?.click()}
            disabled={editDisabled}
            className="inline-flex items-center gap-1 rounded-full border border-teal-600/35 px-2 py-0.5 font-semibold text-teal-800 transition hover:bg-teal-500/10 disabled:opacity-50 dark:text-teal-200"
          >
            <FileSpreadsheet className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span>
              {workflowAction === 'master'
                ? t('workbench.master.attaching')
                : masterDataset
                  ? t('workbench.master.replace')
                  : t('workbench.master.attach')}
            </span>
          </button>
        )}
      </div>
    ) : null
  const llmEvidence = activeCase?.evidence_sources.find((src) => src.source === 'foundry_llm') ?? null
  const twoTierActive = Boolean(llmEvidence && llmEvidence.state !== 'fallback')
  const canRecheckRevised = Boolean(
    activeCase && (activeCase.apply_audit || activeCase.status === 'applied' || activeCase.status === 'approved'),
  )
  const revisedRecheck = activeCase?.recheck_summary?.target_source === 'revised' ? activeCase.recheck_summary : null
  const recheckNewFindings = revisedRecheck
    ? (activeCase?.revised_recheck_findings ?? []).filter((f) => revisedRecheck.new_finding_ids.includes(f.finding_id))
    : []
  const coverage = activeCase?.coverage ?? null
  const manualCustomRules = activeCase?.unverified_custom_rules ?? []
  const coverageUnitKey = coverage ? COVERAGE_UNIT_KEY[coverage.source_format] : undefined
  const coverageUnit = coverageUnitKey ? t(coverageUnitKey) : (coverage?.unit_label ?? '')
  const coverageHasDetails = Boolean(
    (coverage && (coverage.exclusions.length > 0 || coverage.preserved_original_reason)) || manualCustomRules.length > 0,
  )
  const coverageExpanded = coverageHasDetails && coverageExpandedCaseId === activeCase?.case_id
  const canExportOriginal = Boolean(activeCase?.has_preserved_source_binary && activeCase.source_binary_ext)
  const originalExtLabel = (activeCase?.source_binary_ext ?? '').toUpperCase()
  const binaryUnavailableNote =
    activeCase && !activeCase.has_preserved_source_binary ? (activeCase.source_binary_note ?? '').trim() : ''
  const showBinaryNote = Boolean(binaryUnavailableNote && binaryNoteCaseId === activeCase?.case_id)
  const visibleExportSummary =
    exportSummary &&
    activeCase &&
    exportSummary.caseId === activeCase.case_id &&
    exportSummary.revision === activeCase.revision
      ? exportSummary
      : null
  const visibleRedlineModeLabel =
    visibleExportSummary?.format === 'docx_redline' ? redlineModeLabel(visibleExportSummary.result.redlineMode) : ''
  const exportSummaryHasWarnings = Boolean(
    visibleExportSummary &&
      (visibleExportSummary.result.skippedFormulaCount > 0 ||
        visibleExportSummary.result.unmappedCount > 0 ||
        visibleExportSummary.result.conflictedCount > 0),
  )
  const foundryActiveCount = enableLlmReview ? 1 : 0
  const customRegPending = Boolean(
    activeCase && (regulationFile || customRegulations.trim() !== (activeCase.custom_regulations ?? '').trim()),
  )

  const reviewModelLabel = (model: ReviewModelOption): string => {
    const roleKey = REVIEW_MODEL_ROLES.has(model.role) ? model.role : 'custom'
    const base = `${model.id} · ${t(`workbench.model.role.${roleKey}`)}`
    return model.is_default === 'true' ? `${base} (${t('workbench.model.default_suffix')})` : base
  }

  const renderModelOptions = () =>
    reviewModels.map((model) => (
      <option key={model.id} value={model.id}>
        {reviewModelLabel(model)}
      </option>
    ))

  const exportButtonClass =
    'inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:cursor-not-allowed disabled:opacity-50 motion-safe:active:scale-[0.98]'
  const primaryExportButtonClass =
    'inline-flex items-center gap-1 rounded-full border border-[var(--accent)]/50 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-semibold text-[var(--accent-strong)] transition hover:border-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50 motion-safe:active:scale-[0.98]'

  const severityLabel = (severity: SeverityLevel): string =>
    tx(SEVERITY_LABEL[severity].key, SEVERITY_LABEL[severity].fallback)
  // コピーの成否は吹き出し（role="status"）で読み上げ済みのため、通知は画面表示だけにする
  const notifyCopyResult = (ok: boolean, successMessage: string) =>
    pushToast(
      ok
        ? successMessage
        : tx('workbench.copy.failed_detail', 'クリップボードに書き込めませんでした。ブラウザの権限を確認してください。'),
      { tone: ok ? 'success' : 'error', announce: false },
    )
  const isEditorOpen = (finding: ReviewFinding): boolean =>
    editorOpenIds[finding.finding_id] ?? hasSavedCustomization(finding)
  const toggleEditor = (finding: ReviewFinding) =>
    setEditorOpenIds((prev) => ({
      ...prev,
      [finding.finding_id]: !(prev[finding.finding_id] ?? hasSavedCustomization(finding)),
    }))

  // a / r / e の対象は「表示中の一覧で選択中の指摘」を正とする。j / k・カードへのフォーカスで選択も動くため、
  // 選択表示（aria-current）と操作対象は常に一致する。選択が絞り込みで隠れているときだけ、フォーカス中の表示カードを使う
  const resolveShortcutFinding = (target: EventTarget | null): ReviewFinding | null => {
    const selected = selectedFindingId ? filteredFindings.find((f) => f.finding_id === selectedFindingId) : undefined
    if (selected) return selected
    const card = target instanceof Element ? target.closest<HTMLElement>('article[data-finding-id]') : null
    const focusedId = card?.dataset.findingId
    return (focusedId && filteredFindings.find((f) => f.finding_id === focusedId)) || null
  }

  // 単一キーのショートカットの本体。表示されていない指摘（絞り込み・検索で隠れた指摘）には決して実行しない
  shortcutRef.current = (key, target) => {
    if (key === '/') {
      if (!searchInputRef.current) return false
      const wideLayout = typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 64rem)').matches
      // 1 列表示で資料ペインを見ているときは指摘一覧へ切り替え、表示されてから検索欄へフォーカスする
      if (!wideLayout && mobilePane !== 'findings') {
        setMobilePane('findings')
        setSearchFocusRequest((n) => n + 1)
        return true
      }
      searchInputRef.current.focus()
      searchInputRef.current.select()
      return true
    }
    if (key === '?') {
      if (!shortcutHelpRef.current) return false
      shortcutHelpRef.current.toggle()
      return true
    }
    if (!activeCase) return false
    const finding = resolveShortcutFinding(target)
    if (!finding) return false
    if (key === 'a' || key === 'r') {
      // 承認済みの版は単一キーの誤操作で承認を無効にしない（変更が必要ならボタンから明示的に操作する）
      if (editDisabled || latestValidApproval) return false
      setSelectedFindingId(finding.finding_id)
      // ボタンと同じ条件で保存する: 採用済みでも削除採用からの切替・置換案やコメントの再編集は送り直す
      if (key === 'a' && (finding.decision !== 'accepted' || Boolean(finding.delete_match) || isFindingDraftDirty(finding))) {
        void handleDecision(finding, 'accepted', false)
      }
      if (key === 'r' && (finding.decision !== 'rejected' || isFindingDraftDirty(finding))) {
        void handleDecision(finding, 'rejected', false)
      }
      return true
    }
    if (key === 'e') {
      if (editDisabled) return false
      const opening = !isEditorOpen(finding)
      setSelectedFindingId(finding.finding_id)
      toggleEditor(finding)
      if (opening) {
        // 開いた編集欄の置換テキストへフォーカスを移し、そのまま修正案を打ち直せるようにする
        const focusEditor = () =>
          document.getElementById(`${uid}-editor-${finding.finding_id}`)?.querySelector<HTMLInputElement>('input')?.focus()
        if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(focusEditor)
        else window.setTimeout(focusEditor, 0)
      }
      return true
    }
    return false
  }

  const packAccent = selectedPack && HEX_COLOR.test(selectedPack.accent_color) ? selectedPack.accent_color : 'var(--accent)'
  const packGroups = groupPacksByTier(domains)
  const presenterTabsVisible = presenterMode && presenterToolsOpen
  const tabPanelActive = presenterTabsVisible && Boolean(selectedPack)
  const authPromptVisible = Boolean(authRequired && errorMessage && errorMessage === authFailureMessage)
  const showSignInPill = authRequired && !authPromptVisible
  const moreActionsLabel = tx('workbench.action.more_actions', 'その他の操作')

  const statusDetailsAvailable = Boolean(activeCase?.apply_audit || latestValidApproval)
  const statusDetailsExpanded = statusDetailsAvailable && statusDetailsCaseId === activeCase?.case_id
  const showStatusStrip = Boolean(
    activeCase &&
      (activeCase.apply_audit ||
        revisedRecheck ||
        activeCase.approval_chain_valid === false ||
        latestValidApproval ||
        hasInvalidatedApproval ||
        coverage ||
        manualCustomRules.length > 0),
  )
  const toggleCoverageDetails = () => setCoverageExpandedCaseId(coverageExpanded ? null : (activeCase?.case_id ?? null))
  const imageOnlyLabel = coverage
    ? t('workbench.coverage.image_only')
        .replace('{n}', String(coverage.empty_or_image_only_units))
        .replace('{unit}', coverageUnit)
    : ''

  const runExportFromMenu = (format: ExportFormat) => {
    exportMenu.close(true)
    void handleExport(format)
  }

  const customRegButton = (
    <button
      type="button"
      aria-expanded={activeDrawer === 'custom_reg'}
      onClick={() => toggleDrawer('custom_reg')}
      className={`${PILL_BASE} ${activeDrawer === 'custom_reg' ? PILL_ACTIVE : PILL_IDLE}`}
    >
      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
      <span>{t('workbench.action.custom_reg')}</span>
      {(customRegulations.trim() || regulationFile) && (
        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-[var(--accent)]" />
      )}
    </button>
  )

  return (
    <div ref={rootRef} className="wb-root flex min-w-0 flex-1 flex-col gap-3">
      {/* 閉じている間はマウントしない（未使用時の保存済み Pack 取得や隠れた <dialog> / file input を残さない） */}
      {presenterMode && packStudioOpen && packStudioSession && (
        <PackStudioModal
          key={packStudioSession.id}
          open={packStudioOpen}
          onClose={() => {
            packStudioSessionIdRef.current += 1
            setPackStudioOpen(false)
            setPackStudioSession(null)
          }}
          reviewModels={reviewModels}
          t={t}
          onPackPublished={(pack) => {
            const origin = packStudioSession
            const canAutoSelect =
              presenterModeRef.current &&
              packStudioOpenRef.current &&
              packStudioSessionIdRef.current === origin.id &&
              userNavigatedRef.current === origin.openNav
            void reloadDomains(canAutoSelect ? pack.id : undefined, origin.openNav)
            announce(`専用ルールパック「${pack.name}」を公開しました。`)
          }}
          onPackDeleted={() => {
            void reloadDomains()
            announce('カスタムルールパックを削除しました。')
          }}
        />
      )}
      {presenterMode && demoGuideOpen && (
        <SalesDemoGuideModal
          open={demoGuideOpen}
          onClose={() => setDemoGuideOpen(false)}
          onStartDemo={handleStartDemo}
          domains={domains}
          initialDomainId={selectedPack?.id}
        />
      )}
      {activeCase && (
        <WorkbenchApprovalDialog
          open={approvalDialogOpen}
          onRequestClose={() => {
            setApprovalDialogOpen(false)
            setAckOpenHigh(false)
            setAckOfficeExceptions(false)
          }}
          onConfirm={() => void handleApproveCase()}
          approving={approving}
          activeCase={activeCase}
          counts={counts}
          openHighCount={openHighCount}
          officeExceptions={officeExceptions}
          errorMessage={errorMessage}
          approverName={approverName}
          onApproverNameChange={setApproverName}
          approvalComment={approvalComment}
          onApprovalCommentChange={setApprovalComment}
          ackOpenHigh={ackOpenHigh}
          onAckOpenHighChange={setAckOpenHigh}
          ackOfficeExceptions={ackOfficeExceptions}
          onAckOfficeExceptionsChange={setAckOfficeExceptions}
          t={t}
        />
      )}
      {activeCase && (
        <WorkbenchRequestApprovalDialog
          open={requestDialogOpen}
          onRequestClose={() => {
            setRequestDialogOpen(false)
            setAckOpenHigh(false)
            setAckOfficeExceptions(false)
          }}
          onConfirm={() => void handleRequestApproval()}
          submitting={workflowAction === 'request'}
          activeCase={activeCase}
          counts={counts}
          openHighCount={openHighCount}
          officeExceptions={officeExceptions}
          errorMessage={errorMessage}
          reviewerEmail={reviewerEmail}
          onReviewerEmailChange={setReviewerEmail}
          requestComment={requestComment}
          onRequestCommentChange={setRequestComment}
          ackOpenHigh={ackOpenHigh}
          onAckOpenHighChange={setAckOpenHigh}
          ackOfficeExceptions={ackOfficeExceptions}
          onAckOfficeExceptionsChange={setAckOfficeExceptions}
          t={t}
        />
      )}

      {announcement && <p className="visually-hidden">{t('workbench.announce.region_label')}</p>}
      <div role="status" aria-live="polite" aria-atomic="true" className="visually-hidden">
        {announcement}
      </div>
      <WorkbenchToastStack
        toasts={toasts}
        onDismiss={dismissToast}
        regionLabel={tx('workbench.toast.region_label', '通知')}
        closeLabel={tx('workbench.toast.close', '通知を閉じる')}
      />

      {/* 日常ヘッダー 1 行: 左 = Pack・案件 / 中央 = 4 段階レール / 右 = 案件の状態に応じた主操作 */}
      <section
        aria-label={tx('workbench.toolbar.label', '審査ワークベンチの操作')}
        className="min-w-0 rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2.5 shadow-[0_12px_36px_rgba(15,23,42,0.05)] sm:px-4"
      >
        <input
          ref={fileInputRef}
          type="file"
          tabIndex={-1}
          accept={INTAKE_EXTENSIONS.join(',')}
          className="hidden"
          onChange={(e) => void handleFileUpload(e.target.files?.[0])}
        />
        {activeCase && (
          <>
            <input
              ref={revisionFileInputRef}
              type="file"
              tabIndex={-1}
              aria-label={t('workbench.dual.revision_file_label')}
              accept={INTAKE_EXTENSIONS.join(',')}
              className="hidden"
              onChange={(e) => void handleRevisionUpload(e.target.files?.[0])}
            />
            <input
              ref={artifactFileInputRef}
              type="file"
              tabIndex={-1}
              aria-label={t('workbench.artifact.file_label')}
              className="hidden"
              onChange={(e) => void handleVerifyArtifact(e.target.files?.[0])}
            />
            <input
              ref={caseMasterInputRef}
              type="file"
              tabIndex={-1}
              aria-label={t('workbench.master.intake_label')}
              accept={MASTER_EXTENSIONS.join(',')}
              className="hidden"
              onChange={(e) => void handleAttachMaster(e.target.files?.[0])}
            />
          </>
        )}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {activeCasePackMissing && activeCase ? (
              <span
                title={activeCase.domain_id}
                className="inline-flex max-w-[320px] min-w-0 items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/10 px-2.5 py-1 text-[11px] font-semibold text-amber-900 dark:text-amber-200"
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="shrink-0">
                  {tx('workbench.domain.unavailable_pack', 'カスタム基準（削除済み・参照のみ）')}
                </span>
                <span className="min-w-0 truncate font-mono font-normal">{activeCase.domain_id}</span>
              </span>
            ) : (
              <div
                style={{ '--pack-accent': packAccent } as CSSProperties}
                className="relative inline-flex min-w-0 items-center"
              >
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute left-3 h-2 w-2 rounded-full bg-[var(--pack-accent)]"
                />
                <label htmlFor={packSelectId} className="visually-hidden">
                  {t('workbench.domains.label')}
                </label>
                <select
                  id={packSelectId}
                  value={selectedPack?.id ?? ''}
                  onChange={(e) => handleSelectDomain(e.target.value)}
                  disabled={domains.length === 0}
                  title={selectedPack ? `${selectedPack.name} · ${selectedPack.audience}` : undefined}
                  className="wb-field-auto-select min-w-0 truncate rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] py-1 pl-7 pr-3 text-xs font-semibold text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
                >
                  {domains.length === 0 && <option value="">{t('workbench.domains.label')}</option>}
                  {packGroups.map((group) => (
                    <optgroup key={group.tier} label={t(`workbench.domains.group.${group.tier}`)}>
                      {group.packs.map((pack) => (
                        <option key={pack.id} value={pack.id}>
                          {pack.short_name}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </div>
            )}
            {recentCases.length > 0 && (
              <>
                <label htmlFor={recentSelectId} className="visually-hidden">
                  {t('workbench.recent.label')}
                </label>
                <select
                  id={recentSelectId}
                  value={activeCase?.case_id ?? ''}
                  onChange={(e) => void handleResumeCase(e.target.value)}
                  disabled={loading}
                  className="wb-field-auto-select min-w-0 truncate rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
                >
                  <option value="">
                    {t('workbench.recent.placeholder').replace('{n}', String(recentCases.length))}
                  </option>
                  {recentCases.map((c) => (
                    <option key={c.case_id} value={c.case_id}>
                      {c.title} ({c.finding_count})
                    </option>
                  ))}
                </select>
              </>
            )}
            {activeCase && (
              <button
                type="button"
                onClick={handleNewCase}
                className={`${PILL_BASE} ${PILL_IDLE} py-1`}
              >
                <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('workbench.action.new_case')}</span>
              </button>
            )}
          </div>

          <div className="min-w-0 flex-1 basis-[300px]">
            <WorkbenchProgressRail
              stage={workflowStage}
              decided={counts.accepted + counts.rejected}
              total={counts.total}
              t={t}
            />
          </div>

          <div className="flex flex-wrap items-center justify-end gap-1.5">
            {showSignInPill && (
              <button
                type="button"
                onClick={() => void handleSignIn()}
                className={`${PILL_BASE} ${PILL_IDLE} py-1`}
              >
                <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('workbench.auth.sign_in')}</span>
              </button>
            )}
            {!activeCase ? (
              <>
                {customRegButton}
                {/* 原稿が空のときはドロップ欄の「ファイルを選択」「サンプルで体験」が同じ役割を持つため重複させない */}
                {documentText.trim() && (
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={loading}
                    className={`${PILL_BASE} ${PILL_IDLE}`}
                  >
                    <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.action.upload_file')}</span>
                  </button>
                )}
                <button
                  ref={runReviewButtonRef}
                  type="button"
                  onClick={() => void handleRunReview()}
                  disabled={loading || !documentText.trim()}
                  className={PILL_PRIMARY}
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{loading ? t('workbench.status.reviewing') : t('workbench.action.run_review')}</span>
                </button>
              </>
            ) : canRecheckRevised ? (
              <>
                {/* 反映後は独自規程の追加を主操作から外すが、開いたままのドロワーは閉じられるよう切替を残す */}
                {activeDrawer === 'custom_reg' && customRegButton}
                {/* 反映済みの原稿は、Word 等で直した 2 稿目を同じ案件へ取り込んで再審査できる（差し戻し時はバナーに大きく出す） */}
                {activeCase.status === 'applied' && (
                  <button
                    type="button"
                    onClick={() => revisionFileInputRef.current?.click()}
                    disabled={editDisabled}
                    title={t('workbench.dual.revision_hint')}
                    className={`${PILL_BASE} ${PILL_IDLE}`}
                  >
                    <FileUp className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>
                      {workflowAction === 'revision'
                        ? t('workbench.dual.uploading_revision')
                        : t('workbench.dual.upload_revision')}
                    </span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => void handleRecheckRevised()}
                  disabled={editDisabled}
                  title={t('workbench.action.recheck_revised_hint')}
                  className={PILL_PRIMARY}
                >
                  <ListChecks
                    className={`h-3.5 w-3.5 ${rechecking ? 'motion-safe:animate-pulse' : ''}`}
                    aria-hidden="true"
                  />
                  <span>{rechecking ? t('workbench.status.rechecking') : t('workbench.action.recheck_revised')}</span>
                </button>
              </>
            ) : (
              <>
                {customRegButton}
                <button
                  type="button"
                  onClick={() => void handleReRunReview()}
                  disabled={editDisabled}
                  className={PILL_PRIMARY}
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'motion-safe:animate-spin' : ''}`} aria-hidden="true" />
                  <span>{loading ? t('workbench.status.reviewing') : t('workbench.action.rerun_review')}</span>
                </button>
              </>
            )}
            {/* 削除などの破壊的操作は「新規案件」の隣に置かず、「⋯」の中に分けて置く */}
            {activeCase && (
              <div ref={caseMenu.containerRef} onBlur={caseMenu.handleBlur} className="relative">
                <button
                  ref={caseMenu.triggerRef}
                  type="button"
                  aria-expanded={caseMenu.open}
                  aria-controls={caseMenu.open ? caseMenuId : undefined}
                  aria-label={moreActionsLabel}
                  aria-busy={deleting || undefined}
                  title={moreActionsLabel}
                  onClick={caseMenu.toggle}
                  className={`${PILL_BASE} ${caseMenu.open ? PILL_ACTIVE : PILL_IDLE} px-2`}
                >
                  <Ellipsis className="h-4 w-4" aria-hidden="true" />
                </button>
                {caseMenu.open && (
                  <div id={caseMenuId} role="group" aria-label={moreActionsLabel} className={`${MENU_PANEL} right-0 top-full mt-1.5`}>
                    <button
                      type="button"
                      onClick={() => {
                        caseMenu.close()
                        handleResetCase()
                      }}
                      className={MENU_ITEM}
                    >
                      <RotateCcw className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{t('workbench.action.edit_original')}</span>
                    </button>
                    {canRecheckRevised && (
                      <button
                        type="button"
                        disabled={editDisabled}
                        onClick={() => {
                          caseMenu.close(true)
                          void handleReRunReview()
                        }}
                        className={MENU_ITEM}
                      >
                        <RefreshCw className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{tx('workbench.action.rerun_from_original', '原稿から再審査')}</span>
                      </button>
                    )}
                    {/* 主操作は「承認を依頼」。作成者自身による単独承認はデモ・例外用として補助メニューにだけ置く */}
                    <button
                      type="button"
                      aria-haspopup="dialog"
                      disabled={editDisabled}
                      onClick={() => {
                        caseMenu.close()
                        openApprovalDialog()
                      }}
                      className={MENU_ITEM}
                    >
                      <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{t('workbench.dual.single_approve')}</span>
                    </button>
                    <hr className="my-1 border-[var(--panel-border)]" />
                    <button
                      type="button"
                      disabled={editDisabled}
                      onClick={() => {
                        caseMenu.close(true)
                        void handleDeleteCase()
                      }}
                      className={`${MENU_ITEM} text-rose-700 hover:bg-rose-500/10 dark:text-rose-300`}
                    >
                      <Trash2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{deleting ? t('workbench.status.deleting') : t('workbench.action.delete_case')}</span>
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* 削除の受領などの完了のお知らせ。読み上げ（announce）に加えて、閉じるまで画面に残す */}
        {infoBanner && (
          <div className="mt-2.5 flex items-center justify-between gap-2 rounded-xl border border-[var(--accent)]/35 bg-[var(--accent-soft)] px-3 py-1.5 text-xs text-[var(--accent-strong)]">
            <p className="flex min-w-0 items-center gap-2">
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words font-medium">{infoBanner}</span>
            </p>
            <button
              type="button"
              aria-label={tx('workbench.info.dismiss', 'お知らせを閉じる')}
              onClick={() => setInfoBanner(null)}
              className="inline-flex shrink-0 items-center justify-center rounded-full p-0.5 hover:opacity-75"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}

        {/* 2 人承認の状態: 回付中（ロック・共有リンク・取り下げ）/ 差し戻し（コメント・2 稿目取込）/ 承認済み提出版（SHA-256 照合） */}
        {activeCase && caseLocked && (
          <div
            role="group"
            aria-label={fillTemplate(t('workbench.dual.pending_title'), { n: reviewRequest?.round_trip_count ?? 1 })}
            className="mt-2.5 rounded-2xl border border-indigo-500/40 bg-indigo-500/[0.08] px-3.5 py-3 text-xs text-indigo-950 dark:text-indigo-100"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-1">
                <p className="flex items-center gap-1.5 text-sm font-semibold">
                  <Hourglass className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {fillTemplate(t('workbench.dual.pending_title'), { n: reviewRequest?.round_trip_count ?? 1 })}
                </p>
                {reviewRequest && (
                  <p className="break-words tabular-nums opacity-85">
                    {fillTemplate(t('workbench.dual.pending_meta'), {
                      rev: reviewRequest.submitted_revision,
                      expires: shortDateTime(reviewRequest.expires_at),
                    })}
                    {reviewRequest.reviewer_email &&
                      ` · ${fillTemplate(t('workbench.dual.pending_reviewer'), { email: reviewRequest.reviewer_email })}`}
                  </p>
                )}
                <p className="flex items-start gap-1.5">
                  <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="min-w-0 break-words">{t('workbench.dual.pending_lock')}</span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleWithdrawApproval()}
                disabled={workflowAction !== null || loading}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-indigo-500/45 bg-[var(--panel-bg)] px-3 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-500/10 disabled:opacity-50 dark:text-indigo-200"
              >
                <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {workflowAction === 'withdraw' ? t('workbench.dual.withdrawing') : t('workbench.dual.withdraw')}
                </span>
              </button>
            </div>
            {reviewRequest?.expired && (
              <p className="mt-2 flex items-start gap-1.5 rounded-xl border border-amber-500/45 bg-amber-500/10 px-2.5 py-1.5 font-semibold text-amber-900 dark:text-amber-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="min-w-0 break-words">{t('workbench.dual.pending_expired')}</span>
              </p>
            )}
            {visiblePortalUrl ? (
              <div className="mt-2.5 space-y-1.5 border-t border-indigo-500/25 pt-2.5">
                <label htmlFor={portalLinkId} className="font-semibold">
                  {t('workbench.dual.link_label')}
                </label>
                <div className="flex flex-wrap items-center gap-1.5">
                  <input
                    id={portalLinkId}
                    ref={portalLinkInputRef}
                    type="text"
                    readOnly
                    value={visiblePortalUrl}
                    onFocus={(e) => e.currentTarget.select()}
                    className="min-w-0 flex-1 basis-[260px] rounded-full border border-indigo-500/35 bg-[var(--panel-bg)] px-3 py-1.5 font-mono text-[11px] text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
                  />
                  <a
                    href={visiblePortalUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-700"
                  >
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.dual.open_portal')}</span>
                  </a>
                  <button
                    type="button"
                    onClick={() => void handleCopyPortalLink(visiblePortalUrl)}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-indigo-500/45 bg-[var(--panel-bg)] px-3 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-500/10 dark:text-indigo-200"
                  >
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.dual.copy_link')}</span>
                  </button>
                </div>
                <p className="text-[11px] opacity-85">
                  {visiblePortalDeliveryMode === 'workflow' && `${t('workbench.dual.delivery_workflow')} `}
                  {t('workbench.dual.link_once')}
                </p>
              </div>
            ) : (
              <p className="mt-2 text-[11px] opacity-80">{t('workbench.dual.link_hidden')}</p>
            )}
          </div>
        )}

        {activeCase?.status === 'returned' && (
          <div
            role="group"
            aria-label={t('workbench.dual.returned_title')}
            className="mt-2.5 rounded-2xl border border-amber-500/45 bg-amber-500/10 px-3.5 py-3 text-xs text-amber-950 dark:text-amber-100"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-1.5">
                <p className="flex items-center gap-1.5 text-sm font-semibold">
                  <Undo2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {t('workbench.dual.returned_title')}
                </p>
                {latestReturn && (
                  <p className="break-words tabular-nums opacity-85">
                    {fillTemplate(t('workbench.dual.returned_meta'), {
                      name: latestReturn.reviewer_name || '—',
                      at: shortDateTime(latestReturn.decided_at),
                      rev: latestReturn.revision,
                    })}
                  </p>
                )}
                {latestReturn?.comment && (
                  <p className="whitespace-pre-wrap break-words rounded-xl border border-amber-500/30 bg-[var(--panel-bg)] px-3 py-2 text-[13px] leading-relaxed text-[var(--text-primary)]">
                    {latestReturn.comment}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => revisionFileInputRef.current?.click()}
                disabled={editDisabled}
                aria-describedby={revisionHintId}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(217,119,6,0.25)] transition hover:bg-amber-700 disabled:opacity-50 disabled:shadow-none"
              >
                <FileUp className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {workflowAction === 'revision'
                    ? t('workbench.dual.uploading_revision')
                    : t('workbench.dual.upload_revision_rereview')}
                </span>
              </button>
            </div>
            <p id={revisionHintId} className="mt-1.5 text-[11px] opacity-80">
              {t('workbench.dual.revision_hint')}
            </p>
          </div>
        )}

        {activeCase && approvedArtifactSha && (
          <div
            role="group"
            aria-label={t('workbench.artifact.title')}
            className="mt-2.5 rounded-2xl border border-emerald-500/40 bg-emerald-500/[0.08] px-3.5 py-3 text-xs text-emerald-950 dark:text-emerald-100"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-0.5">
                <p className="flex items-center gap-1.5 text-sm font-semibold">
                  <Fingerprint className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {t('workbench.artifact.title')}
                </p>
                <p title={approvedArtifactSha} className="min-w-0 break-all font-mono text-[11px] opacity-85">
                  {activeCase.approved_artifact_filename ? `${activeCase.approved_artifact_filename} · ` : ''}
                  sha256:{approvedArtifactSha.slice(0, 16)}…
                </p>
              </div>
              <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
                {/* Office 原本・テキスト原稿のどちらの承認案件でも、承認時に固定保存した提出版そのものを取り出せる */}
                <button
                  type="button"
                  onClick={() => void handleExport('original')}
                  disabled={exportDisabled}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-800 disabled:opacity-50"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {exportingFormat === 'original' ? t('workbench.artifact.downloading') : t('workbench.artifact.download')}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => artifactFileInputRef.current?.click()}
                  disabled={busy}
                  aria-describedby={artifactHintId}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-emerald-600/45 bg-[var(--panel-bg)] px-3 py-1.5 text-xs font-semibold text-emerald-800 transition hover:bg-emerald-500/10 disabled:opacity-50 dark:text-emerald-200"
                >
                  <ScanSearch className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {workflowAction === 'verify' ? t('workbench.artifact.verifying') : t('workbench.artifact.verify')}
                  </span>
                </button>
              </div>
            </div>
            <p id={artifactHintId} className="mt-1.5 text-[11px] opacity-80">
              {t('workbench.artifact.hint')}
            </p>
            {visibleArtifactCheck && visibleArtifactView && (
              <p
                data-artifact-match={visibleArtifactView.status === 'matched' ? 'true' : 'false'}
                data-artifact-status={visibleArtifactView.status}
                className={`mt-2 flex items-start gap-1.5 rounded-xl border px-2.5 py-1.5 ${
                  ARTIFACT_STATUS_STYLES[visibleArtifactView.status]
                }`}
              >
                {visibleArtifactView.status === 'matched' ? (
                  <CircleCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                ) : visibleArtifactView.status === 'mismatch' ? (
                  <CircleX className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                ) : visibleArtifactView.status === 'invalid_approval' ? (
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                ) : (
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                <span className="min-w-0 break-words">
                  <span className="font-semibold">{t(ARTIFACT_STATUS_TITLE_KEY[visibleArtifactView.status])}</span>{' '}
                  {visibleArtifactView.status === 'matched'
                    ? t('workbench.artifact.matched_detail')
                    : visibleArtifactView.status === 'mismatch'
                      ? fillTemplate(t('workbench.artifact.mismatched_detail'), {
                          sha: `${visibleArtifactCheck.uploaded_sha256.slice(0, 16)}…`,
                        })
                      : visibleArtifactView.status === 'invalid_approval'
                        ? visibleArtifactView.pinnedMismatch
                          ? t('workbench.artifact.pinned_sha_mismatch')
                          : visibleArtifactCheck.message
                        : visibleArtifactCheck.message || t('workbench.artifact.not_approved_detail')}
                </span>
              </p>
            )}
          </div>
        )}

        {/* 管理・提案ツール: 営業・SE・管理者向けの操作は管理・提案モード（?admin=1）のときだけ表示する */}
        {presenterMode && (
          <div className="mt-2.5 rounded-2xl border border-dashed border-[var(--accent)]/35 bg-[var(--panel-strong)]/50">
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-3 py-1.5">
              <button
                type="button"
                aria-expanded={presenterToolsOpen}
                aria-controls={presenterToolsOpen ? presenterToolsId : undefined}
                onClick={() => setPresenterToolsOpen((open) => !open)}
                className="inline-flex min-h-0 items-center gap-1.5 text-xs font-semibold text-[var(--accent-strong)] hover:opacity-85"
              >
                <Briefcase className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{tx('workbench.presenter.title', '管理・提案ツール')}</span>
                <ChevronDown
                  className={`h-3.5 w-3.5 transition-transform ${presenterToolsOpen ? 'rotate-180' : ''}`}
                  aria-hidden="true"
                />
              </button>
              <span className="text-[11px] text-[var(--text-muted)]">
                {tx('workbench.presenter.hint', '営業・SE・管理者向けの設定です。日常の審査画面には表示されません。')}
              </span>
            </div>
            {presenterToolsOpen && (
              <div id={presenterToolsId} className="border-t border-[var(--panel-border)] px-2 pb-2.5 sm:px-3">
                <div className="flex min-w-0 items-end gap-3 border-b border-[var(--panel-border)]">
                  <WorkbenchDomainTabs
                    domains={domains}
                    selectedDomainId={selectedPack?.id ?? selectedDomainId}
                    onSelect={handleSelectDomain}
                    ariaLabel={t('workbench.domains.label')}
                    tabId={tabIdFor}
                    panelId={tabPanelActive ? workbenchPanelId : undefined}
                    groupLabels={{
                      primary: t('workbench.domains.group.primary'),
                      organization: t('workbench.domains.group.organization'),
                      template: t('workbench.domains.group.template'),
                      custom: t('workbench.domains.group.custom'),
                    }}
                    organizationBadgeLabel={t('workbench.domains.org_badge')}
                    versionLabel={(version) => fillTemplate(tx('workbench.domains.version_label', 'ルール版 {version}'), { version })}
                  />
                  {selectedPack && !activeCasePackMissing && (
                    <span className="hidden max-w-[220px] shrink-0 truncate pb-2 text-[11px] text-[var(--text-muted)] 2xl:inline">
                      {selectedPack.audience} ·{' '}
                      {fillTemplate(tx('workbench.domains.version_label', 'ルール版 {version}'), { version: selectedPack.version })}
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-1.5 pt-2.5">
                  <button
                    ref={demoGuideButtonRef}
                    type="button"
                    aria-haspopup="dialog"
                    onClick={() => setDemoGuideOpen(true)}
                    className={`${PILL_BASE} ${PILL_ACTIVE}`}
                  >
                    <Clapperboard className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{tx('workbench.action.demo_guide', '3分デモ台本・URL')}</span>
                  </button>
                  <button
                    ref={packStudioButtonRef}
                    type="button"
                    aria-haspopup="dialog"
                    title={t('workbench.action.pack_studio')}
                    onClick={() => {
                      const nextId = ++packStudioSessionIdRef.current
                      setPackStudioSession({ id: nextId, openNav: userNavigatedRef.current })
                      setPackStudioOpen(true)
                    }}
                    className={`${PILL_BASE} ${PILL_IDLE}`}
                  >
                    <Wand2 className="h-3.5 w-3.5 text-[var(--accent-strong)]" aria-hidden="true" />
                    <span>{t('workbench.action.pack_studio')}</span>
                  </button>
                  <button
                    type="button"
                    aria-expanded={activeDrawer === 'benchmark'}
                    onClick={() => toggleDrawer('benchmark')}
                    className={`${PILL_BASE} ${activeDrawer === 'benchmark' ? PILL_ACTIVE : PILL_IDLE}`}
                  >
                    <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.action.benchmark')}</span>
                  </button>
                  <button
                    type="button"
                    aria-expanded={activeDrawer === 'roi'}
                    onClick={() => toggleDrawer('roi')}
                    className={`${PILL_BASE} ${activeDrawer === 'roi' ? PILL_ACTIVE : PILL_IDLE}`}
                  >
                    <Calculator className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.action.roi')}</span>
                  </button>

                  <span aria-hidden="true" className="mx-1 hidden h-6 w-px bg-[var(--panel-border)] sm:block" />

                  {/* AI 詳細設定: AI 言い換え・文脈チェックはワンクリックで切替、検証モデルは Foundry 拡張設定ドロワーでも選べる */}
                  <span className="text-[11px] font-semibold text-[var(--text-muted)]">
                    {tx('workbench.presenter.ai_settings', 'AI 詳細設定')}
                  </span>
                  <div
                    role="group"
                    aria-label={t('workbench.foundry.group_label')}
                    className="inline-flex max-w-full flex-wrap items-center gap-0.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] p-0.5"
                  >
                    <button
                      type="button"
                      aria-pressed={enableLlmReview}
                      onClick={() => setEnableLlmReview((v) => !v)}
                      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition ${
                        enableLlmReview
                          ? 'bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                          : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('workbench.action.llm_toggle')}</span>
                    </button>
                    {enableLlmReview && reviewModels.length > 0 && activeDrawer !== 'foundry' && (
                      <>
                        <label htmlFor={inlineModelId} className="visually-hidden">
                          {t('workbench.model.select_label')}
                        </label>
                        <select
                          id={inlineModelId}
                          value={selectedReviewModel}
                          onChange={(e) => setSelectedReviewModel(e.target.value)}
                          disabled={loading}
                          className="wb-field-auto-select min-w-0 truncate rounded-full border border-[var(--accent)]/40 bg-[var(--panel-bg)] px-2.5 py-0.5 font-mono text-[11px] text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
                        >
                          {renderModelOptions()}
                        </select>
                      </>
                    )}
                    <button
                      type="button"
                      aria-expanded={activeDrawer === 'foundry'}
                      title={t('workbench.action.foundry_settings')}
                      onClick={() => toggleDrawer('foundry')}
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium transition ${
                        activeDrawer === 'foundry'
                          ? 'bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                          : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span className="visually-hidden">
                        {t('workbench.action.foundry_settings')}
                        {foundryActiveCount > 0 &&
                          t('workbench.foundry.active_suffix').replace('{n}', String(foundryActiveCount))}
                      </span>
                      {foundryActiveCount > 0 && (
                        <span
                          aria-hidden="true"
                          className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[10px] font-semibold tabular-nums text-[var(--accent-ink)]"
                        >
                          {foundryActiveCount}
                        </span>
                      )}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {activeDrawer === 'custom_reg' && (
          <div className="wb-drawer mt-3 border-t border-[var(--panel-border)] pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={customRegId} className="text-xs font-medium text-[var(--text-primary)]">
                {t('workbench.custom_reg.label')}
              </label>
              <div className="flex flex-wrap items-center gap-2">
                {regulationFile && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--accent-strong)]">
                    <span>
                      {t('workbench.custom_reg.selected_file')}: {regulationFile.name}
                    </span>
                    <button
                      type="button"
                      aria-label={t('workbench.custom_reg.clear_file')}
                      disabled={loading}
                      onClick={() => {
                        setRegulationFile(null)
                        if (regFileInputRef.current) regFileInputRef.current.value = ''
                      }}
                      className="ml-0.5 inline-flex min-h-0 items-center hover:opacity-75 disabled:opacity-50"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                )}
                <label htmlFor={regFileId} className="visually-hidden">
                  {t('workbench.custom_reg.file_label')}
                </label>
                <input
                  id={regFileId}
                  ref={regFileInputRef}
                  type="file"
                  accept=".txt,.md,.docx,.pptx,.xlsx,.pdf"
                  onChange={(e) => {
                    sampleDraftDomainIdRef.current = null
                    setRegulationFile(e.target.files?.[0] ?? null)
                  }}
                  disabled={loading}
                  className="max-w-full text-xs text-[var(--text-secondary)] disabled:opacity-50"
                />
              </div>
            </div>
            <textarea
              id={customRegId}
              rows={3}
              value={customRegulations}
              onChange={(e) => {
                sampleDraftDomainIdRef.current = null
                setCustomRegulations(e.target.value)
              }}
              disabled={loading}
              placeholder={t('workbench.custom_reg.placeholder')}
              className="wb-field-auto-textarea mt-2 resize-none rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-xs leading-relaxed text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-60"
            />
            {customRegPending && (
              <div className="mt-2 flex flex-wrap items-start justify-between gap-2 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                <p className="flex min-w-0 flex-1 items-start gap-1.5">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{t('workbench.custom_reg.rerun_note')}</span>
                </p>
                <button
                  type="button"
                  onClick={handleResetCase}
                  className={`${PILL_BASE} ${PILL_IDLE} shrink-0 py-1`}
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('workbench.action.edit_original')}</span>
                </button>
              </div>
            )}
          </div>
        )}

        {presenterMode && activeDrawer === 'foundry' && (
          <div className="wb-drawer mt-3 border-t border-[var(--panel-border)] pt-3">
            <p className="text-xs font-semibold text-[var(--text-primary)]">{t('workbench.foundry.title')}</p>
            <div className="mt-2 max-w-xl">
              <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3">
                <div className="flex items-start gap-3">
                  <input
                    id={llmSwitchId}
                    type="checkbox"
                    role="switch"
                    {...({ switch: '' } as Record<string, string>)}
                    checked={enableLlmReview}
                    onChange={(e) => setEnableLlmReview(e.target.checked)}
                    aria-describedby={llmDescId}
                    className="mt-0.5"
                  />
                  <div className="min-w-0">
                    <label htmlFor={llmSwitchId} className="text-xs font-semibold text-[var(--text-primary)]">
                      {t('workbench.foundry.llm_label')}
                    </label>
                    <p id={llmDescId} className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                      {t('workbench.foundry.llm_desc')}
                    </p>
                  </div>
                </div>
                {enableLlmReview ? (
                  reviewModels.length > 0 && (
                    <div className="mt-3 space-y-1">
                      <label htmlFor={drawerModelId} className="block text-[11px] font-semibold text-[var(--text-primary)]">
                        {t('workbench.model.select_label')}
                      </label>
                      <select
                        id={drawerModelId}
                        value={selectedReviewModel}
                        onChange={(e) => setSelectedReviewModel(e.target.value)}
                        disabled={loading}
                        className="w-full rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
                      >
                        {renderModelOptions()}
                      </select>
                    </div>
                  )
                ) : (
                  <p className="mt-3 text-[11px] text-[var(--text-muted)]">{t('workbench.foundry.model_hint')}</p>
                )}
              </div>
            </div>
          </div>
        )}

        {presenterMode && activeDrawer === 'benchmark' && selectedPack && (
          <div className="wb-drawer">
            <WorkbenchBenchmarkPanel
              domainId={selectedPack.id}
              packName={selectedPack.name}
              t={t}
              reviewModel={requestedReviewModel}
            />
          </div>
        )}

        {presenterMode && activeDrawer === 'roi' && (
          <div className="wb-drawer">
            <WorkbenchRoiDrawer t={t} />
          </div>
        )}

        {errorMessage && !approvalDialogOpen && !requestDialogOpen && (
          <div
            role="alert"
            className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
          >
            <div className="flex min-w-0 items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">{errorMessage}</span>
            </div>
            {/* サインインが必要な操作が実際に 401 で失敗したときだけ、その場でサインインへ誘導する */}
            {authPromptVisible && (
              <button
                type="button"
                onClick={() => void handleSignIn()}
                className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-3 py-1 text-xs font-semibold text-[var(--accent-ink)] hover:opacity-90"
              >
                <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('workbench.auth.sign_in')}</span>
              </button>
            )}
          </div>
        )}
      </section>

      {/* 1 列表示（lg 未満）では資料と指摘一覧を切り替えて、長い資料の下に指摘を埋もれさせない */}
      {activeCase && (
        <div
          role="group"
          aria-label={tx('workbench.pane.label', '表示するペイン')}
          className="sticky top-0 z-20 grid grid-cols-2 gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] p-1 shadow-[0_8px_24px_rgba(15,23,42,0.08)] backdrop-blur lg:hidden"
        >
          {(['document', 'findings'] as const).map((pane) => (
            <button
              key={pane}
              type="button"
              aria-pressed={mobilePane === pane}
              aria-controls={pane === 'document' ? documentPaneId : findingsPaneId}
              onClick={() => setMobilePane(pane)}
              className={`inline-flex items-center justify-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition motion-safe:active:scale-[0.98] ${
                mobilePane === pane
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                  : 'text-[var(--text-secondary)] hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]'
              }`}
            >
              {pane === 'document' ? (
                <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              ) : (
                <ListChecks className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              )}
              <span className="tabular-nums">
                {pane === 'document'
                  ? tx('workbench.pane.document', '資料')
                  : fillTemplate(tx('workbench.pane.findings', '指摘一覧（{n}）'), { n: counts.total })}
              </span>
            </button>
          ))}
        </div>
      )}

      {/* メイン 2 ペイン: lg 以上はビューポート固定の独立スクロールで左右に並べ、lg 未満は 1 列 */}
      <div
        id={workbenchPanelId}
        role={tabPanelActive ? 'tabpanel' : undefined}
        aria-labelledby={tabPanelActive && selectedPack ? tabIdFor(selectedPack.id) : undefined}
        className="grid min-w-0 flex-1 grid-cols-1 gap-3 lg:h-[calc(100dvh-168px)] lg:min-h-[540px] lg:flex-none lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:grid-rows-[minmax(0,1fr)]"
      >
        {/* 左ペイン: 案件原稿・差分（未審査時はファイルのドラッグ＆ドロップ取込に対応） */}
        <section
          id={documentPaneId}
          onDragEnter={handleDragEnter}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`wb-pane-container flex min-h-[420px] min-w-0 flex-col overflow-hidden rounded-[24px] border bg-[var(--panel-bg)] shadow-[0_14px_40px_rgba(15,23,42,0.05)] transition-colors lg:min-h-0 ${
            isDragOver ? 'border-dashed border-[var(--accent)]' : 'border-[var(--panel-border)]'
          } ${activeCase && mobilePane !== 'document' ? 'max-lg:hidden' : ''}`}
        >
          <h2 className="visually-hidden">{t('workbench.document.label')}</h2>
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-[var(--panel-border)] px-4 py-2.5 sm:px-5">
            {/* 案件の作成前は汎用の見出しを出し、選択中 Pack のサンプル物件名を見出し・案件名として見せない */}
            {!activeCase && (
              <h3 className="shrink-0 text-sm font-semibold text-[var(--text-primary)]">{t('workbench.intake.heading')}</h3>
            )}
            {/* 案件名は 14rem 未満に縮めず、表示切替と並ばないときは 1 行目を占有して「販」だけが残るような切れ方をしない */}
            <input
              type="text"
              value={title}
              onChange={(e) => {
                sampleDraftDomainIdRef.current = null
                setTitle(e.target.value)
              }}
              disabled={loading}
              title={activeCase && title ? title : undefined}
              placeholder={activeCase ? t('workbench.title.placeholder') : t('workbench.title.optional_placeholder')}
              aria-label={t('workbench.title.label')}
              className={`min-w-0 flex-1 truncate bg-transparent text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none disabled:opacity-60 ${
                activeCase ? 'basis-[14rem] font-semibold' : 'basis-[160px] font-medium'
              }`}
            />
            {activeCase && (
              <div
                ref={docToolbarRef}
                role="toolbar"
                aria-label={t('workbench.doc.view_label')}
                {...({ focusgroup: 'toolbar wrap' } as Record<string, string>)}
                className="flex max-w-full shrink-0 flex-wrap items-center gap-0.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] p-0.5 text-xs"
              >
                {(activeCase.revision_diff ? [...BASE_DOC_TABS, 'revision_diff' as const] : BASE_DOC_TABS).map((tabKey) => (
                  <button
                    key={tabKey}
                    type="button"
                    aria-pressed={docTab === tabKey}
                    onClick={() => setDocTab(tabKey)}
                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-semibold transition motion-safe:active:scale-[0.98] ${
                      docTab === tabKey
                        ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                        : tabKey === 'visual'
                          ? 'text-[var(--accent-strong)] hover:bg-[var(--accent-soft)]'
                          : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    {tabKey === 'visual' && <Wand2 className="h-3.5 w-3.5" aria-hidden="true" />}
                    {t(`workbench.tab.${tabKey}`)}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 案件の状態は 1 行に要約し、ハッシュや反映内訳などの技術情報は「技術詳細」で開く。
              審査対象外・手動確認の警告だけは折りたたまず、要約行に必ず出す */}
          {showStatusStrip && activeCase && (
            <div className="border-b border-[var(--panel-border)] px-4 py-2 text-xs text-[var(--text-secondary)] sm:px-5">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                {activeCase.approval_chain_valid === false && (
                  <span className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/12 px-2 py-0.5 text-[11px] font-semibold text-rose-800 dark:text-rose-300">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="min-w-0 break-words">
                      {t('workbench.approval.tampered_badge')}
                      {activeCase.approval_chain_message ? ` — ${activeCase.approval_chain_message}` : ''}
                    </span>
                  </span>
                )}

                {latestValidApproval && activeCase.approval_chain_valid !== false && (
                  <span className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 dark:text-emerald-300">
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="min-w-0 break-words">
                      {t('workbench.approval.valid_badge')} · {latestValidApproval.approver_name} (
                      {t('workbench.revision_label').replace('{n}', String(latestValidApproval.approved_revision))})
                    </span>
                  </span>
                )}

                {hasInvalidatedApproval && (
                  <span className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold text-amber-800 dark:text-amber-300">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="min-w-0 break-words">{t('workbench.approval.invalidated_badge')}</span>
                  </span>
                )}

                {activeCase.apply_audit && (
                  <span className="inline-flex items-center gap-1.5 font-medium tabular-nums text-[var(--text-primary)]">
                    <Check className="h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
                    {tx('workbench.status.applied_short', '修正を反映済 · 変更 {n} 行').replace(
                      '{n}',
                      String(activeCase.apply_audit.changed_lines),
                    )}
                  </span>
                )}

                {revisedRecheck && (
                  <div
                    role="group"
                    aria-label={t('workbench.recheck.label')}
                    className={`flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-[var(--accent-strong)] ${
                      recheckNewFindings.length > 0 ? 'basis-full' : ''
                    }`}
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold tabular-nums">
                      <ListChecks className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      {t('workbench.recheck.summary')
                        .replace('{resolved}', String(revisedRecheck.resolved_count))
                        .replace('{remaining}', String(revisedRecheck.remaining_count))
                        .replace('{new}', String(revisedRecheck.new_count))}
                    </span>
                    {revisedRecheck.excluded_llm_finding_count > 0 && (
                      <span className="text-[11px] tabular-nums text-[var(--text-secondary)]">
                        {t('workbench.recheck.excluded_llm').replace(
                          '{n}',
                          String(revisedRecheck.excluded_llm_finding_count),
                        )}
                      </span>
                    )}
                    {recheckNewFindings.length > 0 && (
                      <div className="basis-full space-y-1 rounded-xl border border-[var(--accent)]/30 bg-[var(--accent-soft)] px-2.5 py-1.5">
                        <ul
                          aria-label={t('workbench.recheck.new_findings_label')}
                          className="space-y-0.5 text-[11px] text-[var(--text-primary)]"
                        >
                          {(showAllRecheckNew
                            ? recheckNewFindings
                            : recheckNewFindings.slice(0, MAX_RECHECK_NEW_FINDINGS_SHOWN)
                          ).map((f) => (
                            <li key={f.finding_id} className="flex min-w-0 items-baseline gap-1.5">
                              <span
                                className={`shrink-0 rounded-full border px-1.5 text-[10px] font-semibold ${SEVERITY_STYLES[f.severity]}`}
                              >
                                {severityLabel(f.severity)}
                              </span>
                              <span className="shrink-0 font-mono text-[var(--text-muted)]">{f.location}</span>
                              <span className="min-w-0 break-words">
                                {f.title}
                                {f.original_excerpt ? `（「${f.original_excerpt}」）` : ''}
                              </span>
                            </li>
                          ))}
                        </ul>
                        {recheckNewFindings.length > MAX_RECHECK_NEW_FINDINGS_SHOWN && (
                          <button
                            type="button"
                            onClick={() => setShowAllRecheckNew((v) => !v)}
                            className="text-[11px] font-semibold text-[var(--accent-strong)] underline hover:opacity-80"
                          >
                            {showAllRecheckNew
                              ? '折りたたむ'
                              : `ほか ${recheckNewFindings.length - MAX_RECHECK_NEW_FINDINGS_SHOWN} 件をすべて表示`}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {(coverage || manualCustomRules.length > 0) && (
                  <div
                    role="group"
                    aria-label={t('workbench.coverage.label')}
                    className={`flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 ${coverageExpanded ? 'basis-full' : ''}`}
                  >
                    {coverage && (
                      <span className="inline-flex items-center gap-1.5 font-semibold tabular-nums text-[var(--text-primary)]">
                        <ScanSearch className="h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
                        {t('workbench.coverage.read_range')
                          .replace('{extracted}', String(coverage.extracted_units))
                          .replace('{total}', String(coverage.total_units))
                          .replace('{unit}', coverageUnit)}
                      </span>
                    )}
                    {coverage &&
                      coverage.empty_or_image_only_units > 0 &&
                      (coverageHasDetails ? (
                        <button
                          type="button"
                          aria-expanded={coverageExpanded}
                          aria-controls={coverageExpanded ? coverageDetailId : undefined}
                          onClick={toggleCoverageDetails}
                          className={PILL_WARNING}
                        >
                          <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                          {imageOnlyLabel}
                        </button>
                      ) : (
                        <span className={PILL_WARNING}>
                          <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                          {imageOnlyLabel}
                        </span>
                      ))}
                    {/* ヘッダー・フッターや画像内の文字など審査対象外の範囲は必ず明示する。空・画像のみの件数ピルが出ているときは
                        同じ注意を 2 つ並べず、そのピル（押すと内訳を開く）にまとめる */}
                    {coverage && coverage.exclusions.length > 0 && coverage.empty_or_image_only_units === 0 && (
                      <button
                        type="button"
                        aria-expanded={coverageExpanded}
                        aria-controls={coverageExpanded ? coverageDetailId : undefined}
                        onClick={toggleCoverageDetails}
                        className={PILL_WARNING}
                      >
                        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                        {tx('workbench.coverage.exclusions_pill', '審査対象外あり')}
                      </button>
                    )}
                    {manualCustomRules.length > 0 ? (
                      <button
                        type="button"
                        aria-expanded={coverageExpanded}
                        aria-controls={coverageExpanded ? coverageDetailId : undefined}
                        onClick={toggleCoverageDetails}
                        className={PILL_WARNING}
                      >
                        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                        {tx('workbench.coverage.manual_pill', '手動確認 {n} 件').replace(
                          '{n}',
                          String(manualCustomRules.length),
                        )}
                      </button>
                    ) : (
                      coverage &&
                      coverage.custom_rule_total > 0 && (
                        <span className="tabular-nums">
                          {t('workbench.coverage.custom_rules')
                            .replace('{auto}', String(coverage.custom_rule_auto_evaluated))
                            .replace('{manual}', String(coverage.custom_rule_manual_count))}
                        </span>
                      )
                    )}
                    {coverageHasDetails && (
                      <button
                        type="button"
                        aria-expanded={coverageExpanded}
                        aria-controls={coverageExpanded ? coverageDetailId : undefined}
                        onClick={toggleCoverageDetails}
                        className="inline-flex min-h-0 items-center gap-1 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      >
                        <span>{t('workbench.coverage.details')}</span>
                        <ChevronDown
                          className={`h-3.5 w-3.5 transition-transform ${coverageExpanded ? 'rotate-180' : ''}`}
                          aria-hidden="true"
                        />
                      </button>
                    )}
                    {coverageExpanded && (
                      <div id={coverageDetailId} className="grid basis-full gap-2.5 text-[11px] leading-relaxed">
                        {coverage && (coverage.exclusions.length > 0 || coverage.preserved_original_reason) && (
                          <section>
                            <h3 className="font-semibold text-[var(--text-primary)]">
                              {t('workbench.coverage.exclusions_title')}
                            </h3>
                            <ul className="mt-1 list-disc space-y-0.5 pl-4">
                              {coverage.exclusions.map((item) => (
                                <li key={item} className="break-words">
                                  {item}
                                </li>
                              ))}
                              {coverage.preserved_original_reason && (
                                <li className="break-words">{coverage.preserved_original_reason}</li>
                              )}
                            </ul>
                          </section>
                        )}
                        {manualCustomRules.length > 0 && (
                          <section>
                            <h3 id={manualChecklistTitleId} className="font-semibold text-[var(--text-primary)]">
                              {t('workbench.coverage.manual_title').replace('{n}', String(manualCustomRules.length))}
                            </h3>
                            {coverage && coverage.custom_rule_total > 0 && (
                              <p className="mt-0.5 tabular-nums text-[var(--text-secondary)]">
                                {t('workbench.coverage.custom_rules')
                                  .replace('{auto}', String(coverage.custom_rule_auto_evaluated))
                                  .replace('{manual}', String(coverage.custom_rule_manual_count))}
                              </p>
                            )}
                            <p className="mt-0.5 text-[var(--text-muted)]">{t('workbench.coverage.manual_hint')}</p>
                            <ol
                              aria-labelledby={manualChecklistTitleId}
                              className="mt-1.5 max-h-48 space-y-1 overflow-y-auto rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-2"
                            >
                              {manualCustomRules.map((rule, idx) => (
                                <li key={`${idx}-${rule}`} className="flex min-w-0 items-start gap-2">
                                  <span
                                    aria-hidden="true"
                                    className="mt-0.5 h-3 w-3 shrink-0 rounded-[3px] border border-[var(--text-muted)]"
                                  />
                                  <span className="min-w-0 break-words text-[var(--text-primary)]">{rule}</span>
                                </li>
                              ))}
                            </ol>
                          </section>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {statusDetailsAvailable && (
                  <button
                    type="button"
                    aria-expanded={statusDetailsExpanded}
                    aria-controls={statusDetailsExpanded ? statusDetailsId : undefined}
                    onClick={() => setStatusDetailsCaseId(statusDetailsExpanded ? null : activeCase.case_id)}
                    className="ml-auto inline-flex min-h-0 items-center gap-1 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    <span>{tx('workbench.status.details', '技術詳細')}</span>
                    <ChevronDown
                      className={`h-3.5 w-3.5 transition-transform ${statusDetailsExpanded ? 'rotate-180' : ''}`}
                      aria-hidden="true"
                    />
                  </button>
                )}
              </div>

              {statusDetailsExpanded && (
                <dl
                  id={statusDetailsId}
                  className="mt-2 grid gap-x-4 gap-y-1 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-[11px] leading-relaxed sm:grid-cols-[auto_minmax(0,1fr)]"
                >
                  {activeCase.apply_audit && (
                    <>
                      <dt className="font-semibold text-[var(--text-primary)]">
                        {tx('workbench.status.apply_breakdown', '反映の内訳')}
                      </dt>
                      <dd className="min-w-0 break-words tabular-nums">
                        {t('workbench.audit.summary')
                          .replace('{changed}', String(activeCase.apply_audit.changed_lines))
                          .replace('{unchanged}', String(activeCase.apply_audit.unchanged_lines))
                          .replace('{appended}', String(activeCase.apply_audit.appended_notes))}
                        {` （適用 ${activeCase.apply_audit.applied_finding_ids.length} 件 / 競合 ${activeCase.apply_audit.conflicted_finding_ids?.length ?? 0} 件 / 対象外 ${activeCase.apply_audit.skipped_finding_ids.length} 件）`}
                      </dd>
                    </>
                  )}
                  {latestValidApproval && (
                    <>
                      <dt className="font-semibold text-[var(--text-primary)]">
                        {tx('workbench.status.approval_record', '承認記録')}
                      </dt>
                      <dd className="min-w-0 break-words tabular-nums">
                        {latestValidApproval.approver_name} ·{' '}
                        {t('workbench.revision_label').replace('{n}', String(latestValidApproval.approved_revision))} ·{' '}
                        {latestValidApproval.approved_at.replace('T', ' ').slice(0, 16)}
                      </dd>
                      <dt className="font-semibold text-[var(--text-primary)]">
                        {tx('workbench.status.chain_hash', '整合性ハッシュ')}
                      </dt>
                      <dd className="min-w-0 break-all font-mono">sha256:{latestValidApproval.chain_hash.slice(0, 16)}…</dd>
                    </>
                  )}
                </dl>
              )}
            </div>
          )}

          <div className="flex-1 overflow-y-auto p-4 sm:p-5">
            {!activeCase ? (
              <div className="flex h-full min-h-[360px] flex-col gap-3">
                <div
                  className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-dashed px-4 py-3 transition-colors ${
                    isDragOver
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                      : 'border-[var(--panel-border)] bg-[var(--panel-strong)]'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <span
                      aria-hidden="true"
                      className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-strong)]"
                    >
                      <FileUp className="h-4 w-4" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-xs font-semibold text-[var(--text-primary)]">
                        {isDragOver ? t('workbench.intake.drop_active') : t('workbench.intake.drop_title')}
                      </p>
                      {!documentText.trim() && (
                        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                          {t('workbench.intake.drop_hint')}
                        </p>
                      )}
                    </div>
                  </div>
                  <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
                    {isRealEstateShowcase(selectedPack) ? (
                      <>
                        {/* 不動産広告: 販売図面 Word（全4ページ・50 住戸 5 シートの物件一覧・デモ会議メモ付きで ① → ④ を積み上げ）を主導線に、画像 PDF の OCR を副導線に置く */}
                        <button
                          type="button"
                          onClick={() => void handleLoadSample('docx')}
                          disabled={!selectedPack?.sample_document.trim() || loading}
                          title={t('workbench.intake.try_sample_word_hint')}
                          className={PILL_PRIMARY}
                        >
                          <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{t('workbench.intake.try_sample_word')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleLoadSample('pdf_image')}
                          disabled={!selectedPack?.sample_document.trim() || loading}
                          title={t('workbench.intake.try_sample_pdf_hint')}
                          className={`${PILL_BASE} ${PILL_ACTIVE}`}
                        >
                          <FileImage className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{t('workbench.intake.try_sample_pdf')}</span>
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void handleLoadSample()}
                        disabled={!selectedPack?.sample_document.trim() || loading}
                        className={`${PILL_BASE} ${PILL_ACTIVE}`}
                      >
                        <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('workbench.intake.try_sample')}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      disabled={loading}
                      className={`${PILL_BASE} ${PILL_IDLE}`}
                    >
                      <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('workbench.intake.choose_file')}</span>
                    </button>
                  </div>
                </div>
                {/* マスター（物件一覧・価格表）: 添付すると資料の価格・面積・徒歩分数などをセル単位で照合する */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-teal-600/25 bg-teal-500/[0.05] px-4 py-2.5">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-teal-700 dark:text-teal-300" aria-hidden="true" />
                    <div className="min-w-0">
                      <p className="text-xs font-semibold text-[var(--text-primary)]">{t('workbench.master.intake_label')}</p>
                      <p id={masterIntakeHintId} className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {t('workbench.master.intake_hint')}
                      </p>
                      {masterFile && (
                        <p className="mt-0.5 text-[11px] leading-relaxed text-teal-800 dark:text-teal-200">
                          {t('workbench.master.sample_ignores_selection')}
                        </p>
                      )}
                    </div>
                  </div>
                  <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
                    {masterFile && (
                      <span className="inline-flex min-w-0 max-w-[min(260px,100%)] items-center gap-1 rounded-full border border-teal-600/40 bg-teal-500/12 px-2.5 py-0.5 text-[11px] font-medium text-teal-800 dark:text-teal-200">
                        <span className="min-w-0 truncate">
                          {fillTemplate(t('workbench.master.selected'), { name: masterFile.name })}
                        </span>
                        <button
                          type="button"
                          aria-label={t('workbench.master.clear')}
                          disabled={loading}
                          onClick={clearMasterFileSelection}
                          className="ml-0.5 inline-flex min-h-0 shrink-0 items-center hover:opacity-75 disabled:opacity-50"
                        >
                          <X className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </span>
                    )}
                    <input
                      id={masterIntakeId}
                      ref={masterFileInputRef}
                      type="file"
                      tabIndex={-1}
                      aria-label={t('workbench.master.intake_label')}
                      accept={MASTER_EXTENSIONS.join(',')}
                      className="hidden"
                      onChange={(e) => handleIntakeMasterFile(e.target.files?.[0])}
                    />
                    <button
                      type="button"
                      onClick={() => masterFileInputRef.current?.click()}
                      disabled={loading}
                      aria-describedby={masterIntakeHintId}
                      className={`${PILL_BASE} ${PILL_IDLE}`}
                    >
                      <FileSpreadsheet className="h-3.5 w-3.5 text-teal-700 dark:text-teal-300" aria-hidden="true" />
                      <span>{masterFile ? t('workbench.master.replace') : t('workbench.master.choose')}</span>
                    </button>
                  </div>
                </div>
                <textarea
                  value={documentText}
                  onChange={(e) => {
                    sampleDraftDomainIdRef.current = null
                    setDocumentText(e.target.value)
                  }}
                  disabled={loading}
                  placeholder={t('workbench.document.placeholder')}
                  aria-label={t('workbench.document.label')}
                  className="min-h-[300px] w-full flex-1 resize-none rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-4 font-mono text-xs leading-relaxed text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-60"
                />
              </div>
            ) : docTab === 'visual' ? (
              <WorkbenchVisualDocument
                originalDocument={activeCase.original_document}
                sourceFilename={activeCase.source_filename}
                findings={activeCase.findings}
                selectedFindingId={selectedFindingId}
                onSelectFinding={(finding) => selectFinding(finding, 'line')}
                onQuickDecision={
                  caseLocked
                    ? undefined
                    : (finding, decision, deleteMatch) => void handleDecision(finding, decision, deleteMatch)
                }
                draftReplacements={draftReplacements}
                mutating={editDisabled}
                t={t}
              />
            ) : docTab === 'revision_diff' ? (
              activeCase.revision_diff ? (
                <WorkbenchUnifiedDiff diff={activeCase.revision_diff} />
              ) : (
                <p className="text-sm text-[var(--text-muted)]">{t('workbench.diff.empty')}</p>
              )
            ) : docTab === 'diff' ? (
              activeCase.last_diff ? (
                <WorkbenchUnifiedDiff diff={activeCase.last_diff} />
              ) : (
                <p className="text-sm text-[var(--text-muted)]">{t('workbench.diff.empty')}</p>
              )
            ) : (
              <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3 font-mono text-xs leading-relaxed">
                {renderedDocumentLines.map((line, idx) => {
                  const lineNo = idx + 1
                  const sev = docTab === 'original' ? highlightedLineNumbers.get(lineNo) : undefined
                  const lineFindingId = docTab === 'original' ? lineFindingMap.get(lineNo) : undefined
                  const isFocused = selectedLine === lineNo
                  const rowHighlight = isFocused
                    ? 'bg-[var(--accent-soft)] text-[var(--text-primary)] ring-1 ring-[var(--accent)]'
                    : sev === 'high'
                      ? 'bg-rose-500/10 text-[var(--text-primary)]'
                      : sev === 'medium'
                        ? 'bg-amber-500/10 text-[var(--text-primary)]'
                        : 'text-[var(--text-secondary)]'
                  return (
                    <div
                      key={lineNo}
                      id={`wb-doc-line-${lineNo}`}
                      onClick={lineFindingId ? () => selectFindingFromLine(lineFindingId) : undefined}
                      className={`flex scroll-my-6 gap-3 rounded px-2 py-0.5 ${rowHighlight} ${lineFindingId ? 'cursor-pointer' : ''}`}
                    >
                      {lineFindingId ? (
                        <button
                          type="button"
                          aria-label={t('workbench.doc.jump_to_finding').replace('{n}', String(lineNo))}
                          onClick={(e) => {
                            e.stopPropagation()
                            selectFindingFromLine(lineFindingId)
                          }}
                          className="min-h-0 w-7 shrink-0 select-none rounded text-right font-semibold tabular-nums text-[var(--accent-strong)] underline decoration-dotted underline-offset-2 hover:text-[var(--text-primary)]"
                        >
                          {lineNo}
                        </button>
                      ) : (
                        <span className="w-7 shrink-0 select-none text-right tabular-nums text-[var(--text-muted)]">
                          {lineNo}
                        </span>
                      )}
                      <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{line || ' '}</span>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </section>

        {/* 右ペイン: 指摘一覧 & 1件採否 & 承認 & Office 出力。tabIndex=-1 でカードの余白を押してもペインにフォーカスが入り、
            j / k / a / r / e のショートカットが使える */}
        <section
          ref={findingsPaneRef}
          id={findingsPaneId}
          tabIndex={-1}
          data-shortcut-scope="findings"
          aria-labelledby={`${findingsPaneId}-heading`}
          className={`wb-pane-container flex min-h-[480px] min-w-0 flex-col overflow-hidden rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_14px_40px_rgba(15,23,42,0.05)] lg:min-h-0 ${
            activeCase && mobilePane !== 'findings' ? 'max-lg:hidden' : ''
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--panel-border)] px-4 py-2.5 sm:px-5">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h2 id={`${findingsPaneId}-heading`} className="text-sm font-semibold text-[var(--text-primary)]">
                {t('workbench.findings.heading')}
              </h2>
              {activeCase && (
                <div className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums">
                  <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-medium text-emerald-700 dark:text-emerald-300">
                    {t('workbench.count.accepted')} {counts.accepted}
                  </span>
                  <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-0.5 text-[var(--text-secondary)]">
                    {t('workbench.count.pending')} {counts.pending}
                  </span>
                </div>
              )}
            </div>
            {activeCase && (
              <div className="flex shrink-0 items-center gap-1.5">
                <WorkbenchCopyButton
                  getText={() =>
                    formatReviewSummaryForCopy(activeCase, filteredFindings, t, {
                      filtered: findingFilter !== 'all' || searchActive,
                    })
                  }
                  label={tx('workbench.copy.summary', '指摘をコピー')}
                  title={tx(
                    'workbench.copy.summary_hint',
                    '案件名・件数・対応が必要な指摘を、Teams やメールに貼り付けやすい形でコピーします',
                  )}
                  copiedLabel={tx('workbench.copy.copied', 'コピーしました')}
                  failedLabel={tx('workbench.copy.failed', 'コピーできませんでした')}
                  onResult={(ok) =>
                    notifyCopyResult(
                      ok,
                      fillTemplate(tx('workbench.copy.summary_copied', '指摘 {n} 件の要約をコピーしました'), {
                        n: filteredFindings.filter((f) => f.decision !== 'rejected').length,
                      }),
                    )
                  }
                  className="inline-flex min-h-7 items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 motion-safe:active:scale-[0.98]"
                />
                <WorkbenchShortcutHelp ref={shortcutHelpRef} t={t} />
              </div>
            )}
          </div>

          {/* 4IQ 積み上げ + 意思決定フィルタ + 検索 + 一括採用。根拠・外部送信クエリ・マスターシート・審査方式は 1 行の折りたたみに収め、
              1 件目の指摘カードをファーストビューに出す */}
          {activeCase && (
            <div className="space-y-2 border-b border-[var(--panel-border)] px-4 py-2.5 sm:px-5">
              <WorkbenchIqLayerBar
                mode={currentIqMode}
                pendingMode={pendingIqMode}
                provenance={iqProvenance}
                disabled={editDisabled}
                onSelect={(mode) => void handleReRunReview({ iqLayerMode: mode })}
                t={t}
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div
                  role="group"
                  aria-label={t('workbench.filter.group_label')}
                  className="flex min-w-0 flex-wrap items-center gap-1"
                >
                  <button
                    type="button"
                    aria-pressed={findingFilter === 'all'}
                    onClick={() => setFindingFilter('all')}
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${
                      findingFilter === 'all'
                        ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-ink)]'
                        : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    <span>{t('workbench.filter.all')}</span>
                    <span className="tabular-nums opacity-80">{counts.total}</span>
                  </button>
                  {DECISION_BUCKETS.map((bucket) => {
                    const pressed = findingFilter === bucket
                    return (
                      <button
                        key={bucket}
                        type="button"
                        aria-pressed={pressed}
                        data-decision-bucket={bucket}
                        title={t(`workbench.decision_bucket.${bucket}_hint`)}
                        onClick={() => setFindingFilter(pressed ? 'all' : bucket)}
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${
                          pressed ? BUCKET_FILTER_STYLES[bucket].active : BUCKET_FILTER_STYLES[bucket].idle
                        } ${bucketCounts[bucket] === 0 && !pressed ? 'opacity-60' : ''}`}
                      >
                        <span>{t(`workbench.decision_bucket.${bucket}`)}</span>
                        <span className="tabular-nums">{bucketCounts[bucket]}</span>
                      </button>
                    )
                  })}
                  {/* 検出層・採否による従来の絞り込みは、ファーストビューを占有しない小さな選択に収める */}
                  <label htmlFor={detailFilterId} className="visually-hidden">
                    {t('workbench.filter.more_label')}
                  </label>
                  <select
                    id={detailFilterId}
                    value={(DETAIL_FINDING_FILTERS as readonly string[]).includes(findingFilter) ? findingFilter : ''}
                    onChange={(e) => setFindingFilter((e.target.value || 'all') as FindingFilter)}
                    className="wb-field-auto-select min-w-0 max-w-[160px] truncate rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] focus:border-[var(--accent)] focus:outline-none"
                  >
                    <option value="">{t('workbench.filter.more_placeholder')}</option>
                    {DETAIL_FINDING_FILTERS.map((fKey) => (
                      <option key={fKey} value={fKey}>
                        {fKey === 'confirmed'
                          ? `${t('workbench.filter.confirmed')} (${counts.confirmed})`
                          : fKey === 'llm_candidate'
                            ? `${t('workbench.filter.llm_candidate')} (${counts.llmCandidates})`
                            : t(`workbench.filter.${fKey}`)}
                      </option>
                    ))}
                  </select>
                </div>
                {/* キーワード検索（/ でフォーカス・Esc で消去）。タイトル・指摘・行・ID・ルール・根拠・マスターのセル値を横断する */}
                <div role="search" className="relative flex min-w-[9rem] flex-1 basis-[10rem] items-center sm:max-w-[15rem]">
                  <Search
                    className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[var(--text-muted)]"
                    aria-hidden="true"
                  />
                  <input
                    ref={searchInputRef}
                    id={searchInputId}
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key !== 'Escape' || e.nativeEvent.isComposing) return
                      e.preventDefault()
                      e.stopPropagation()
                      if (searchQuery) setSearchQuery('')
                      else e.currentTarget.blur()
                    }}
                    aria-label={tx('workbench.search.label', '指摘を検索')}
                    aria-describedby={searchActive ? `${searchInputId}-count` : undefined}
                    aria-keyshortcuts="/"
                    placeholder={tx('workbench.search.placeholder', '指摘を検索（タイトル・行・ID・セル値）')}
                    autoComplete="off"
                    spellCheck={false}
                    className="wb-search-input w-full min-w-0 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] py-1 pl-7 pr-8 text-[11px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent)] focus:outline-none"
                  />
                  {searchActive && (
                    <span id={`${searchInputId}-count`} className="visually-hidden">
                      {fillTemplate(tx('workbench.search.result_count', '{n} 件が一致'), { n: filteredFindings.length })}
                    </span>
                  )}
                  {searchQuery ? (
                    <button
                      type="button"
                      aria-label={tx('workbench.search.clear', '検索をクリア')}
                      title={tx('workbench.search.clear', '検索をクリア')}
                      onClick={() => {
                        setSearchQuery('')
                        searchInputRef.current?.focus()
                      }}
                      className="absolute right-1 inline-flex min-h-6 min-w-6 items-center justify-center rounded-full text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  ) : (
                    <kbd
                      aria-hidden="true"
                      className="wb-search-kbd pointer-events-none absolute right-2.5 items-center rounded border border-[var(--panel-border)] bg-[var(--panel-bg)] px-1 font-mono text-[10px] text-[var(--text-muted)]"
                    >
                      /
                    </kbd>
                  )}
                </div>
                {autoFixablePendingCount > 0 && (
                  <button
                    type="button"
                    disabled={editDisabled}
                    onClick={() => void handleAcceptAllAutoFixable()}
                    className="inline-flex items-center gap-1 rounded-full border border-emerald-600/35 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:opacity-50 motion-safe:active:scale-[0.98] dark:text-emerald-300"
                  >
                    <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('workbench.action.accept_auto_fixable')} ({autoFixablePendingCount})</span>
                  </button>
                )}
              </div>
              {masterNeedsAction && masterStatusGroup}
              <details key={activeCase.case_id} className="wb-disclosure group text-[11px]">
                <summary className="flex w-fit cursor-pointer list-none items-center gap-1 rounded-md font-semibold text-[var(--text-secondary)] select-none hover:text-[var(--text-primary)] [&::-webkit-details-marker]:hidden">
                  <ChevronDown
                    className="h-3.5 w-3.5 shrink-0 -rotate-90 transition-transform group-open:rotate-0"
                    aria-hidden="true"
                  />
                  <span>{fillTemplate(t('workbench.sources.summary'), { n: activeCase.evidence_sources.length })}</span>
                </summary>
                <div className="mt-2 max-h-[min(32vh,300px)] space-y-2.5 overflow-y-auto rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)]/50 px-3 py-2.5">
                  {!masterNeedsAction && masterStatusGroup}
                  {(activeCase.evidence_sources.length > 0 || (presenterMode && onOpenArchitecture)) && (
                    <div className="flex flex-wrap items-start justify-between gap-1.5">
                      {activeCase.evidence_sources.length > 0 && (
                        <ul
                          role="list"
                          aria-label={t('workbench.evidence.sources_label')}
                          className="flex min-w-0 flex-1 flex-wrap gap-1.5"
                        >
                          {activeCase.evidence_sources.map((src, idx) => {
                            const usedInVerdict = typeof src.used_in_verdict === 'boolean' ? src.used_in_verdict : null
                            return (
                              <li
                                key={`${src.source}-${idx}`}
                                title={src.excerpt}
                                className={`inline-flex max-w-full items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] ${
                                  usedInVerdict === false
                                    ? 'border-dashed border-[var(--panel-border)] text-[var(--text-muted)]'
                                    : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)]'
                                }`}
                              >
                                {usedInVerdict === true && (
                                  <BadgeCheck className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                                )}
                                <span className="shrink-0 font-semibold text-[var(--text-primary)]">
                                  {sourceRecordLabel(src)}
                                </span>
                                {src.source === 'egov_law' &&
                                  (src.state === 'grounded' ? (
                                    <>
                                      <span className="shrink-0 rounded-full border border-indigo-500/35 bg-indigo-500/10 px-1.5 text-[10px] font-semibold text-indigo-800 dark:text-indigo-200">
                                        {tx('workbench.evidence.egov_matched', '照合済')}
                                      </span>
                                      {unverifiedStatuteCount > 0 && (
                                        <span className="shrink-0 rounded-full border border-amber-500/45 bg-amber-500/12 px-1.5 text-[10px] font-semibold text-amber-900 dark:text-amber-200">
                                          {tx('workbench.evidence.egov_article_unverified', '指定条文未確認')} {unverifiedStatuteCount}
                                        </span>
                                      )}
                                    </>
                                  ) : (
                                    <span className="shrink-0 rounded-full border border-dashed border-[var(--panel-border)] px-1.5 text-[10px] font-semibold text-[var(--text-muted)]">
                                      {tx('workbench.evidence.egov_unmatched', '未照合')}
                                    </span>
                                  ))}
                                <span className="max-w-[180px] truncate">{src.title}</span>
                                {usedInVerdict !== null && (
                                  <span
                                    className={`shrink-0 rounded-full px-1.5 text-[10px] font-semibold ${
                                      usedInVerdict
                                        ? 'bg-emerald-500/12 text-emerald-800 dark:text-emerald-300'
                                        : 'border border-dashed border-[var(--panel-border)] text-[var(--text-muted)]'
                                    }`}
                                  >
                                    {usedInVerdict ? t('workbench.evidence.used_in_verdict') : t('workbench.evidence.reference_only')}
                                  </span>
                                )}
                              </li>
                            )
                          })}
                        </ul>
                      )}
                      {presenterMode && onOpenArchitecture && (
                        <button
                          type="button"
                          aria-haspopup="dialog"
                          onClick={onOpenArchitecture}
                          className="inline-flex shrink-0 items-center gap-1 rounded-full border border-dashed border-[var(--accent)]/45 px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent-strong)] transition hover:border-[var(--accent)] hover:bg-[var(--accent-soft)]"
                        >
                          <Waypoints className="h-3 w-3 shrink-0" aria-hidden="true" />
                          <span>{t('workbench.evidence.open_architecture')}</span>
                        </button>
                      )}
                    </div>
                  )}
                  <WorkbenchEvidenceDisclosure
                    sources={activeCase.evidence_sources}
                    iqStatuses={activeCase.iq_layer_statuses ?? []}
                    masterDataset={masterDataset}
                    masterSheetName={activeCase.master_sheet_name ?? null}
                    meetingNoteAttached={Boolean((activeCase.meeting_context_text ?? '').trim())}
                    sheetDisabled={editDisabled}
                    onSelectSheet={handleSelectMasterSheet}
                    sourceLabel={sourceRecordLabel}
                    reviewMode={{ twoTier: twoTierActive, detail: llmEvidence?.title || undefined }}
                    t={t}
                  />
                </div>
              </details>
            </div>
          )}

          {/* 指摘リスト（独立スクロール） */}
          <div className="flex-1 space-y-3 overflow-y-auto p-4 sm:p-5">
            {!activeCase ? (
              <div className="flex h-full min-h-[280px] flex-col items-center justify-center text-center">
                <span
                  aria-hidden="true"
                  className="inline-flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--accent-soft)] text-[var(--accent-strong)]"
                >
                  <ShieldCheck className="h-5 w-5" />
                </span>
                <p className="mt-3 max-w-md text-sm font-semibold text-[var(--text-primary)]">
                  {t('workbench.empty.title')}
                </p>
                {/* 法務用語の長文ではなく、業務で得られる効果を 3 行で示す */}
                <ol
                  aria-label={t('workbench.empty.benefits_label')}
                  className="mt-3 grid max-w-md gap-1.5 text-left text-xs leading-relaxed text-[var(--text-secondary)]"
                >
                  {(['master', 'context', 'word'] as const).map((benefit, idx) => (
                    <li key={benefit} className="flex items-start gap-2">
                      <span
                        aria-hidden="true"
                        className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--accent-soft)] text-[11px] font-semibold text-[var(--accent-strong)]"
                      >
                        {idx + 1}
                      </span>
                      <span className="min-w-0">{t(`workbench.empty.benefit_${benefit}`)}</span>
                    </li>
                  ))}
                </ol>
              </div>
            ) : filteredFindings.length === 0 && searchActive ? (
              <div className="flex flex-col items-start gap-2 rounded-2xl border border-dashed border-[var(--panel-border)] px-4 py-5 text-xs">
                <p className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                  <Search className="h-4 w-4 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
                  {tx('workbench.search.no_results', '該当する指摘がありません')}
                </p>
                <p className="break-words text-[var(--text-secondary)]">
                  {fillTemplate(
                    tx(
                      'workbench.search.no_results_hint',
                      '「{query}」に一致する指摘は見つかりませんでした。別の語句で探すか、検索をクリアしてください。',
                    ),
                    { query: searchQuery.trim() },
                  )}
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setSearchQuery('')
                    searchInputRef.current?.focus()
                  }}
                  className={`${PILL_BASE} ${PILL_IDLE}`}
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{tx('workbench.search.clear', '検索をクリア')}</span>
                </button>
              </div>
            ) : filteredFindings.length === 0 ? (
              <p className="text-sm text-emerald-700 dark:text-emerald-300">{t('workbench.findings.none')}</p>
            ) : (
              filteredFindings.map((finding, index) => {
                const isSelected = selectedFindingId === finding.finding_id
                const decisionDisabled = editDisabled
                const editorOpen = isEditorOpen(finding)
                const editorId = `${uid}-editor-${finding.finding_id}`
                const replacementPreview = (draftReplacements[finding.finding_id] ?? '').trim()
                const commentPreview = (draftComments[finding.finding_id] ?? '').trim()
                const customized = hasSavedCustomization(finding) || isFindingDraftDirty(finding)
                const deletionChosen = finding.decision === 'accepted' && Boolean(finding.delete_match)
                const statute = finding.statutory_reference ?? null
                const statuteUrl = statute ? safeEgovUrl(statute) : null
                const statuteStatus = statute ? statuteVerificationStatus(statute) : null
                const bucket = findingDecisionBucket(finding)
                const masterCitation = finding.master_citation ?? null
                // セルのライブ編集は添付したローカル正本 Excel の指摘だけ（Fabric IQ の構造化正本は書き換えない）。
                // パーセント書式のセルは編集ボタンを無効にし、Excel 側での編集を案内する（WorkbenchMasterCellEditor）
                const showMasterCellEditor = Boolean(
                  canEditMasterCell &&
                    masterCitation &&
                    resolveCitationSource(masterCitation, iqProvenance.ledger) === 'master_data' &&
                    masterCitation.sheet_name?.trim() &&
                    masterCitation.cell_ref?.trim(),
                )
                // カードは tabIndex=-1 で j / k の選択に合わせてフォーカスを受け、カード内へフォーカスが入ったら（Tab・クリック）
                // そのカードを選択する。選択表示とショートカット（a / r / e）の対象が食い違わないようにするため
                return (
                  <article
                    key={finding.finding_id}
                    id={`wb-finding-${finding.finding_id}`}
                    data-finding-id={finding.finding_id}
                    data-detection-tier={findingTier(finding)}
                    data-decision-bucket={bucket}
                    aria-current={isSelected ? 'true' : undefined}
                    tabIndex={-1}
                    onFocus={() => setSelectedFindingId(finding.finding_id)}
                    onClick={() => selectFinding(finding, 'card')}
                    className={`wb-finding-card ${index >= DEFERRED_FINDING_INDEX ? 'wb-deferred-finding' : ''} relative min-w-0 scroll-my-3 overflow-hidden rounded-2xl border p-3 pl-4 transition sm:pl-[1.125rem] ${
                      isSelected
                        ? 'border-[var(--accent)] bg-[var(--panel-strong)] ring-1 ring-[var(--accent)]'
                        : 'border-[var(--panel-border)] bg-[var(--panel-strong)]/60 hover:border-[var(--accent)]/40'
                    }`}
                  >
                    <span aria-hidden="true" className={`absolute inset-y-0 left-0 w-1 ${BUCKET_STRIPE[bucket]}`} />
                    <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <WorkbenchDecisionBadge
                          bucket={bucket}
                          workIqHold={isWorkIqConflict(finding)}
                          decision={finding.decision}
                          t={t}
                        />
                        {/* 同じ意味の語を並べない: 「参考」バケットの重大度「参考」、「公開不可」の重大度「重大」は重ねて出さない */}
                        {!(bucket === 'reference' && finding.severity === 'low') &&
                          !(bucket === 'block_publish' && finding.severity === 'high') && (
                            <span
                              className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${SEVERITY_STYLES[finding.severity]}`}
                            >
                              {severityLabel(finding.severity)}
                            </span>
                          )}
                        <WorkbenchTierBadge finding={finding} t={t} />
                        {finding.requires_evidence && (
                          <span className="rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:text-amber-300">
                            {t('workbench.finding.requires_evidence')}
                          </span>
                        )}
                        <span className="text-xs text-[var(--text-muted)]">{finding.location}</span>
                        <span className="font-mono text-[10px] text-[var(--text-muted)]">{finding.finding_id}</span>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <span className="text-[11px] text-[var(--text-muted)]">{findingEvidenceLabel(finding)}</span>
                        <span className="wb-finding-copy">
                          <WorkbenchCopyButton
                            iconOnly
                            tipPlacement="start"
                            getText={() => formatFindingForCopy(finding, t)}
                            label={fillTemplate(tx('workbench.copy.finding_label', '{id}「{title}」をコピー'), {
                              id: finding.finding_id,
                              title: finding.title,
                            })}
                            copiedLabel={tx('workbench.copy.copied', 'コピーしました')}
                            failedLabel={tx('workbench.copy.failed', 'コピーできませんでした')}
                            onResult={(ok) =>
                              notifyCopyResult(
                                ok,
                                fillTemplate(tx('workbench.copy.finding_copied', '{id} をコピーしました'), {
                                  id: finding.finding_id,
                                }),
                              )
                            }
                            className="inline-flex min-h-6 min-w-6 items-center justify-center rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] text-[var(--text-secondary)] transition hover:border-[var(--accent)]/50 hover:text-[var(--text-primary)] motion-safe:active:scale-[0.96]"
                          />
                        </span>
                      </div>
                    </div>

                    <h3 className="mt-1.5 break-words text-sm font-semibold text-[var(--text-primary)]">{finding.title}</h3>
                    <p className="mt-1 break-words text-xs leading-relaxed text-[var(--text-secondary)]">{finding.issue}</p>

                    {masterCitation && <WorkbenchMasterCitation citation={masterCitation} t={t} />}
                    {masterCitation && showMasterCellEditor && (
                      <WorkbenchMasterCellEditor
                        key={`${activeCase.case_id}-${activeCase.revision}-${finding.finding_id}`}
                        citation={masterCitation}
                        disabled={editDisabled}
                        submitting={workflowAction === 'master_cell'}
                        onSubmit={handleUpdateMasterCell}
                        t={t}
                      />
                    )}

                    <div className="mt-1.5 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-1.5 text-xs">
                      <div className="break-words font-medium text-[var(--text-primary)]">
                        {t('workbench.finding.citation')}: {finding.evidence_citation}
                      </div>
                      <div className="mt-1 break-words text-[var(--text-secondary)]">{finding.suggested_guidance}</div>
                    </div>

                    {statute && statuteStatus && (
                      <div
                        role="group"
                        aria-label={tx('workbench.statute.label', 'e-Gov 法令 API v2 照合')}
                        data-verification-status={statuteStatus}
                        className={`mt-2 rounded-xl border px-3 py-2 text-xs ${
                          statuteStatus === 'article_not_found'
                            ? 'border-amber-500/45 bg-amber-500/[0.07]'
                            : statuteStatus === 'law_only'
                              ? 'border-slate-500/30 bg-slate-500/[0.05]'
                              : 'border-indigo-500/30 bg-indigo-500/[0.06]'
                        }`}
                      >
                        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
                          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-indigo-500/40 bg-indigo-500/12 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-800 dark:text-indigo-200">
                            <Landmark className="h-3 w-3" aria-hidden="true" />
                            {tx('workbench.evidence.egov_law', 'e-Gov 公式法令')}
                          </span>
                          {statuteStatus === 'article_verified' ? (
                            <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-600/35 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800 dark:text-emerald-300">
                              <BadgeCheck className="h-3 w-3" aria-hidden="true" />
                              {tx('workbench.statute.article_verified', '条文確認済')}
                            </span>
                          ) : statuteStatus === 'law_only' ? (
                            <span className="shrink-0 rounded-full border border-slate-500/35 bg-slate-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:text-slate-200">
                              {tx('workbench.statute.law_only', '法令情報のみ（条文指定なし）')}
                            </span>
                          ) : (
                            <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-500/45 bg-amber-500/12 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900 dark:text-amber-200">
                              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                              {tx('workbench.statute.article_not_found', '指定条文未確認')}
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                          <span className="min-w-0 break-words font-semibold text-[var(--text-primary)]">
                            {statute.law_title}
                            {statute.law_num ? `（${statute.law_num}）` : ''}
                          </span>
                          {statuteStatus === 'article_verified' && statute.article_label && (
                            <span className="shrink-0 font-medium text-indigo-800 dark:text-indigo-200">{statute.article_label}</span>
                          )}
                          {statuteStatus === 'article_verified' && (
                            <span className="shrink-0 tabular-nums text-[11px] text-[var(--text-muted)]">
                              {statute.enforcement_date
                                ? `${tx('workbench.statute.enforcement_date', '施行日')}: ${statute.enforcement_date}`
                                : tx('workbench.statute.enforcement_date_unknown', '施行日情報なし')}
                            </span>
                          )}
                          {statuteStatus === 'law_only' && statute.enforcement_date && (
                            <span className="shrink-0 tabular-nums text-[11px] text-[var(--text-muted)]">
                              {tx('workbench.statute.enforcement_date', '施行日')}: {statute.enforcement_date}
                            </span>
                          )}
                        </div>
                        {statuteStatus === 'article_not_found' && (
                          <p className="mt-1.5 break-words text-[11px] leading-relaxed text-amber-900 dark:text-amber-200">
                            {tx(
                              'workbench.statute.article_not_found_body',
                              '「{article}」の本則条文は e-Gov API で確認できませんでした。公式法令ページで該当条文と最新の改正状況をご確認ください。',
                            ).replace(
                              '{article}',
                              statuteArticleDisplayLabel(statute) || tx('workbench.statute.cited_article', '引用条文'),
                            )}
                          </p>
                        )}
                        {statuteStatus === 'article_verified' && statute.excerpt ? (
                          <details className="wb-disclosure mt-1.5" onClick={(e) => e.stopPropagation()}>
                            <summary className="w-fit cursor-pointer select-none rounded text-[11px] font-medium text-indigo-700 marker:text-indigo-500 hover:underline dark:text-indigo-300">
                              {tx('workbench.statute.show_article', '公式条文（本則）を表示')}
                            </summary>
                            <blockquote className="mt-1.5 whitespace-pre-wrap break-words border-l-2 border-indigo-500/45 pl-2.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                              {statute.excerpt}
                            </blockquote>
                            {statuteUrl && (
                              <a
                                href={statuteUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                onClick={(e) => e.stopPropagation()}
                                className="mt-1.5 inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-700 underline-offset-2 hover:underline dark:text-indigo-300"
                              >
                                {tx('workbench.statute.open_egov', 'e-Gov 法令検索で全文を確認 ↗')}
                              </a>
                            )}
                          </details>
                        ) : (
                          statuteUrl && (
                            <a
                              href={statuteUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className={`mt-1.5 inline-flex items-center gap-1 text-[11px] font-semibold underline-offset-2 hover:underline ${
                                statuteStatus === 'article_not_found'
                                  ? 'text-amber-900 dark:text-amber-200'
                                  : 'text-indigo-700 dark:text-indigo-300'
                              }`}
                            >
                              {statuteStatus === 'article_not_found'
                                ? tx('workbench.statute.open_egov_check_article', 'e-Gov 法令検索で該当条文を確認 ↗')
                                : tx('workbench.statute.open_egov_law', 'e-Gov 法令検索で法令ページを確認 ↗')}
                            </a>
                          )
                        )}
                      </div>
                    )}

                    {/* 採用で本文に入る置換案を常に見せ、入力欄は「編集して採用」で開く */}
                    {!editorOpen && (replacementPreview || commentPreview) && !deletionChosen && (
                      <div className="mt-1.5 space-y-0.5 text-xs">
                        {replacementPreview && (
                          <p className="flex min-w-0 items-baseline gap-1.5">
                            <span className="shrink-0 text-[var(--text-muted)]">
                              {tx('workbench.finding.replacement_preview', '修正案')}
                            </span>
                            <span className="min-w-0 break-words font-medium text-emerald-800 dark:text-emerald-300">
                              → {replacementPreview}
                            </span>
                            {customized && (
                              <span className="shrink-0 rounded-full border border-[var(--panel-border)] px-1.5 text-[10px] font-medium text-[var(--text-muted)]">
                                {tx('workbench.finding.edited', '編集済み')}
                              </span>
                            )}
                          </p>
                        )}
                        {commentPreview && (
                          <p className="flex min-w-0 items-baseline gap-1.5">
                            <span className="shrink-0 text-[var(--text-muted)]">
                              {tx('workbench.finding.comment_preview', 'コメント')}
                            </span>
                            <span className="min-w-0 break-words text-[var(--text-secondary)]">{commentPreview}</span>
                          </p>
                        )}
                      </div>
                    )}

                    {editorOpen && (
                      <div id={editorId} className="wb-finding-fields mt-2">
                        <input
                          type="text"
                          value={draftReplacements[finding.finding_id] ?? ''}
                          onChange={(e) =>
                            setDraftReplacements((prev) => ({ ...prev, [finding.finding_id]: e.target.value }))
                          }
                          onClick={(e) => e.stopPropagation()}
                          placeholder={t('workbench.finding.replacement_placeholder')}
                          aria-label={`${finding.finding_id} replacement`}
                          className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
                        />
                        <input
                          type="text"
                          value={draftComments[finding.finding_id] ?? ''}
                          onChange={(e) =>
                            setDraftComments((prev) => ({ ...prev, [finding.finding_id]: e.target.value }))
                          }
                          onClick={(e) => e.stopPropagation()}
                          placeholder={t('workbench.finding.comment_placeholder')}
                          aria-label={`${finding.finding_id} comment`}
                          className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
                        />
                      </div>
                    )}

                    <div className="wb-finding-actions mt-2">
                      <button
                        type="button"
                        disabled={decisionDisabled}
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDecision(finding, 'accepted', false)
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-semibold transition disabled:opacity-50 motion-safe:active:scale-[0.98] ${
                          finding.decision === 'accepted' && !finding.delete_match
                            ? 'border-emerald-600 bg-emerald-600 text-white'
                            : 'border-emerald-600/40 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-300'
                        }`}
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('workbench.decision.accept')}</span>
                      </button>
                      <button
                        type="button"
                        aria-expanded={editorOpen}
                        aria-controls={editorOpen ? editorId : undefined}
                        disabled={caseLocked}
                        onClick={(e) => {
                          e.stopPropagation()
                          toggleEditor(finding)
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50 motion-safe:active:scale-[0.98] ${
                          editorOpen
                            ? 'border-[var(--accent)]/55 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                            : 'border-[var(--panel-border)] bg-[var(--panel-bg)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                        }`}
                      >
                        <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{tx('workbench.decision.edit_accept', '編集して採用')}</span>
                      </button>
                      {finding.line_number != null && (
                        <button
                          type="button"
                          disabled={decisionDisabled}
                          onClick={(e) => {
                            e.stopPropagation()
                            void handleDecision(finding, 'accepted', true)
                          }}
                          className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50 motion-safe:active:scale-[0.98] ${
                            deletionChosen
                              ? 'border-rose-600 bg-rose-600 text-white'
                              : 'border-rose-500/35 bg-rose-500/10 text-rose-700 hover:bg-rose-500/20 dark:text-rose-300'
                          }`}
                        >
                          <span>{t('workbench.decision.delete_accept')}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={decisionDisabled}
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDecision(finding, 'rejected', false)
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50 motion-safe:active:scale-[0.98] ${
                          finding.decision === 'rejected'
                            ? 'border-slate-500 bg-slate-600 text-white'
                            : 'border-[var(--panel-border)] bg-[var(--panel-bg)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                        }`}
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('workbench.decision.reject')}</span>
                      </button>
                    </div>
                  </article>
                )
              })
            )}
          </div>

          {visibleExportSummary && (
            <div
              role="group"
              aria-label={t(
                visibleExportSummary.format === 'docx_redline'
                  ? 'workbench.export.redline_summary_label'
                  : 'workbench.export.summary_label',
              )}
              className={`flex items-start justify-between gap-2 border-t px-4 py-2.5 text-xs sm:px-5 ${
                exportSummaryHasWarnings
                  ? 'border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-300'
                  : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300'
              }`}
            >
              <div className="flex min-w-0 items-start gap-2">
                {exportSummaryHasWarnings ? (
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                ) : (
                  <BadgeCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                <div className="min-w-0 space-y-0.5 tabular-nums">
                  <p className="break-words font-semibold">
                    {exportHeadline(visibleExportSummary.format, visibleExportSummary.result)}
                    {visibleExportSummary.format === 'docx_redline'
                      ? visibleRedlineModeLabel && (
                          <span className="ml-1.5 text-[11px] font-medium opacity-80">{visibleRedlineModeLabel}</span>
                        )
                      : visibleExportSummary.result.preservedFormat && (
                          <span className="ml-1.5 font-mono text-[11px] font-medium opacity-80">
                            .{visibleExportSummary.result.preservedFormat.toUpperCase()}
                          </span>
                        )}
                    <span className="ml-1.5 rounded-full border border-current/30 px-1.5 font-mono text-[10px] font-medium opacity-80">
                      {t('workbench.export.revision_badge').replace('{n}', String(visibleExportSummary.revision))}
                    </span>
                  </p>
                  {visibleExportSummary.result.isApprovedArtifact && visibleExportSummary.result.artifactSha256 && (
                    <p className="break-all font-mono text-[10px] opacity-80">
                      sha256:{visibleExportSummary.result.artifactSha256}
                    </p>
                  )}
                  {(exportSummaryHasWarnings || visibleExportSummary.result.appendedNotes > 0) && (
                    <ul className="flex flex-wrap gap-x-3 gap-y-0.5">
                      {visibleExportSummary.result.skippedFormulaCount > 0 && (
                        <li className="break-words font-semibold">
                          {t('workbench.export.skipped_formula').replace(
                            '{n}',
                            String(visibleExportSummary.result.skippedFormulaCount),
                          )}
                        </li>
                      )}
                      {visibleExportSummary.result.unmappedCount > 0 && (
                        <li className="break-words">
                          {t('workbench.export.unmapped').replace(
                            '{n}',
                            String(visibleExportSummary.result.unmappedCount),
                          )}
                        </li>
                      )}
                      {visibleExportSummary.result.conflictedCount > 0 && (
                        <li className="break-words">
                          {t('workbench.export.conflicted').replace(
                            '{n}',
                            String(visibleExportSummary.result.conflictedCount),
                          )}
                        </li>
                      )}
                      {visibleExportSummary.result.appendedNotes > 0 && (
                        <li className="break-words opacity-90">
                          {t('workbench.export.appended_notes').replace(
                            '{n}',
                            String(visibleExportSummary.result.appendedNotes),
                          )}
                        </li>
                      )}
                    </ul>
                  )}
                </div>
              </div>
              <button
                type="button"
                aria-label={t('workbench.export.dismiss')}
                title={t('workbench.export.dismiss')}
                onClick={() => setExportSummary(null)}
                className="inline-flex shrink-0 items-center justify-center rounded-full p-0.5 hover:opacity-75"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {showBinaryNote && (
            <p
              id={binaryNoteId}
              role="note"
              className="flex items-start gap-1.5 border-t border-[var(--panel-border)] bg-[var(--panel-strong)] px-4 py-2 text-[11px] leading-relaxed text-[var(--text-secondary)] sm:px-5"
            >
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">{binaryUnavailableNote}</span>
            </p>
          )}

          {/* 下部固定アクションバー: 修正を反映 + 承認 + 出力（Word 変更履歴・Excel 指摘対応表 + その他の形式） */}
          {activeCase && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--panel-border)] px-4 py-3 sm:px-5">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleApplyAccepted()}
                  disabled={editDisabled || counts.accepted === 0}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-ink)] transition hover:opacity-95 disabled:opacity-45 motion-safe:active:scale-[0.98]"
                >
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {applying
                      ? t('workbench.status.applying')
                      : t('workbench.action.apply_accepted').replace('{n}', String(counts.accepted))}
                  </span>
                </button>
                {/* 主承認操作は 2 人承認の「承認を依頼」。単独承認（デモ・例外）は「⋯」メニューに置く */}
                <button
                  type="button"
                  aria-haspopup="dialog"
                  aria-describedby={manualCustomRules.length > 0 ? approvalReminderId : undefined}
                  onClick={openRequestDialog}
                  disabled={requestApprovalDisabled}
                  className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/45 bg-indigo-500/10 px-3 py-1.5 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-500/20 disabled:opacity-45 motion-safe:active:scale-[0.98] dark:text-indigo-300"
                >
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {workflowAction === 'request' ? t('workbench.dual.submitting') : t('workbench.dual.request_button')}
                  </span>
                </button>
                {/* 自動判定できない持ち込み規程は、承認の直前にも見落とさないよう件数を添える */}
                {manualCustomRules.length > 0 && (
                  <p
                    id={approvalReminderId}
                    className="inline-flex min-w-0 items-center gap-1 rounded-full border border-amber-500/45 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-amber-800 dark:text-amber-300"
                  >
                    <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span className="min-w-0 break-words">
                      {tx('workbench.approval.manual_reminder', '承認前に手動確認 {n} 件をご確認ください').replace(
                        '{n}',
                        String(manualCustomRules.length),
                      )}
                    </span>
                  </p>
                )}
              </div>

              {/* 主出力は Word（変更履歴付き）と Excel 指摘対応表の 2 本。書式維持のクリーン原本・審査記録・PPTX・Markdown は「その他の形式」にまとめる */}
              <div
                role="group"
                aria-label={t('workbench.export.group_label')}
                aria-busy={exportingFormat !== null}
                className="flex flex-wrap items-center gap-1.5"
              >
                <button
                  type="button"
                  disabled={exportDisabled}
                  onClick={() => void handleExport('docx_redline')}
                  title={t('workbench.export.redline_hint')}
                  className={primaryExportButtonClass}
                >
                  <FileDiff className="h-3.5 w-3.5 text-rose-600 dark:text-rose-400" aria-hidden="true" />
                  <span>{t('workbench.export.redline_button')}</span>
                </button>
                <button
                  type="button"
                  disabled={exportDisabled}
                  onClick={() => void handleExport('xlsx')}
                  className={exportButtonClass}
                >
                  <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                  <span>{t('workbench.export.xlsx_button')}</span>
                </button>
                <div ref={exportMenu.containerRef} onBlur={exportMenu.handleBlur} className="relative">
                  <button
                    ref={exportMenu.triggerRef}
                    type="button"
                    aria-expanded={exportMenu.open}
                    aria-controls={exportMenu.open ? exportMenuId : undefined}
                    onClick={exportMenu.toggle}
                    className={exportButtonClass}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{tx('workbench.export.more', 'その他の形式')}</span>
                    <ChevronDown
                      className={`h-3.5 w-3.5 transition-transform ${exportMenu.open ? 'rotate-180' : ''}`}
                      aria-hidden="true"
                    />
                  </button>
                  {exportMenu.open && (
                    <div
                      id={exportMenuId}
                      role="group"
                      aria-label={tx('workbench.export.more_label', 'その他の出力形式')}
                      className={`${MENU_PANEL} bottom-full right-0 mb-1.5`}
                    >
                      {canExportOriginal && (
                        <button
                          type="button"
                          disabled={exportDisabled}
                          onClick={() => runExportFromMenu('original')}
                          className={MENU_ITEM}
                        >
                          <BadgeCheck className="h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
                          <span>{t('workbench.export.original_button').replace('{ext}', originalExtLabel)}</span>
                        </button>
                      )}
                      {/* 原本を保管できなかった理由は、書式維持出力の代わりにここで開閉して示す */}
                      {binaryUnavailableNote && (
                        <button
                          type="button"
                          aria-expanded={showBinaryNote}
                          aria-controls={binaryNoteId}
                          title={binaryUnavailableNote}
                          onClick={() => setBinaryNoteCaseId(showBinaryNote ? null : (activeCase?.case_id ?? null))}
                          className={`${MENU_ITEM} text-[var(--text-muted)]`}
                        >
                          <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>{t('workbench.export.original_unavailable')}</span>
                        </button>
                      )}
                      {(canExportOriginal || binaryUnavailableNote) && (
                        <hr className="my-1 border-[var(--panel-border)]" />
                      )}
                      <button
                        type="button"
                        disabled={exportDisabled}
                        onClick={() => runExportFromMenu('docx')}
                        className={MENU_ITEM}
                      >
                        <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{tx('workbench.export.more_docx', 'Word 審査記録')}</span>
                      </button>
                      <button
                        type="button"
                        disabled={exportDisabled}
                        onClick={() => runExportFromMenu('pptx')}
                        className={MENU_ITEM}
                      >
                        <Presentation className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{tx('workbench.export.more_pptx', '報告 PPTX')}</span>
                      </button>
                      <button
                        type="button"
                        disabled={exportDisabled}
                        onClick={() => runExportFromMenu('md')}
                        className={MENU_ITEM}
                      >
                        <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>Markdown</span>
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
