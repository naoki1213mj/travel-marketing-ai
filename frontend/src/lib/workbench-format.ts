import { sanitizeHttpUrl } from './safe-url'
import type {
  ConfidenceLevel,
  DecisionBucket,
  DetectionTier,
  MasterCellCitation,
  ReviewFinding,
} from './workbench-client'

const CONFIDENCE_LEVELS: ReadonlySet<string> = new Set<ConfidenceLevel>(['high', 'medium', 'low'])
const DECISION_BUCKETS: ReadonlySet<string> = new Set<DecisionBucket>(['block_publish', 'needs_review', 'reference'])
// サーバーの BLOCKING_MASTER_RULES と同じ（正本台帳との決定的な不一致。重大度 high なら公開阻止）
const BLOCKING_MASTER_RULES: ReadonlySet<string> = new Set([
  'MASTER-PRICE-MISMATCH',
  'MASTER-SOLD-OUT-BAIT',
  'MASTER-WALK-MISMATCH',
  'MASTER-AREA-MISMATCH',
  'MASTER-ATTR-MISMATCH',
  'MASTER-DATE-STALE',
])

/** 検出層。detection_tier を返さない旧ペイロードは決定的ルール（確定）として扱う */
export function findingTier(finding: Pick<ReviewFinding, 'detection_tier'>): DetectionTier {
  const tier = finding.detection_tier
  return tier === 'master_data' || tier === 'llm_candidate' ? tier : 'deterministic'
}

export function isLlmCandidate(finding: Pick<ReviewFinding, 'detection_tier'>): boolean {
  return findingTier(finding) === 'llm_candidate'
}

/** Work IQ（会議・メールの合意 / 添付会議メモ）と正本台帳の矛盾による公開保留の指摘か */
export function isWorkIqConflict(finding: Pick<ReviewFinding, 'rule_id'>): boolean {
  return (finding.rule_id ?? '').startsWith('WORKIQ-')
}

/**
 * 意思決定バケット（公開阻止 / 要確認 / 参考）。却下済みは常に「参考」とし、それ以外はサーバーが返した値を優先する。
 * 返さない旧サーバーではサーバーの classify_decision_bucket と同じ規則で導出する。
 */
export function findingDecisionBucket(
  finding: Pick<ReviewFinding, 'decision_bucket' | 'rule_id' | 'severity' | 'detection_tier' | 'decision'>,
): DecisionBucket {
  // 却下済み（レビュアーが確認済み）は常に「参考」（サーバーの classify_decision_bucket と同じ。古いバケット値を残さない）
  if (finding.decision === 'rejected') return 'reference'
  if (typeof finding.decision_bucket === 'string' && DECISION_BUCKETS.has(finding.decision_bucket)) {
    return finding.decision_bucket
  }
  const ruleId = finding.rule_id ?? ''
  const tier = finding.detection_tier ?? 'deterministic'
  if (ruleId.startsWith('WORKIQ-') || ruleId.startsWith('LLM-') || tier === 'llm_candidate') return 'needs_review'
  if (ruleId === 'BYOD-MANUAL-CHECK') return 'needs_review'
  if (finding.severity === 'high' && (BLOCKING_MASTER_RULES.has(ruleId) || tier === 'deterministic' || tier === 'master_data')) {
    return 'block_publish'
  }
  if (finding.severity === 'low') return 'reference'
  return 'needs_review'
}

const DECISION_BUCKET_RANK: Record<DecisionBucket, number> = { block_publish: 0, needs_review: 1, reference: 2 }

/**
 * 表示順を「公開阻止 → 要確認 → 参考（却下済みを含む）」へ並べ直す。同じバケット内はサーバーの並び順を保ち、
 * finding_id は振り直さない（却下・取り消しの直後も ID と赤入れ・承認記録の対応がずれない）
 */
export function sortFindingsByDecisionBucket<
  T extends Pick<ReviewFinding, 'decision_bucket' | 'rule_id' | 'severity' | 'detection_tier' | 'decision'>,
>(findings: readonly T[]): T[] {
  return findings
    .map((finding, index) => ({ finding, index, rank: DECISION_BUCKET_RANK[findingDecisionBucket(finding)] }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map((entry) => entry.finding)
}

/** LLM 候補の確度。想定外の値は表示しない */
export function findingConfidence(finding: Pick<ReviewFinding, 'detection_tier' | 'confidence'>): ConfidenceLevel | null {
  if (!isLlmCandidate(finding)) return null
  const level = finding.confidence
  return typeof level === 'string' && CONFIDENCE_LEVELS.has(level) ? level : null
}

/** 正本セルの所在（例: 物件台帳.xlsx / Sheet1!E4） */
export function formatMasterCellRef(citation: MasterCellCitation): string {
  const sheet = (citation.sheet_name ?? '').trim()
  const cell = (citation.cell_ref ?? '').trim()
  const location = sheet && cell ? `${sheet}!${cell}` : sheet || cell
  return [(citation.filename ?? '').trim(), location].filter(Boolean).join(' / ')
}

/**
 * {name} 形式の差し込みを 1 回で置換する。
 * 利用者由来の値（氏名・コメント・セル値）に含まれる `$&` や `{x}` を置換パターンとして解釈しない。
 */
export function fillTemplate(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (match, key: string) =>
    Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : match,
  )
}

/** ISO 8601 の日時を「YYYY-MM-DD HH:MM」に短縮する（タイムゾーン変換はしない） */
export function shortDateTime(iso: string | null | undefined): string {
  return (iso ?? '').replace('T', ' ').slice(0, 16)
}

/** 承認者ポータルの共有 URL を絶対 URL に解決し、http(s) 以外（javascript: 等）は表示もリンク化もしない */
export function resolvePortalUrl(raw: string | null | undefined, origin: string): string | null {
  const value = (raw ?? '').trim()
  if (!value) return null
  try {
    return sanitizeHttpUrl(new URL(value, origin).toString()) ?? null
  } catch {
    return null
  }
}
