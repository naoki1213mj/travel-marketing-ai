/**
 * 指摘一覧のキーワード検索。全角・半角や大文字・小文字の違いを NFKC 正規化でそろえ、
 * 空白区切りの語をすべて含む指摘だけを残す（AND 検索）。
 */

import type { ReviewFinding } from './workbench-client'

/** 検索用に文字幅・大文字小文字・連続空白をそろえる */
export function normalizeSearchText(value: string | null | undefined): string {
  return (value ?? '').normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').trim()
}

/** 検索語を空白で分割した正規化済みの語の一覧（空なら絞り込まない） */
export function searchTerms(query: string): string[] {
  const normalized = normalizeSearchText(query)
  return normalized ? normalized.split(' ') : []
}

function searchableText(finding: ReviewFinding): string {
  const master = finding.master_citation
  return normalizeSearchText(
    [
      finding.title,
      finding.issue,
      finding.location,
      finding.finding_id,
      finding.rule_id,
      finding.suggested_guidance,
      finding.evidence_citation,
      master?.record_key,
      master?.field_name,
      master?.expected_value,
      master?.observed_value,
    ]
      .filter((part): part is string => typeof part === 'string' && part.trim() !== '')
      .join('\n'),
  )
}

/** 指摘が検索語をすべて含むか（検索語が空なら常に true） */
export function findingMatchesSearch(finding: ReviewFinding, terms: readonly string[]): boolean {
  if (terms.length === 0) return true
  const haystack = searchableText(finding)
  return terms.every((term) => haystack.includes(term))
}
