import {
  AlertTriangle,
  BarChart3,
  Calculator,
  Check,
  CheckCheck,
  Download,
  FileSpreadsheet,
  FileText,
  Play,
  Presentation,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  applyWorkbenchFindings,
  approveWorkbenchCase,
  bulkUpdateWorkbenchFindings,
  createWorkbenchCase,
  downloadWorkbenchExport,
  fetchDomainPacks,
  getLastWorkbenchAuthNeedsSignIn,
  getWorkbenchCase,
  listWorkbenchCases,
  signInForWorkbench,
  type DomainPackSummary,
  type EvidenceState,
  type ExportFormat,
  type FindingDecision,
  type ReviewCase,
  type ReviewCaseListItem,
  type ReviewFinding,
  type SeverityLevel,
  updateWorkbenchFinding,
  uploadWorkbenchCase,
  WorkbenchApiError,
} from '../lib/workbench-client'
import { WorkbenchBenchmarkPanel } from './WorkbenchBenchmarkPanel'
import { WorkbenchRoiDrawer } from './WorkbenchRoiDrawer'

interface ReviewWorkbenchProps {
  initialDomainId?: string
  t: (key: string) => string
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

export function ReviewWorkbench({ initialDomainId, t }: ReviewWorkbenchProps) {
  const [domains, setDomains] = useState<DomainPackSummary[]>([])
  const [selectedDomainId, setSelectedDomainId] = useState<string>(initialDomainId || 'proposal_review')
  const [title, setTitle] = useState('')
  const [documentText, setDocumentText] = useState('')
  const [customRegulations, setCustomRegulations] = useState('')
  const [regulationFile, setRegulationFile] = useState<File | null>(null)
  const [activeDrawer, setActiveDrawer] = useState<'none' | 'custom_reg' | 'benchmark' | 'roi'>('none')
  const [enableLlmReview, setEnableLlmReview] = useState(false)
  const [activeCase, setActiveCase] = useState<ReviewCase | null>(null)
  const [docTab, setDocTab] = useState<'original' | 'revised' | 'diff'>('original')
  const [findingFilter, setFindingFilter] = useState<'all' | 'pending' | 'high' | 'accepted'>('all')
  const [draftReplacements, setDraftReplacements] = useState<Record<string, string>>({})
  const [draftComments, setDraftComments] = useState<Record<string, string>>({})
  const [approverName, setApproverName] = useState('')
  const [approvalComment, setApprovalComment] = useState('')
  const [ackOpenHigh, setAckOpenHigh] = useState(false)
  const [showApprovalForm, setShowApprovalForm] = useState(false)
  const [recentCases, setRecentCases] = useState<ReviewCaseListItem[]>([])
  const [loading, setLoading] = useState(false)
  const [mutating, setMutating] = useState(false)
  const [applying, setApplying] = useState(false)
  const [approving, setApproving] = useState(false)
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [authRequired, setAuthRequired] = useState(false)
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement>(null)
  const regFileInputRef = useRef<HTMLInputElement>(null)
  const requestGenRef = useRef(0)
  const activeCaseIdRef = useRef<string | null>(null)
  activeCaseIdRef.current = activeCase?.case_id ?? null
  const tRef = useRef(t)
  tRef.current = t

  const resetApprovalDraft = () => {
    setShowApprovalForm(false)
    setApprovalComment('')
    setAckOpenHigh(false)
  }

  const cancelPendingOperations = () => {
    requestGenRef.current += 1
    setLoading(false)
    setMutating(false)
    setApplying(false)
    setApproving(false)
  }

  const handleApiError = (err: unknown, fallbackKey: string) => {
    if (err instanceof WorkbenchApiError && err.requiresSignIn) {
      setAuthRequired(true)
    }
    setErrorMessage(err instanceof Error ? err.message : tRef.current(fallbackKey))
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
      if (ok) {
        setAuthRequired(false)
        refreshRecentCases()
      }
    } catch (err: unknown) {
      handleApiError(err, 'workbench.error.load_domains')
    }
  }

  useEffect(() => {
    let active = true
    fetchDomainPacks()
      .then((res) => {
        if (!active) return
        setDomains(res.domains)
        const preferred =
          initialDomainId && res.domains.some((d) => d.id === initialDomainId)
            ? initialDomainId
            : res.default_domain_id
        setSelectedDomainId((prev) => (prev && res.domains.some((d) => d.id === prev) ? prev : preferred))
      })
      .catch((err: unknown) => {
        if (active) {
          setErrorMessage(err instanceof Error ? err.message : tRef.current('workbench.error.load_domains'))
        }
      })
    refreshRecentCases()
    return () => {
      active = false
    }
  }, [initialDomainId])

