/**
 * 審査結果をチャット・メールへ貼り付けるためのテキスト整形とクリップボード書き込み。
 * JSON や内部 ID の羅列ではなく、担当者がそのまま読める短い文章にする。
 */

import type { DecisionBucket, ReviewCase, ReviewFinding } from './workbench-client'
import { effectiveReplacement, isAcceptedDeletion } from './workbench-decision'
import { fillTemplate, findingDecisionBucket, formatMasterCellRef, sortFindingsByDecisionBucket } from './workbench-format'

export type Translate = (key: string) => string

const DECISION_BUCKETS: readonly DecisionBucket[] = ['block_publish', 'needs_review', 'reference']
const DEFAULT_SUMMARY_LIMIT = 10
const INDENT = '   '

// i18n.ts に未登録のキーは日本語の既定文言で補う（コピー結果にキー名を混ぜない）
const FALLBACKS: Record<string, string> = {
  'workbench.copy.format.heading': '審査結果：{title}（{revision}）',
  'workbench.copy.format.headline': '{title}（{id}）',
  'workbench.copy.format.with_ref': '{text}（{ref}）',
  'workbench.copy.format.replace': '「{from}」→「{to}」',
  'workbench.copy.format.replace_only': '→「{to}」',
  'workbench.copy.format.overview': '指摘 {total} 件（{buckets}）・採用 {accepted} 件・未対応 {pending} 件',
  'workbench.copy.format.bucket_count': '{label} {n} 件',
  'workbench.copy.format.bucket': '【{label}】',
  'workbench.copy.format.field': '{label}：{value}',
  'workbench.copy.format.top_heading': '対応が必要な指摘',
  'workbench.copy.format.none': '対応が必要な指摘はありません。',
  'workbench.copy.format.filtered_note': '［絞り込み表示：{shown} / {total} 件］',
  'workbench.copy.format.filtered_none':
    '現在の絞り込み条件に該当する指摘はありません（案件全体では対応が必要な指摘が {n} 件あります）。',
  'workbench.copy.format.more': 'ほか {n} 件',
  'workbench.copy.format.issue': '指摘',
  'workbench.copy.format.fix': '修正案',
  'workbench.copy.format.guidance': '対応',
  'workbench.copy.format.master': 'マスター照合',
  'workbench.copy.format.citation': '根拠',
  'workbench.copy.format.decision': '採否',
  'workbench.copy.format.delete': '該当箇所を削除',
  'workbench.master.citation_values': 'マスター「{expected}」／資料「{observed}」',
  'workbench.decision_bucket.block_publish': '公開不可',
  'workbench.decision_bucket.needs_review': '要確認',
  'workbench.decision_bucket.reference': '参考',
  'workbench.decision.accept': '採用',
  'workbench.decision.delete_accept': '該当を削除',
  'workbench.decision.reject': '却下',
  'workbench.count.pending': '未対応',
  'workbench.title.untitled': '無題の案件',
  'workbench.revision_label': '第 {n} 版',
}

function translator(t: Translate) {
  return (key: string): string => {
    const value = t(key)
    return value && value !== key ? value : (FALLBACKS[key] ?? key)
  }
}

/** 改行・連続空白を 1 つの空白へ詰め、貼り付け先で行が崩れないようにする */
function oneLine(value: string | null | undefined): string {
  return (value ?? '').replace(/\s+/g, ' ').trim()
}

function decisionLabel(finding: ReviewFinding, tr: (key: string) => string): string {
  if (finding.decision === 'accepted') {
    return tr(isAcceptedDeletion(finding) ? 'workbench.decision.delete_accept' : 'workbench.decision.accept')
  }
  return tr(finding.decision === 'rejected' ? 'workbench.decision.reject' : 'workbench.count.pending')
}

/** 採用で本文へ入る修正（削除採用は「該当箇所を削除」）。修正案がなければ空 */
function fixText(finding: ReviewFinding, tr: (key: string) => string): string {
  if (isAcceptedDeletion(finding)) return tr('workbench.copy.format.delete')
  const replacement = oneLine(effectiveReplacement(finding.custom_replacement, finding.suggested_replacement))
  if (!replacement) return ''
  const excerpt = oneLine(finding.original_excerpt)
  return excerpt
    ? fillTemplate(tr('workbench.copy.format.replace'), { from: excerpt, to: replacement })
    : fillTemplate(tr('workbench.copy.format.replace_only'), { to: replacement })
}

function findingLines(finding: ReviewFinding, tr: (key: string) => string): { headline: string; details: string[] } {
  const bucket = findingDecisionBucket(finding)
  const field = (labelKey: string, value: string) =>
    fillTemplate(tr('workbench.copy.format.field'), { label: tr(labelKey), value })
  const badge = fillTemplate(tr('workbench.copy.format.bucket'), { label: tr(`workbench.decision_bucket.${bucket}`) })
  const location = oneLine(finding.location)
  const title = fillTemplate(tr('workbench.copy.format.headline'), { title: oneLine(finding.title), id: finding.finding_id })
  const headline = [badge, location, title].filter(Boolean).join(' ')

  const details: string[] = []
  const issue = oneLine(finding.issue)
  if (issue) details.push(field('workbench.copy.format.issue', issue))
  const fix = fixText(finding, tr)
  if (fix) {
    details.push(field('workbench.copy.format.fix', fix))
  } else {
    const guidance = oneLine(finding.suggested_guidance)
    if (guidance) details.push(field('workbench.copy.format.guidance', guidance))
  }
  const master = finding.master_citation
  if (master) {
    const comparison = fillTemplate(tr('workbench.master.citation_values'), {
      expected: oneLine(master.expected_value),
      observed: oneLine(master.observed_value),
    })
    const cell = formatMasterCellRef(master)
    details.push(
      field(
        'workbench.copy.format.master',
        cell ? fillTemplate(tr('workbench.copy.format.with_ref'), { text: comparison, ref: cell }) : comparison,
      ),
    )
  }
  const citation = oneLine(finding.evidence_citation)
  if (citation) details.push(field('workbench.copy.format.citation', citation))
  if (finding.decision !== 'pending') details.push(field('workbench.copy.format.decision', decisionLabel(finding, tr)))
  return { headline, details }
}

