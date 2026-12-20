import { getDelegatedApiAuth } from './api-auth'
import { apiUrl } from './api-base'
import type { ArchitectureSummary } from './architecture-data'

export type EvidenceState = 'deterministic' | 'custom_regulation' | 'grounded' | 'llm_contextual' | 'fallback'
export type FindingDecision = 'pending' | 'accepted' | 'rejected'
export type SeverityLevel = 'high' | 'medium' | 'low'
export type ExportFormat = 'xlsx' | 'docx' | 'pptx' | 'md' | 'original' | 'docx_redline'
export type PreservedOfficeExt = 'docx' | 'pptx' | 'xlsx'
/** format='original' で保存できる拡張子。承認済み提出版はテキスト原稿 (.txt / .md) の場合もある */
export type ExportArtifactExt = PreservedOfficeExt | 'txt' | 'md'
/** 審査対象: 原文（通常の再審査）/ 局所反映済みの修正版（第 2 稿の非破壊再チェック） */
export type ReviewTargetSource = 'original' | 'revised'
/**
 * 4IQ の積み上げモード: Foundry IQ（文書知識）→ ＋Fabric IQ（正本台帳）→ ＋Work IQ（会議・メール）→
 * ＋Web IQ / e-Gov（最新法令）。未指定時のサーバー既定は full_4iq
 */
export type IqLayerMode = 'foundry_only' | 'foundry_fabric' | 'foundry_fabric_work' | 'full_4iq'
/** 意思決定の優先度: 公開阻止 / 要確認 / 参考（サーバーが重大度・ルール・検出層・採否から導出する） */
export type DecisionBucket = 'block_publish' | 'needs_review' | 'reference'
/** 「サンプルで体験」の同梱素材: Word 原本（既定）/ 画像マイソク PDF（Content Understanding で OCR。不動産のみ） */
export type SampleVariant = 'docx' | 'pdf_image'

const EXPORT_ARTIFACT_EXTS: readonly ExportArtifactExt[] = ['docx', 'pptx', 'xlsx', 'txt', 'md']

export interface ReviewModelOption {
  id: string
  role: string
  is_default: string
}

export interface DomainPacksResponse {
  domains: DomainPackSummary[]
  default_domain_id: string
  review_models?: ReviewModelOption[]
  /** 組織共有 Pack（org-*）の公開・更新・削除権限を持つ Entra 管理者か */
  can_manage_org_packs?: boolean
}

/** カスタム Pack の公開範囲。organization は Entra 認証済み利用者だけに返る組織共有 Pack（ID は org- 必須） */
export type PackScope = 'private' | 'organization'

/** format='original' / 'docx_redline' 時に X-Workbench-* レスポンスヘッダーから復元する反映サマリ */
export interface ExportDownloadResult {
  patchedCount: number
  conflictedCount: number
  skippedFormulaCount: number
  unmappedCount: number
  appendedNotes: number
  preservedFormat: ExportArtifactExt | ''
  filename: string
  /** 反映件数ヘッダーが実際に返ったか。承認版・テキスト成果物では返らないため、0 件反映と偽って表示しない */
  patchCountsReported: boolean
  /** X-Workbench-Case-Revision: サーバーが実際に出力した案件リビジョン */
  caseRevision?: number
  /** X-Workbench-Redline-Mode: 'preserved_docx'（取込済み原本へ記録）/ 'generated_docx'（テキストから生成） */
  redlineMode?: string
  /** X-Workbench-Approved-Artifact: 承認確定時に不変保存した提出版そのもの（再生成していない） */
  isApprovedArtifact?: boolean
  /** X-Workbench-Artifact-Sha256: 承認済み提出版の SHA-256 */
  artifactSha256?: string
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
  /** 原本 Office へ書き込めなかった採用指摘 ID（サーバーが返す場合のみ。未返却時は 3 種の ID から求める） */
  exception_finding_ids?: string[]
}

/** Entra ID 利用者の単独承認は self_exception として監査記録へ明示される */
export type ApproverAuthMode =
  | 'delegated'
  | 'reviewer_link_delegated'
  | 'reviewer_link_demo'
  | 'local_demo'
  | 'self_exception'

export interface ApprovalRecord {
  approval_id: string
  approved_revision: number
  approver_id: string
  approver_name: string
  approver_auth_mode: ApproverAuthMode
  approval_comment: string
  approved_at: string
  original_doc_sha256: string
  revised_doc_sha256: string
  findings_sha256: string
  previous_chain_hash: string
  chain_hash: string
  valid: boolean
  invalidated_reason: string
  hmac_signature?: string
  approved_artifact_sha256?: string
}

/** 二層審査の検出層: 決定的ルール（確定）/ 構造化正本突合 / 全文チャンク LLM（AI 確認候補） */
export type DetectionTier = 'deterministic' | 'master_data' | 'llm_candidate'
export type ConfidenceLevel = 'high' | 'medium' | 'low'

/** 正本セル出典の取得元: Fabric IQ（Fabric Lakehouse の構造化正本へ実接続）/ ローカル正本 Excel（添付ファイル） */
export type MasterCitationSource = 'fabric_iq' | 'master_data'

/** 正本（物件台帳・価格表）の突合根拠セル */
export interface MasterCellCitation {
  filename: string
  sheet_name: string
  cell_ref: string
  record_key: string
  field_name: string
  /** 表示用の期待値（例: 「徒歩8分（道路距離 640m）」）。セルの生値とは限らない */
  expected_value: string
  observed_value: string
  /** 正本セルの生値（例: 640）。セル書き換えの初期値に使う（旧サーバーは省略） */
  raw_cell_value?: string
  /** セルの種類（'number' / 'percent' / 'text' / 'date' など。旧サーバーは省略）。'percent' はライブ編集の対象外 */
  cell_kind?: string
  /** 正本の取得元（旧サーバーは省略。省略時は案件の根拠ソースから推定する） */
  source?: MasterCitationSource
}

