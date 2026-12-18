import { getDelegatedApiAuth } from './api-auth'
import { apiUrl } from './api-base'
import type { ArchitectureSummary } from './architecture-data'

export type EvidenceState = 'deterministic' | 'custom_regulation' | 'grounded' | 'llm_contextual' | 'fallback'
export type FindingDecision = 'pending' | 'accepted' | 'rejected'
export type SeverityLevel = 'high' | 'medium' | 'low'
export type ExportFormat = 'xlsx' | 'docx' | 'pptx' | 'md' | 'original' | 'docx_redline'
export type PreservedOfficeExt = 'docx' | 'pptx' | 'xlsx'
/** 審査対象: 原文（通常の再審査）/ 局所反映済みの修正版（第 2 稿の非破壊再チェック） */
export type ReviewTargetSource = 'original' | 'revised'

const PRESERVED_OFFICE_EXTS: readonly PreservedOfficeExt[] = ['docx', 'pptx', 'xlsx']

export interface ReviewModelOption {
  id: string
  role: string
  is_default: string
}

export interface DomainPacksResponse {
  domains: DomainPackSummary[]
  default_domain_id: string
  review_models?: ReviewModelOption[]
}

/** format='original' / 'docx_redline' 時に X-Workbench-* レスポンスヘッダーから復元する反映サマリ */
export interface ExportDownloadResult {
  patchedCount: number
  conflictedCount: number
  skippedFormulaCount: number
  unmappedCount: number
  appendedNotes: number
  preservedFormat: PreservedOfficeExt | ''
  filename: string
  /** X-Workbench-Case-Revision: サーバーが実際に出力した案件リビジョン */
  caseRevision?: number
  /** X-Workbench-Redline-Mode: 'preserved_docx'（取込済み原本へ記録）/ 'generated_docx'（テキストから生成） */
  redlineMode?: string
}

export interface DeleteCaseResult {
  deleted: boolean
  case_id: string
  binary_deleted: boolean
  deleted_at: string
}

/** 審査で実際に読めた範囲・読めなかった範囲と、持ち込み規程の自動判定率 */
export interface ReviewCoverageSummary {
  source_format: string
  source_size_bytes: number
  total_chars: number
  total_lines: number
  unit_label: string
  total_units: number
  extracted_units: number
  empty_or_image_only_units: number
  preserved_original_available: boolean
  preserved_original_reason: string
  custom_rule_total: number
  custom_rule_auto_evaluated: number
  custom_rule_manual_count: number
  exclusions: string[]
}

/** 修正版（第 2 稿）の決定的再チェック結果と前回指摘との突合 */
export interface RecheckSummary {
  target_source: ReviewTargetSource
  previous_finding_count: number
  resolved_count: number
  remaining_count: number
  new_count: number
  resolved_finding_ids: string[]
  remaining_finding_ids: string[]
  new_finding_ids: string[]
  excluded_llm_finding_count: number
  checked_at: string
}

/** 原本書式維持パッチの監査サマリ（承認前の Office 適用可否ゲートに使用） */
export interface OfficePatchAuditSummary {
  patched_finding_ids: string[]
  conflicted_finding_ids: string[]
  skipped_formula_finding_ids: string[]
  unmapped_finding_ids: string[]
  appended_notes: number
  source_binary_sha256: string
  checked_at: string
}

export interface ApprovalRecord {
  approval_id: string
  approved_revision: number
  approver_id: string
  approver_name: string
  approver_auth_mode: 'delegated' | 'local_demo'
  approval_comment: string
  approved_at: string
  original_doc_sha256: string
  revised_doc_sha256: string
  findings_sha256: string
  previous_chain_hash: string
  chain_hash: string
  valid: boolean
  invalidated_reason: string
}

export interface BenchmarkCaseResult {
  case_id: string
  title: string
  is_clean_control: boolean
  expected_rule_ids: string[]
  detected_rule_ids: string[]
  matched_rule_ids: string[]
  missed_rule_ids: string[]
  false_positive_rule_ids: string[]
  passed: boolean
}

export interface BenchmarkInputCase {
  case_id: string
  title: string
  document: string
  custom_regulations?: string
  expected_rule_ids: string[]
  is_clean_control?: boolean
  manual_review_minutes?: number | null
}

