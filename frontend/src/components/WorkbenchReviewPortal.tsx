import {
  AlertTriangle,
  CircleCheck,
  Clock,
  FileSpreadsheet,
  History,
  LoaderCircle,
  LogIn,
  RefreshCcw,
  ScanSearch,
  ShieldAlert,
  Undo2,
} from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { clearWorkbenchReviewPortalReturn, saveWorkbenchReviewPortalReturn } from '../lib/app-route'
import {
  fetchWorkbenchReviewPortal,
  getLastWorkbenchAuthNeedsSignIn,
  signInForWorkbenchStatus,
  submitWorkbenchReviewDecision,
  WorkbenchApiError,
  type OfficePatchAuditSummary,
  type ReviewCase,
  type ReviewFinding,
  type ReviewPortalDecision,
  type ReviewPortalPayload,
  type ReviewReturnRecord,
  type SeverityLevel,
  type WorkbenchSignInStatus,
} from '../lib/workbench-client'
import { fillTemplate, shortDateTime } from '../lib/workbench-format'
import { WorkbenchMasterCitation } from './WorkbenchMasterCitation'
import { WorkbenchTierBadge } from './WorkbenchTierBadge'
import { WorkbenchUnifiedDiff } from './WorkbenchUnifiedDiff'
import { WorkbenchVisualDocument } from './WorkbenchVisualDocument'

interface WorkbenchReviewPortalProps {
  caseId: string
  reviewerToken: string
  t: (key: string) => string
}

type PortalStatus =
  | 'loading'
  | 'ready'
  | 'submitting'
  | 'approved'
  | 'returned'
  | 'auth_required'
  | 'expired'
  | 'invalid'
  | 'error'

type PortalView = 'visual' | 'diff' | 'revision_diff'
/** 対話サインインの進行: redirecting の間はブラウザが Entra ID へ遷移中なので、退避した承認リンクを消さない */
type SignInState = 'idle' | 'signing_in' | 'redirecting' | 'failed'

/** バックエンドの承認・回付ゲートと同じ「Office 原本へ未反映」の内訳と件数 */
const OFFICE_EXCEPTION_GROUPS: ReadonlyArray<{
  field: 'skipped_formula_finding_ids' | 'unmapped_finding_ids' | 'conflicted_finding_ids'
  labelKey: string
}> = [
  { field: 'skipped_formula_finding_ids', labelKey: 'workbench.approval.office_skipped_formula' },
  { field: 'unmapped_finding_ids', labelKey: 'workbench.approval.office_unmapped' },
  { field: 'conflicted_finding_ids', labelKey: 'workbench.approval.office_conflicted' },
]

const COMMENT_MAX_LENGTH = 500

interface OpenHighItem {
  id: string
  title: string
  fromRecheck: boolean
}

/** 未対応の重大指摘（High・未判断）と、2 稿目の再チェックで新規に見つかった High 指摘 */
function collectOpenHighItems(reviewCase: ReviewCase): OpenHighItem[] {
  const open = (reviewCase.findings ?? [])
    .filter((f) => f.severity === 'high' && f.decision === 'pending')
    .map((f) => ({ id: f.finding_id, title: f.title, fromRecheck: false }))
  const newIds = new Set(reviewCase.recheck_summary?.new_finding_ids ?? [])
  const recheck = (reviewCase.revised_recheck_findings ?? [])
    .filter((f) => newIds.has(f.finding_id) && f.severity === 'high')
    .map((f) => ({ id: f.finding_id, title: f.title, fromRecheck: true }))
  return [...open, ...recheck]
}

function officeExceptionGroups(audit: OfficePatchAuditSummary | null | undefined) {
  if (!audit) return []
  const groups = OFFICE_EXCEPTION_GROUPS.map((group) => ({
    labelKey: group.labelKey,
    ids: audit[group.field] ?? [],
  })).filter((group) => group.ids.length > 0)
  if (groups.length === 0 && (audit.exception_finding_ids?.length ?? 0) > 0) {
    return [{ labelKey: 'workbench.portal.office_exceptions', ids: audit.exception_finding_ids ?? [] }]
  }
  return groups
}

const SEVERITY_STYLES: Record<SeverityLevel, string> = {
  high: 'border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300',
  medium: 'border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-300',
  low: 'border-sky-500/35 bg-sky-500/10 text-sky-800 dark:text-sky-300',
}

const PANEL = 'rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_14px_40px_rgba(15,23,42,0.05)]'
const SELF_APPROVAL_CODE = 'SELF_APPROVAL_FORBIDDEN'