  const selectedPack = useMemo(
    () => domains.find((d) => d.id === selectedDomainId) ?? domains[0] ?? null,
    [domains, selectedDomainId],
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

  const counts = useMemo(() => {
    const list = activeCase?.findings ?? []
    return {
      total: list.length,
      high: list.filter((f) => f.severity === 'high').length,
      medium: list.filter((f) => f.severity === 'medium').length,
      accepted: list.filter((f) => f.decision === 'accepted').length,
      rejected: list.filter((f) => f.decision === 'rejected').length,
      pending: list.filter((f) => f.decision === 'pending').length,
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
  }

  const handleSelectDomain = (domainId: string) => {
    cancelPendingOperations()
    if (activeCase && activeCase.domain_id !== domainId) {
      setActiveCase(null)
      setSelectedFindingId(null)
      setDocTab('original')
      resetApprovalDraft()
    }
    setSelectedDomainId(domainId)
    setErrorMessage(null)
  }

  const handleLoadSample = () => {
    if (!selectedPack) return
    cancelPendingOperations()
    setTitle(selectedPack.sample_title)
    setDocumentText(selectedPack.sample_document)
    setCustomRegulations(selectedPack.sample_custom_regulation)
    setRegulationFile(null)
    if (regFileInputRef.current) regFileInputRef.current.value = ''
    if (selectedPack.sample_custom_regulation) {
      setActiveDrawer('custom_reg')
    }
    setActiveCase(null)
    setSelectedFindingId(null)
    setDocTab('original')
    setFindingFilter('all')
    resetApprovalDraft()
    setErrorMessage(null)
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
      const caseTitle = title.trim() || selectedPack?.sample_title || 'Review Case'
      const created = regFile
        ? await uploadWorkbenchCase({
            domain_id: selectedDomainId,
            title: caseTitle,
            custom_regulations: customRegulations,
            file: new File([documentText], 'draft.md', { type: 'text/markdown' }),
            regulationFile: regFile,
            enable_llm_review: enableLlmReview,
          })
        : await createWorkbenchCase({
            domain_id: selectedDomainId,
            title: caseTitle,
            document: documentText,
            custom_regulations: customRegulations,
            auto_review: true,
            enable_llm_review: enableLlmReview,
          })
      if (gen !== requestGenRef.current) return
      setActiveCase(created)
      setCustomRegulations(created.custom_regulations)
      // 抽出済み規程本文が custom_regulations へ結合されたため、次回再結合を防ぐよう添付選択をクリア
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      syncCaseDrafts(created)
      setDocTab('original')
      setFindingFilter('all')
      setActiveDrawer('none')
      resetApprovalDraft()
      setAuthRequired(getLastWorkbenchAuthNeedsSignIn())
      refreshRecentCases()
    } catch (err: unknown) {
      if (gen !== requestGenRef.current) return
      handleApiError(err, 'workbench.error.review_failed')
    } finally {
      if (gen === requestGenRef.current) setLoading(false)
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
      const created = await uploadWorkbenchCase({
        domain_id: selectedDomainId,
        title: title.trim() || file.name,
        custom_regulations: customRegulations,
        file,
        regulationFile: regFile,
        enable_llm_review: enableLlmReview,
      })
      if (gen !== requestGenRef.current) return
      setTitle(created.title)
      setDocumentText(created.original_document)
      setCustomRegulations(created.custom_regulations)
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      setActiveCase(created)
      syncCaseDrafts(created)
      setDocTab('original')
      setFindingFilter('all')
      setActiveDrawer('none')
      resetApprovalDraft()
      setAuthRequired(getLastWorkbenchAuthNeedsSignIn())
      refreshRecentCases()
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
    cancelPendingOperations()
    const gen = requestGenRef.current
    setLoading(true)
    setErrorMessage(null)
    resetApprovalDraft()
    try {
      const loaded = await getWorkbenchCase(caseId)
      if (gen !== requestGenRef.current) return
      setSelectedDomainId(loaded.domain_id)
      setTitle(loaded.title)
      setDocumentText(loaded.original_document)
      setCustomRegulations(loaded.custom_regulations)
      setRegulationFile(null)
      if (regFileInputRef.current) regFileInputRef.current.value = ''
      setActiveCase(loaded)
      syncCaseDrafts(loaded)
      setDocTab(loaded.last_diff ? 'diff' : 'original')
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
      } catch {
        // ignore follow-up fetch failure
      }
    }
  }

  const handleDecision = async (finding: ReviewFinding, decision: FindingDecision, deleteMatch = false) => {
    if (!activeCase || mutating || applying) return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setMutating(true)
    setErrorMessage(null)
    try {
      const updated = await updateWorkbenchFinding(targetCaseId, finding.finding_id, {
        decision,
        custom_replacement: deleteMatch ? '' : (draftReplacements[finding.finding_id] ?? finding.suggested_replacement ?? ''),
        delete_match: deleteMatch,
        reviewer_comment: draftComments[finding.finding_id] ?? '',
        expected_revision: activeCase.revision,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase((prev) => (!prev || prev.case_id !== targetCaseId || updated.revision >= prev.revision ? updated : prev))
      if (docTab === 'diff' && !updated.last_diff) {
        setDocTab('original')
      }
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
    if (!activeCase || mutating || applying || approving) return
    // 事実確認が必須な項目 (requires_evidence=true) および画面上で個別編集中の項目は一括自動採用から除外
    const candidates = activeCase.findings.filter(
      (f) =>
        f.decision === 'pending' &&
        !f.requires_evidence &&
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
      if (docTab === 'diff' && !updated.last_diff) {
        setDocTab('original')
      }
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.decision_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setMutating(false)
    }
  }

  const handleApplyAccepted = async () => {
    if (!activeCase || mutating || applying || approving) return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setApplying(true)
    setErrorMessage(null)
    try {
      const updated = await applyWorkbenchFindings(targetCaseId, activeCase.revision)
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase((prev) => (!prev || prev.case_id !== targetCaseId || updated.revision >= prev.revision ? updated : prev))
      setDocTab('diff')
      refreshRecentCases()
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.apply_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setApplying(false)
    }
  }

  const handleApproveCase = async () => {
    if (!activeCase || mutating || applying || approving) return
    const targetCaseId = activeCase.case_id
    const gen = requestGenRef.current
    setApproving(true)
    setErrorMessage(null)
    try {
      const updated = await approveWorkbenchCase(targetCaseId, {
        approver_name: approverName.trim(),
        approval_comment: approvalComment.trim(),
        acknowledge_open_high: ackOpenHigh,
        expected_revision: activeCase.revision,
      })
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      setActiveCase(updated)
      resetApprovalDraft()
      refreshRecentCases()
    } catch (err: unknown) {
      if (gen !== requestGenRef.current || activeCaseIdRef.current !== targetCaseId) return
      handleApiError(err, 'workbench.error.approve_failed')
      await resyncOnConflict(targetCaseId, gen, err)
    } finally {
      if (gen === requestGenRef.current) setApproving(false)
    }
  }

  const handleExport = async (format: ExportFormat) => {
    if (!activeCase || exportingFormat) return
    const targetCaseId = activeCase.case_id
    setExportingFormat(format)
    setErrorMessage(null)
    try {
      await downloadWorkbenchExport(targetCaseId, format)
    } catch (err: unknown) {
      handleApiError(err, 'workbench.error.export_failed')
    } finally {
      setExportingFormat(null)
    }
  }

  const handleResetCase = () => {
    cancelPendingOperations()
    setActiveCase(null)
    setSelectedFindingId(null)
    setDocTab('original')
    resetApprovalDraft()
    setErrorMessage(null)
  }

  const filteredFindings = useMemo(() => {
    const list = activeCase?.findings ?? []
    if (findingFilter === 'pending') return list.filter((f) => f.decision === 'pending')
    if (findingFilter === 'high') return list.filter((f) => f.severity === 'high')
    if (findingFilter === 'accepted') return list.filter((f) => f.decision === 'accepted')
    return list
  }, [activeCase, findingFilter])

  const openHighCount = useMemo(
    () => (activeCase?.findings ?? []).filter((f) => f.severity === 'high' && f.decision === 'pending').length,
    [activeCase],
  )

  const autoFixablePendingCount = useMemo(
    () =>
      (activeCase?.findings ?? []).filter((f) => {
        if (f.decision !== 'pending' || f.requires_evidence || !(f.suggested_replacement ?? '').trim()) {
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

  const latestValidApproval = useMemo(
    () => (activeCase?.approval_history ?? []).slice().reverse().find((a) => a.valid) ?? null,
    [activeCase],
  )
  const hasInvalidatedApproval = Boolean(
    !latestValidApproval && (activeCase?.approval_history?.length ?? 0) > 0,
  )

  const selectedLine = useMemo(() => {
    if (!activeCase || !selectedFindingId) return null
    return activeCase.findings.find((f) => f.finding_id === selectedFindingId)?.line_number ?? null
  }, [activeCase, selectedFindingId])

  const renderedDocumentLines = useMemo(() => {
    const text = docTab === 'revised' ? activeCase?.revised_document || documentText : activeCase?.original_document || documentText
    return text.split('\n')
  }, [activeCase, docTab, documentText])

  return (
    <div className="mt-4 flex min-w-0 flex-1 flex-col gap-4">
      {/* Pack 選択 + 入力操作バー */}
      <section className="min-w-0 rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] px-4 py-3.5 shadow-[0_12px_36px_rgba(15,23,42,0.05)] sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label={t('workbench.domains.label')}>
            {domains.map((pack) => {
              const isSelected = pack.id === selectedDomainId
              return (
                <button
                  key={pack.id}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  onClick={() => handleSelectDomain(pack.id)}
                  className={`rounded-full border px-3.5 py-1.5 text-xs font-semibold transition ${
                    isSelected
                      ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-ink)] shadow-sm'
                      : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:border-[var(--accent)]/40 hover:text-[var(--text-primary)]'
                  }`}
                >
                  {pack.short_name}
                </button>
              )
            })}
            {selectedPack && (
              <span className="ml-1 text-xs text-[var(--text-muted)]">
                {selectedPack.audience} · v{selectedPack.version}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {recentCases.length > 0 && (
              <select
                aria-label="Recent cases"
                value={activeCase?.case_id ?? ''}
                onChange={(e) => void handleResumeCase(e.target.value)}
                disabled={loading}
                className="max-w-[180px] rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
              >
                <option value="">最近の案件 ({recentCases.length})</option>
                {recentCases.map((c) => (
                  <option key={c.case_id} value={c.case_id}>
                    {c.title} ({c.finding_count})
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              onClick={handleLoadSample}
              disabled={!selectedPack || loading}
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:opacity-50"
            >
              <FileText className="h-3.5 w-3.5" />
              <span>{t('workbench.action.load_sample')}</span>
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".txt,.md,.markdown,.docx,.pptx,.xlsx,.pdf"
              className="hidden"
              onChange={(e) => void handleFileUpload(e.target.files?.[0])}
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>{t('workbench.action.upload_file')}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveDrawer((d) => (d === 'custom_reg' ? 'none' : 'custom_reg'))}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                activeDrawer === 'custom_reg' || customRegulations.trim()
                  ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                  : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>{t('workbench.action.custom_reg')}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveDrawer((d) => (d === 'benchmark' ? 'none' : 'benchmark'))}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                activeDrawer === 'benchmark'
                  ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                  : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              <span>{t('workbench.action.benchmark')}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveDrawer((d) => (d === 'roi' ? 'none' : 'roi'))}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                activeDrawer === 'roi'
                  ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                  : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              <Calculator className="h-3.5 w-3.5" />
              <span>{t('workbench.action.roi')}</span>
            </button>
            <button
              type="button"
              aria-pressed={enableLlmReview}
              onClick={() => setEnableLlmReview((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                enableLlmReview
                  ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                  : 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>{t('workbench.action.llm_toggle')}</span>
            </button>
            <button
              type="button"
              onClick={() => void handleRunReview()}
              disabled={loading || !documentText.trim()}
              className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-1.5 text-xs font-semibold text-[var(--accent-ink)] transition hover:opacity-95 disabled:opacity-45"
            >
              <Play className="h-3.5 w-3.5" />
              <span>{loading ? t('workbench.status.reviewing') : t('workbench.action.run_review')}</span>
            </button>
          </div>
        </div>

        {activeDrawer === 'custom_reg' && (
          <div className="mt-3 border-t border-[var(--panel-border)] pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor="workbench-custom-reg" className="text-xs font-medium text-[var(--text-primary)]">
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
                      aria-label="Clear policy file"
                      onClick={() => {
                        setRegulationFile(null)
                        if (regFileInputRef.current) regFileInputRef.current.value = ''
                      }}
                      className="ml-0.5 hover:opacity-75"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                )}
                <input
                  ref={regFileInputRef}
                  type="file"
                  accept=".txt,.md,.docx,.pptx,.xlsx,.pdf"
                  onChange={(e) => setRegulationFile(e.target.files?.[0] ?? null)}
                  className="max-w-full text-xs text-[var(--text-secondary)]"
                />
              </div>
            </div>
            <textarea
              id="workbench-custom-reg"
              rows={3}
              value={customRegulations}
              onChange={(e) => setCustomRegulations(e.target.value)}
              placeholder={t('workbench.custom_reg.placeholder')}
              className="mt-2 w-full rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
        )}

        {activeDrawer === 'benchmark' && selectedPack && (
          <WorkbenchBenchmarkPanel domainId={selectedPack.id} packName={selectedPack.name} t={t} />
        )}

        {activeDrawer === 'roi' && <WorkbenchRoiDrawer t={t} />}

        {(errorMessage || authRequired) && (
          <div
            role="alert"
            className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
          >
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{errorMessage || t('workbench.auth.sign_in')}</span>
            </div>
            {authRequired && (
              <button
                type="button"
                onClick={() => void handleSignIn()}
                className="rounded-full bg-[var(--accent)] px-3 py-1 text-xs font-semibold text-[var(--accent-ink)] hover:opacity-90"
              >
                {t('workbench.auth.sign_in')}
              </button>
            )}
          </div>
        )}
      </section>

      {/* メイン 2 ペイン: デスクトップはビューポート固定の独立スクロール、モバイルは 1 列 */}
      <div className="grid min-w-0 flex-1 grid-cols-1 gap-4 xl:h-[calc(100vh-188px)] xl:min-h-[560px] xl:grid-cols-[minmax(0,1.02fr)_minmax(0,0.98fr)]">
        {/* 左ペイン: 案件原稿・局所差分 */}
        <section className="flex min-h-[420px] min-w-0 flex-col overflow-hidden rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_14px_40px_rgba(15,23,42,0.05)] xl:min-h-0">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--panel-border)] px-4 py-3 sm:px-5">
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={selectedPack?.sample_title || t('workbench.title.placeholder')}
              aria-label={t('workbench.title.label')}
              className="min-w-0 flex-1 bg-transparent text-sm font-semibold text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
            />
            {activeCase && (
              <div className="flex shrink-0 items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] p-0.5 text-xs">
                {(['original', 'revised', 'diff'] as const).map((tabKey) => (
                  <button
                    key={tabKey}
                    type="button"
                    onClick={() => setDocTab(tabKey)}
                    className={`rounded-full px-3 py-1 font-semibold transition ${
                      docTab === tabKey
                        ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                        : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    {t(`workbench.tab.${tabKey}`)}
                  </button>
                ))}
              </div>
            )}
          </div>

          {activeCase?.apply_audit && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--panel-border)] bg-[var(--panel-strong)] px-4 py-2 text-xs tabular-nums text-[var(--text-secondary)] sm:px-5">
              <span>
                {t('workbench.audit.summary')
                  .replace('{changed}', String(activeCase.apply_audit.changed_lines))
                  .replace('{unchanged}', String(activeCase.apply_audit.unchanged_lines))
                  .replace('{appended}', String(activeCase.apply_audit.appended_notes))}
              </span>
              <button
                type="button"
                onClick={handleResetCase}
                className="inline-flex items-center gap-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>{t('workbench.action.edit_original')}</span>
              </button>
            </div>
          )}

          {activeCase?.approval_chain_valid === false && (
            <div className="flex items-center gap-2 border-b border-rose-500/40 bg-rose-500/12 px-4 py-2 text-xs font-semibold text-rose-800 dark:text-rose-300 sm:px-5">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>
                {t('workbench.approval.tampered_badge')}
                {activeCase.approval_chain_message ? ` — ${activeCase.approval_chain_message}` : ''}
              </span>
            </div>
          )}

          {latestValidApproval && activeCase?.approval_chain_valid !== false && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-emerald-500/30 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-800 dark:text-emerald-300 sm:px-5">
              <span className="font-semibold">
                {t('workbench.approval.valid_badge')} · {latestValidApproval.approver_name} (rev.{latestValidApproval.approved_revision})
              </span>
              <span className="font-mono text-[11px] opacity-80">
                sha256:{latestValidApproval.chain_hash.slice(0, 16)}…
              </span>
            </div>
          )}

          {hasInvalidatedApproval && (
            <div className="flex items-center gap-2 border-b border-amber-500/35 bg-amber-500/10 px-4 py-2 text-xs font-medium text-amber-800 dark:text-amber-300 sm:px-5">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>{t('workbench.approval.invalidated_badge')}</span>
            </div>
          )}

          <div className="flex-1 overflow-y-auto p-4 sm:p-5">
            {!activeCase ? (
              <textarea
                value={documentText}
                onChange={(e) => setDocumentText(e.target.value)}
                placeholder={t('workbench.document.placeholder')}
                aria-label={t('workbench.document.label')}
                className="h-full min-h-[360px] w-full resize-none rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-4 font-mono text-xs leading-relaxed text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
              />
            ) : docTab === 'diff' ? (
              activeCase.last_diff ? (
                <pre className="whitespace-pre-wrap break-words rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-4 font-mono text-xs leading-relaxed">
                  {activeCase.last_diff.split('\n').map((line, i) => {
                    const colorClass = line.startsWith('+') && !line.startsWith('+++')
                      ? 'bg-emerald-500/12 text-emerald-800 dark:text-emerald-300'
                      : line.startsWith('-') && !line.startsWith('---')
                        ? 'bg-rose-500/12 text-rose-800 dark:text-rose-300'
                        : line.startsWith('@@')
                          ? 'text-[var(--accent-strong)] font-semibold'
                          : 'text-[var(--text-secondary)]'
                    return (
                      <div key={i} className={`px-2 py-0.5 ${colorClass}`}>
                        {line || ' '}
                      </div>
                    )
                  })}
                </pre>
              ) : (
                <p className="text-sm text-[var(--text-muted)]">{t('workbench.diff.empty')}</p>
              )
            ) : (
              <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3 font-mono text-xs leading-relaxed">
                {renderedDocumentLines.map((line, idx) => {
                  const lineNo = idx + 1
                  const sev = docTab === 'original' ? highlightedLineNumbers.get(lineNo) : undefined
                  const isFocused = selectedLine === lineNo
                  const rowHighlight = isFocused
                    ? 'bg-[var(--accent-soft)] text-[var(--text-primary)] ring-1 ring-[var(--accent)]'
                    : sev === 'high'
                      ? 'bg-rose-500/10 text-[var(--text-primary)]'
                      : sev === 'medium'
                        ? 'bg-amber-500/10 text-[var(--text-primary)]'
                        : 'text-[var(--text-secondary)]'
                  return (
                    <div key={lineNo} className={`flex gap-3 rounded px-2 py-0.5 ${rowHighlight}`}>
                      <span className="w-7 shrink-0 select-none text-right tabular-nums text-[var(--text-muted)]">
                        {lineNo}
                      </span>
                      <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{line || ' '}</span>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </section>

        {/* 右ペイン: 根拠付き指摘一覧 & 1件採否 & 承認 & Office 出力 */}
        <section className="flex min-h-[480px] min-w-0 flex-col overflow-hidden rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] shadow-[0_14px_40px_rgba(15,23,42,0.05)] xl:min-h-0">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--panel-border)] px-4 py-3 sm:px-5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              {t('workbench.findings.heading')}
            </h2>
            {activeCase && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums">
                <span className="rounded-full border border-rose-500/30 bg-rose-500/10 px-2.5 py-0.5 font-medium text-rose-700 dark:text-rose-300">
                  {t('workbench.count.high')} {counts.high}
                </span>
                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-medium text-emerald-700 dark:text-emerald-300">
                  {t('workbench.count.accepted')} {counts.accepted}
                </span>
                <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-0.5 text-[var(--text-secondary)]">
                  {t('workbench.count.pending')} {counts.pending}
                </span>
              </div>
            )}
          </div>

          {/* フィルタ + 一括採用 + 根拠ソース */}
          {activeCase && (
            <div className="space-y-2 border-b border-[var(--panel-border)] px-4 py-2.5 sm:px-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1">
                  {(['all', 'pending', 'high', 'accepted'] as const).map((fKey) => (
                    <button
                      key={fKey}
                      type="button"
                      onClick={() => setFindingFilter(fKey)}
                      className={`rounded-full px-2.5 py-1 text-[11px] font-semibold transition ${
                        findingFilter === fKey
                          ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                          : 'bg-[var(--panel-strong)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      {t(`workbench.filter.${fKey}`)}
                    </button>
                  ))}
                </div>
                {autoFixablePendingCount > 0 && (
                  <button
                    type="button"
                    disabled={mutating || applying || approving}
                    onClick={() => void handleAcceptAllAutoFixable()}
                    className="inline-flex items-center gap-1 rounded-full border border-emerald-600/35 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:opacity-50 dark:text-emerald-300"
                  >
                    <CheckCheck className="h-3.5 w-3.5" />
                    <span>{t('workbench.action.accept_auto_fixable')} ({autoFixablePendingCount})</span>
                  </button>
                )}
              </div>
              {activeCase.evidence_sources.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {activeCase.evidence_sources.map((src, idx) => (
                    <span
                      key={`${src.source}-${idx}`}
                      title={src.excerpt}
                      className="inline-flex max-w-full items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-0.5 text-[11px] text-[var(--text-secondary)]"
                    >
                      <span className="shrink-0 font-semibold text-[var(--text-primary)]">
                        {t(EVIDENCE_STATE_KEY[src.state])}
                      </span>
                      <span className="max-w-[180px] truncate">{src.title}</span>
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 指摘リスト（独立スクロール） */}
          <div className="flex-1 space-y-3 overflow-y-auto p-4 sm:p-5">
            {!activeCase ? (
              <div className="flex h-full min-h-[280px] flex-col items-center justify-center text-center">
                <p className="max-w-md text-sm font-medium text-[var(--text-primary)]">
                  {t('workbench.empty.title')}
                </p>
                <p className="mt-2 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
                  {selectedPack?.description || t('workbench.empty.body')}
                </p>
                <button
                  type="button"
                  onClick={handleLoadSample}
                  disabled={!selectedPack}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-4 py-2 text-xs font-semibold text-[var(--accent-strong)] transition hover:opacity-90"
                >
                  <FileText className="h-3.5 w-3.5" />
                  <span>{t('workbench.action.load_sample')}</span>
                </button>
              </div>
            ) : filteredFindings.length === 0 ? (
              <p className="text-sm text-emerald-700 dark:text-emerald-300">{t('workbench.findings.none')}</p>
            ) : (
              filteredFindings.map((finding) => {
                const isSelected = selectedFindingId === finding.finding_id
                return (
                  <article
                    key={finding.finding_id}
                    onClick={() => setSelectedFindingId(finding.finding_id)}
                    className={`min-w-0 rounded-2xl border p-3.5 transition sm:p-4 ${
                      isSelected
                        ? 'border-[var(--accent)] bg-[var(--panel-strong)]'
                        : 'border-[var(--panel-border)] bg-[var(--panel-strong)]/60 hover:border-[var(--accent)]/40'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono text-xs font-semibold text-[var(--text-primary)]">
                          {finding.finding_id}
                        </span>
                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${SEVERITY_STYLES[finding.severity]}`}>
                          {finding.severity.toUpperCase()}
                        </span>
                        <span className="text-xs text-[var(--text-muted)]">{finding.location}</span>
                        {finding.requires_evidence && (
                          <span className="rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:text-amber-300">
                            {t('workbench.finding.requires_evidence')}
                          </span>
                        )}
                      </div>
                      <span className="text-[11px] text-[var(--text-muted)]">
                        {t(EVIDENCE_STATE_KEY[finding.evidence_state])}
                      </span>
                    </div>

                    <h3 className="mt-2 break-words text-sm font-semibold text-[var(--text-primary)]">{finding.title}</h3>
                    <p className="mt-1 break-words text-xs leading-relaxed text-[var(--text-secondary)]">{finding.issue}</p>

                    <div className="mt-2 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs">
                      <div className="break-words font-medium text-[var(--text-primary)]">
                        {t('workbench.finding.citation')}: {finding.evidence_citation}
                      </div>
                      <div className="mt-1 break-words text-[var(--text-secondary)]">{finding.suggested_guidance}</div>
                    </div>

                    <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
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

                    <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
                      <button
                        type="button"
                        disabled={mutating || applying || approving}
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDecision(finding, 'rejected', false)
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50 ${
                          finding.decision === 'rejected'
                            ? 'border-slate-500 bg-slate-600 text-white'
                            : 'border-[var(--panel-border)] bg-[var(--panel-bg)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                        }`}
                      >
                        <X className="h-3.5 w-3.5" />
                        <span>{t('workbench.decision.reject')}</span>
                      </button>
                      {finding.line_number != null && (
                        <button
                          type="button"
                          disabled={mutating || applying || approving}
                          onClick={(e) => {
                            e.stopPropagation()
                            void handleDecision(finding, 'accepted', true)
                          }}
                          className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50 ${
                            finding.decision === 'accepted' && finding.delete_match
                              ? 'border-rose-600 bg-rose-600 text-white'
                              : 'border-rose-500/35 bg-rose-500/10 text-rose-700 hover:bg-rose-500/20 dark:text-rose-300'
                          }`}
                        >
                          <span>{t('workbench.decision.delete_accept')}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={mutating || applying || approving}
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDecision(finding, 'accepted', false)
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs font-semibold transition disabled:opacity-50 ${
                          finding.decision === 'accepted' && !finding.delete_match
                            ? 'border-emerald-600 bg-emerald-600 text-white'
                            : 'border-emerald-600/40 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-300'
                        }`}
                      >
                        <Check className="h-3.5 w-3.5" />
                        <span>{t('workbench.decision.accept')}</span>
                      </button>
                    </div>
                  </article>
                )
              })
            )}
          </div>

          {/* 承認フォーム（トグル展開） */}
          {activeCase && showApprovalForm && (
            <div className="space-y-2 border-t border-[var(--panel-border)] bg-[var(--panel-strong)] px-4 py-3 sm:px-5">
              <div className="text-xs font-semibold text-[var(--text-primary)]">{t('workbench.approval.heading')}</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <input
                  type="text"
                  value={approverName}
                  onChange={(e) => setApproverName(e.target.value)}
                  placeholder={t('workbench.approval.name_placeholder')}
                  className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
                />
                <input
                  type="text"
                  value={approvalComment}
                  onChange={(e) => setApprovalComment(e.target.value)}
                  placeholder={t('workbench.approval.comment_placeholder')}
                  className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
                />
              </div>
              {openHighCount > 0 && (
                <label className="flex items-center gap-2 text-xs text-amber-800 dark:text-amber-300">
                  <input
                    type="checkbox"
                    checked={ackOpenHigh}
                    onChange={(e) => setAckOpenHigh(e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  <span>
                    {t('workbench.approval.ack_high')} ({openHighCount})
                  </span>
                </label>
              )}
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowApprovalForm(false)}
                  className="rounded-full border border-[var(--panel-border)] px-3 py-1 text-xs text-[var(--text-secondary)]"
                >
                  {t('workbench.approval.cancel')}
                </button>
                <button
                  type="button"
                  disabled={approving}
                  onClick={() => void handleApproveCase()}
                  className="inline-flex items-center gap-1 rounded-full bg-emerald-600 px-3.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{t('workbench.approval.button')}</span>
                </button>
              </div>
            </div>
          )}

          {/* 下部固定アクションバー: 局所反映 + 承認 + Office 4形式出力 */}
          {activeCase && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--panel-border)] px-4 py-3 sm:px-5">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleApplyAccepted()}
                  disabled={applying || approving || counts.accepted === 0}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-ink)] transition hover:opacity-95 disabled:opacity-45"
                >
                  <Check className="h-3.5 w-3.5" />
                  <span>
                    {applying
                      ? t('workbench.status.applying')
                      : t('workbench.action.apply_accepted').replace('{n}', String(counts.accepted))}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => setShowApprovalForm((v) => !v)}
                  disabled={applying || approving}
                  className="inline-flex items-center gap-1.5 rounded-full border border-emerald-600/45 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:opacity-45 dark:text-emerald-300"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{t('workbench.approval.button')}</span>
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExport('xlsx')}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:opacity-50"
                >
                  <FileSpreadsheet className="h-3.5 w-3.5" />
                  <span>Excel</span>
                </button>
                <button
                  type="button"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExport('docx')}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:opacity-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Word</span>
                </button>
                <button
                  type="button"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExport('pptx')}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] transition hover:border-[var(--accent)]/50 disabled:opacity-50"
                >
                  <Presentation className="h-3.5 w-3.5" />
                  <span>PPTX</span>
                </button>
                <button
                  type="button"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExport('md')}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition hover:text-[var(--text-primary)] disabled:opacity-50"
                >
                  <span>MD</span>
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