/** PoC 合否ゲートの判定。内蔵ゴールデン回帰は顧客 PoC の合否対象外 (not_applicable) */
export type PocGateStatus = 'pass' | 'fail' | 'insufficient_evidence' | 'not_applicable'

export interface BenchmarkReport {
  domain_id: string
  pack_version: string
  pack_name?: string
  evaluation_mode?: 'golden_regression' | 'builtin_golden' | 'customer_poc'
  /** サーバー保管済みの評価実行 ID。レポート出力はこの ID で再取得し、クライアント側で集計値を改変できないようにする */
  evaluation_run_id?: string
  poc_gate_status?: PocGateStatus
  total_cases: number
  clean_control_cases: number
  true_positives: number
  false_negatives: number
  false_positives: number
  recall: number
  precision: number
  false_positive_rate: number
  clean_control_pass_rate: number
  total_elapsed_ms?: number
  avg_elapsed_ms?: number
  avg_manual_minutes?: number | null
  estimated_minutes_saved_per_case?: number | null
  poc_pass_threshold_recall?: number
  poc_gate_passed?: boolean
  case_results: BenchmarkCaseResult[]
  missed_summary: Array<{ case_id: string; title: string; missed_rule_id: string }>
  disclaimer: string
}

export interface DomainPackSummary {
  id: string
  version: string
  name: string
  short_name: string
  audience: string
  description: string
  accent_color: string
  rule_count: number
  required_item_count: number
  sample_title: string
  sample_document: string
  sample_custom_regulation: string
  sample_change_scenario: string
  is_custom?: boolean
  /** primary = 実務対応の重点パック / template = 業種テンプレート（参考） / custom = 組織のカスタム基準 */
  pack_tier?: 'primary' | 'template' | 'custom'
}

export interface DraftRuleCandidate {
  rule_id: string
  category: string
  severity: SeverityLevel
  title: string
  pattern: string
  issue_template: string
  citation: string
  suggested_replacement: string | null
  suggested_guidance: string
  requires_evidence: boolean
  source_clause: string
  extraction_method: 'deterministic' | 'ai_candidate'
  enabled: boolean
}

export interface DraftRequiredItemCandidate {
  rule_id: string
  category: string
  severity: SeverityLevel
  title: string
  any_keywords: string[]
  required_groups: Record<string, string[]>
  required_group_patterns?: Record<string, string>
  issue: string
  citation: string
  suggested_addition: string
  source_clause: string
  extraction_method: 'deterministic' | 'ai_candidate'
  enabled: boolean
}

export interface PackStudioDraft {
  id: string
  version: string
  name: string
  short_name: string
  audience: string
  description: string
  accent_color: string
  regulations_summary: string
  base_domain_id?: string | null
  rules: DraftRuleCandidate[]
  required_items: DraftRequiredItemCandidate[]
  unextracted_clauses: string[]
  sample_title: string
  sample_document: string
  sample_custom_regulation: string
  sample_change_scenario: string
  ai_used: boolean
  ai_model: string
  ai_note: string
}

export interface PackPreviewResult {
  finding_count: number
  high_count: number
  medium_count: number
  low_count: number
  findings: ReviewFinding[]
  matched_rule_ids: string[]
  unmatched_rule_ids: string[]
  unverified_rules?: string[]
}

export interface SavedCustomPackEntry {
  summary: DomainPackSummary
  draft: PackStudioDraft
}

export type EvidenceSourceKind =
  | 'pack_rule'
  | 'custom_regulation'
  | 'foundry_iq'
  | 'foundry_llm'
  | 'web_iq'
  | 'egov_law'

export interface EvidenceSourceRecord {
  source: EvidenceSourceKind
  state: EvidenceState
  title: string
  excerpt: string
  used_in_verdict?: boolean
}

/**
 * e-Gov 法令 API v2 で照合した公式法令（施行日・本則条文の抜粋）。原稿本文は送信しない。
 * `verification_status` は条文まで確認できたか（article_verified）・法令単位のみか（law_only）・
 * 引用条文を本則で確認できなかったか（article_not_found）を表す。旧ペイロードでは省略される。
 */
