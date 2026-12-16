import { getDelegatedApiAuth } from './api-auth'
import { apiUrl } from './api-base'

export type EvidenceState = 'deterministic' | 'custom_regulation' | 'grounded' | 'llm_contextual' | 'fallback'
export type FindingDecision = 'pending' | 'accepted' | 'rejected'
export type SeverityLevel = 'high' | 'medium' | 'low'
export type ExportFormat = 'xlsx' | 'docx' | 'pptx' | 'md'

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

export interface BenchmarkReport {
  domain_id: string
  pack_version: string
  total_cases: number
  clean_control_cases: number
  true_positives: number
  false_negatives: number
  false_positives: number
  recall: number
  precision: number
  false_positive_rate: number
  clean_control_pass_rate: number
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
}

export interface EvidenceSourceRecord {
  source: string
  state: EvidenceState
  title: string
  excerpt: string
  used_in_verdict?: boolean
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

export async function fetchDomainPacks(): Promise<{ domains: DomainPackSummary[]; default_domain_id: string }> {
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
}): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/cases'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      ...input,
      auto_review: input.auto_review ?? true,
      enable_llm_review: input.enable_llm_review ?? false,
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
}): Promise<ReviewCase> {
  const form = new FormData()
  form.append('domain_id', input.domain_id)
  form.append('title', input.title || input.file.name)
  form.append('custom_regulations', input.custom_regulations || '')
  form.append('auto_review', 'true')
  form.append('enable_llm_review', input.enable_llm_review ? 'true' : 'false')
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

export async function runWorkbenchBenchmark(domainId: string): Promise<BenchmarkReport> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/benchmark'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({ domain_id: domainId }),
  })
  const data = await parseJsonOrThrow<{ report: BenchmarkReport }>(response, needsSignIn)
  return data.report
}

export function buildWorkbenchExportUrl(caseId: string, format: ExportFormat): string {
  return apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/export?format=${format}`)
}

export async function downloadWorkbenchExport(caseId: string, format: ExportFormat): Promise<void> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(buildWorkbenchExportUrl(caseId, format), {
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
  const blob = await response.blob()
  const objectUrl = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = objectUrl
    a.download = `review-${caseId}.${format}`
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}
