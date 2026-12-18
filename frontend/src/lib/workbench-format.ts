import { sanitizeHttpUrl } from './safe-url'
import type { ConfidenceLevel, DetectionTier, MasterCellCitation, ReviewFinding } from './workbench-client'

const CONFIDENCE_LEVELS: ReadonlySet<string> = new Set<ConfidenceLevel>(['high', 'medium', 'low'])

/** 検出層。detection_tier を返さない旧ペイロードは決定的ルール（確定）として扱う */
export function findingTier(finding: Pick<ReviewFinding, 'detection_tier'>): DetectionTier {
  const tier = finding.detection_tier
  return tier === 'master_data' || tier === 'llm_candidate' ? tier : 'deterministic'
}

export function isLlmCandidate(finding: Pick<ReviewFinding, 'detection_tier'>): boolean {
  return findingTier(finding) === 'llm_candidate'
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