export interface StatutoryReference {
  law_id: string
  law_title: string
  law_num: string
  article_label: string
  enforcement_date: string
  excerpt: string
  egov_url: string
  verification_status?: 'article_verified' | 'law_only' | 'article_not_found'
  article_verified?: boolean
  source: 'egov_api_v2'
}

export interface ReviewFinding {
  finding_id: string
  rule_id: string
  category: string
  severity: SeverityLevel
  title: string
  location: string
  line_number: number | null
  match_start?: number | null
  match_end?: number | null
  original_excerpt: string
  issue: string
  evidence_source: string
  evidence_citation: string
  evidence_state: EvidenceState
  statutory_reference?: StatutoryReference | null
  requires_evidence: boolean
  suggested_replacement: string | null
  suggested_guidance: string
  decision: FindingDecision
  custom_replacement: string | null
  delete_match?: boolean
  reviewer_comment: string
  decided_at: string | null
}

export interface ApplyAuditSummary {
  applied_finding_ids: string[]
  conflicted_finding_ids?: string[]
  skipped_finding_ids: string[]
  total_original_lines: number
  changed_lines: number
  unchanged_lines: number
  appended_notes: number
  applied_at: string
}

export interface ReviewCase {
  case_id: string
  domain_id: string
  pack_version: string
  revision: number
  title: string
  source_filename: string
  original_document: string
  revised_document: string
  custom_regulations: string
  unverified_custom_rules?: string[]
  status: 'draft' | 'reviewed' | 'applied' | 'approved'
  evidence_sources: EvidenceSourceRecord[]
  findings: ReviewFinding[]
  last_diff: string
  apply_audit: ApplyAuditSummary | null
  approval_history?: ApprovalRecord[]
  approval_chain_valid?: boolean
  approval_chain_message?: string
  storage_backend?: string
  has_preserved_source_binary?: boolean
  source_binary_ext?: PreservedOfficeExt | ''
  source_binary_sha256?: string
  source_binary_note?: string
  office_patch_audit?: OfficePatchAuditSummary | null
  coverage?: ReviewCoverageSummary | null
  recheck_summary?: RecheckSummary | null
  revised_recheck_findings?: ReviewFinding[]
  created_at: string
  updated_at: string
}

export interface ReviewCaseListItem {
  case_id: string
  domain_id: string
  pack_version: string
  title: string
  status: string
  finding_count: number
  high_count: number
  accepted_count: number
  updated_at: string
}

interface AuthHeadersResult {
  headers: Record<string, string>
  needsSignIn: boolean
}

let lastWorkbenchNeedsSignIn = false

export function getLastWorkbenchAuthNeedsSignIn(): boolean {
  return lastWorkbenchNeedsSignIn
}

async function buildAuthHeadersWithStatus(extra?: Record<string, string>): Promise<AuthHeadersResult> {
  const headers: Record<string, string> = { ...(extra ?? {}) }
  let needsSignIn = false
  try {
    const auth = await getDelegatedApiAuth({ interactive: false, foundryOnly: true })
    if (auth.status === 'ok' && auth.headers.Authorization) {
      headers.Authorization = auth.headers.Authorization
      lastWorkbenchNeedsSignIn = false
    } else if (auth.status === 'auth_required' || auth.status === 'consent_required') {
      needsSignIn = true
      lastWorkbenchNeedsSignIn = true
    } else {
      lastWorkbenchNeedsSignIn = false
    }
  } catch {
    // 匿名利用や MSAL 未構成環境ではヘッダーなしで継続
  }
  return { headers, needsSignIn }
}

export async function signInForWorkbench(): Promise<boolean> {
  const auth = await getDelegatedApiAuth({ interactive: true, foundryOnly: true })
  const ok = auth.status === 'ok' && Boolean(auth.headers.Authorization)
  if (ok) {
    lastWorkbenchNeedsSignIn = false
  }
  return ok
}

