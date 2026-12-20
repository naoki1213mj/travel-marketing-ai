import { afterEach, describe, expect, it, vi } from 'vitest'
import { translations } from './i18n'
import type { ReviewFinding } from './workbench-client'
import { copyTextToClipboard, formatFindingForCopy, formatReviewSummaryForCopy, legacyCopy } from './workbench-copy'

const tJa = (key: string) => translations.ja[key] ?? key
const tEn = (key: string) => translations.en[key] ?? key

const baseFinding: ReviewFinding = {
  finding_id: 'REV-001',
  rule_id: 'MASTER-PRICE-MISMATCH',
  category: 'マスター照合',
  severity: 'high',
  title: '販売価格がマスターと不一致',
  location: 'L12',
  line_number: 12,
  original_excerpt: '4,980万円',
  issue: 'マスターの販売価格と\n異なります。',
  evidence_source: 'master_data',
  evidence_citation: '不動産公正競争規約 第8条',
  evidence_state: 'deterministic',
  requires_evidence: false,
  suggested_replacement: '5,280万円',
  suggested_guidance: 'マスターの価格へ修正してください。',
  decision: 'pending',
  custom_replacement: null,
  reviewer_comment: '',
  decided_at: null,
  detection_tier: 'master_data',
  decision_bucket: 'block_publish',
  master_citation: {
    filename: '物件一覧.xlsx',
    sheet_name: '住戸価格',
    cell_ref: 'F2',
    record_key: '301',
    field_name: '販売価格',
    expected_value: '5,280万円',
    observed_value: '4,980万円',
  },
}

const finding = (overrides: Partial<ReviewFinding>): ReviewFinding => ({ ...baseFinding, ...overrides })

describe('formatFindingForCopy', () => {
  it('formats one finding as readable plain text with bucket, location, fix, master comparison and citation', () => {
    expect(formatFindingForCopy(baseFinding, tJa)).toBe(
      [
        '【公開不可】 L12 販売価格がマスターと不一致（REV-001）',
        '指摘：マスターの販売価格と 異なります。',
        '修正案：「4,980万円」→「5,280万円」',
        'マスター照合：マスター「5,280万円」／資料「4,980万円」（物件一覧.xlsx / 住戸価格!F2）',
        '根拠：不動産公正競争規約 第8条',
      ].join('\n'),
    )
  })

  it('uses the edited replacement, shows deletions and decisions, and falls back to guidance when there is no fix', () => {
    const edited = formatFindingForCopy(finding({ decision: 'accepted', custom_replacement: '5,280万円（税込）' }), tJa)
    expect(edited).toContain('修正案：「4,980万円」→「5,280万円（税込）」')
    expect(edited).toContain('採否：採用')

    const deleted = formatFindingForCopy(finding({ decision: 'accepted', delete_match: true }), tJa)
    expect(deleted).toContain('修正案：該当箇所を削除')
    expect(deleted).toContain('採否：該当を削除')

    const guidanceOnly = formatFindingForCopy(
      finding({ suggested_replacement: null, master_citation: null, decision_bucket: 'needs_review', severity: 'medium' }),
      tJa,
    )
    expect(guidanceOnly).toContain('【要確認】')
    expect(guidanceOnly).toContain('対応：マスターの価格へ修正してください。')
    expect(guidanceOnly).not.toContain('修正案')
    expect(guidanceOnly).not.toContain('マスター照合')
  })

  it('switches punctuation and labels with the locale', () => {
    const text = formatFindingForCopy(baseFinding, tEn)
    expect(text.split('\n')[0]).toBe('[Do not publish] L12 販売価格がマスターと不一致 (REV-001)')
    expect(text).toContain('Fix: "4,980万円" → "5,280万円"')
    expect(text).toContain('Master check: Master "5,280万円" / Draft "4,980万円" (物件一覧.xlsx / 住戸価格!F2)')
  })

  it('never leaks raw translation keys when a locale misses the copy templates', () => {
    const text = formatFindingForCopy(baseFinding, (key) => key)
    expect(text).not.toMatch(/workbench\./)
    expect(text.split('\n')[0]).toBe('【公開不可】 L12 販売価格がマスターと不一致（REV-001）')
  })
})