export type MasterMatchStatus = 'matched' | 'ambiguous' | 'not_found' | 'manual'

export interface MasterCandidateRow {
  row_index: number
  key: string
  preview: string
}

/** 案件に保存される正本の要約（ヘッダー・突合済み行・候補行のみ。全行はサーバー側バイナリストアに保管） */
export interface MasterDatasetSummary {
  filename: string
  sheet_name: string
  headers: string[]
  row_count: number
  matched_row_index: number | null
  matched_record_key: string
  match_status: MasterMatchStatus
  candidate_rows: MasterCandidateRow[]
  matched_row_values: Record<string, string>
  /** 正本ワークブックの全シート（selected は主テーブルとして突合したシート）。旧案件・CSV では省略または 1 件 */
  available_sheets?: MasterSheetInfo[]
}

export interface MasterSheetInfo {
  name: string
  row_count: number
  role?: string
  has_key_columns?: boolean
  selected?: boolean
  note?: string
}

export type ReviewDeliveryMode = 'manual' | 'workflow'

/** 2 人承認回付の公開情報（トークンハッシュはサーバー側で秘匿） */
export interface CaseReviewRequestPublic {
  request_id: string
  requested_by_name: string
  reviewer_email: string
  submitted_revision: number
  submitted_document_sha256: string
  request_comment: string
  requested_at: string
  expires_at: string
  delivery_mode: ReviewDeliveryMode
  round_trip_count: number
  expired: boolean
}

/** 承認者の決裁履歴（差し戻しコメントを含む） */
export interface ReviewReturnRecord {
  decision_id: string
  decision: 'approved' | 'returned'
  revision: number
  reviewer_name: string
  reviewer_auth_mode: string
  comment: string
  decided_at: string
}

export type ReviewCaseStatus = 'draft' | 'reviewed' | 'applied' | 'pending_review' | 'returned' | 'approved'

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
  /**
   * primary = 実務対応の重点パック / template = 業種テンプレート（参考） / custom = 個人のカスタム基準 /
   * organization = 組織共有基準（Entra 認証済み利用者のみ）
   */
  pack_tier?: 'primary' | 'template' | 'custom' | 'organization'
  scope?: PackScope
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