function formatErrorDetail(rawDetail: unknown, fallback: string): string {
  if (typeof rawDetail === 'string' && rawDetail.trim()) {
    return rawDetail
  }
  if (Array.isArray(rawDetail) && rawDetail.length > 0) {
    const msgs = rawDetail
      .map((item) => {
        if (typeof item === 'string') return item
        if (item && typeof item === 'object' && 'msg' in item) {
          const loc = Array.isArray((item as { loc?: unknown }).loc)
            ? (item as { loc: unknown[] }).loc.filter((v) => v !== 'body').join('.')
            : ''
          return loc ? `${loc}: ${String((item as { msg: unknown }).msg)}` : String((item as { msg: unknown }).msg)
        }
        return ''
      })
      .filter(Boolean)
    if (msgs.length > 0) return msgs.join(' / ')
  }
  return fallback
}

export class WorkbenchApiError extends Error {
  status: number
  requiresSignIn: boolean
  constructor(message: string, status: number, requiresSignIn = false) {
    super(message)
    this.status = status
    this.requiresSignIn = requiresSignIn
  }
}

async function parseJsonOrThrow<T>(response: Response, needsSignIn = false): Promise<T> {
  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    try {
      const payload = (await response.json()) as { detail?: unknown; error?: unknown; details?: unknown }
      detail = formatErrorDetail(payload.detail ?? payload.error ?? payload.details, detail)
    } catch {
      // ignore non-JSON error body
    }
    throw new WorkbenchApiError(detail, response.status, response.status === 401 || needsSignIn)
  }
  return (await response.json()) as T
}

export async function fetchDomainPacks(): Promise<DomainPacksResponse> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/domains'), { credentials: 'same-origin', headers })
  return parseJsonOrThrow(response, needsSignIn)
}

export async function listWorkbenchCases(): Promise<ReviewCaseListItem[]> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/cases'), { credentials: 'same-origin', headers })
  const data = await parseJsonOrThrow<{ cases: ReviewCaseListItem[] }>(response, needsSignIn)
  return data.cases
}

export async function getWorkbenchCase(caseId: string): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}`), {
    credentials: 'same-origin',
    headers,
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function createWorkbenchCase(input: {
  domain_id: string
  title: string
  document: string
  custom_regulations?: string
  source_filename?: string
  auto_review?: boolean
  enable_llm_review?: boolean
  enable_web_iq?: boolean
  review_model?: string
}): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const reviewModel = input.review_model?.trim()
  const response = await fetch(apiUrl('/api/workbench/cases'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      ...input,
      auto_review: input.auto_review ?? true,
      enable_llm_review: input.enable_llm_review ?? false,
      enable_web_iq: input.enable_web_iq ?? false,
      review_model: reviewModel || undefined,
    }),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function uploadWorkbenchCase(input: {
  domain_id: string
  title?: string
  custom_regulations?: string
  file: File
  regulationFile?: File | null
  enable_llm_review?: boolean
  enable_web_iq?: boolean
  review_model?: string
}): Promise<ReviewCase> {
  const form = new FormData()
  form.append('domain_id', input.domain_id)
  form.append('title', input.title || input.file.name)
  form.append('custom_regulations', input.custom_regulations || '')
  form.append('auto_review', 'true')
  form.append('enable_llm_review', input.enable_llm_review ? 'true' : 'false')
  form.append('enable_web_iq', input.enable_web_iq ? 'true' : 'false')
  const reviewModel = input.review_model?.trim()
  if (reviewModel) {
    form.append('review_model', reviewModel)
  }
  form.append('file', input.file)
  if (input.regulationFile) {
    form.append('regulation_file', input.regulationFile)
  }

  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/cases/upload'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

/**
 * 既存案件を同じ case_id のまま再審査する。
 * 新規案件を作り直さないため、取込済み Office 原本バイナリ (has_preserved_source_binary) が維持される。
 * target_source='revised' は局所反映済みの修正版を非破壊に再チェックし、原文の差分・採否・承認は変更しない。
 */
export async function reRunWorkbenchReview(
  caseId: string,
  payload: {
    expected_revision: number
    enable_llm_review?: boolean
    enable_web_iq?: boolean
    review_model?: string
    target_source?: ReviewTargetSource
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const reviewModel = payload.review_model?.trim()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/review`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      expected_revision: payload.expected_revision,
      enable_llm_review: payload.enable_llm_review ?? false,
      enable_web_iq: payload.enable_web_iq ?? false,
      review_model: reviewModel || undefined,
      target_source: payload.target_source,
    }),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