describe('formatReviewSummaryForCopy', () => {
  const reviewCase = {
    title: '2027年春 販売図面',
    revision: 3,
    findings: [
      finding({ finding_id: 'REV-003', decision_bucket: 'reference', severity: 'low', title: '表記ゆれ', location: 'L30' }),
      finding({ finding_id: 'REV-002', decision_bucket: 'needs_review', severity: 'medium', title: '会議合意と不一致', location: 'L20' }),
      baseFinding,
      finding({ finding_id: 'REV-004', decision: 'rejected', title: '却下した指摘', location: 'L40' }),
    ],
  }

  it('summarizes counts and lists actionable findings in decision order without rejected ones', () => {
    const text = formatReviewSummaryForCopy(reviewCase, reviewCase.findings, tJa)
    const lines = text.split('\n')
    expect(lines[0]).toBe('審査結果：2027年春 販売図面（第 3 版）')
    // 却下済みは「参考」バケットに数える
    expect(lines[1]).toBe('指摘 4 件（公開不可 1 件 / 要確認 1 件 / 参考 2 件）・採用 0 件・未対応 3 件')
    expect(lines[3]).toBe('対応が必要な指摘')
    expect(lines.filter((line) => /^\d+\. /.test(line))).toEqual([
      '1. 【公開不可】 L12 販売価格がマスターと不一致（REV-001）',
      '2. 【要確認】 L20 会議合意と不一致（REV-002）',
      '3. 【参考】 L30 表記ゆれ（REV-003）',
    ])
    expect(text).toContain('   修正案：「4,980万円」→「5,280万円」')
    expect(text).not.toContain('REV-004')
    expect(text).not.toMatch(/[{}]|workbench\./)
  })

  it('limits the list, mentions the rest, and reports when nothing needs action', () => {
    const limited = formatReviewSummaryForCopy(reviewCase, reviewCase.findings, tJa, { limit: 1 })
    expect(limited).toContain('1. 【公開不可】')
    expect(limited).not.toContain('2. ')
    expect(limited.split('\n').at(-1)).toBe('ほか 2 件')

    // 「対応が必要な指摘はありません」は案件全体で対応が必要な指摘が 0 件のときだけ
    const rejectedOnly = { ...reviewCase, title: '', findings: [reviewCase.findings[3]] }
    const none = formatReviewSummaryForCopy(rejectedOnly, rejectedOnly.findings, tJa)
    expect(none.split('\n')[0]).toBe('審査結果：無題の案件（第 3 版）')
    expect(none.split('\n').at(-1)).toBe('対応が必要な指摘はありません。')
  })

  it('marks a filtered copy and never reports "nothing needs action" when the filter hides the open findings (B4)', () => {
    const openCase = { ...reviewCase, findings: reviewCase.findings.slice(0, 3) }
    const text = formatReviewSummaryForCopy(openCase, [], tJa, { filtered: true })
    const lines = text.split('\n')
    expect(lines[0]).toBe('審査結果：2027年春 販売図面（第 3 版） ［絞り込み表示：0 / 3 件］')
    expect(lines[1]).toBe('指摘 3 件（公開不可 1 件 / 要確認 1 件 / 参考 1 件）・採用 0 件・未対応 3 件')
    expect(lines.at(-1)).toBe(
      '現在の絞り込み条件に該当する指摘はありません（案件全体では対応が必要な指摘が 3 件あります）。',
    )
    expect(text).not.toContain('対応が必要な指摘はありません')

    // 絞り込みで一部だけを表示しているときも見出しで明示する（filtered を渡し忘れても一部だけなら絞り込みとみなす）
    const partial = formatReviewSummaryForCopy(openCase, [openCase.findings[1]], tJa)
    expect(partial.split('\n')[0]).toBe('審査結果：2027年春 販売図面（第 3 版） ［絞り込み表示：1 / 3 件］')
    expect(partial).toContain('1. 【要確認】 L20 会議合意と不一致（REV-002）')

    // 絞り込み条件がすべてに一致していても、絞り込み中であることは伝える。英語でも同じ
    expect(formatReviewSummaryForCopy(openCase, openCase.findings, tJa, { filtered: true }).split('\n')[0]).toBe(
      '審査結果：2027年春 販売図面（第 3 版） ［絞り込み表示：3 / 3 件］',
    )
    const english = formatReviewSummaryForCopy(openCase, [], tEn, { filtered: true })
    expect(english.split('\n')[0]).toContain('[Filtered view: 0 of 3]')
    expect(english.split('\n').at(-1)).toBe(
      'No findings match the current filter (3 findings in the whole case still need action).',
    )
    expect(english).not.toContain('No findings need action.')
    // 未登録の言語でもキー名を混ぜない
    expect(formatReviewSummaryForCopy(openCase, [], (key) => key, { filtered: true })).not.toMatch(/workbench\.|[{}]/)
  })
})

describe('copyTextToClipboard', () => {
  const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')
  const originalExecCommand = Object.getOwnPropertyDescriptor(document, 'execCommand')

  const setClipboard = (writeText: ((text: string) => Promise<void>) | undefined) => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: writeText ? { writeText } : undefined,
    })
  }
  const setExecCommand = (impl: ((command: string) => boolean) | undefined) => {
    Object.defineProperty(document, 'execCommand', { configurable: true, writable: true, value: impl })
  }

  afterEach(() => {
    if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard)
    else Reflect.deleteProperty(navigator, 'clipboard')
    if (originalExecCommand) Object.defineProperty(document, 'execCommand', originalExecCommand)
    else Reflect.deleteProperty(document, 'execCommand')
    document.body.innerHTML = ''
  })

  it('writes with the Async Clipboard API when available', async () => {
    const writeText = vi.fn(async () => undefined)
    setClipboard(writeText)
    const execCommand = vi.fn(() => true)
    setExecCommand(execCommand)

    await expect(copyTextToClipboard('審査結果')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledWith('審査結果')
    expect(execCommand).not.toHaveBeenCalled()
  })

  it('falls back to execCommand when the clipboard write is rejected, restoring focus and cleaning up', async () => {
    setClipboard(vi.fn(async () => Promise.reject(new DOMException('denied', 'NotAllowedError'))))
    const execCommand = vi.fn((command: string) => command === 'copy')
    setExecCommand(execCommand)
    const trigger = document.createElement('button')
    document.body.append(trigger)
    trigger.focus()

    await expect(copyTextToClipboard('fallback text')).resolves.toBe(true)
    expect(execCommand).toHaveBeenCalledWith('copy')
    expect(document.activeElement).toBe(trigger)
    expect(document.querySelector('textarea')).toBeNull()
  })

  it('reports failure when neither the Clipboard API nor execCommand can copy, and skips empty text', async () => {
    setClipboard(undefined)
    setExecCommand(undefined)
    await expect(copyTextToClipboard('text')).resolves.toBe(false)
    expect(legacyCopy('text')).toBe(false)

    const writeText = vi.fn(async () => undefined)
    setClipboard(writeText)
    await expect(copyTextToClipboard('')).resolves.toBe(false)
    expect(writeText).not.toHaveBeenCalled()
  })
})