/** 正本列突合ルール（バックエンドの MasterColumnRule と対応） */
export interface MasterColumnRuleDraft {
  rule_id: string
  title: string
  category: string
  severity: SeverityLevel
  citation: string
  key_column: string
  target_column: string
  /** 数値列の許容誤差（%）。0 は完全一致 */
  tolerance_percent: number
  guidance: string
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
  /** フォーム型の AI 文脈チェック観点（観点の正本。regulations_summary 内の同じ接頭辞の行も保存時に取り込まれる） */
  context_guidelines?: string[]
  /** フォーム型の正本列突合ルール（正本台帳のキー列で行を特定し、対象列の値を原稿と突合する） */
  master_column_rules?: MasterColumnRuleDraft[]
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

export type PackRuleDraft = DraftRuleCandidate
export type PackRequiredItemDraft = DraftRequiredItemCandidate

export interface PackStudioSavedPack {
  summary: DomainPackSummary
  draft: PackStudioDraft
  scope?: PackScope
  published_by?: string
  published_at?: string
  changelog?: string
}

export interface PackStudioPackList {
  packs: PackStudioSavedPack[]
  can_manage_org_packs?: boolean
}

/** 業務フォームから正規表現なしで作るルールの種類（バックエンドの compile_structured_rule と対応） */
export type StructuredRuleType =
  | 'prohibited_phrases'
  | 'required_disclosure'
  | 'numeric_limit'
  | 'master_column_check'
  | 'ai_context_guideline'

export interface StructuredRuleInput {
  rule_type: StructuredRuleType
  title: string
  category: string
  severity: SeverityLevel
  citation: string
  phrases?: string[]
  exceptions?: string[]
  replacement?: string | null
  guidance?: string
  requires_evidence?: boolean
  required_groups?: Record<string, string[]>
  suggested_addition?: string
  unit?: '%' | '万円' | '円'
  max_value?: number
  master_key_column?: string
  master_target_column?: string
  /** 正本列突合の許容誤差（%・0〜50） */
  tolerance_percent?: number
  guideline_text?: string
}

export interface CompileStructuredRuleResult {
  kind: 'domain_rule' | 'required_item' | 'guideline' | 'master_column_rule'
  domain_rule?: PackRuleDraft
  required_item?: PackRequiredItemDraft
  guideline_text?: string
  master_column_rule?: MasterColumnRuleDraft
}

export type CompiledStructuredRule = CompileStructuredRuleResult

/** 「サンプルで体験」: Word 原本・正本台帳サンプルを同梱する Pack では実アップロード経路と同じコードで取り込まれる */
export interface WorkbenchSampleCaseResult {
  case: ReviewCase
  used_office_sample: boolean
  used_master_sample: boolean
  /** サーバーが実際に取り込んだ同梱素材（旧サーバーは省略） */
  sample_variant?: SampleVariant
  /** デモ検証用の会議メモ（ライブ Work IQ ではない）を照合に使ったか */
  used_demo_meeting_note?: boolean
}

export type DocxSpanSeverity = 'high' | 'medium' | 'low' | 'unknown'
export type DocxChangeType = 'deletion' | 'comment' | 'deletion_and_comment'

/** 実 Word の変更履歴・コメントから抽出した正解スパン（担当者が重大度を補正できる） */
export interface DocxGroundTruthSpan {
  span_id: string
  line_number: number | null
  excerpt: string
  reviewer_comment: string
  change_type: DocxChangeType
  expected_rule_id: string | null
  severity: DocxSpanSeverity
  /** 赤入れで挿入された修正後テキスト（あれば） */
  inserted_text?: string
  author?: string
}

export interface DocxGroundTruthExtraction {
  filename: string
  original_document: string
  total_lines: number
  spans: DocxGroundTruthSpan[]
  warnings: string[]
}

export type DocxBacklogRuleType = 'prohibited_phrases' | 'required_disclosure' | 'ai_context_guideline'

export interface DocxGapMatchedItem {
  span_id: string
  line_number: number | null
  excerpt: string
  reviewer_comment: string
  severity: string
  matched_tier: 'layer1' | 'layer2'
  matched_finding_id: string
  matched_rule_id: string
  matched_title: string
}

export interface DocxGapBacklogItem {
  span_id: string
  line_number: number | null
  excerpt: string
  reviewer_comment: string
  severity: string
  suggested_rule_type: DocxBacklogRuleType
  suggestion_note?: string
}

/** 実 Word 赤入れギャップ診断（customer_poc の合否ゲートとは独立した docx_redline_gap モード） */
export interface DocxGapAnalysisReport {
  evaluation_mode: 'docx_redline_gap'
  domain_id: string
  pack_name: string
  pack_version: string
  filename: string
  include_llm: boolean
  /**
   * Layer 2 を要求したが AI 確認を実行できなかった場合は fallback（Layer 1 のみの結果）、
   * 原稿の一部範囲しか AI 確認できなかった場合は partial（未確認範囲は Layer 1 のみの結果）
   */
  llm_status?: 'not_requested' | 'completed' | 'partial' | 'fallback'
  llm_notice?: string
  /** 旧 API 応答の注記（llm_notice が無い場合に表示する） */
  llm_note?: string
  total_spans: number
  matched_layer1_count: number
  matched_layer2_count: number
  uncovered_count: number
  location_recall: number
  high_severity_total: number
  high_severity_missed: number
  unknown_severity_count: number
  elapsed_ms: number
  matched_items: DocxGapMatchedItem[]
  uncovered_backlog: DocxGapBacklogItem[]
  disclaimer: string
}

export type EvidenceSourceKind =
  | 'pack_rule'
  | 'custom_regulation'
  | 'master_data'
  | 'fabric_iq'
  | 'foundry_iq'
  | 'work_iq'
  | 'work_iq_demo_note'
  | 'foundry_llm'
  | 'web_iq'
  | 'egov_law'

/** Foundry IQ などの引用（文字列のみ）。finding_ids は引用を裏付けた指摘 ID（サーバーは「REV-001, REV-002」形式で返す） */
export interface EvidenceCitation {
  title?: string
  source_file?: string
  excerpt?: string
  finding_ids?: string | string[]
  [key: string]: unknown
}

export interface EvidenceSourceRecord {
  source: EvidenceSourceKind
  state: EvidenceState
  title: string
  excerpt: string
  used_in_verdict?: boolean
  /** 外部（e-Gov・Web IQ・Azure AI Search・Fabric・Work IQ）へ実際に送信したクエリ。原稿本文は含まない */
  sent_queries?: string[]
  /** 判定に使った引用 */
  citations?: EvidenceCitation[]
}

/** 直近の審査で各 IQ レイヤーを実際に使ったか（4IQ の積み上げ表示用） */
export interface IqLayerStatus {
  layer: 'foundry_iq' | 'fabric_iq' | 'work_iq' | 'web_iq'
  label: string
  enabled: boolean
  state: string
  source: string
  used_in_verdict: boolean
  note?: string
  sent_queries?: string[]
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
  /** 省略時は deterministic（旧ペイロード互換） */
  detection_tier?: DetectionTier
  confidence?: ConfidenceLevel | null
  master_citation?: MasterCellCitation | null
  /** 省略時（旧サーバー）は画面側で同じ規則から導出する */
  decision_bucket?: DecisionBucket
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
  status: ReviewCaseStatus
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
  master_dataset?: MasterDatasetSummary | null
  selected_master_row_index?: number | null
  review_request?: CaseReviewRequestPublic | null
  review_decisions?: ReviewReturnRecord[]
  /** 直前提出版（または前版修正本文）と 2 稿目本文の unified diff */
  revision_diff?: string
  approved_artifact_sha256?: string
  approved_artifact_filename?: string
  /** 4IQ の積み上げモード（旧案件は省略・サーバー既定 full_4iq） */
  iq_layer_mode?: IqLayerMode
  /** Work IQ 検証用の添付会議メモ（デモ用。ライブ Work IQ ではない） */
  meeting_context_text?: string
  /** 正本の主テーブルとして突合するシート（null は自動選択） */
  master_sheet_name?: string | null
  iq_layer_statuses?: IqLayerStatus[]
  /** 直近の審査で Web IQ を有効にしたか（サーバーが記録している場合だけ。省略時は根拠ソースから判定する） */
  enable_web_iq?: boolean
  decision_bucket_counts?: Partial<Record<DecisionBucket, number>>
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
const WORK_IQ_GRAPH_HEADER = 'X-Work-IQ-Graph-Authorization'
/** 審査を実行する要求（作成と同時の審査・取込・サンプル・再審査・正本添付・正本セル更新）だけに Work IQ 委任トークンを添える */
const REVIEW_AUTH_OPTIONS = { workIqGraph: true } as const

export function getLastWorkbenchAuthNeedsSignIn(): boolean {
  return lastWorkbenchNeedsSignIn
}

async function buildAuthHeadersWithStatus(
  extra?: Record<string, string>,
  options?: { workIqGraph?: boolean },
): Promise<AuthHeadersResult> {
  const headers: Record<string, string> = { ...(extra ?? {}) }
  let needsSignIn = false
  try {
    const auth = await getDelegatedApiAuth({
      interactive: false,
      foundryOnly: true,
      includeWorkIqGraph: options?.workIqGraph === true,
    })
    if (auth.status === 'ok' && auth.headers.Authorization) {
      headers.Authorization = auth.headers.Authorization
      // ライブ Work IQ（OBO）は審査を実行する要求にだけ、取得できた場合に限って添える（未取得でも審査は続行）
      const workIqGraph = auth.headers[WORK_IQ_GRAPH_HEADER]
      if (options?.workIqGraph && workIqGraph) headers[WORK_IQ_GRAPH_HEADER] = workIqGraph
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

/** 対話サインインの結果: 'redirecting' はブラウザが Entra ID へ遷移中（ページを離れる前に一時状態を消さない） */
export type WorkbenchSignInStatus = 'signed_in' | 'redirecting' | 'failed'

export async function signInForWorkbenchStatus(): Promise<WorkbenchSignInStatus> {
  const auth = await getDelegatedApiAuth({ interactive: true, foundryOnly: true })
  if (auth.status === 'ok' && Boolean(auth.headers.Authorization)) {
    lastWorkbenchNeedsSignIn = false
    return 'signed_in'
  }
  return auth.status === 'redirecting' ? 'redirecting' : 'failed'
}

export async function signInForWorkbench(): Promise<boolean> {
  return (await signInForWorkbenchStatus()) === 'signed_in'
}

function formatErrorDetail(rawDetail: unknown, fallback: string): string {
  if (typeof rawDetail === 'string' && rawDetail.trim()) {
    return rawDetail
  }
  if (rawDetail && typeof rawDetail === 'object' && !Array.isArray(rawDetail)) {
    const record = rawDetail as Record<string, unknown>
    for (const key of ['message', 'detail', 'error']) {
      const value = record[key]
      if (typeof value === 'string' && value.trim()) return value
    }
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

const ERROR_CODE_RE = /\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b/

/** エラー応答から機械判定用のコード（例: SELF_APPROVAL_FORBIDDEN）を取り出す。detail が文字列でも本文中のコードを拾う */
function extractErrorCode(payload: { detail?: unknown; code?: unknown; error_code?: unknown }, message: string): string {
  const detail = payload.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const record = detail as Record<string, unknown>
    for (const key of ['code', 'error_code']) {
      const value = record[key]
      if (typeof value === 'string' && value.trim()) return value.trim()
    }
  }
  for (const value of [payload.code, payload.error_code]) {
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ERROR_CODE_RE.exec(message)?.[1] ?? ''
}

export class WorkbenchApiError extends Error {
  status: number
  requiresSignIn: boolean
  code: string
  constructor(message: string, status: number, requiresSignIn = false, code = '') {
    super(message)
    this.status = status
    this.requiresSignIn = requiresSignIn
    this.code = code
  }
}

async function buildApiError(response: Response, needsSignIn: boolean): Promise<WorkbenchApiError> {
  let detail = `HTTP ${response.status}`
  let code = ''
  try {
    const payload = (await response.json()) as {
      detail?: unknown
      error?: unknown
      details?: unknown
      code?: unknown
      error_code?: unknown
    }
    detail = formatErrorDetail(payload.detail ?? payload.error ?? payload.details, detail)
    code = extractErrorCode(payload, detail)
  } catch {
    // ignore non-JSON error body
  }
  return new WorkbenchApiError(detail, response.status, response.status === 401 || needsSignIn, code)
}

async function parseJsonOrThrow<T>(response: Response, needsSignIn = false): Promise<T> {
  if (!response.ok) {
    throw await buildApiError(response, needsSignIn)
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
  iq_layer_mode?: IqLayerMode
  meeting_context_text?: string
}): Promise<ReviewCase> {
  const autoReview = input.auto_review !== false
  // 作成と同時に審査する（既定）ときは、取込・再審査と同じく非対話で取得できた Work IQ 委任トークンを添える
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(
    { 'Content-Type': 'application/json' },
    autoReview ? REVIEW_AUTH_OPTIONS : undefined,
  )
  const reviewModel = input.review_model?.trim()
  const response = await fetch(apiUrl('/api/workbench/cases'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      ...input,
      auto_review: autoReview,
      enable_llm_review: input.enable_llm_review ?? true,
      enable_web_iq: input.enable_web_iq ?? false,
      review_model: reviewModel || undefined,
    }),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

/**
 * Pack 同梱のサンプルで案件を作成して審査する。Word 原本・正本台帳サンプルを持つ Pack（不動産広告など）では、
 * サーバーが実アップロード経路と同じコードで .docx / .xlsx を取り込み、書式維持出力と台帳突合まで 1 回で完走させる。
 * 不動産広告だけは `sample_variant: 'pdf_image'`（画像マイソク PDF の OCR）と `include_demo_meeting_note`
 * （デモ検証用の会議メモ。ライブ Work IQ ではない）を指定できる。未指定の項目は送らずサーバー既定に任せる。
 */
export async function createWorkbenchSampleCase(input: {
  domain_id: string
  enable_llm_review?: boolean
  review_model?: string
  sample_variant?: SampleVariant
  iq_layer_mode?: IqLayerMode
  include_demo_meeting_note?: boolean
  /** Web IQ を明示的に有効化したときだけ送る（未指定はサーバー既定の無効） */
  enable_web_iq?: boolean
}): Promise<WorkbenchSampleCaseResult> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(
    { 'Content-Type': 'application/json' },
    REVIEW_AUTH_OPTIONS,
  )
  const reviewModel = input.review_model?.trim()
  const response = await fetch(apiUrl('/api/workbench/cases/sample'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      domain_id: input.domain_id,
      enable_llm_review: input.enable_llm_review ?? true,
      review_model: reviewModel || undefined,
      sample_variant: input.sample_variant,
      iq_layer_mode: input.iq_layer_mode,
      include_demo_meeting_note: input.include_demo_meeting_note,
      enable_web_iq: input.enable_web_iq === true ? true : undefined,
    }),
  })
  const data = await parseJsonOrThrow<Partial<WorkbenchSampleCaseResult> & { case: ReviewCase }>(response, needsSignIn)
  return {
    case: data.case,
    used_office_sample: data.used_office_sample === true,
    used_master_sample: data.used_master_sample === true,
    sample_variant: data.sample_variant === 'pdf_image' || data.sample_variant === 'docx' ? data.sample_variant : undefined,
    used_demo_meeting_note: data.used_demo_meeting_note === true,
  }
}

function appendOptionalIndex(form: FormData, key: string, value: number | null | undefined): void {
  if (typeof value === 'number' && Number.isInteger(value) && value >= 0) {
    form.append(key, String(value))
  }
}

/** 4IQ の積み上げ・正本シート・添付会議メモは指定したときだけ送り、未指定は案件（またはサーバー既定）の設定に任せる */
function appendIqOptions(
  form: FormData,
  options: { iq_layer_mode?: IqLayerMode; master_sheet_name?: string; meeting_context_text?: string },
): void {
  if (options.iq_layer_mode) form.append('iq_layer_mode', options.iq_layer_mode)
  if (typeof options.master_sheet_name === 'string') form.append('master_sheet_name', options.master_sheet_name)
  if (typeof options.meeting_context_text === 'string') form.append('meeting_context_text', options.meeting_context_text)
}

/** 再審査を伴う multipart 送信で、AI 確認（二層審査）の ON/OFF と検証モデルを引き継ぐ */
function appendReviewOptions(form: FormData, enableLlmReview: boolean | undefined, reviewModel: string | undefined): void {
  form.append('enable_llm_review', (enableLlmReview ?? true) ? 'true' : 'false')
  const model = reviewModel?.trim()
  if (model) {
    form.append('review_model', model)
  }
}

/** Web IQ を有効にした案件の再審査だけ enable_web_iq=true を送る（未指定はサーバー既定の無効） */
function appendWebIqOption(form: FormData, enableWebIq: boolean | undefined): void {
  if (enableWebIq === true) form.append('enable_web_iq', 'true')
}

export async function uploadWorkbenchCase(input: {
  domain_id: string
  title?: string
  custom_regulations?: string
  file: File
  regulationFile?: File | null
  /** 正本（物件台帳・価格表 .xlsx / .csv）。添付時はサーバーが構造化突合を行う */
  masterFile?: File | null
  selected_master_row_index?: number | null
  enable_llm_review?: boolean
  enable_web_iq?: boolean
  review_model?: string
  iq_layer_mode?: IqLayerMode
  /** 複数シートの正本で主テーブルとして突合するシート（空文字は自動選択） */
  master_sheet_name?: string
  /** Work IQ 検証用の添付会議メモ */
  meeting_context_text?: string
}): Promise<ReviewCase> {
  const form = new FormData()
  form.append('domain_id', input.domain_id)
  form.append('title', input.title || input.file.name)
  form.append('custom_regulations', input.custom_regulations || '')
  form.append('auto_review', 'true')
  form.append('enable_llm_review', (input.enable_llm_review ?? true) ? 'true' : 'false')
  form.append('enable_web_iq', input.enable_web_iq ? 'true' : 'false')
  const reviewModel = input.review_model?.trim()
  if (reviewModel) {
    form.append('review_model', reviewModel)
  }
  appendIqOptions(form, input)
  form.append('file', input.file)
  if (input.regulationFile) {
    form.append('regulation_file', input.regulationFile)
  }
  if (input.masterFile) {
    form.append('master_file', input.masterFile)
    appendOptionalIndex(form, 'selected_master_row_index', input.selected_master_row_index)
  }

  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(undefined, REVIEW_AUTH_OPTIONS)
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
    /** 正本の行が曖昧・未検出のときに利用者が選んだ対象行 */
    selected_master_row_index?: number | null
    /** 4IQ の積み上げモード（指定時だけ案件の設定を更新する） */
    iq_layer_mode?: IqLayerMode
    /** 正本の主テーブルとして突合するシート（空文字は自動選択へ戻す） */
    master_sheet_name?: string
    meeting_context_text?: string
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(
    { 'Content-Type': 'application/json' },
    REVIEW_AUTH_OPTIONS,
  )
  const reviewModel = payload.review_model?.trim()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/review`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      expected_revision: payload.expected_revision,
      enable_llm_review: payload.enable_llm_review ?? true,
      enable_web_iq: payload.enable_web_iq ?? false,
      review_model: reviewModel || undefined,
      target_source: payload.target_source,
      selected_master_row_index: payload.selected_master_row_index,
      iq_layer_mode: payload.iq_layer_mode,
      master_sheet_name: payload.master_sheet_name,
      meeting_context_text: payload.meeting_context_text,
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

/** 既存案件へ正本（.xlsx / .csv）を添付・差し替えし、構造化突合付きで再審査させる */
export async function attachWorkbenchMasterData(
  caseId: string,
  payload: {
    masterFile: File
    selected_master_row_index?: number | null
    expected_revision?: number
    enable_llm_review?: boolean
    enable_web_iq?: boolean
    review_model?: string
    iq_layer_mode?: IqLayerMode
    /** 主テーブルとして突合するシート（未指定・空文字は自動選択） */
    master_sheet_name?: string
    meeting_context_text?: string
  },
): Promise<{ case: ReviewCase }> {
  const form = new FormData()
  form.append('master_file', payload.masterFile)
  appendOptionalIndex(form, 'selected_master_row_index', payload.selected_master_row_index)
  if (typeof payload.expected_revision === 'number' && payload.expected_revision > 0) {
    form.append('expected_revision', String(payload.expected_revision))
  }
  appendReviewOptions(form, payload.enable_llm_review, payload.review_model)
  appendWebIqOption(form, payload.enable_web_iq)
  appendIqOptions(form, payload)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(undefined, REVIEW_AUTH_OPTIONS)
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/master-data`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
}

/**
 * 添付済みの正本 Excel（.xlsx）の 1 セル（例: 住戸価格!F2）を書き換え、即座に二層審査 + 4IQ を再実行する。
 * 回付中は 409（CASE_LOCKED_PENDING_REVIEW）、CSV 正本・数式セル・不正なセル座標は 400。
 */
export async function updateWorkbenchMasterCell(
  caseId: string,
  payload: {
    sheet_name: string
    cell_ref: string
    new_value: string
    expected_revision: number
    iq_layer_mode?: IqLayerMode
    enable_llm_review?: boolean
    enable_web_iq?: boolean
    review_model?: string
  },
): Promise<ReviewCase> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus(
    { 'Content-Type': 'application/json' },
    REVIEW_AUTH_OPTIONS,
  )
  const reviewModel = payload.review_model?.trim()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/master-cell`), {
    method: 'PATCH',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      sheet_name: payload.sheet_name,
      cell_ref: payload.cell_ref,
      new_value: payload.new_value,
      expected_revision: payload.expected_revision,
      iq_layer_mode: payload.iq_layer_mode,
      enable_llm_review: payload.enable_llm_review ?? true,
      enable_web_iq: payload.enable_web_iq ?? false,
      review_model: reviewModel || undefined,
    }),
  })
  const data = await parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
  return data.case
}

export interface RequestApprovalResult {
  case: ReviewCase
  /** 承認者専用ポータルの共有 URL。reviewer_token は URL ハッシュにのみ含まれ、発行時に 1 回だけ返る */
  review_portal_url: string
  delivery_mode: ReviewDeliveryMode
  expires_at: string
}

/** 承認者へ回付する（status=pending_review へ遷移し、回付中は採否・反映・再審査・削除がロックされる） */
export async function requestWorkbenchApproval(
  caseId: string,
  payload: {
    expected_revision: number
    reviewer_email?: string
    request_comment?: string
    acknowledge_open_high?: boolean
    acknowledge_office_exceptions?: boolean
  },
): Promise<RequestApprovalResult> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/request-approval`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<RequestApprovalResult>(response, needsSignIn)
}

/** 回付を取り下げ、編集可能な状態（applied）へ戻す。発行済みの承認リンクは即時無効になる */
export async function withdrawWorkbenchApproval(
  caseId: string,
  payload: { expected_revision: number },
): Promise<{ case: ReviewCase }> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/withdraw-approval`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
}

export interface ReviewPortalPayload {
  case: ReviewCase
  /** Entra ID 作成案件。閲覧・決裁とも同一テナントの Entra 認証が必須 */
  requires_entra_auth: boolean
  open_high_count: number
  office_exception_count: number
}

/** 承認者ポータル用の Entra ベアラー（サインイン済みの場合のみ）と回付トークンのヘッダー */
async function buildReviewerHeaders(
  reviewerToken: string,
  extra?: Record<string, string>,
): Promise<AuthHeadersResult> {
  const result = await buildAuthHeadersWithStatus(extra)
  return { ...result, headers: { ...result.headers, 'X-Reviewer-Token': reviewerToken } }
}

/** 承認者ポータルの案件を取得する。回付トークンはクエリ文字列に載せず X-Reviewer-Token ヘッダーだけで送る */
export async function fetchWorkbenchReviewPortal(caseId: string, reviewerToken: string): Promise<ReviewPortalPayload> {
  const { headers, needsSignIn } = await buildReviewerHeaders(reviewerToken)
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/review-portal`), {
    credentials: 'same-origin',
    cache: 'no-store',
    headers,
  })
  return parseJsonOrThrow<ReviewPortalPayload>(response, needsSignIn)
}

export type ReviewPortalDecision = 'approve' | 'return'

/** 承認者ポータルから承認・差し戻しを送信する（承認者自身の例外確認と理由コメントを含む） */
export async function submitWorkbenchReviewDecision(
  caseId: string,
  reviewerToken: string,
  payload: {
    decision: ReviewPortalDecision
    reviewer_name?: string
    comment?: string
    acknowledge_open_high?: boolean
    acknowledge_office_exceptions?: boolean
  },
): Promise<{ case: ReviewCase; decision: ReviewReturnRecord }> {
  const { headers, needsSignIn } = await buildReviewerHeaders(reviewerToken, { 'Content-Type': 'application/json' })
  const response = await fetch(
    apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/review-portal/decision`),
    {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers,
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrThrow<{ case: ReviewCase; decision: ReviewReturnRecord }>(response, needsSignIn)
}

/** 差し戻し後・反映後に Word 等で修正した 2 稿目を取り込み、前稿との差分を算出して再審査する */
export async function uploadWorkbenchRevision(
  caseId: string,
  payload: { file: File; expected_revision?: number; enable_llm_review?: boolean; enable_web_iq?: boolean; review_model?: string },
): Promise<{ case: ReviewCase }> {
  const form = new FormData()
  form.append('file', payload.file)
  if (typeof payload.expected_revision === 'number' && payload.expected_revision > 0) {
    form.append('expected_revision', String(payload.expected_revision))
  }
  appendReviewOptions(form, payload.enable_llm_review, payload.review_model)
  appendWebIqOption(form, payload.enable_web_iq)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/upload-revision`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow<{ case: ReviewCase }>(response, needsSignIn)
}

/**
 * 提出前ファイル照合の判定。matched=完全一致 / mismatch=改変あり / invalid_approval=承認チェーン検証エラー /
 * not_approved=有効な承認版なし。旧サーバーは省略するため、UI 側で matched と承認版 SHA から補う
 */
export type ArtifactVerifyStatus = 'matched' | 'mismatch' | 'invalid_approval' | 'not_approved'

export interface VerifyArtifactResult {
  case_id: string
  matched: boolean
  status?: ArtifactVerifyStatus
  uploaded_sha256: string
  approved_artifact_sha256: string
  approved_artifact_filename: string
  message: string
}

/** 提出直前のファイルを承認時に固定保存した提出版と SHA-256 でバイナリ照合する */
export async function verifyWorkbenchArtifact(caseId: string, file: File): Promise<VerifyArtifactResult> {
  const form = new FormData()
  form.append('file', file)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl(`/api/workbench/cases/${encodeURIComponent(caseId)}/verify-artifact`), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow<VerifyArtifactResult>(response, needsSignIn)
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

/** 法務の赤入れ済み .docx（変更履歴 / コメント）から赤入れ前の原本と正解スパン候補を抽出する */
export async function extractDocxGroundTruth(file: File): Promise<DocxGroundTruthExtraction> {
  const form = new FormData()
  form.append('file', file)
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/benchmarks/extract-docx-ground-truth'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: form,
  })
  return parseJsonOrThrow<DocxGroundTruthExtraction>(response, needsSignIn)
}

/** 抽出した正解スパンとワークベンチ審査結果を位置突合し、Layer 1 / Layer 2 / 未カバーの 3 分類で返す */
export async function runDocxGapAnalysis(input: {
  domain_id: string
  filename?: string
  original_document: string
  spans: DocxGroundTruthSpan[]
  include_llm?: boolean
  review_model?: string
}): Promise<DocxGapAnalysisReport> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const reviewModel = input.review_model?.trim()
  const response = await fetch(apiUrl('/api/workbench/benchmarks/docx-gap-analysis'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({
      domain_id: input.domain_id,
      filename: input.filename,
      original_document: input.original_document,
      spans: input.spans,
      include_llm: input.include_llm ?? false,
      review_model: reviewModel || undefined,
    }),
  })
  return parseJsonOrThrow<DocxGapAnalysisReport>(response, needsSignIn)
}