/** 案件レコードと保管済み Office 原本バイナリを完全に削除する（復元不可） */
export async function deleteWorkbenchCase(caseId: string): Promise<DeleteCaseResult> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}`), {
    method: 'DELETE',
    credentials: 'same-origin',
    headers,
  })
  return parseJsonOrThrow<DeleteCaseResult>(response, needsSignIn)
}

/**
 * 構成図モーダル用の非機密ランタイム情報（接続有無の真偽値・既定モデル等）を取得する。
 * 取得できない環境（オフライン・未デプロイ・テスト）では null を返し、静的な既定値で描画させる。
 */
export async function fetchArchitectureSummary(): Promise<ArchitectureSummary | null> {
  try {
    const response = await fetch(apiUrl('/api/architecture/summary'), { credentials: 'same-origin' })
    if (!response.ok) return null
    const data = (await response.json()) as unknown
    return data && typeof data === 'object' && !Array.isArray(data) ? (data as ArchitectureSummary) : null
  } catch {
    return null
  }
}

export async function updateWorkbenchFinding(
  caseId: string,
  findingId: string,
  payload: {
    decision: FindingDecision
    custom_replacement?: string | null
    delete_match?: boolean
    reviewer_comment?: string | null
    expected_revision: number
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(
    apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/findings/${encodeURIComponent(findingId)}`),
    {
      method: 'PATCH',
      credentials: 'same-origin',
      headers,
      body: JSON.stringify(payload),
    },
  )
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function bulkUpdateWorkbenchFindings(
  caseId: string,
  payload: {
    finding_ids: string[]
    decision: FindingDecision
    reviewer_comment?: string
    expected_revision: number
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(
    apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/findings/bulk-decision`),
    {
      method: 'POST',
      credentials: 'same-origin',
      headers,
      body: JSON.stringify(payload),
    },
  )
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function applyWorkbenchFindings(
  caseId: string,
  expectedRevision?: number,
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/apply`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(expectedRevision ? { expected_revision: expectedRevision } : {}),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function approveWorkbenchCase(
  caseId: string,
  payload: {
    approver_name: string
    approval_comment?: string
    acknowledge_open_high?: boolean
    /** office_patch_audit に未反映 (数式保護・位置不明・競合) がある場合の確認済み宣言 */
    acknowledge_office_exceptions?: boolean
    expected_revision: number
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/approve`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(payload),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export async function runWorkbenchBenchmark(
  domainId: string,
  customCases?: BenchmarkInputCase[],
): Promise<BenchmarkReport> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/benchmark'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(
      customCases && customCases.length > 0 ? { domain_id: domainId, custom_cases: customCases } : { domain_id: domainId },
    ),
  })
  const data = await parseJsonOrThrow<{ report: BenchmarkReport }>(response, needsSignIn)
  return data.report
}

async function triggerBlobDownload(response: Response, filename: string, needsSignIn = false): Promise<void> {
  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    try {
      const payload = (await response.json()) as { detail?: unknown; error?: unknown; details?: unknown }
      detail = formatErrorDetail(payload.detail ?? payload.error ?? payload.details, detail)
    } catch {
      // ignore non-JSON body
    }
    throw new WorkbenchApiError(detail, response.status, response.status === 401 || needsSignIn)
  }
  const blob = await response.blob()
  const objectUrl = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = objectUrl
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

export async function downloadBenchmarkTemplate(domainId: string): Promise<void> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/benchmark/template?domain_id=${encodeURIComponent(domainId)}`), {
    credentials: 'same-origin',
    headers,
  })
  await triggerBlobDownload(response, `poc-benchmark-template-${domainId}.xlsx`, needsSignIn)
}

export async function importBenchmarkXlsx(
  domainId: string,
  file: File,
): Promise<{ imported_count: number; cases: BenchmarkInputCase[]; report: BenchmarkReport }> {
  const form = new FormData()
  form.append('domain_id', domainId)
  form.append('file', file)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/benchmark/import'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow(response, needsSignIn)
}

/**
 * 稟議・報告用 PoC 評価レポートを出力する。
 * 集計値はクライアントから送らず、evaluation_run_id（サーバー保管済みの評価結果）で再取得させる。
 * evaluation_run_id が無い旧形式の結果だけ、評価に使った案件 (custom_cases) をサーバーで再評価させる。
 */
export async function downloadPocEvaluationReport(input: {
  domain_id: string
  evaluation_run_id?: string
  custom_cases?: BenchmarkInputCase[]
  customer_name?: string
  notes?: string
  format: 'pptx' | 'docx'
}): Promise<void> {
  const evaluationRunId = input.evaluation_run_id?.trim() || undefined
  const payload = {
    domain_id: input.domain_id,
    evaluation_run_id: evaluationRunId,
    format: input.format,
    customer_name: input.customer_name ?? '',
    notes: input.notes ?? '',
    ...(!evaluationRunId && input.custom_cases && input.custom_cases.length > 0 ? { custom_cases: input.custom_cases } : {}),
  }
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/benchmark/report'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(payload),
  })
  await triggerBlobDownload(response, `poc-report-${input.domain_id}.${input.format}`, needsSignIn)
}

