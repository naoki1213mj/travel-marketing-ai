import {
  CheckCircle2,
  Download,
  FileSearch,
  FileText,
  FlaskConical,
  Info,
  Play,
  Plus,
  Presentation,
  ShieldCheck,
  Trash2,
  TriangleAlert,
  Upload,
  XCircle,
} from 'lucide-react'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import {
  downloadBenchmarkTemplate,
  downloadPocEvaluationReport,
  extractDocxGroundTruth,
  importBenchmarkXlsx,
  runDocxGapAnalysis,
  runWorkbenchBenchmark,
  type BenchmarkInputCase,
  type BenchmarkReport,
  type DocxBacklogRuleType,
  type DocxChangeType,
  type DocxGapAnalysisReport,
  type DocxGroundTruthExtraction,
  type DocxGroundTruthSpan,
  type DocxSpanSeverity,
  type PocGateStatus,
} from '../lib/workbench-client'

interface WorkbenchBenchmarkPanelProps {
  domainId: string
  packName: string
  t: (key: string) => string
  /** 実 Word 赤入れギャップ診断を Layer 1 + 2 で行うときの検証モデル（管理・提案モードの AI 詳細設定） */
  reviewModel?: string
}

type EvaluationTab = 'regression' | 'poc' | 'docx_gap'
type BusyAction = 'regression' | 'poc_run' | 'import' | 'template' | 'docx_extract' | 'docx_gap'
type ReportFormat = 'pptx' | 'docx'

interface KpiCard {
  key: string
  label: string
  value: string
  caption?: string
}

const TAB_ORDER: EvaluationTab[] = ['regression', 'poc', 'docx_gap']
// バックエンド BenchmarkRequest / BenchmarkInputCase / BenchmarkReportRequest の上限に合わせる
const MAX_CUSTOM_CASES = 100
const MAX_CASE_ID_LENGTH = 64
const MAX_TITLE_LENGTH = 160
const MAX_DOCUMENT_LENGTH = 100_000
const MAX_MANUAL_MINUTES = 600
const MAX_CUSTOMER_NAME_LENGTH = 120
const MAX_NOTES_LENGTH = 1000
const DEFAULT_POC_RECALL_THRESHOLD = 0.9
const XLSX_ACCEPT = '.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const DOCX_ACCEPT = '.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document'

const SPAN_SEVERITIES: readonly DocxSpanSeverity[] = ['high', 'medium', 'low', 'unknown']
const SPAN_SEVERITY_FALLBACK: Record<DocxSpanSeverity, string> = {
  high: 'High（重大）',
  medium: 'Medium（要注意）',
  low: 'Low（軽微）',
  unknown: '未設定',
}
const CHANGE_TYPE_FALLBACK: Record<DocxChangeType, string> = {
  deletion: '削除',
  comment: 'コメント',
  deletion_and_comment: '削除＋コメント',
}
const BACKLOG_RULE_TYPE_FALLBACK: Record<DocxBacklogRuleType, string> = {
  prohibited_phrases: '禁止表現',
  required_disclosure: '必須記載',
  ai_context_guideline: 'AI 文脈チェック観点',
}
const SEVERITY_TONE: Record<DocxSpanSeverity, string> = {
  high: 'border-rose-500/40 bg-rose-500/10 text-rose-800 dark:text-rose-200',
  medium: 'border-amber-500/45 bg-amber-500/10 text-amber-900 dark:text-amber-200',
  low: 'border-sky-500/40 bg-sky-500/10 text-sky-900 dark:text-sky-200',
  unknown: 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)]',
}

function toSpanSeverity(value: string): DocxSpanSeverity {
  return (SPAN_SEVERITIES as readonly string[]).includes(value) ? (value as DocxSpanSeverity) : 'unknown'
}

const KPI_GRID_COLUMNS: Record<number, string> = {
  4: 'sm:grid-cols-4',
  5: 'sm:grid-cols-3 lg:grid-cols-5',
  6: 'sm:grid-cols-3 lg:grid-cols-6',
}

const FIELD_CLASS =
  'mt-1 w-full rounded-lg border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50'
const PRIMARY_BUTTON_CLASS =
  'inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-ink)] transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50'
const SECONDARY_BUTTON_CLASS =
  'inline-flex items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3.5 py-1.5 text-xs font-semibold text-[var(--text-primary)] transition hover:border-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50'

function formatPocCaseId(index: number): string {
  return `POC-${String(index).padStart(2, '0')}`
}

function suggestNextCaseId(cases: BenchmarkInputCase[]): string {
  const used = new Set(cases.map((c) => c.case_id))
  let index = cases.length + 1
  while (used.has(formatPocCaseId(index))) index += 1
  return formatPocCaseId(index)
}