async function triggerBlobDownload(response: Response, filename: string, needsSignIn = false): Promise<void> {
  if (!response.ok) {
    throw await buildApiError(response, needsSignIn)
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

export async function listPackStudioPacks(): Promise<PackStudioPackList> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(apiUrl('/api/workbench/pack-studio/packs'), {
    credentials: 'same-origin',
    headers,
  })
  const data = await parseJsonOrThrow<PackStudioPackList>(response, needsSignIn)
  return {
    packs: Array.isArray(data.packs) ? data.packs : [],
    can_manage_org_packs: data.can_manage_org_packs === true,
  }
}

/** 業務フォームの入力を、ReDoS 安全な正規表現ルール / 必須記載 / AI 文脈チェック観点へサーバー側で決定的に変換する */
export async function compilePackStudioRule(input: StructuredRuleInput): Promise<CompiledStructuredRule> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const response = await fetch(apiUrl('/api/workbench/pack-studio/compile-rule'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(input),
  })
  return parseJsonOrThrow<CompiledStructuredRule>(response, needsSignIn)
}

export interface PackStudioSaveResult {
  pack: DomainPackSummary
  draft: PackStudioDraft
  scope?: PackScope
  published_by?: string
  published_at?: string
  changelog?: string
}

/**
 * カスタム Pack を公開保存する。
 * 既存の保存済み Pack を更新する場合は読み込んだ版を expected_version に渡し、別タブ等で新しい版が公開済みなら 409 で拒否させる（CAS）。
 * 新規作成時は expected_version を省略する。scope='organization' は Pack 管理者だけが org- 付き ID で公開できる。
 */