export async function generatePackStudioDraft(input: {
  policy_text: string
  pack_name?: string
  audience?: string
  pack_id?: string
  base_domain_id?: string
  enable_ai?: boolean
  review_model?: string
  sample_document?: string
}): Promise<PackStudioDraft> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/pack-studio/draft'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(input),
  })
  const data = await parseJsonOrThrow<{ draft: PackStudioDraft }>(response, needsSignIn)
  return data.draft
}

export async function uploadPackStudioDraft(input: {
  file: File
  pack_name?: string
  audience?: string
  pack_id?: string
  base_domain_id?: string
  enable_ai?: boolean
  review_model?: string
  sample_document?: string
}): Promise<{ draft: PackStudioDraft; extracted_chars: number }> {
  const form = new FormData()
  form.append('file', input.file)
  if (input.pack_name) form.append('pack_name', input.pack_name)
  if (input.audience) form.append('audience', input.audience)
  if (input.pack_id) form.append('pack_id', input.pack_id)
  if (input.base_domain_id) form.append('base_domain_id', input.base_domain_id)
  form.append('enable_ai', input.enable_ai ? 'true' : 'false')
  if (input.review_model) form.append('review_model', input.review_model)
  if (input.sample_document) form.append('sample_document', input.sample_document)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/pack-studio/draft-upload'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow(response, needsSignIn)
}

export async function previewPackStudioDraft(input: {
  draft: PackStudioDraft
  sample_document: string
  custom_regulations?: string
}): Promise<PackPreviewResult> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/pack-studio/preview'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(input),
  })
  const data = await parseJsonOrThrow<{ preview: PackPreviewResult }>(response, needsSignIn)
  return data.preview
}

export async function listCustomPacks(): Promise<SavedCustomPackEntry[]> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/pack-studio/packs'), {
    credentials: 'same-origin',
    headers,
  })
  const data = await parseJsonOrThrow<{ packs: SavedCustomPackEntry[] }>(response, needsSignIn)
  return data.packs
}

/**
 * カスタム Pack を公開保存する。
 * 既存の保存済み Pack を更新する場合は読み込んだ版を expected_version に渡し、別タブ等で新しい版が公開済みなら 409 で拒否させる（CAS）。
 * 新規作成時は expected_version を省略する。
 */
export async function saveCustomPack(
  draft: PackStudioDraft,
  options: { expected_version?: string } = {},
): Promise<{ pack: DomainPackSummary; draft: PackStudioDraft }> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const expectedVersion = options.expected_version?.trim() || undefined
  const response = await fetch(apiUrl('/api/workbench/pack-studio/packs'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({ draft, expected_version: expectedVersion }),
  })
  return parseJsonOrThrow(response, needsSignIn)
}

export async function exportCustomPackJson(packId: string): Promise<void> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/pack-studio/packs/${encodeURIComponent(packId)}/export`), {
    credentials: 'same-origin',
    headers,
  })
  await triggerBlobDownload(response, `${packId}.json`, needsSignIn)
}

export async function deleteCustomPack(packId: string): Promise<{ deleted: boolean; pack_id: string }> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/pack-studio/packs/${encodeURIComponent(packId)}`), {
    method: 'DELETE',
    credentials: 'same-origin',
    headers,
  })
  return parseJsonOrThrow(response, needsSignIn)
}