/** 読込・決裁の失敗を画面状態へ振り分ける（401/403 はサインイン導線、410 は期限切れ、404/409 は無効・使用済み） */
function classifyPortalError(err: unknown): PortalStatus {
  if (!(err instanceof WorkbenchApiError)) return 'error'
  if (err.status === 401 || err.status === 403) return 'auth_required'
  if (err.status === 410) return 'expired'
  if (err.status === 404 || err.status === 409) return 'invalid'
  return 'error'
}

function isSelfApprovalError(err: unknown): boolean {
  return (
    err instanceof WorkbenchApiError &&
    err.status === 403 &&
    (err.code === SELF_APPROVAL_CODE || err.message.includes(SELF_APPROVAL_CODE))
  )
}

/**
 * 審査ワークベンチの承認者ポータル本体。
 * 回付トークンは X-Reviewer-Token ヘッダーだけで送り、画面・ログ・クエリ文字列には一切出さない。
 */
export function WorkbenchReviewPortal({ caseId, reviewerToken, t }: WorkbenchReviewPortalProps) {
  const [status, setStatus] = useState<PortalStatus>(reviewerToken ? 'loading' : 'invalid')
  const [payload, setPayload] = useState<ReviewPortalPayload | null>(null)
  const [loadErrorMessage, setLoadErrorMessage] = useState('')
  const [formError, setFormError] = useState('')
  const [view, setView] = useState<PortalView>('visual')
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null)
  const [reviewerName, setReviewerName] = useState('')
  const [comment, setComment] = useState('')
  const [ackHigh, setAckHigh] = useState(false)
  const [ackOffice, setAckOffice] = useState(false)
  const [decided, setDecided] = useState<{ case: ReviewCase; decision: ReviewReturnRecord } | null>(null)
  const [signInState, setSignInState] = useState<SignInState>('idle')
  const loadSeqRef = useRef(0)
  const resultHeadingRef = useRef<HTMLHeadingElement>(null)
  const nameInputRef = useRef<HTMLInputElement>(null)
  const commentInputRef = useRef<HTMLTextAreaElement>(null)

  const uid = useId()
  const nameId = `${uid}-name`
  const nameHintId = `${uid}-name-hint`
  const commentId = `${uid}-comment`
  const commentHintId = `${uid}-comment-hint`
  const ackHighId = `${uid}-ack-high`
  const ackOfficeId = `${uid}-ack-office`
  const openHighListId = `${uid}-open-high-list`
  const openHighItemsId = `${uid}-open-high-items`
  const officeListId = `${uid}-office-list`
  const officeItemsId = `${uid}-office-items`
  const exceptionsTitleId = `${uid}-exceptions`
  const formErrorId = `${uid}-form-error`

  // 回付案件の取得。状態更新は応答到着後（then コールバック内）だけに限り、初回読込の effect から直接呼べるようにする
  const fetchPortal = useCallback((): Promise<void> => {
    if (!reviewerToken) return Promise.resolve()
    const seq = ++loadSeqRef.current
    return fetchWorkbenchReviewPortal(caseId, reviewerToken).then(
      (next) => {
        if (seq !== loadSeqRef.current) return
        setPayload(next)
        setView('visual')
        setSelectedFindingId(null)
        // Entra 必須の案件で未サインインと分かっている場合は、決裁フォームではなくサインイン導線を出す
        setStatus(next.requires_entra_auth && getLastWorkbenchAuthNeedsSignIn() ? 'auth_required' : 'ready')
      },
      (err: unknown) => {
        if (seq !== loadSeqRef.current) return
        setPayload(null)
        setStatus(classifyPortalError(err))
        setLoadErrorMessage(err instanceof Error ? err.message : '')
      },
    )
  }, [caseId, reviewerToken])

  // 再読み込み・サインイン後の読み直し: 読込中表示へ戻してから取得し直す
  const load = useCallback(async () => {
    if (!reviewerToken) return
    setStatus('loading')
    setLoadErrorMessage('')
    await fetchPortal()
  }, [fetchPortal, reviewerToken])

  useEffect(() => {
    void fetchPortal()
  }, [fetchPortal])

  useEffect(() => {
    if (status === 'approved' || status === 'returned') resultHeadingRef.current?.focus()
  }, [status])

  const handleSignIn = async () => {
    setSignInState('signing_in')
    setLoadErrorMessage('')
    // サインインの redirect から既定パスへ戻ったときに、この承認リンクを 1 回限り復元できるよう、遷移前に退避する
    saveWorkbenchReviewPortalReturn({ caseId, reviewerToken })
    let result: WorkbenchSignInStatus
    try {
      result = await signInForWorkbenchStatus()
    } catch (err: unknown) {
      clearWorkbenchReviewPortalReturn()
      setSignInState('failed')
      setLoadErrorMessage(err instanceof Error ? err.message : '')
      return
    }
    // Entra ID へ遷移中はページを離れるまで退避した承認リンクを残す（ここで消すと戻り先で承認ページを復元できない）
    if (result === 'redirecting') {
      setSignInState('redirecting')
      return
    }
    clearWorkbenchReviewPortalReturn()
    if (result === 'signed_in') {
      setSignInState('idle')
      await load()
      return
    }
    setSignInState('failed')
  }

  const submitDecision = async (decision: ReviewPortalDecision) => {
    if (!payload || status !== 'ready') return
    const name = reviewerName.trim()
    const text = comment.trim()
    const hasOpenHigh = payload.open_high_count > 0
    const hasOfficeExceptions = payload.office_exception_count > 0
    const fail = (key: string, focusTarget?: HTMLElement | null) => {
      setFormError(t(key))
      focusTarget?.focus()
    }
    if (!payload.requires_entra_auth && !name) return fail('workbench.portal.error.name_required', nameInputRef.current)
    if (decision === 'return' && !text) {
      return fail('workbench.portal.error.comment_required_return', commentInputRef.current)
    }
    if (decision === 'approve') {
      if ((hasOpenHigh && !ackHigh) || (hasOfficeExceptions && !ackOffice)) {
        return fail('workbench.portal.error.ack_required')
      }
      if ((hasOpenHigh || hasOfficeExceptions) && !text) {
        return fail('workbench.portal.error.comment_required_exception', commentInputRef.current)
      }
    }

    setStatus('submitting')
    setFormError('')
    try {
      const result = await submitWorkbenchReviewDecision(caseId, reviewerToken, {
        decision,
        reviewer_name: name,
        comment: text,
        acknowledge_open_high: decision === 'approve' && hasOpenHigh && ackHigh,
        acknowledge_office_exceptions: decision === 'approve' && hasOfficeExceptions && ackOffice,
      })
      setDecided(result)
      setStatus(decision === 'approve' ? 'approved' : 'returned')
    } catch (err: unknown) {
      if (isSelfApprovalError(err)) {
        setStatus('ready')
        setFormError(t('workbench.portal.error.self_approval'))
        return
      }
      const next = classifyPortalError(err)
      if (next === 'error') {
        setStatus('ready')
        setFormError(err instanceof Error && err.message ? err.message : t('workbench.portal.error.submit_failed'))
        return
      }
      setLoadErrorMessage(err instanceof Error ? err.message : '')
      setStatus(next)
    }
  }

  if (status === 'loading') {
    return (
      <div className={`${PANEL} flex min-h-[50vh] items-center justify-center px-6 py-10`}>
        <p role="status" className="flex items-center gap-3 text-sm text-[var(--text-secondary)]">
          <LoaderCircle className="h-5 w-5 animate-spin text-[var(--accent)]" aria-hidden="true" />
          <span>{t('workbench.portal.loading')}</span>
        </p>
      </div>
    )
  }

  if (status === 'auth_required') {
    const signInBusy = signInState === 'signing_in' || signInState === 'redirecting'
    return (
      <section className={`${PANEL} px-6 py-8`} aria-labelledby={`${uid}-auth-title`}>
        <div className="flex items-start gap-3">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-indigo-600 dark:text-indigo-300" aria-hidden="true" />
          <div className="min-w-0">
            <h2 id={`${uid}-auth-title`} className="text-lg font-semibold">
              {t('workbench.portal.auth_title')}
            </h2>
            <p className="mt-2 text-sm leading-6 text-[var(--text-secondary)]">{t('workbench.portal.auth_body')}</p>
            {signInState === 'failed' && (
              <p
                role="alert"
                className="mt-3 flex items-start gap-2 rounded-2xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="min-w-0 break-words">{t('workbench.portal.sign_in_failed')}</span>
              </p>
            )}
            {loadErrorMessage && (
              <p className="mt-2 break-words text-xs text-[var(--text-muted)]">{loadErrorMessage}</p>
            )}
            <button
              type="button"
              onClick={() => void handleSignIn()}
              disabled={signInBusy}
              className="mt-4 inline-flex items-center gap-2 rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-ink)] transition hover:opacity-90 disabled:opacity-60"
            >
              {signInBusy ? (
                <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <LogIn className="h-4 w-4" aria-hidden="true" />
              )}
              <span>{t('workbench.portal.sign_in')}</span>
            </button>
            {signInState === 'redirecting' && (
              <p role="status" className="mt-2 text-xs text-[var(--text-secondary)]">
                {t('workbench.portal.redirecting')}
              </p>
            )}
          </div>
        </div>
      </section>
    )
  }

  if (status === 'expired' || status === 'invalid' || status === 'error' || !payload) {
    const titleKey =
      status === 'expired'
        ? 'workbench.portal.expired_title'
        : status === 'error'
          ? 'workbench.portal.error_title'
          : 'workbench.portal.invalid_title'
    const bodyKey = status === 'expired' ? 'workbench.portal.expired_body' : 'workbench.portal.invalid_body'
    return (
      <section
        aria-labelledby={`${uid}-unavailable-title`}
        className={`rounded-[24px] border px-6 py-8 shadow-[0_14px_40px_rgba(15,23,42,0.05)] ${
          status === 'expired'
            ? 'border-amber-500/40 bg-amber-500/10'
            : 'border-rose-500/35 bg-rose-500/[0.07]'
        }`}
      >
        <div className="flex items-start gap-3">
          {status === 'expired' ? (
            <Clock className="mt-0.5 h-5 w-5 shrink-0 text-amber-700 dark:text-amber-300" aria-hidden="true" />
          ) : (
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-600 dark:text-rose-300" aria-hidden="true" />
          )}
          <div className="min-w-0">
            <h2 id={`${uid}-unavailable-title`} className="text-lg font-semibold">
              {t(titleKey)}
            </h2>
            <p className="mt-2 text-sm leading-6 text-[var(--text-secondary)]">
              {status === 'error' && loadErrorMessage ? loadErrorMessage : t(bodyKey)}
            </p>
            {status === 'error' && (
              <button
                type="button"
                onClick={() => void load()}
                className="mt-4 inline-flex items-center gap-2 rounded-full border border-[var(--panel-border)] px-4 py-2 text-sm font-medium transition hover:bg-[var(--panel-strong)]"
              >
                <RefreshCcw className="h-4 w-4" aria-hidden="true" />
                {t('workbench.portal.retry')}
              </button>
            )}
          </div>
        </div>
      </section>
    )
  }

  const reviewCase = payload.case
  const request = reviewCase.review_request ?? null

  if ((status === 'approved' || status === 'returned') && decided) {
    const approved = status === 'approved'
    const artifactSha = decided.case.approved_artifact_sha256 ?? ''
    const artifactName = decided.case.approved_artifact_filename ?? ''
    return (
      <section
        aria-labelledby={`${uid}-result-title`}
        className={`rounded-[24px] border px-6 py-8 shadow-[0_14px_40px_rgba(15,23,42,0.05)] ${
          approved ? 'border-emerald-500/40 bg-emerald-500/[0.07]' : 'border-amber-500/40 bg-amber-500/[0.08]'
        }`}
      >
        <div className="flex items-start gap-3">
          {approved ? (
            <CircleCheck className="mt-0.5 h-6 w-6 shrink-0 text-emerald-600 dark:text-emerald-300" aria-hidden="true" />
          ) : (
            <Undo2 className="mt-0.5 h-6 w-6 shrink-0 text-amber-700 dark:text-amber-300" aria-hidden="true" />
          )}
          <div className="min-w-0 flex-1 space-y-3">
            <h2
              id={`${uid}-result-title`}
              ref={resultHeadingRef}
              tabIndex={-1}
              className="text-xl font-semibold focus:outline-none"
            >
              {t(approved ? 'workbench.portal.approved_title' : 'workbench.portal.returned_title')}
            </h2>
            <p className="text-sm font-medium">{reviewCase.title}</p>
            <p className="text-sm leading-6 text-[var(--text-secondary)]">
              {t(approved ? 'workbench.portal.approved_body' : 'workbench.portal.returned_body')}
            </p>
            {approved && artifactSha && (
              <dl className="rounded-2xl border border-emerald-500/35 bg-[var(--panel-bg)] px-4 py-3 text-xs">
                <dt className="font-semibold text-[var(--text-primary)]">{t('workbench.portal.approved_sha')}</dt>
                <dd className="mt-1 break-all font-mono text-[12px] text-emerald-800 dark:text-emerald-200">
                  {artifactSha}
                </dd>
                {artifactName && <dd className="mt-1 break-words text-[var(--text-muted)]">{artifactName}</dd>}
              </dl>
            )}
            {decided.decision.comment && (
              <p className="whitespace-pre-wrap break-words rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-4 py-3 text-sm text-[var(--text-secondary)]">
                {decided.decision.comment}
              </p>
            )}
          </div>
        </div>
      </section>
    )
  }

  const submitting = status === 'submitting'
  const findings = reviewCase.findings ?? []
  const returnHistory = (reviewCase.review_decisions ?? []).filter((record) => record.decision === 'returned')
  const hasOpenHigh = payload.open_high_count > 0
  const hasOfficeExceptions = payload.office_exception_count > 0
  const hasExceptions = hasOpenHigh || hasOfficeExceptions
  const openHighItems = hasOpenHigh ? collectOpenHighItems(reviewCase) : []
  const officeGroups = hasOfficeExceptions ? officeExceptionGroups(reviewCase.office_patch_audit) : []
  const findingTitles = new Map(findings.map((finding) => [finding.finding_id, finding.title]))
  const coverage = reviewCase.coverage ?? null
  const manualRules = reviewCase.unverified_custom_rules ?? []
  const coverageItems = [
    ...(coverage?.exclusions ?? []),
    ...(coverage?.preserved_original_reason ? [coverage.preserved_original_reason] : []),
    ...(coverage && coverage.empty_or_image_only_units > 0
      ? [
          fillTemplate(t('workbench.coverage.image_only'), {
            n: coverage.empty_or_image_only_units,
            unit: coverage.unit_label,
          }),
        ]
      : []),
  ]
  const masterDataset = reviewCase.master_dataset ?? null
  const views: PortalView[] = ['visual', 'diff', ...(reviewCase.revision_diff ? (['revision_diff'] as const) : [])]
  const activeView = views.includes(view) ? view : 'visual'

  const severityLabel = (severity: SeverityLevel) => t(`workbench.severity.${severity}`)
  const decisionLabel = (finding: ReviewFinding): string => {
    if (finding.decision === 'accepted') {
      return finding.delete_match ? t('workbench.decision.delete_accept') : t('workbench.count.accepted')
    }
    return finding.decision === 'rejected' ? t('workbench.count.rejected') : t('workbench.count.pending')
  }

  const metaItems: Array<{ label: string; value: string }> = [
    { label: t('workbench.portal.requested_by'), value: request?.requested_by_name || '—' },
    {
      label: t('workbench.portal.submitted_revision'),
      value: t('workbench.revision_label').replace('{n}', String(request?.submitted_revision ?? reviewCase.revision)),
    },
    {
      label: t('workbench.portal.round_trip'),
      value: t('workbench.portal.round_trip_value').replace('{n}', String(request?.round_trip_count ?? 1)),
    },
    { label: t('workbench.portal.requested_at'), value: shortDateTime(request?.requested_at) || '—' },
    { label: t('workbench.portal.expires_at'), value: shortDateTime(request?.expires_at) || '—' },
  ]

  return (
    <div className="space-y-4">
      <section aria-labelledby={`${uid}-case-title`} className={`${PANEL} px-5 py-5 sm:px-6`}>
        <p className="text-xs text-[var(--text-secondary)]">{t('workbench.portal.subtitle')}</p>
        <h2 id={`${uid}-case-title`} className="mt-1.5 break-words text-xl font-semibold tracking-tight">
          {reviewCase.title}
        </h2>
        <div role="group" aria-label={t('workbench.portal.meta_label')} className="mt-4">
          <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
            {metaItems.map((item) => (
              <div key={item.label} className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
                <dt className="text-[11px] text-[var(--text-muted)]">{item.label}</dt>
                <dd className="mt-0.5 break-words font-semibold tabular-nums text-[var(--text-primary)]">{item.value}</dd>
              </div>
            ))}
          </dl>
        </div>
        {masterDataset && masterDataset.matched_record_key && (masterDataset.match_status === 'matched' || masterDataset.match_status === 'manual') && (
          <p className="mt-3 inline-flex max-w-full items-center gap-1.5 rounded-full border border-teal-600/40 bg-teal-500/10 px-2.5 py-1 text-[11px] font-semibold text-teal-800 dark:text-teal-200">
            <FileSpreadsheet className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 break-words">
              {fillTemplate(t('workbench.master.matched'), {
                filename: masterDataset.filename,
                key: masterDataset.matched_record_key,
              })}
            </span>
          </p>
        )}
        {request?.request_comment && (
          <div className="mt-3 rounded-2xl border border-indigo-500/30 bg-indigo-500/[0.06] px-4 py-3">
            <p className="text-[11px] font-semibold text-indigo-800 dark:text-indigo-200">
              {t('workbench.portal.request_comment')}
            </p>
            <p className="mt-1 whitespace-pre-wrap break-words text-sm text-[var(--text-primary)]">
              {request.request_comment}
            </p>
          </div>
        )}
      </section>

      {returnHistory.length > 0 && (
        <section aria-labelledby={`${uid}-history-title`} className={`${PANEL} px-5 py-4 sm:px-6`}>
          <h3 id={`${uid}-history-title`} className="flex items-center gap-1.5 text-sm font-semibold">
            <History className="h-4 w-4 text-amber-700 dark:text-amber-300" aria-hidden="true" />
            {t('workbench.portal.history_title')}
          </h3>
          <ol className="mt-2 space-y-2">
            {returnHistory.map((record) => (
              <li
                key={record.decision_id}
                className="rounded-2xl border border-amber-500/30 bg-amber-500/[0.06] px-3.5 py-2.5 text-xs"
              >
                <p className="font-semibold tabular-nums text-amber-900 dark:text-amber-200">
                  {fillTemplate(t('workbench.dual.returned_meta'), {
                    name: record.reviewer_name || '—',
                    at: shortDateTime(record.decided_at),
                    rev: record.revision,
                  })}
                </p>
                {record.comment && (
                  <p className="mt-1 whitespace-pre-wrap break-words text-[var(--text-primary)]">{record.comment}</p>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}

      <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <section aria-labelledby={`${uid}-doc-title`} className={`${PANEL} flex min-w-0 flex-col overflow-hidden`}>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--panel-border)] px-4 py-3 sm:px-5">
            <h3 id={`${uid}-doc-title`} className="text-sm font-semibold">
              {t('workbench.document.label')}
            </h3>
            <div
              role="group"
              aria-label={t('workbench.portal.view_label')}
              className="flex shrink-0 flex-wrap items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] p-0.5 text-xs"
            >
              {views.map((key) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={activeView === key}
                  onClick={() => setView(key)}
                  className={`rounded-full px-3 py-1 font-semibold transition ${
                    activeView === key
                      ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {t(`workbench.portal.view.${key}`)}
                </button>
              ))}
            </div>
          </div>
          <div className="max-h-[min(72vh,52rem)] flex-1 overflow-y-auto p-4 sm:p-5">
            {activeView === 'visual' ? (
              <WorkbenchVisualDocument
                originalDocument={reviewCase.original_document}
                sourceFilename={reviewCase.source_filename}
                findings={findings}
                selectedFindingId={selectedFindingId}
                onSelectFinding={(finding) => setSelectedFindingId(finding.finding_id)}
                mutating={submitting}
                t={t}
              />
            ) : activeView === 'revision_diff' && reviewCase.revision_diff ? (
              <WorkbenchUnifiedDiff diff={reviewCase.revision_diff} />
            ) : reviewCase.last_diff ? (
              <WorkbenchUnifiedDiff diff={reviewCase.last_diff} />
            ) : (
              <p className="text-sm text-[var(--text-muted)]">{t('workbench.portal.diff_empty')}</p>
            )}
          </div>
        </section>

        <div className="flex min-w-0 flex-col gap-4">
          <section aria-labelledby={`${uid}-coverage-title`} className={`${PANEL} px-4 py-4 sm:px-5`}>
            <h3 id={`${uid}-coverage-title`} className="flex items-center gap-1.5 text-sm font-semibold">
              <ScanSearch className="h-4 w-4 text-[var(--accent-strong)]" aria-hidden="true" />
              {t('workbench.portal.coverage_title')}
            </h3>
            {coverage && (
              <p className="mt-1.5 text-xs tabular-nums text-[var(--text-secondary)]">
                {fillTemplate(t('workbench.coverage.read_range'), {
                  extracted: coverage.extracted_units,
                  total: coverage.total_units,
                  unit: coverage.unit_label,
                })}
              </p>
            )}
            {coverageItems.length > 0 || manualRules.length > 0 ? (
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-amber-900 dark:text-amber-200">
                {coverageItems.map((item, idx) => (
                  <li key={`${idx}-${item}`} className="break-words">
                    {item}
                  </li>
                ))}
                {manualRules.length > 0 && (
                  <li className="break-words">
                    {t('workbench.portal.coverage_manual').replace('{n}', String(manualRules.length))}
                  </li>
                )}
              </ul>
            ) : (
              <p className="mt-2 text-xs text-[var(--text-muted)]">{t('workbench.portal.coverage_none')}</p>
            )}
          </section>

          <section aria-labelledby={`${uid}-findings-title`} className={`${PANEL} flex min-w-0 flex-col overflow-hidden`}>
            <h3
              id={`${uid}-findings-title`}
              className="border-b border-[var(--panel-border)] px-4 py-3 text-sm font-semibold sm:px-5"
            >
              {t('workbench.portal.findings_title').replace('{n}', String(findings.length))}
            </h3>
            {findings.length === 0 ? (
              <p className="px-4 py-4 text-sm text-[var(--text-muted)] sm:px-5">{t('workbench.portal.findings_none')}</p>
            ) : (
              <ul className="max-h-[min(56vh,40rem)] space-y-2 overflow-y-auto p-4 sm:p-5">
                {findings.map((finding) => {
                  const replacement =
                    finding.decision === 'accepted' && !finding.delete_match
                      ? (finding.custom_replacement ?? finding.suggested_replacement ?? '').trim()
                      : ''
                  return (
                    <li
                      key={finding.finding_id}
                      data-finding-id={finding.finding_id}
                      aria-current={selectedFindingId === finding.finding_id ? 'true' : undefined}
                      className={`rounded-2xl border px-3.5 py-3 text-xs ${
                        selectedFindingId === finding.finding_id
                          ? 'border-[var(--accent)] bg-[var(--panel-strong)]'
                          : 'border-[var(--panel-border)] bg-[var(--panel-strong)]/60'
                      }`}
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${SEVERITY_STYLES[finding.severity]}`}
                        >
                          {severityLabel(finding.severity)}
                        </span>
                        <WorkbenchTierBadge finding={finding} t={t} />
                        <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--text-primary)]">
                          {decisionLabel(finding)}
                        </span>
                        <span className="text-[11px] text-[var(--text-muted)]">{finding.location}</span>
                      </div>
                      <p className="mt-1.5 break-words text-sm font-semibold text-[var(--text-primary)]">{finding.title}</p>
                      {finding.original_excerpt && (
                        <p className="mt-1 break-words text-[var(--text-secondary)]">
                          「{finding.original_excerpt}」
                          {replacement && (
                            <span className="ml-1 font-medium text-emerald-800 dark:text-emerald-300">→ {replacement}</span>
                          )}
                        </p>
                      )}
                      {finding.master_citation && <WorkbenchMasterCitation citation={finding.master_citation} t={t} />}
                      {finding.reviewer_comment && (
                        <p className="mt-1.5 break-words text-[var(--text-muted)]">{finding.reviewer_comment}</p>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
        </div>
      </div>

      <section
        aria-label={`${t('workbench.portal.approve')} / ${t('workbench.portal.return')}`}
        className={`${PANEL} space-y-4 px-5 py-5 sm:px-6`}
      >
        {hasExceptions && (
          <div
            role="group"
            aria-labelledby={exceptionsTitleId}
            className="space-y-2.5 rounded-2xl border-2 border-amber-500/55 bg-amber-500/[0.12] px-4 py-3.5 text-sm text-amber-950 dark:text-amber-100"
          >
            <p id={exceptionsTitleId} className="flex items-center gap-2 font-semibold">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              {t('workbench.portal.exceptions_title')}
            </p>
            <p className="text-xs leading-relaxed">{t('workbench.portal.exceptions_body')}</p>
            <ul className="flex flex-wrap gap-2 text-xs font-semibold">
              {hasOpenHigh && (
                <li className="rounded-full border border-rose-500/40 bg-rose-500/10 px-2.5 py-0.5 text-rose-800 dark:text-rose-200">
                  {t('workbench.portal.open_high').replace('{n}', String(payload.open_high_count))}
                </li>
              )}
              {hasOfficeExceptions && (
                <li className="rounded-full border border-amber-600/40 bg-amber-500/10 px-2.5 py-0.5">
                  {t('workbench.portal.office_exceptions').replace('{n}', String(payload.office_exception_count))}
                </li>
              )}
            </ul>
            {openHighItems.length > 0 && (
              <div className="space-y-1 text-xs">
                <p id={openHighListId} className="font-semibold">
                  {t('workbench.portal.open_high_list')}
                </p>
                <ul id={openHighItemsId} aria-labelledby={openHighListId} className="space-y-0.5">
                  {openHighItems.map((item) => (
                    <li key={`${item.fromRecheck ? 'recheck' : 'base'}-${item.id}`} className="break-words">
                      <span className="font-mono text-[11px] font-semibold">{item.id}</span>
                      {item.fromRecheck && (
                        <span className="ml-1.5 rounded-full border border-rose-500/40 px-1.5 text-[10px] font-semibold text-rose-800 dark:text-rose-200">
                          {t('workbench.portal.recheck_new_badge')}
                        </span>
                      )}
                      <span className="ml-1.5">{item.title}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {officeGroups.length > 0 && (
              <div className="space-y-1 text-xs">
                <p id={officeListId} className="font-semibold">
                  {t('workbench.portal.office_exception_list')}
                </p>
                <ul id={officeItemsId} aria-labelledby={officeListId} className="space-y-1">
                  {officeGroups.map((group) => (
                    <li key={group.labelKey} className="break-words">
                      <span className="font-semibold">{t(group.labelKey).replace('{n}', String(group.ids.length))}</span>
                      <ul className="mt-0.5 space-y-0.5 pl-3">
                        {group.ids.map((id) => (
                          <li key={id} className="break-words">
                            <span className="font-mono text-[11px] font-semibold">{id}</span>
                            {findingTitles.get(id) && <span className="ml-1.5">{findingTitles.get(id)}</span>}
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="space-y-1.5 border-t border-amber-500/35 pt-2.5 text-xs">
              {hasOpenHigh && (
                <div className="flex items-start gap-2">
                  <input
                    id={ackHighId}
                    type="checkbox"
                    checked={ackHigh}
                    disabled={submitting}
                    aria-describedby={openHighItems.length > 0 ? openHighItemsId : undefined}
                    onChange={(event) => setAckHigh(event.target.checked)}
                    className="mt-0.5 accent-[var(--accent)]"
                  />
                  <label htmlFor={ackHighId} className="font-semibold">
                    {t('workbench.portal.ack_high')}
                  </label>
                </div>
              )}
              {hasOfficeExceptions && (
                <div className="flex items-start gap-2">
                  <input
                    id={ackOfficeId}
                    type="checkbox"
                    checked={ackOffice}
                    disabled={submitting}
                    aria-describedby={officeGroups.length > 0 ? officeItemsId : undefined}
                    onChange={(event) => setAckOffice(event.target.checked)}
                    className="mt-0.5 accent-[var(--accent)]"
                  />
                  <label htmlFor={ackOfficeId} className="font-semibold">
                    {t('workbench.portal.ack_office')}
                  </label>
                </div>
              )}
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
          <div className="space-y-1">
            <label htmlFor={nameId} className="text-xs font-semibold">
              {t('workbench.portal.reviewer_name')}
            </label>
            <input
              ref={nameInputRef}
              id={nameId}
              type="text"
              autoComplete="name"
              value={reviewerName}
              disabled={submitting}
              aria-required={!payload.requires_entra_auth}
              aria-describedby={payload.requires_entra_auth ? nameHintId : undefined}
              onChange={(event) => setReviewerName(event.target.value)}
              placeholder={t('workbench.portal.reviewer_name_placeholder')}
              className="w-full rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-60"
            />
            {payload.requires_entra_auth && (
              <p id={nameHintId} className="text-[11px] text-[var(--text-muted)]">
                {t('workbench.portal.reviewer_name_entra')}
              </p>
            )}
          </div>
          <div className="space-y-1">
            <label htmlFor={commentId} className="text-xs font-semibold">
              {t('workbench.portal.comment')}
            </label>
            <textarea
              ref={commentInputRef}
              id={commentId}
              rows={3}
              maxLength={COMMENT_MAX_LENGTH}
              value={comment}
              disabled={submitting}
              aria-describedby={commentHintId}
              onChange={(event) => setComment(event.target.value)}
              placeholder={t('workbench.portal.comment_placeholder')}
              className="w-full resize-y rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-sm leading-relaxed text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-60"
            />
            <p id={commentHintId} className="text-[11px] text-[var(--text-muted)]">
              {t('workbench.portal.comment_hint')}
            </p>
          </div>
        </div>

        {formError && (
          <p
            id={formErrorId}
            role="alert"
            className="flex items-start gap-2 rounded-2xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
          >
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 break-words">{formError}</span>
          </p>
        )}

        <div className="flex flex-col gap-3 sm:flex-row">
          <button
            type="button"
            onClick={() => void submitDecision('approve')}
            disabled={submitting}
            aria-describedby={formError ? formErrorId : undefined}
            className="inline-flex items-center justify-center gap-2 rounded-full bg-emerald-600 px-5 py-3 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting ? (
              <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <CircleCheck className="h-4 w-4" aria-hidden="true" />
            )}
            {t('workbench.portal.approve')}
          </button>
          <button
            type="button"
            onClick={() => void submitDecision('return')}
            disabled={submitting}
            aria-describedby={formError ? formErrorId : undefined}
            className="inline-flex items-center justify-center gap-2 rounded-full border border-amber-500/55 bg-amber-500/10 px-5 py-3 text-sm font-semibold text-amber-900 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-60 dark:text-amber-100"
          >
            {submitting ? (
              <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <Undo2 className="h-4 w-4" aria-hidden="true" />
            )}
            {t('workbench.portal.return')}
          </button>
          {submitting && (
            <span role="status" className="self-center text-xs text-[var(--text-muted)]">
              {t('workbench.portal.submitting')}
            </span>
          )}
        </div>
      </section>
    </div>
  )
}