export async function savePackStudioPack(
  draft: PackStudioDraft,
  options: { expected_version?: string; scope?: PackScope; changelog?: string } = {},
): Promise<PackStudioSaveResult> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus({ 'Content-Type': 'application/json' })
  const expectedVersion = options.expected_version?.trim() || undefined
  const changelog = options.changelog?.trim() || undefined
  const response = await fetch(apiUrl('/api/workbench/pack-studio/packs'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({ draft, expected_version: expectedVersion, scope: options.scope, changelog }),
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

export async function deletePackStudioPack(
  packId: string,
  scope?: PackScope,
): Promise<{ deleted: boolean; pack_id: string }> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const scopeQuery = scope ? `?scope=${encodeURIComponent(scope)}` : ''
  const response = await fetch(apiUrl(`/api/workbench/pack-studio/packs/${encodeURIComponent(packId)}${scopeQuery}`), {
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

/** 複数の別名ヘッダー（新旧サーバー）のうち、最初に返ったものの値を返す。どれも無ければ null */
function firstHeader(response: Response, ...names: string[]): string | null {
  for (const name of names) {
    const value = response.headers.get(name)
    if (value !== null) return value
  }
  return null
}

function parseCountValue(value: string | null): number {
  const parsed = Number.parseInt(value ?? '', 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
}

function parseCountHeader(response: Response, ...names: string[]): number {
  return parseCountValue(firstHeader(response, ...names))
}

const PATCHED_COUNT_HEADERS = ['X-Workbench-Office-Patched-Count', 'X-Workbench-Patched-Count'] as const
const SHA256_HEX = /^[0-9a-f]{64}$/

function parseRevisionHeader(response: Response): number | undefined {
  const parsed = Number.parseInt(response.headers.get('X-Workbench-Case-Revision') ?? '', 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

function normalizeArtifactExt(value: string | null | undefined): ExportArtifactExt | '' {
  const cleaned = (value ?? '').trim().toLowerCase().replace(/^\./, '')
  return (EXPORT_ARTIFACT_EXTS as readonly string[]).includes(cleaned) ? (cleaned as ExportArtifactExt) : ''
}

function filenameExt(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1) : ''
}

/** Content-Disposition から保存名を取り出す（RFC 5987 の filename* を優先） */
function parseContentDispositionFilename(header: string | null): string {
  if (!header) return ''
  const encoded = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header)?.[1]?.trim().replace(/^"|"$/g, '')
  if (encoded) {
    try {
      return decodeURIComponent(encoded)
    } catch {
      // 不正なパーセントエンコードは plain の filename へフォールバックする
    }
  }
  const plain = /filename\s*=\s*(?:"([^"]*)"|([^;]+))/i.exec(header)
  return (plain?.[1] ?? plain?.[2] ?? '').trim()
}

const UNSAFE_FILENAME_CHARS = '<>:"|?*'

/** サーバー指定の保存名をパス要素・制御文字なしの単一ファイル名へ整え、拡張子を許可リストの形式へ揃える */
function safeDownloadFilename(raw: string | undefined, ext: ExportArtifactExt): string {
  const base = (raw ?? '').split(/[\\/]/).pop() ?? ''
  const cleaned = Array.from(base)
    .map((ch) => {
      const code = ch.charCodeAt(0)
      return code < 0x20 || code === 0x7f || UNSAFE_FILENAME_CHARS.includes(ch) ? '_' : ch
    })
    .join('')
    .replace(/^[.\s]+/, '')
    .trim()
  if (!cleaned) return ''
  const currentExt = filenameExt(cleaned)
  if (currentExt.toLowerCase() === ext) return cleaned
  const stem = currentExt ? cleaned.slice(0, -(currentExt.length + 1)) : cleaned
  return stem ? `${stem}.${ext}` : ''
}

/**
 * 監査用エクスポートをダウンロードする。
 * expectedRevision を渡すと、画面で閲覧中のリビジョンと異なる場合にサーバーが 409 で拒否する（B8: リビジョン固定出力）。
 * 承認済み案件の format='original' は承認確定時に不変保存した提出版（Office またはテキスト原稿）がそのまま返る。
 */
export async function downloadWorkbenchExport(
  caseId: string,
  format: ExportFormat,
  expectedRevision?: number,
  options?: { sourceBinaryExt?: string; approvedArtifactFilename?: string; shouldCommit?: () => boolean },
): Promise<ExportDownloadResult | null> {
  const { headers, needsSignIn } = await buildAuthHeadersWithStatus()
  const response = await fetch(buildWorkbenchExportUrl(caseId, format, expectedRevision), {
    credentials: 'same-origin',
    headers,
  })
  if (!response.ok) {
    throw await buildApiError(response, needsSignIn)
  }

  let filename = `review-${caseId}.${format}`
  let result: ExportDownloadResult | null = null
  if (format === 'original') {
    const isApprovedArtifact =
      response.headers.get('X-Workbench-Approved-Artifact')?.trim().toLowerCase() === 'true' ||
      response.headers.get('X-Workbench-Artifact-Source')?.trim() === 'approved_immutable'
    const rawSha = firstHeader(response, 'X-Workbench-Artifact-Sha256', 'X-Workbench-Approved-Artifact-Sha256')
    const artifactSha256 = (rawSha ?? '').trim().toLowerCase()
    const serverFilename = parseContentDispositionFilename(response.headers.get('Content-Disposition'))
    // 'original' は拡張子ではないため、実際に出力された形式（Office / 承認済みテキスト原稿）を拡張子に使う
    const preservedFormat =
      normalizeArtifactExt(response.headers.get('X-Workbench-Preserved-Format')) ||
      normalizeArtifactExt(filenameExt(serverFilename)) ||
      (isApprovedArtifact ? normalizeArtifactExt(filenameExt(options?.approvedArtifactFilename ?? '')) : '') ||
      normalizeArtifactExt(options?.sourceBinaryExt)
    const approvedFilename =
      isApprovedArtifact && preservedFormat
        ? safeDownloadFilename(serverFilename, preservedFormat) ||
          safeDownloadFilename(options?.approvedArtifactFilename, preservedFormat)
        : ''
    filename = approvedFilename || `${isApprovedArtifact ? 'approved' : 'patched'}-review-${caseId}.${preservedFormat || 'bin'}`
    result = {
      patchedCount: parseCountHeader(response, ...PATCHED_COUNT_HEADERS),
      conflictedCount: parseCountHeader(response, 'X-Workbench-Conflicted-Count'),
      skippedFormulaCount: parseCountHeader(response, 'X-Workbench-Skipped-Formula-Count'),
      unmappedCount: parseCountHeader(response, 'X-Workbench-Unmapped-Count'),
      appendedNotes: parseCountHeader(response, 'X-Workbench-Appended-Notes'),
      preservedFormat,
      filename,
      patchCountsReported: firstHeader(response, ...PATCHED_COUNT_HEADERS) !== null,
      caseRevision: parseRevisionHeader(response),
      isApprovedArtifact,
      artifactSha256: SHA256_HEX.test(artifactSha256) ? artifactSha256 : undefined,
    }
  } else if (format === 'docx_redline') {
    // 'docx_redline' は拡張子ではないため、Word 変更履歴として .docx で保存する
    filename = `redline-review-${caseId}.docx`
    result = {
      patchedCount: parseCountHeader(response, ...PATCHED_COUNT_HEADERS),
      conflictedCount: parseCountHeader(response, 'X-Workbench-Conflicted-Count'),
      skippedFormulaCount: 0,
      unmappedCount: parseCountHeader(response, 'X-Workbench-Unmapped-Count'),
      appendedNotes: 0,
      preservedFormat: 'docx',
      filename,
      patchCountsReported: firstHeader(response, ...PATCHED_COUNT_HEADERS) !== null,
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