export function buildWorkbenchExportUrl(caseId: string, format: ExportFormat, expectedRevision?: number): string {
  const revisionQuery =
    typeof expectedRevision === 'number' && Number.isInteger(expectedRevision) && expectedRevision > 0
      ? `&expected_revision=${expectedRevision}`
      : ''
  return apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/export?format=${format}${revisionQuery}`)
}

function parseCountHeader(response: Response, name: string): number {
  const parsed = Number.parseInt(response.headers.get(name) ?? '', 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
}

function parseRevisionHeader(response: Response): number | undefined {
  const parsed = Number.parseInt(response.headers.get('X-Workbench-Case-Revision') ?? '', 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

function normalizePreservedExt(value: string | null | undefined): PreservedOfficeExt | '' {
  const cleaned = (value ?? '').trim().toLowerCase().replace(/^\./, '')
  return (PRESERVED_OFFICE_EXTS as readonly string[]).includes(cleaned) ? (cleaned as PreservedOfficeExt) : ''
}

/**
 * 監査用エクスポートをダウンロードする。
 * expectedRevision を渡すと、画面で閲覧中のリビジョンと異なる場合にサーバーが 409 で拒否する（B8: リビジョン固定出力）。
 */
export async function downloadWorkbenchExport(
  caseId: string,
  format: ExportFormat,
  expectedRevision?: number,
  options?: { sourceBinaryExt?: string; shouldCommit?: () => boolean },
): Promise<ExportDownloadResult | null> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(buildWorkbenchExportUrl(caseId, format, expectedRevision), {
    credentials: 'same-origin',
    headers,
  })
  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    try {
      const payload = (await response.json()) as { detail?: unknown; error?: unknown; details?: unknown }
      detail = formatErrorDetail(payload.detail ?? payload.error ?? payload.details, detail)
    } catch {
      // ignore non-JSON body
    }
    throw new WorkbenchApiError(detail, response.status, response.status === 401 || needsSignIn)
  }

  let filename = `review-${caseId}.${format}`
  let result: ExportDownloadResult | null = null
  if (format === 'original') {
    // 'original' は拡張子ではないため、実際に維持された Office 形式を拡張子に使う
    const preservedFormat =
      normalizePreservedExt(response.headers.get('X-Workbench-Preserved-Format')) ||
      normalizePreservedExt(options?.sourceBinaryExt)
    filename = `patched-review-${caseId}.${preservedFormat || 'bin'}`
    result = {
      patchedCount: parseCountHeader(response, 'X-Workbench-Patched-Count'),
      conflictedCount: parseCountHeader(response, 'X-Workbench-Conflicted-Count'),
      skippedFormulaCount: parseCountHeader(response, 'X-Workbench-Skipped-Formula-Count'),
      unmappedCount: parseCountHeader(response, 'X-Workbench-Unmapped-Count'),
      appendedNotes: parseCountHeader(response, 'X-Workbench-Appended-Notes'),
      preservedFormat,
      filename,
      caseRevision: parseRevisionHeader(response),
    }
  } else if (format === 'docx_redline') {
    // 'docx_redline' は拡張子ではないため、Word 変更履歴として .docx で保存する
    filename = `redline-review-${caseId}.docx`
    result = {
      patchedCount: parseCountHeader(response, 'X-Workbench-Patched-Count'),
      conflictedCount: parseCountHeader(response, 'X-Workbench-Conflicted-Count'),
      skippedFormulaCount: 0,
      unmappedCount: parseCountHeader(response, 'X-Workbench-Unmapped-Count'),
      appendedNotes: 0,
      preservedFormat: 'docx',
      filename,
      caseRevision: parseRevisionHeader(response),
      redlineMode: response.headers.get('X-Workbench-Redline-Mode')?.trim() || undefined,
    }
  }

  const blob = await response.blob()
  if (options?.shouldCommit && !options.shouldCommit()) {
    return null
  }
  const objectUrl = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = objectUrl
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
  return result
}