function parseRuleIds(raw: string): string[] {
  const ids = raw
    .split(/[,、，\s]+/)
    .map((id) => id.trim())
    .filter(Boolean)
  return Array.from(new Set(ids))
}

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`
}

function formatDecimal(value: number, maximumFractionDigits: number): string {
  return value.toLocaleString('ja-JP', { maximumFractionDigits })
}

function fillTemplate(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce((text, [name, value]) => text.split(`{${name}}`).join(String(value)), template)
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback
}

export function WorkbenchBenchmarkPanel({ domainId, packName, t, reviewModel }: WorkbenchBenchmarkPanelProps) {
  const [tab, setTab] = useState<EvaluationTab>('regression')
  const [regressionReport, setRegressionReport] = useState<BenchmarkReport | null>(null)
  const [pocReport, setPocReport] = useState<BenchmarkReport | null>(null)
  const [pocReportStale, setPocReportStale] = useState(false)
  const [busy, setBusy] = useState<BusyAction | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [customCases, setCustomCases] = useState<BenchmarkInputCase[]>([])
  const [caseIdDraft, setCaseIdDraft] = useState<string | null>(null)
  const [titleDraft, setTitleDraft] = useState('')
  const [documentDraft, setDocumentDraft] = useState('')
  const [expectedDraft, setExpectedDraft] = useState('')
  const [cleanControlDraft, setCleanControlDraft] = useState(false)
  const [minutesDraft, setMinutesDraft] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [customerName, setCustomerName] = useState('')
  const [notes, setNotes] = useState('')
  const [exporting, setExporting] = useState<ReportFormat | null>(null)
  const [exportError, setExportError] = useState<string | null>(null)
  const [docxExtraction, setDocxExtraction] = useState<DocxGroundTruthExtraction | null>(null)
  const [docxSpans, setDocxSpans] = useState<DocxGroundTruthSpan[]>([])
  const [docxIncludeLlm, setDocxIncludeLlm] = useState(false)
  const [docxReport, setDocxReport] = useState<DocxGapAnalysisReport | null>(null)
  const [docxReportStale, setDocxReportStale] = useState(false)
  const [docxDragOver, setDocxDragOver] = useState(false)
  const [lastDomainId, setLastDomainId] = useState(domainId)
  const domainRef = useRef(domainId)
  const requestSeqRef = useRef(0)
  const exportSeqRef = useRef(0)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const docxInputRef = useRef<HTMLInputElement>(null)
  const tabRefs = useRef<Record<EvaluationTab, HTMLButtonElement | null>>({ regression: null, poc: null, docx_gap: null })
  const baseId = useId()

  useEffect(() => {
    domainRef.current = domainId
    // A→B→A 往復時に旧 A 向けのリクエスト応答が復活しないよう、Pack 切替ごとに評価・出力双方の世代トークンを無効化する
    requestSeqRef.current += 1
    exportSeqRef.current += 1
  }, [domainId])

  // 期待ルール ID・評価結果・報告書の宛名は Pack 固有のため、Pack 切替時はすべて破棄して旧 Pack の結果を蘇らせない
  if (lastDomainId !== domainId) {
    setLastDomainId(domainId)
    setBusy(null)
    setExporting(null)
    setError(null)
    setStatusMessage(null)
    setRegressionReport(null)
    setPocReport(null)
    setCustomCases([])
    setPocReportStale(false)
    setCaseIdDraft(null)
    setTitleDraft('')
    setDocumentDraft('')
    setExpectedDraft('')
    setCleanControlDraft(false)
    setMinutesDraft('')
    setFormError(null)
    setCustomerName('')
    setNotes('')
    setExportError(null)
    setDocxExtraction(null)
    setDocxSpans([])
    setDocxReport(null)
    setDocxReportStale(false)
    setDocxDragOver(false)
  }

  // i18n.ts に未登録のキーは日本語の既定文言で表示する
  const tx = (key: string, fallback: string): string => {
    const value = t(key)
    return value && value !== key ? value : fallback
  }

  const isLatestRequest = (requestedDomainId: string, seq: number) =>
    domainRef.current === requestedDomainId && requestSeqRef.current === seq
  const suggestedCaseId = suggestNextCaseId(customCases)
  const isBusy = busy !== null

  const rawReport = tab === 'regression' ? regressionReport : tab === 'poc' ? pocReport : null
  const report = rawReport && rawReport.domain_id === domainId ? rawReport : null
  const reportMode = report?.evaluation_mode ?? (tab === 'poc' ? 'customer_poc' : 'golden_regression')
  const isCustomerMode = reportMode === 'customer_poc'
  // 評価キューが結果と食い違う間・評価中・出力中、またはサーバーで再現できない顧客 PoC 結果は出力させない
  const queueDirty = tab === 'poc' && pocReportStale
  const exportLocked =
    queueDirty ||
    isBusy ||
    exporting !== null ||
    !report ||
    (isCustomerMode && !report.evaluation_run_id && customCases.length === 0)

  const ids = {
    tab: (name: EvaluationTab) => `${baseId}-tab-${name}`,
    panel: (name: EvaluationTab) => `${baseId}-panel-${name}`,
    stepA: `${baseId}-step-a`,
    stepB: `${baseId}-step-b`,
    caseId: `${baseId}-case-id`,
    title: `${baseId}-case-title`,
    document: `${baseId}-case-document`,
    expected: `${baseId}-case-expected`,
    expectedHint: `${baseId}-case-expected-hint`,
    clean: `${baseId}-case-clean`,
    minutes: `${baseId}-case-minutes`,
    queue: `${baseId}-queue`,
    reportHeading: `${baseId}-report-heading`,
    missedHeading: `${baseId}-missed-heading`,
    customerName: `${baseId}-customer-name`,
    notes: `${baseId}-notes`,
    docxStep1: `${baseId}-docx-step1`,
    docxStep2: `${baseId}-docx-step2`,
    docxSpans: `${baseId}-docx-spans`,
    docxLayer: `${baseId}-docx-layer`,
    docxReportHeading: `${baseId}-docx-report-heading`,
    docxMatchedHeading: `${baseId}-docx-matched-heading`,
    docxBacklogHeading: `${baseId}-docx-backlog-heading`,
  }

  const selectTab = (next: EvaluationTab, focus = false) => {
    if (next !== tab) {
      setTab(next)
      setError(null)
      setStatusMessage(null)
      setExportError(null)
    }
    if (focus) tabRefs.current[next]?.focus()
  }

  const handleTabKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const currentIndex = TAB_ORDER.indexOf(tab)
    let nextIndex: number | null = null
    if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % TAB_ORDER.length
    else if (event.key === 'ArrowLeft') nextIndex = (currentIndex - 1 + TAB_ORDER.length) % TAB_ORDER.length
    else if (event.key === 'Home') nextIndex = 0
    else if (event.key === 'End') nextIndex = TAB_ORDER.length - 1
    if (nextIndex === null) return
    event.preventDefault()
    selectTab(TAB_ORDER[nextIndex], true)
  }

  const handleRunRegression = async () => {
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    setBusy('regression')
    setError(null)
    setStatusMessage(null)
    try {
      const next = await runWorkbenchBenchmark(requestedDomainId)
      if (isLatestRequest(requestedDomainId, seq)) {
        setRegressionReport(next)
        setExportError(null)
      }
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) setError(errorText(err, t('workbench.error.review_failed')))
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const handleRunCustomCases = async () => {
    if (customCases.length === 0) return
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    const casesToEvaluate = customCases
    setBusy('poc_run')
    setError(null)
    setStatusMessage(null)
    try {
      const next = await runWorkbenchBenchmark(requestedDomainId, casesToEvaluate)
      if (isLatestRequest(requestedDomainId, seq)) {
        setPocReport(next)
        setPocReportStale(false)
        setExportError(null)
      }
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) setError(errorText(err, t('workbench.error.review_failed')))
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const handleDownloadTemplate = async () => {
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    setBusy('template')
    setError(null)
    try {
      await downloadBenchmarkTemplate(requestedDomainId)
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) {
        setError(errorText(err, tx('workbench.poc.error_template', 'テンプレートのダウンロードに失敗しました。')))
      }
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const handleImportFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      setError(tx('workbench.poc.error_xlsx_only', 'Excel ファイル（.xlsx）を選択してください。'))
      return
    }
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    setBusy('import')
    setError(null)
    setStatusMessage(null)
    try {
      const result = await importBenchmarkXlsx(requestedDomainId, file)
      if (!isLatestRequest(requestedDomainId, seq)) return
      setCustomCases(result.cases)
      setCaseIdDraft(null)
      setPocReport(result.report)
      setPocReportStale(false)
      setExportError(null)
      setStatusMessage(
        fillTemplate(tx('workbench.poc.import_done', '{filename} から {count} 件を取り込み、評価を実行しました。'), {
          filename: file.name,
          count: result.imported_count,
        }),
      )
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) {
        setError(errorText(err, tx('workbench.poc.error_import', 'Excel の取込に失敗しました。')))
      }
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const handleAddCase = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (customCases.length >= MAX_CUSTOM_CASES) {
      setFormError(
        fillTemplate(tx('workbench.poc.error_max_cases', '一度に評価できるのは {max} 件までです。'), { max: MAX_CUSTOM_CASES }),
      )
      return
    }
    const caseId = (caseIdDraft ?? suggestedCaseId).trim() || suggestedCaseId
    if (customCases.some((c) => c.case_id === caseId)) {
      setFormError(
        fillTemplate(tx('workbench.poc.error_duplicate_id', 'ケース ID「{id}」は既に追加されています。'), { id: caseId }),
      )
      return
    }
    if (!documentDraft.trim()) {
      setFormError(tx('workbench.poc.error_document_required', '原稿本文を入力してください。'))
      return
    }
    let manualMinutes: number | null = null
    if (minutesDraft.trim()) {
      const parsed = Number(minutesDraft)
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > MAX_MANUAL_MINUTES) {
        setFormError(
          fillTemplate(tx('workbench.poc.error_minutes', '現行の手作業時間は 0〜{max} 分の数値で入力してください。'), {
            max: MAX_MANUAL_MINUTES,
          }),
        )
        return
      }
      manualMinutes = parsed
    }
    const expectedRuleIds = cleanControlDraft ? [] : parseRuleIds(expectedDraft)
    const nextCase: BenchmarkInputCase = {
      case_id: caseId,
      title: titleDraft.trim() || caseId,
      document: documentDraft,
      expected_rule_ids: expectedRuleIds,
      is_clean_control: expectedRuleIds.length === 0,
      ...(manualMinutes !== null ? { manual_review_minutes: manualMinutes } : {}),
    }
    setCustomCases((prev) => [...prev, nextCase])
    setCaseIdDraft(null)
    setTitleDraft('')
    setDocumentDraft('')
    setExpectedDraft('')
    setCleanControlDraft(false)
    setMinutesDraft('')
    setFormError(null)
    setStatusMessage(null)
    if (pocReport) setPocReportStale(true)
  }

  const handleRemoveCase = (caseId: string) => {
    setCustomCases((prev) => prev.filter((c) => c.case_id !== caseId))
    setStatusMessage(null)
    if (pocReport) setPocReportStale(true)
  }

  const handleExport = async (format: ReportFormat) => {
    if (!report || exportLocked) return
    const requestedDomainId = domainId
    const seq = ++exportSeqRef.current
    setExporting(format)
    setExportError(null)
    try {
      await downloadPocEvaluationReport({
        domain_id: requestedDomainId,
        evaluation_run_id: report.evaluation_run_id,
        // 評価実行 ID を持たない旧形式の顧客 PoC 結果だけ、同じ案件をサーバーで再評価させる
        ...(isCustomerMode && !report.evaluation_run_id ? { custom_cases: customCases } : {}),
        customer_name: customerName.trim(),
        notes: notes.trim(),
        format,
      })
    } catch (err: unknown) {
      if (domainRef.current === requestedDomainId && exportSeqRef.current === seq) {
        setExportError(errorText(err, tx('workbench.poc.error_export', 'レポートの出力に失敗しました。')))
      }
    } finally {
      if (exportSeqRef.current === seq) setExporting(null)
    }
  }

  const handleDocxFile = async (file: File | undefined) => {
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.docx')) {
      setError(tx('workbench.docx_gap.error_docx_only', 'Word ファイル（.docx）を選択してください。'))
      return
    }
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    setBusy('docx_extract')
    setError(null)
    setStatusMessage(null)
    try {
      const extraction = await extractDocxGroundTruth(file)
      if (!isLatestRequest(requestedDomainId, seq)) return
      setDocxExtraction(extraction)
      setDocxSpans(extraction.spans.map((span) => ({ ...span, severity: toSpanSeverity(span.severity) })))
      setDocxReport(null)
      setDocxReportStale(false)
      setStatusMessage(
        fillTemplate(tx('workbench.docx_gap.extract_done', '{filename} から赤入れ {count} 件を抽出しました。'), {
          filename: extraction.filename || file.name,
          count: extraction.spans.length,
        }),
      )
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) {
        setError(errorText(err, tx('workbench.docx_gap.error_extract', '赤入れの抽出に失敗しました。')))
      }
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const handleDocxInput = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    void handleDocxFile(file)
  }

  const handleDocxDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    if (!isBusy) setDocxDragOver(true)
  }

  const handleDocxDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    setDocxDragOver(false)
    if (isBusy) return
    void handleDocxFile(event.dataTransfer.files?.[0])
  }

  const handleSpanSeverityChange = (spanId: string, severity: DocxSpanSeverity) => {
    setDocxSpans((prev) => prev.map((span) => (span.span_id === spanId ? { ...span, severity } : span)))
    if (docxReport) setDocxReportStale(true)
  }

  const handleDocxLayerChange = (includeLlm: boolean) => {
    setDocxIncludeLlm(includeLlm)
    if (docxReport) setDocxReportStale(true)
  }

  const handleRunDocxGap = async () => {
    if (!docxExtraction || docxSpans.length === 0) return
    const requestedDomainId = domainId
    const seq = ++requestSeqRef.current
    const includeLlm = docxIncludeLlm
    setBusy('docx_gap')
    setError(null)
    setStatusMessage(null)
    try {
      const next = await runDocxGapAnalysis({
        domain_id: requestedDomainId,
        filename: docxExtraction.filename,
        original_document: docxExtraction.original_document,
        spans: docxSpans,
        include_llm: includeLlm,
        ...(includeLlm && reviewModel ? { review_model: reviewModel } : {}),
      })
      if (isLatestRequest(requestedDomainId, seq)) {
        setDocxReport(next)
        setDocxReportStale(false)
      }
    } catch (err: unknown) {
      if (isLatestRequest(requestedDomainId, seq)) {
        setError(errorText(err, tx('workbench.docx_gap.error_run', 'ギャップ診断に失敗しました。')))
      }
    } finally {
      if (requestSeqRef.current === seq) setBusy(null)
    }
  }

  const buildKpiCards = (r: BenchmarkReport): KpiCard[] => {
    const cleanPassedCount = r.case_results.filter((c) => c.is_clean_control && c.false_positive_rule_ids.length === 0).length
    const cards: KpiCard[] = [
      {
        key: 'recall',
        label: t('workbench.benchmark.recall'),
        value: formatPercent(r.recall),
        caption: fillTemplate(tx('workbench.poc.caption_recall', '検出 {tp} / 期待 {expected}'), {
          tp: r.true_positives,
          expected: r.true_positives + r.false_negatives,
        }),
      },
      {
        key: 'precision',
        label: t('workbench.benchmark.precision'),
        value: formatPercent(r.precision),
        caption: fillTemplate(tx('workbench.poc.caption_precision', '正解 {tp} / 指摘 {detected}'), {
          tp: r.true_positives,
          detected: r.true_positives + r.false_positives,
        }),
      },
      {
        key: 'fdr',
        label: t('workbench.benchmark.fpr'),
        value: formatPercent(r.false_positive_rate),
        caption: fillTemplate(tx('workbench.poc.caption_fdr', '誤指摘 {fp} 件'), { fp: r.false_positives }),
      },
      r.clean_control_cases > 0
        ? {
            key: 'clean',
            label: t('workbench.benchmark.clean_pass'),
            value: formatPercent(r.clean_control_pass_rate),
            caption: fillTemplate(tx('workbench.poc.caption_clean', '{passed} / {total} 件で誤報なし'), {
              passed: cleanPassedCount,
              total: r.clean_control_cases,
            }),
          }
        : {
            key: 'clean',
            label: t('workbench.benchmark.clean_pass'),
            value: '—',
            caption: tx('workbench.poc.caption_clean_none', '正常原稿の投入なし'),
          },
    ]
    if (typeof r.avg_elapsed_ms === 'number') {
      cards.push({
        key: 'speed',
        label: tx('workbench.poc.kpi_speed', '実測処理速度'),
        value: fillTemplate(tx('workbench.poc.value_ms_per_case', '{value} ms/件'), {
          value: formatDecimal(r.avg_elapsed_ms, r.avg_elapsed_ms < 10 ? 1 : 0),
        }),
        caption:
          typeof r.total_elapsed_ms === 'number'
            ? fillTemplate(tx('workbench.poc.caption_speed', '合計 {total} ms・{count} 件'), {
                total: formatDecimal(r.total_elapsed_ms, 0),
                count: r.total_cases,
              })
            : undefined,
      })
    }
    if (typeof r.estimated_minutes_saved_per_case === 'number') {
      cards.push({
        key: 'saved',
        label: tx('workbench.poc.kpi_saved', '想定短縮時間'),
        value: fillTemplate(tx('workbench.poc.value_minutes_per_case', '{value} 分/件'), {
          value: formatDecimal(r.estimated_minutes_saved_per_case, 1),
        }),
        caption:
          typeof r.avg_manual_minutes === 'number'
            ? fillTemplate(tx('workbench.poc.caption_saved', '現行 {manual} 分/件・人の最終確認込みの保守的推計'), {
                manual: formatDecimal(r.avg_manual_minutes, 1),
              })
            : tx('workbench.poc.caption_saved_plain', '人の最終確認込みの保守的推計'),
      })
    }
    return cards
  }

  /** サーバー判定 (poc_gate_status) を優先し、旧形式は poc_gate_passed から復元する。内蔵ゴールデンは常に参考値扱い */
  const resolveGateStatus = (r: BenchmarkReport): PocGateStatus | null => {
    if (r.evaluation_mode === 'builtin_golden' || r.evaluation_mode === 'golden_regression') return 'not_applicable'
    if (r.poc_gate_status) return r.poc_gate_status
    if (reportMode !== 'customer_poc' || r.poc_gate_passed === undefined) return null
    return r.poc_gate_passed ? 'pass' : 'fail'
  }

  const renderGateBadge = (r: BenchmarkReport) => {
    const status = resolveGateStatus(r)
    if (!status) return null
    const threshold = r.poc_pass_threshold_recall ?? DEFAULT_POC_RECALL_THRESHOLD
    const failDetail =
      r.recall < threshold
        ? fillTemplate(tx('workbench.poc.gate_fail_recall', 'Recall {recall} < 目安 {threshold}'), {
            recall: formatPercent(r.recall),
            threshold: formatPercent(threshold),
          })
        : tx('workbench.poc.gate_fail_clean', '正常原稿の誤報を確認')
    const badge: Record<PocGateStatus, { label: string; detail?: string; tone: string; Icon: typeof ShieldCheck }> = {
      pass: {
        label: tx('workbench.poc.gate_pass', 'PoC 合格基準達成 (PASS)'),
        detail: fillTemplate(tx('workbench.poc.gate_pass_detail', 'Recall ≧ {threshold}'), {
          threshold: formatPercent(threshold),
        }),
        tone: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
        Icon: ShieldCheck,
      },
      fail: {
        label: tx('workbench.poc.gate_fail', 'PoC 基準未達 (要チューニング)'),
        detail: failDetail,
        tone: 'border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-200',
        Icon: TriangleAlert,
      },
      insufficient_evidence: {
        label: tx('workbench.poc.gate_insufficient', 'データ不足（違反ケース・正常ケース両方が必要）'),
        tone: 'border-sky-500/40 bg-sky-500/10 text-sky-800 dark:text-sky-200',
        Icon: Info,
      },
      not_applicable: {
        label: tx('workbench.poc.gate_not_applicable', '回帰ベンチマーク（参考値）'),
        tone: 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)]',
        Icon: FlaskConical,
      },
    }
    const { label, detail, tone, Icon } = badge[status]
    return (
      <span
        data-gate-status={status}
        className={`inline-flex flex-wrap items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${tone}`}
      >
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{label}</span>
        {detail && <span className="font-normal">（{detail}）</span>}
      </span>
    )
  }

  const renderReport = (r: BenchmarkReport) => {
    const cards = buildKpiCards(r)
    const gridColumns = KPI_GRID_COLUMNS[cards.length] ?? 'sm:grid-cols-4'
    return (
      <section aria-labelledby={ids.reportHeading} aria-busy={isBusy} className="mt-3 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h4 id={ids.reportHeading} className="text-xs font-semibold text-[var(--text-primary)]">
            {tx('workbench.poc.report_heading', '評価結果')}
          </h4>
          {reportMode === 'customer_poc' ? (
            <span className="rounded-full border border-[var(--accent)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent)]">
              {tx('workbench.poc.mode_customer', '顧客 PoC 実測')}
            </span>
          ) : (
            <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
              {tx('workbench.poc.mode_regression', '機能・回帰テスト')}
            </span>
          )}
          {renderGateBadge(r)}
          <span className="text-[11px] text-[var(--text-muted)]">
            {fillTemplate(tx('workbench.poc.report_meta', '{pack} v{version}・{total} 件（正常原稿 {clean} 件）'), {
              pack: r.pack_name || packName,
              version: r.pack_version,
              total: r.total_cases,
              clean: r.clean_control_cases,
            })}
          </span>
        </div>

        {tab === 'poc' && pocReportStale && (
          <p className="text-[11px] text-amber-800 dark:text-amber-200">
            {tx('workbench.poc.report_stale', '評価キューが変更されています。最新の結果を得るには再度評価を実行してください。')}
          </p>
        )}

        <div className={`grid grid-cols-2 gap-2 ${gridColumns}`}>
          {cards.map((card) => (
            <div
              key={card.key}
              className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2"
            >
              <div className="text-[11px] text-[var(--text-muted)]">{card.label}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">{card.value}</div>
              {card.caption && (
                <div className="mt-0.5 text-[10px] leading-snug text-[var(--text-muted)]">{card.caption}</div>
              )}
            </div>
          ))}
        </div>

        {r.missed_summary.length > 0 && (
          <div
            role="note"
            aria-labelledby={ids.missedHeading}
            className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2"
          >
            <p
              id={ids.missedHeading}
              className="flex items-center gap-1.5 text-xs font-semibold text-amber-800 dark:text-amber-200"
            >
              <TriangleAlert className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {fillTemplate(tx('workbench.poc.missed_heading', '見逃し {count} 件 — 次にチューニングするルール'), {
                  count: r.missed_summary.length,
                })}
              </span>
            </p>
            <ul className="mt-1.5 space-y-1">
              {r.missed_summary.map((item, index) => (
                <li
                  key={`${item.case_id}-${item.missed_rule_id}-${index}`}
                  className="text-[11px] text-[var(--text-secondary)]"
                >
                  <span className="font-mono text-[var(--text-muted)]">{item.case_id}</span> {item.title} →{' '}
                  <span className="font-mono font-semibold text-amber-800 dark:text-amber-200">{item.missed_rule_id}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {r.case_results.length > 0 && (
          <div className="overflow-x-auto rounded-xl border border-[var(--panel-border)]">
            <table className="w-full min-w-[34rem] text-left text-xs">
              <caption className="sr-only">{tx('workbench.poc.table_caption', '案件ごとの評価結果')}</caption>
              <thead className="border-b border-[var(--panel-border)] bg-[var(--panel-strong)] text-[11px] text-[var(--text-muted)]">
                <tr>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {tx('workbench.poc.col_case', 'ケース')}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {t('workbench.benchmark.col_expected')}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {t('workbench.benchmark.col_missed')}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {tx('workbench.poc.col_false_positive', '誤指摘')}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {t('workbench.benchmark.col_result')}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--panel-border)]">
                {r.case_results.map((c) => (
                  <tr key={c.case_id} className="bg-[var(--panel-bg)]">
                    <td className="px-3 py-1.5 font-medium text-[var(--text-primary)]">
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">{c.case_id}</span> {c.title}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-[var(--text-secondary)]">
                      {c.expected_rule_ids.length > 0 ? c.expected_rule_ids.join(', ') : '0 (Clean)'}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-rose-700 dark:text-rose-300">
                      {c.missed_rule_ids.length > 0 ? c.missed_rule_ids.join(', ') : '-'}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-amber-800 dark:text-amber-200">
                      {c.false_positive_rule_ids.length > 0 ? c.false_positive_rule_ids.join(', ') : '-'}
                    </td>
                    <td className="px-3 py-1.5">
                      {c.passed ? (
                        <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-300">
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>PASS</span>
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-rose-700 dark:text-rose-300">
                          <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>FAIL</span>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3">
          <p className="text-xs font-semibold text-[var(--text-primary)]">
            {tx('workbench.poc.export_heading', '稟議・経営報告用レポートを 1 クリック出力')}
          </p>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            <div>
              <label htmlFor={ids.customerName} className="text-[11px] text-[var(--text-secondary)]">
                {tx('workbench.poc.customer_name', '顧客名（表紙・ヘッダーに記載）')}
              </label>
              <input
                id={ids.customerName}
                type="text"
                value={customerName}
                maxLength={MAX_CUSTOMER_NAME_LENGTH}
                onChange={(e) => setCustomerName(e.target.value)}
                placeholder={tx('workbench.poc.customer_name_placeholder', '株式会社〇〇 御中')}
                className={FIELD_CLASS}
              />
            </div>
            <div>
              <label htmlFor={ids.notes} className="text-[11px] text-[var(--text-secondary)]">
                {tx('workbench.poc.notes', '所見メモ')}
              </label>
              <input
                id={ids.notes}
                type="text"
                value={notes}
                maxLength={MAX_NOTES_LENGTH}
                onChange={(e) => setNotes(e.target.value)}
                placeholder={tx('workbench.poc.notes_placeholder', '例: 見逃しルールの閾値を調整して再計測予定')}
                className={FIELD_CLASS}
              />
            </div>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void handleExport('pptx')}
              disabled={exportLocked}
              aria-busy={exporting === 'pptx'}
              className={PRIMARY_BUTTON_CLASS}
            >
              <Presentation className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {exporting === 'pptx'
                  ? tx('workbench.poc.exporting', '出力中…')
                  : tx('workbench.poc.export_pptx', '稟議用 PPTX 出力')}
              </span>
            </button>
            <button
              type="button"
              onClick={() => void handleExport('docx')}
              disabled={exportLocked}
              aria-busy={exporting === 'docx'}
              className={SECONDARY_BUTTON_CLASS}
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {exporting === 'docx'
                  ? tx('workbench.poc.exporting', '出力中…')
                  : tx('workbench.poc.export_docx', 'Word 評価報告書出力')}
              </span>
            </button>
          </div>
          {exportError && (
            <p role="alert" className="mt-2 text-xs text-rose-700 dark:text-rose-300">
              {exportError}
            </p>
          )}
        </div>

        <p className="text-[11px] text-[var(--text-muted)]">{r.disclaimer}</p>
      </section>
    )
  }

  const spanSeverityLabel = (severity: DocxSpanSeverity) =>
    tx(`workbench.docx_gap.severity.${severity}`, SPAN_SEVERITY_FALLBACK[severity])
  const changeTypeLabel = (changeType: DocxChangeType) =>
    tx(`workbench.docx_gap.change.${changeType}`, CHANGE_TYPE_FALLBACK[changeType] ?? changeType)
  const backlogRuleTypeLabel = (ruleType: DocxBacklogRuleType) =>
    tx(`workbench.pack_studio.form.type.${ruleType}`, BACKLOG_RULE_TYPE_FALLBACK[ruleType] ?? ruleType)
  const lineLabel = (lineNumber: number | null) => (lineNumber == null ? '—' : `L${lineNumber}`)
  const countValue = (count: number) => fillTemplate(tx('workbench.docx_gap.value_count', '{n} 件'), { n: count })

  const renderSeverityBadge = (raw: string) => {
    const severity = toSpanSeverity(raw)
    return (
      <span className={`inline-flex rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${SEVERITY_TONE[severity]}`}>
        {spanSeverityLabel(severity)}
      </span>
    )
  }

  const buildDocxKpiCards = (r: DocxGapAnalysisReport): KpiCard[] => [
    {
      key: 'location_recall',
      label: tx('workbench.docx_gap.kpi_recall', '位置一致再現率'),
      value: formatPercent(r.location_recall),
      caption: fillTemplate(tx('workbench.docx_gap.caption_recall', '一致 {matched} / 赤入れ {total}'), {
        matched: r.matched_layer1_count + r.matched_layer2_count,
        total: r.total_spans,
      }),
    },
    {
      key: 'layer1',
      label: tx('workbench.docx_gap.kpi_layer1', 'Layer 1 確定検出'),
      value: countValue(r.matched_layer1_count),
      caption: tx('workbench.docx_gap.caption_layer1', 'Pack ルールで確定検出'),
    },
    {
      key: 'layer2',
      label: tx('workbench.docx_gap.kpi_layer2', 'Layer 2 AI 候補検出'),
      value: countValue(r.matched_layer2_count),
      caption: r.include_llm
        ? tx('workbench.docx_gap.caption_layer2', 'AI 確認候補で検出')
        : tx('workbench.docx_gap.caption_layer2_off', '未実行（Layer 1 確定のみ）'),
    },
    {
      key: 'uncovered',
      label: tx('workbench.docx_gap.kpi_uncovered', '未カバー件数'),
      value: countValue(r.uncovered_count),
      caption: tx('workbench.docx_gap.caption_uncovered', 'Pack ルール追加の候補'),
    },
    {
      key: 'high_missed',
      label: tx('workbench.docx_gap.kpi_high_missed', 'High 重大見逃し件数'),
      value: countValue(r.high_severity_missed),
      caption: fillTemplate(
        tx('workbench.docx_gap.caption_high_missed', 'High {high} 件中・重大度未設定 {unknown} 件は別枠'),
        { high: r.high_severity_total, unknown: r.unknown_severity_count },
      ),
    },
  ]

  const renderDocxReport = (r: DocxGapAnalysisReport) => {
    const cards = buildDocxKpiCards(r)
    return (
      <section aria-labelledby={ids.docxReportHeading} aria-busy={isBusy} className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h4 id={ids.docxReportHeading} className="text-xs font-semibold text-[var(--text-primary)]">
            {tx('workbench.docx_gap.report_heading', 'ギャップ診断結果')}
          </h4>
          <span className="rounded-full border border-[var(--accent)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent)]">
            {tx('workbench.docx_gap.mode_badge', '実 Word 赤入れギャップ診断')}
          </span>
          <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
            {r.include_llm
              ? tx('workbench.docx_gap.layer_both', 'Layer 1 + Layer 2 二層')
              : tx('workbench.docx_gap.layer1_only', 'Layer 1 確定のみ')}
          </span>
          <span className="text-[11px] text-[var(--text-muted)]">
            {fillTemplate(tx('workbench.docx_gap.report_meta', '{pack} v{version}・{filename}・{ms} ms'), {
              pack: r.pack_name || packName,
              version: r.pack_version,
              filename: r.filename,
              ms: formatDecimal(r.elapsed_ms, 0),
            })}
          </span>
        </div>

        {docxReportStale && (
          <p className="text-[11px] text-amber-800 dark:text-amber-200">
            {tx(
              'workbench.docx_gap.report_stale',
              '重大度または評価レイヤーが変更されています。最新の結果を得るには再度ギャップ診断を実行してください。',
            )}
          </p>
        )}

        {(r.llm_status === 'fallback' || r.llm_status === 'partial') && (
          <p
            role="note"
            className="flex items-start gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-800 dark:text-amber-200"
          >
            <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 break-words">
              {r.llm_notice ||
                r.llm_note ||
                (r.llm_status === 'partial'
                  ? tx(
                      'workbench.docx_gap.llm_partial',
                      'Layer 2（AI 確認）は原稿の一部範囲だけ実行できました。未確認範囲の赤入れは Layer 1 確定のみで評価しています。',
                    )
                  : tx(
                      'workbench.docx_gap.llm_fallback',
                      'Layer 2（AI 確認）を実行できなかったため、Layer 1 確定のみの結果です。',
                    ))}
            </span>
          </p>
        )}

        <div className={`grid grid-cols-2 gap-2 ${KPI_GRID_COLUMNS[cards.length] ?? 'sm:grid-cols-4'}`}>
          {cards.map((card) => (
            <div key={card.key} className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
              <div className="text-[11px] text-[var(--text-muted)]">{card.label}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">{card.value}</div>
              {card.caption && <div className="mt-0.5 text-[10px] leading-snug text-[var(--text-muted)]">{card.caption}</div>}
            </div>
          ))}
        </div>

        <div>
          <h5 id={ids.docxMatchedHeading} className="text-[11px] font-semibold text-[var(--text-secondary)]">
            {fillTemplate(tx('workbench.docx_gap.matched_heading', '検出済みの赤入れ（{count} 件）'), {
              count: r.matched_items.length,
            })}
          </h5>
          {r.matched_items.length === 0 ? (
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">
              {tx('workbench.docx_gap.matched_empty', '位置が一致した指摘はありません。')}
            </p>
          ) : (
            <div className="mt-1.5 overflow-x-auto rounded-xl border border-[var(--panel-border)]">
              <table aria-labelledby={ids.docxMatchedHeading} className="w-full min-w-[36rem] text-left text-xs">
                <thead className="border-b border-[var(--panel-border)] bg-[var(--panel-strong)] text-[11px] text-[var(--text-muted)]">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      {tx('workbench.docx_gap.col_line', '行')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      {tx('workbench.docx_gap.col_excerpt', '赤入れ箇所・法務コメント')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      {tx('workbench.docx_gap.col_tier', '検出層')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      {tx('workbench.docx_gap.col_rule', '一致したルール')}
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--panel-border)]">
                  {r.matched_items.map((item) => (
                    <tr key={item.span_id} className="bg-[var(--panel-bg)] align-top">
                      <td className="px-3 py-1.5 font-mono text-[11px] text-[var(--text-muted)]">{lineLabel(item.line_number)}</td>
                      <td className="px-3 py-1.5">
                        <p className="break-words font-medium text-[var(--text-primary)]">{item.excerpt}</p>
                        {item.reviewer_comment && (
                          <p className="mt-0.5 break-words text-[11px] text-[var(--text-secondary)]">{item.reviewer_comment}</p>
                        )}
                        <div className="mt-1">{renderSeverityBadge(item.severity)}</div>
                      </td>
                      <td className="px-3 py-1.5">
                        <span
                          data-matched-tier={item.matched_tier}
                          className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            item.matched_tier === 'layer1'
                              ? 'border-emerald-600/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200'
                              : 'border-violet-500/40 bg-violet-500/10 text-violet-800 dark:text-violet-200'
                          }`}
                        >
                          {item.matched_tier === 'layer1'
                            ? tx('workbench.docx_gap.tier_layer1', 'Layer 1 確定')
                            : tx('workbench.docx_gap.tier_layer2', 'Layer 2 AI 候補')}
                        </span>
                      </td>
                      <td className="px-3 py-1.5">
                        <span className="font-mono text-[11px] font-semibold text-[var(--text-primary)]">
                          {item.matched_rule_id}
                        </span>
                        {item.matched_title && (
                          <p className="mt-0.5 break-words text-[11px] text-[var(--text-secondary)]">{item.matched_title}</p>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div
          role="region"
          aria-labelledby={ids.docxBacklogHeading}
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2"
        >
          <h5
            id={ids.docxBacklogHeading}
            className="flex items-center gap-1.5 text-xs font-semibold text-amber-800 dark:text-amber-200"
          >
            <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              {fillTemplate(
                tx('workbench.docx_gap.backlog_heading', '未カバーの差し戻し理由（Pack ルール追加バックログ）{count} 件'),
                { count: r.uncovered_backlog.length },
              )}
            </span>
          </h5>
          {r.uncovered_backlog.length === 0 ? (
            <p className="mt-1 text-[11px] text-[var(--text-secondary)]">
              {tx('workbench.docx_gap.backlog_empty', 'すべての赤入れを現在の Pack で検出できています。')}
            </p>
          ) : (
            <ul className="mt-1.5 space-y-1.5">
              {r.uncovered_backlog.map((item) => (
                <li
                  key={item.span_id}
                  className="rounded-lg border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2.5 py-1.5 text-[11px]"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono text-[var(--text-muted)]">{lineLabel(item.line_number)}</span>
                    {renderSeverityBadge(item.severity)}
                    <span
                      data-suggested-rule-type={item.suggested_rule_type}
                      className="rounded-full border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-strong)]"
                    >
                      {fillTemplate(tx('workbench.docx_gap.suggested_rule', '推奨: {type}'), {
                        type: backlogRuleTypeLabel(item.suggested_rule_type),
                      })}
                    </span>
                  </div>
                  <p className="mt-1 break-words font-medium text-[var(--text-primary)]">{item.excerpt}</p>
                  {item.reviewer_comment && (
                    <p className="mt-0.5 break-words text-[var(--text-secondary)]">{item.reviewer_comment}</p>
                  )}
                  {item.suggestion_note && (
                    <p className="mt-0.5 break-words text-[var(--text-muted)]">{item.suggestion_note}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        <p className="text-[11px] text-[var(--text-muted)]">{r.disclaimer}</p>
      </section>
    )
  }

  const tabLabels: Record<EvaluationTab, string> = {
    regression: tx('workbench.poc.tab_regression', '内蔵回帰テスト'),
    poc: tx('workbench.poc.tab_customer', '顧客実案件で PoC 評価'),
    docx_gap: tx('workbench.docx_gap.tab', '実 Word 赤入れギャップ診断'),
  }

  return (
    <div className="mt-3 border-t border-[var(--panel-border)] pt-3">
      <div>
        <h3 className="text-xs font-semibold text-[var(--text-primary)]">
          {t('workbench.benchmark.title')} — {packName}
        </h3>
        <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.subtitle')}</p>
      </div>

      <div
        role="tablist"
        aria-label={tx('workbench.poc.tablist_label', '評価モード')}
        onKeyDown={handleTabKeyDown}
        className="mt-3 inline-flex flex-wrap gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] p-1"
      >
        {TAB_ORDER.map((name) => {
          const selected = tab === name
          return (
            <button
              key={name}
              ref={(node) => {
                tabRefs.current[name] = node
              }}
              id={ids.tab(name)}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={ids.panel(name)}
              tabIndex={selected ? 0 : -1}
              onClick={() => selectTab(name)}
              className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                selected
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              {tabLabels[name]}
            </button>
          )
        })}
      </div>

      {tab === 'regression' ? (
        <div role="tabpanel" id={ids.panel('regression')} aria-labelledby={ids.tab('regression')} className="mt-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
            <p className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]">
              <FlaskConical className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{tx('workbench.poc.regression_notice', '機能・回帰テスト（本番精度は顧客実案件タブで計測）')}</span>
            </p>
            <button
              type="button"
              onClick={() => void handleRunRegression()}
              disabled={isBusy}
              className={PRIMARY_BUTTON_CLASS}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{busy === 'regression' ? t('workbench.status.reviewing') : t('workbench.benchmark.run')}</span>
            </button>
          </div>
        </div>
      ) : tab === 'poc' ? (
        <div role="tabpanel" id={ids.panel('poc')} aria-labelledby={ids.tab('poc')} className="mt-3 space-y-3">
          <section
            aria-labelledby={ids.stepA}
            className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3"
          >
            <h4 id={ids.stepA} className="text-xs font-semibold text-[var(--text-primary)]">
              {tx('workbench.poc.step_a', 'Step A — テンプレート取得 & Excel 一括取込')}
            </h4>
            <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
              {tx(
                'workbench.poc.step_a_desc',
                'テンプレートに過去の差し戻し案件・正常原稿と正解ルール ID を記入して取り込むと、その場で評価します。',
              )}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void handleDownloadTemplate()}
                disabled={isBusy}
                className={SECONDARY_BUTTON_CLASS}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {busy === 'template'
                    ? tx('workbench.poc.downloading', 'ダウンロード中…')
                    : tx('workbench.poc.download_template', 'Excel テンプレートを DL')}
                </span>
              </button>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={isBusy}
                className={PRIMARY_BUTTON_CLASS}
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {busy === 'import'
                    ? tx('workbench.poc.importing', '取込・評価中…')
                    : tx('workbench.poc.import_xlsx', '過去案件 Excel を一括取込して評価')}
                </span>
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept={XLSX_ACCEPT}
                tabIndex={-1}
                aria-label={tx('workbench.poc.import_xlsx', '過去案件 Excel を一括取込して評価')}
                onChange={(e) => void handleImportFile(e)}
                className="hidden"
              />
            </div>
          </section>

          <section
            aria-labelledby={ids.stepB}
            className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3"
          >
            <h4 id={ids.stepB} className="text-xs font-semibold text-[var(--text-primary)]">
              {tx('workbench.poc.step_b', 'Step B — 画面から 1 件ずつ実案件を追加 / 削除')}
            </h4>
            <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
              {tx('workbench.poc.step_b_desc', '商談の場で顧客の原稿を貼り付けて、即興で評価に投入できます。')}
            </p>
            <form onSubmit={handleAddCase} noValidate className="mt-2 grid gap-2 sm:grid-cols-2">
              <div>
                <label htmlFor={ids.caseId} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_case_id', 'ケース ID')}
                </label>
                <input
                  id={ids.caseId}
                  type="text"
                  value={caseIdDraft ?? suggestedCaseId}
                  maxLength={MAX_CASE_ID_LENGTH}
                  onChange={(e) => setCaseIdDraft(e.target.value)}
                  className={`${FIELD_CLASS} font-mono`}
                />
              </div>
              <div>
                <label htmlFor={ids.title} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_title', 'タイトル')}
                </label>
                <input
                  id={ids.title}
                  type="text"
                  value={titleDraft}
                  maxLength={MAX_TITLE_LENGTH}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  placeholder={tx('workbench.poc.field_title_placeholder', '例: 春キャンペーン POP（差し戻し）')}
                  className={FIELD_CLASS}
                />
              </div>
              <div className="sm:col-span-2">
                <label htmlFor={ids.document} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_document', '原稿本文')}
                </label>
                <textarea
                  id={ids.document}
                  rows={4}
                  value={documentDraft}
                  maxLength={MAX_DOCUMENT_LENGTH}
                  onChange={(e) => setDocumentDraft(e.target.value)}
                  placeholder={tx('workbench.poc.field_document_placeholder', '審査対象の原稿を貼り付けてください')}
                  className={`${FIELD_CLASS} resize-y leading-relaxed`}
                />
              </div>
              <div>
                <label htmlFor={ids.expected} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_expected', '期待ルール ID（カンマ区切り）')}
                </label>
                <input
                  id={ids.expected}
                  type="text"
                  value={cleanControlDraft ? '' : expectedDraft}
                  disabled={cleanControlDraft}
                  onChange={(e) => setExpectedDraft(e.target.value)}
                  placeholder={tx('workbench.poc.field_expected_placeholder', '例: RET-001, RET-003')}
                  aria-describedby={ids.expectedHint}
                  className={`${FIELD_CLASS} font-mono`}
                />
                <p id={ids.expectedHint} className="mt-0.5 text-[10px] text-[var(--text-muted)]">
                  {tx('workbench.poc.field_expected_hint', '空欄の場合は正常原稿（誤報ゼロ確認用）として扱います。')}
                </p>
              </div>
              <div>
                <label htmlFor={ids.minutes} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_minutes', '現行の手作業審査時間（分/件・任意）')}
                </label>
                <input
                  id={ids.minutes}
                  type="number"
                  inputMode="decimal"
                  min={0}
                  max={MAX_MANUAL_MINUTES}
                  step="any"
                  value={minutesDraft}
                  onChange={(e) => setMinutesDraft(e.target.value)}
                  placeholder={tx('workbench.poc.field_minutes_placeholder', '例: 45')}
                  className={FIELD_CLASS}
                />
              </div>
              <div className="flex items-center gap-2 sm:col-span-2">
                <input
                  id={ids.clean}
                  type="checkbox"
                  checked={cleanControlDraft}
                  onChange={(e) => setCleanControlDraft(e.target.checked)}
                />
                <label htmlFor={ids.clean} className="text-[11px] text-[var(--text-secondary)]">
                  {tx('workbench.poc.field_clean', '正常原稿（誤報ゼロ確認用コントロール）')}
                </label>
              </div>
              {formError && (
                <p role="alert" className="text-xs text-rose-700 dark:text-rose-300 sm:col-span-2">
                  {formError}
                </p>
              )}
              <div className="sm:col-span-2">
                <button
                  type="submit"
                  disabled={isBusy || customCases.length >= MAX_CUSTOM_CASES}
                  className={SECONDARY_BUTTON_CLASS}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{tx('workbench.poc.add_case', '案件を追加')}</span>
                </button>
              </div>
            </form>

            <div className="mt-3 border-t border-[var(--panel-border)] pt-3">
              <p id={ids.queue} className="text-[11px] font-semibold text-[var(--text-secondary)]">
                {fillTemplate(tx('workbench.poc.queue_heading', '評価キュー（{count} 件）'), { count: customCases.length })}
              </p>
              {customCases.length === 0 ? (
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                  {tx('workbench.poc.queue_empty', 'まだ案件がありません。Excel 取込または上のフォームから追加してください。')}
                </p>
              ) : (
                <ul aria-labelledby={ids.queue} className="mt-1.5 max-h-56 space-y-1 overflow-y-auto">
                  {customCases.map((c) => (
                    <li
                      key={c.case_id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2.5 py-1.5"
                    >
                      <div className="min-w-0 text-[11px]">
                        <span className="font-mono text-[var(--text-muted)]">{c.case_id}</span>{' '}
                        <span className="font-medium text-[var(--text-primary)]">{c.title}</span>
                        <span className="ml-1.5 font-mono text-[var(--text-secondary)]">
                          {c.expected_rule_ids.length > 0
                            ? c.expected_rule_ids.join(', ')
                            : tx('workbench.poc.queue_clean', '正常原稿')}
                        </span>
                        {typeof c.manual_review_minutes === 'number' && (
                          <span className="ml-1.5 text-[var(--text-muted)]">
                            {fillTemplate(tx('workbench.poc.value_minutes_per_case', '{value} 分/件'), {
                              value: formatDecimal(c.manual_review_minutes, 1),
                            })}
                          </span>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => handleRemoveCase(c.case_id)}
                        disabled={isBusy}
                        aria-label={fillTemplate(tx('workbench.poc.remove_case', '{id} を削除'), { id: c.case_id })}
                        className="shrink-0 rounded-full p-1 text-[var(--text-muted)] transition hover:text-rose-700 disabled:opacity-50 dark:hover:text-rose-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <button
                type="button"
                onClick={() => void handleRunCustomCases()}
                disabled={isBusy || customCases.length === 0}
                className={`${PRIMARY_BUTTON_CLASS} mt-2`}
              >
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {busy === 'poc_run'
                    ? t('workbench.status.reviewing')
                    : fillTemplate(tx('workbench.poc.run_custom', '顧客案件 {count} 件で評価を実行'), {
                        count: customCases.length,
                      })}
                </span>
              </button>
            </div>
          </section>
        </div>
      ) : (
        <div role="tabpanel" id={ids.panel('docx_gap')} aria-labelledby={ids.tab('docx_gap')} className="mt-3 space-y-3">
          <p className="flex items-start gap-1.5 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-[11px] font-medium text-[var(--text-secondary)]">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              {tx(
                'workbench.docx_gap.notice',
                '法務が赤入れした Word（変更履歴・コメント）をそのまま正解として、位置一致で検出力を診断します。顧客 PoC の合否ゲートとは別の診断です。',
              )}
            </span>
          </p>

          <section
            aria-labelledby={ids.docxStep1}
            className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3"
          >
            <h4 id={ids.docxStep1} className="text-xs font-semibold text-[var(--text-primary)]">
              {tx('workbench.docx_gap.step1', 'Step 1 — 赤入れ済み Word を取り込み、正解スパンを確認')}
            </h4>
            <div
              onDragOver={handleDocxDragOver}
              onDragLeave={() => setDocxDragOver(false)}
              onDrop={handleDocxDrop}
              className={`mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed px-3 py-3 transition-colors ${
                docxDragOver ? 'border-[var(--accent)] bg-[var(--accent-soft)]' : 'border-[var(--panel-border)] bg-[var(--panel-bg)]'
              }`}
            >
              <p className="flex min-w-0 items-center gap-2 text-[11px] text-[var(--text-secondary)]">
                <FileSearch className="h-4 w-4 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
                <span>
                  {tx(
                    'workbench.docx_gap.drop_hint',
                    '変更履歴（削除）やコメントを含む .docx をドロップするか、ファイルを選択してください。',
                  )}
                </span>
              </p>
              <button
                type="button"
                onClick={() => docxInputRef.current?.click()}
                disabled={isBusy}
                className={PRIMARY_BUTTON_CLASS}
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {busy === 'docx_extract'
                    ? tx('workbench.docx_gap.extracting', '抽出中…')
                    : tx('workbench.docx_gap.choose_docx', '赤入れ済み .docx を選択')}
                </span>
              </button>
              <input
                ref={docxInputRef}
                type="file"
                accept={DOCX_ACCEPT}
                tabIndex={-1}
                aria-label={tx('workbench.docx_gap.choose_docx', '赤入れ済み .docx を選択')}
                onChange={handleDocxInput}
                className="hidden"
              />
            </div>

            {docxExtraction && (
              <div className="mt-3 space-y-2">
                <p className="text-[11px] text-[var(--text-secondary)]">
                  {fillTemplate(
                    tx('workbench.docx_gap.extract_summary', '{filename}・本文 {lines} 行・赤入れ {count} 件'),
                    {
                      filename: docxExtraction.filename,
                      lines: docxExtraction.total_lines,
                      count: docxSpans.length,
                    },
                  )}
                </p>
                {docxExtraction.warnings.length > 0 && (
                  <ul
                    aria-label={tx('workbench.docx_gap.warnings_label', '抽出時の注意')}
                    className="space-y-0.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200"
                  >
                    {docxExtraction.warnings.map((warning, index) => (
                      <li key={`${index}-${warning}`} className="break-words">
                        {warning}
                      </li>
                    ))}
                  </ul>
                )}
                {docxSpans.length === 0 ? (
                  <p className="text-[11px] text-[var(--text-muted)]">
                    {tx(
                      'workbench.docx_gap.spans_empty',
                      '変更履歴（削除）またはコメントが見つかりませんでした。赤入れ済みの .docx か確認してください。',
                    )}
                  </p>
                ) : (
                  <div className="max-h-80 overflow-auto rounded-xl border border-[var(--panel-border)]">
                    <table className="w-full min-w-[36rem] text-left text-xs">
                      <caption id={ids.docxSpans} className="sr-only">
                        {tx('workbench.docx_gap.spans_caption', '抽出した正解スパン（重大度は補正できます）')}
                      </caption>
                      <thead className="sticky top-0 border-b border-[var(--panel-border)] bg-[var(--panel-strong)] text-[11px] text-[var(--text-muted)]">
                        <tr>
                          <th scope="col" className="px-3 py-2 font-semibold">
                            {tx('workbench.docx_gap.col_line', '行')}
                          </th>
                          <th scope="col" className="px-3 py-2 font-semibold">
                            {tx('workbench.docx_gap.col_excerpt', '赤入れ箇所・法務コメント')}
                          </th>
                          <th scope="col" className="px-3 py-2 font-semibold">
                            {tx('workbench.docx_gap.col_change', '種別')}
                          </th>
                          <th scope="col" className="px-3 py-2 font-semibold">
                            {tx('workbench.docx_gap.col_severity', '重大度')}
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--panel-border)]">
                        {docxSpans.map((span) => (
                          <tr key={span.span_id} className="bg-[var(--panel-bg)] align-top">
                            <td className="px-3 py-1.5 font-mono text-[11px] text-[var(--text-muted)]">
                              {lineLabel(span.line_number)}
                            </td>
                            <td className="px-3 py-1.5">
                              <p className="break-words font-medium text-[var(--text-primary)]">{span.excerpt}</p>
                              {span.inserted_text && (
                                <p className="mt-0.5 break-words text-[11px] text-emerald-800 dark:text-emerald-200">
                                  {fillTemplate(tx('workbench.docx_gap.inserted', '修正案: {text}'), {
                                    text: span.inserted_text,
                                  })}
                                </p>
                              )}
                              {span.reviewer_comment && (
                                <p className="mt-0.5 break-words text-[11px] text-[var(--text-secondary)]">
                                  {span.reviewer_comment}
                                </p>
                              )}
                              {span.author && (
                                <p className="mt-0.5 text-[10px] text-[var(--text-muted)]">
                                  {fillTemplate(tx('workbench.docx_gap.author', '赤入れ: {author}'), { author: span.author })}
                                </p>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-1.5 text-[11px] text-[var(--text-secondary)]">
                              {changeTypeLabel(span.change_type)}
                            </td>
                            <td className="px-3 py-1.5">
                              <select
                                value={span.severity}
                                disabled={isBusy}
                                aria-label={fillTemplate(tx('workbench.docx_gap.severity_label', '{id} の重大度'), {
                                  id: span.span_id,
                                })}
                                onChange={(e) =>
                                  handleSpanSeverityChange(span.span_id, toSpanSeverity(e.target.value))
                                }
                                className={`wb-field-auto-select rounded-lg border px-2 py-1 text-[11px] font-semibold disabled:opacity-50 ${SEVERITY_TONE[span.severity]}`}
                              >
                                {SPAN_SEVERITIES.map((severity) => (
                                  <option key={severity} value={severity}>
                                    {spanSeverityLabel(severity)}
                                  </option>
                                ))}
                              </select>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </section>

          <section
            aria-labelledby={ids.docxStep2}
            className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-3"
          >
            <h4 id={ids.docxStep2} className="text-xs font-semibold text-[var(--text-primary)]">
              {tx('workbench.docx_gap.step2', 'Step 2 — 評価レイヤーを選んでギャップ診断')}
            </h4>
            <fieldset className="mt-2 flex flex-wrap gap-x-4 gap-y-1.5">
              <legend id={ids.docxLayer} className="sr-only">
                {tx('workbench.docx_gap.layer_label', '評価レイヤー')}
              </legend>
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--text-primary)]">
                <input
                  type="radio"
                  name={ids.docxLayer}
                  checked={!docxIncludeLlm}
                  disabled={isBusy}
                  onChange={() => handleDocxLayerChange(false)}
                />
                {tx('workbench.docx_gap.layer1_only', 'Layer 1 確定のみ')}
              </label>
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--text-primary)]">
                <input
                  type="radio"
                  name={ids.docxLayer}
                  checked={docxIncludeLlm}
                  disabled={isBusy}
                  onChange={() => handleDocxLayerChange(true)}
                />
                {tx('workbench.docx_gap.layer_both', 'Layer 1 + Layer 2 二層')}
              </label>
            </fieldset>
            <p className="mt-1 text-[10px] text-[var(--text-muted)]">
              {tx(
                'workbench.docx_gap.layer_hint',
                'Layer 1 は原稿を外部 AI へ送らない決定的評価です。Layer 2 を含めると AI 確認候補の検出力も実測します。',
              )}
            </p>
            <button
              type="button"
              onClick={() => void handleRunDocxGap()}
              disabled={isBusy || !docxExtraction || docxSpans.length === 0}
              className={`${PRIMARY_BUTTON_CLASS} mt-2`}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {busy === 'docx_gap'
                  ? t('workbench.status.reviewing')
                  : tx('workbench.docx_gap.run', 'ギャップ診断を実行')}
              </span>
            </button>
          </section>
        </div>
      )}

      {statusMessage && (
        <p role="status" className="mt-2 text-xs text-emerald-700 dark:text-emerald-300">
          {statusMessage}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </p>
      )}

      {report && renderReport(report)}
      {tab === 'docx_gap' && docxReport && <div className="mt-3">{renderDocxReport(docxReport)}</div>}
    </div>
  )
}