/** 1 件の指摘を、意思決定バケット・位置・タイトル・指摘内容・修正案・マスター照合・根拠の順に整形する */
export function formatFindingForCopy(finding: ReviewFinding, t: Translate): string {
  const { headline, details } = findingLines(finding, translator(t))
  return [headline, ...details].join('\n')
}

/**
 * Teams・Slack・メールへそのまま貼れる審査結果の要約。案件名と件数の内訳に続けて、
 * 却下済みを除いた指摘を「公開不可 → 要確認 → 参考」の順に上位 limit 件まで並べる。
 * `findings` は画面で絞り込み・検索中の一覧を渡せる（件数の内訳は案件全体から数える）。絞り込み中（`filtered`、
 * または案件の一部だけを渡したとき）は見出しにその旨と表示件数を添え、該当 0 件を「対応不要」と誤読させない
 */
export function formatReviewSummaryForCopy(
  reviewCase: Pick<ReviewCase, 'title' | 'revision' | 'findings'>,
  findings: readonly ReviewFinding[],
  t: Translate,
  options: { limit?: number; filtered?: boolean } = {},
): string {
  const tr = translator(t)
  const limit = Math.max(1, options.limit ?? DEFAULT_SUMMARY_LIMIT)
  const all = reviewCase.findings ?? []
  const filtered = Boolean(options.filtered) || findings.length < all.length
  const tally: Record<DecisionBucket, number> = { block_publish: 0, needs_review: 0, reference: 0 }
  for (const finding of all) tally[findingDecisionBucket(finding)] += 1
  const buckets = DECISION_BUCKETS.map((bucket) =>
    fillTemplate(tr('workbench.copy.format.bucket_count'), { label: tr(`workbench.decision_bucket.${bucket}`), n: tally[bucket] }),
  ).join(' / ')

  const title = oneLine(reviewCase.title) || tr('workbench.title.untitled')
  const revision = fillTemplate(tr('workbench.revision_label'), { n: reviewCase.revision })
  const heading = fillTemplate(tr('workbench.copy.format.heading'), { title, revision })
  const filteredNote = fillTemplate(tr('workbench.copy.format.filtered_note'), { shown: findings.length, total: all.length })
  const lines = [
    filtered ? `${heading} ${filteredNote}` : heading,
    fillTemplate(tr('workbench.copy.format.overview'), {
      total: all.length,
      buckets,
      accepted: all.filter((f) => f.decision === 'accepted').length,
      pending: all.filter((f) => f.decision === 'pending').length,
    }),
    '',
  ]

  const actionable = sortFindingsByDecisionBucket(findings.filter((f) => f.decision !== 'rejected'))
  if (actionable.length === 0) {
    // 「対応が必要な指摘はありません」は案件全体で本当に 0 件のときだけ。絞り込みで 0 件なら残りの件数を明記する
    const caseActionable = all.filter((f) => f.decision !== 'rejected').length
    lines.push(
      caseActionable === 0
        ? tr('workbench.copy.format.none')
        : fillTemplate(tr('workbench.copy.format.filtered_none'), { n: caseActionable }),
    )
    return lines.join('\n')
  }
  lines.push(tr('workbench.copy.format.top_heading'))
  actionable.slice(0, limit).forEach((finding, index) => {
    const { headline, details } = findingLines(finding, tr)
    lines.push(`${index + 1}. ${headline}`, ...details.map((detail) => `${INDENT}${detail}`))
  })
  if (actionable.length > limit) {
    lines.push(fillTemplate(tr('workbench.copy.format.more'), { n: actionable.length - limit }))
  }
  return lines.join('\n')
}

/**
 * Async Clipboard API が使えない（非セキュアコンテキスト・権限拒否）場合の最終手段。
 * 一時的な textarea を選択して execCommand('copy') を呼び、選択で移ったフォーカスを必ず元へ戻す
 */
export function legacyCopy(text: string): boolean {
  if (typeof document === 'undefined' || typeof document.execCommand !== 'function') return false
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const field = document.createElement('textarea')
  field.value = text
  field.setAttribute('readonly', '')
  field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0'
  document.body.append(field)
  field.select()
  try {
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    field.remove()
    previousFocus?.focus({ preventScroll: true })
  }
}

/** テキストをクリップボードへ書き込み、成否を返す（例外は投げない） */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false
  try {
    if (typeof navigator === 'undefined' || typeof navigator.clipboard?.writeText !== 'function') {
      throw new Error('Clipboard API is unavailable')
    }
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return legacyCopy(text)
  }
}
