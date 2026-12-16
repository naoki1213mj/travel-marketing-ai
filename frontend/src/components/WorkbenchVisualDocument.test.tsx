import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ReviewFinding } from '../lib/workbench-client'
import { WorkbenchVisualDocument } from './WorkbenchVisualDocument'

const t = (key: string) => key

function finding(overrides: Partial<ReviewFinding> & Pick<ReviewFinding, 'finding_id'>): ReviewFinding {
  return {
    rule_id: 'NG-001',
    category: '禁止表現',
    severity: 'high',
    title: '断定表現',
    location: 'L1',
    line_number: 1,
    match_start: null,
    match_end: null,
    original_excerpt: '',
    issue: '',
    evidence_source: 'pack_rule',
    evidence_citation: '広告規程 第3条',
    evidence_state: 'deterministic',
    requires_evidence: false,
    suggested_replacement: null,
    suggested_guidance: '',
    decision: 'pending',
    custom_replacement: null,
    delete_match: false,
    reviewer_comment: '',
    decided_at: null,
    ...overrides,
  }
}

const SLIDE_DOCUMENT = [
  '## [スライド 1]',
  '春の沖縄キャンペーン',
  '業界最安値のツアーをご用意しました',
  '',
  '## [スライド 2]',
  ' | 大人 | 子供',
  '基本 | 50,000円 | 30,000円',
  '',
  '## [シート: 料金表]',
  'プラン | 価格',
  '絶対お得 | 9,800円',
].join('\n')

const ACCEPTED = finding({
  finding_id: 'REV-001',
  line_number: 3,
  match_start: 2,
  match_end: 5,
  original_excerpt: '最安値',
  suggested_replacement: 'お手頃価格',
  custom_replacement: 'お手頃価格',
  decision: 'accepted',
})

const PENDING_IN_TABLE = finding({
  finding_id: 'REV-002',
  severity: 'medium',
  title: '価格表示の根拠',
  line_number: 7,
  match_start: 5,
  match_end: 12,
  original_excerpt: '50,000円',
})

const REJECTED_IN_SHEET = finding({
  finding_id: 'REV-003',
  line_number: 11,
  match_start: 0,
  match_end: 2,
  original_excerpt: '絶対',
  decision: 'rejected',
})

describe('WorkbenchVisualDocument', () => {
  it('groups slides into cards and pipe rows into tables while keeping every 1-based line id', () => {
    const { container } = render(
      <WorkbenchVisualDocument
        originalDocument={SLIDE_DOCUMENT}
        sourceFilename="campaign.pptx"
        findings={[]}
        selectedFindingId={null}
        onSelectFinding={vi.fn()}
        t={t}
      />,
    )

    const slide1 = screen.getByRole('article', { name: 'Slide 1' })
    const slide2 = screen.getByRole('article', { name: 'Slide 2' })
    expect(slide1).toHaveAttribute('data-block-kind', 'slide')
    expect(within(slide1).getByText('業界最安値のツアーをご用意しました')).toBeInTheDocument()
    expect(within(slide1).queryByText('大人')).not.toBeInTheDocument()

    const slideTable = within(slide2).getByRole('table')
    const headerRow = container.querySelector('#wb-visual-line-6') as HTMLElement
    expect(slideTable).toContainElement(headerRow)
    expect(within(headerRow).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['', '大人', '子供'])
    const priceRow = container.querySelector('#wb-visual-line-7') as HTMLElement
    expect(priceRow.tagName).toBe('TR')
    expect(slideTable).toContainElement(priceRow)
    expect(within(priceRow).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['基本', '50,000円', '30,000円'])

    const sheet = screen.getByRole('article', { name: 'シート: 料金表' })
    expect(within(sheet).getByRole('table')).toContainElement(container.querySelector('#wb-visual-line-11') as HTMLElement)

    const lineCount = SLIDE_DOCUMENT.split('\n').length
    for (let lineNo = 1; lineNo <= lineCount; lineNo += 1) {
      expect(container.querySelector(`#wb-visual-line-${lineNo}`)).not.toBeNull()
    }
    expect(screen.getByText('赤取消線=削除・置換前')).toBeInTheDocument()
    expect(screen.getByText('緑ハイライト=採用後の修正')).toBeInTheDocument()
    expect(screen.getByText('下線=未対応（クリックで選択）')).toBeInTheDocument()
  })

  it('renders accepted redlines with del/ins, pending highlights that select, and rejected chips', () => {
    const onSelectFinding = vi.fn()
    const { container } = render(
      <WorkbenchVisualDocument
        originalDocument={SLIDE_DOCUMENT}
        findings={[ACCEPTED, PENDING_IN_TABLE, REJECTED_IN_SHEET]}
        selectedFindingId={null}
        onSelectFinding={onSelectFinding}
        t={t}
      />,
    )

    const acceptedLine = container.querySelector('#wb-visual-line-3') as HTMLElement
    expect(acceptedLine.querySelector('del')).toHaveTextContent('最安値')
    expect(acceptedLine.querySelector('ins')).toHaveTextContent('お手頃価格')
    expect(acceptedLine.textContent).toContain('業界最安値お手頃価格')
    expect(acceptedLine.textContent).toContain('のツアーをご用意しました')

    const pending = screen.getByRole('button', { name: /50,000円\s*REV-002/ })
    expect(pending.closest('td')).toHaveTextContent('50,000円')
    fireEvent.click(pending)
    expect(onSelectFinding).toHaveBeenCalledWith(PENDING_IN_TABLE)

    const rejectedRow = container.querySelector('#wb-visual-line-11') as HTMLElement
    expect(within(rejectedRow).getByText('却下済')).toBeInTheDocument()
    expect(rejectedRow.querySelector('del')).toBeNull()
  })

  it('shows inline quick accept / reject for the selected finding and disables it while mutating', () => {
    const onQuickDecision = vi.fn()
    const { rerender } = render(
      <WorkbenchVisualDocument
        originalDocument={SLIDE_DOCUMENT}
        findings={[ACCEPTED, PENDING_IN_TABLE]}
        selectedFindingId="REV-002"
        onSelectFinding={vi.fn()}
        onQuickDecision={onQuickDecision}
        t={t}
      />,
    )

    const strip = screen.getByRole('group', { name: /REV-002/ })
    fireEvent.click(within(strip).getByRole('button', { name: '採用' }))
    fireEvent.click(within(strip).getByRole('button', { name: '却下' }))
    expect(onQuickDecision).toHaveBeenNthCalledWith(1, PENDING_IN_TABLE, 'accepted', false)
    expect(onQuickDecision).toHaveBeenNthCalledWith(2, PENDING_IN_TABLE, 'rejected', false)
    expect(screen.getAllByRole('group')).toHaveLength(1)

    rerender(
      <WorkbenchVisualDocument
        originalDocument={SLIDE_DOCUMENT}
        findings={[ACCEPTED, PENDING_IN_TABLE]}
        selectedFindingId="REV-002"
        onSelectFinding={vi.fn()}
        onQuickDecision={onQuickDecision}
        mutating
        t={t}
      />,
    )
    const busyStrip = screen.getByRole('group', { name: /REV-002/ })
    expect(within(busyStrip).getByRole('button', { name: '採用' })).toBeDisabled()
    expect(within(busyStrip).getByRole('button', { name: '却下' })).toBeDisabled()
  })

  it('maps Python code-point offsets past emoji and never duplicates text for overlapping or unanchored findings', () => {
    const doc = '# 🎉 特別企画\n🎉 最安値 保証'
    const emojiFinding = finding({
      finding_id: 'REV-010',
      line_number: 2,
      match_start: 2,
      match_end: 5,
      original_excerpt: '最安値',
      suggested_replacement: '納得価格',
      decision: 'accepted',
    })
    const overlapping = finding({
      finding_id: 'REV-011',
      line_number: 2,
      match_start: 3,
      match_end: 8,
      original_excerpt: '安値 保証',
    })
    const earlierPending = finding({
      finding_id: 'REV-013',
      line_number: 2,
      match_start: 1,
      match_end: 4,
      original_excerpt: ' 最安',
    })
    const mismatched = finding({
      finding_id: 'REV-012',
      line_number: 2,
      match_start: 0,
      match_end: 1,
      original_excerpt: '存在しない',
    })
    const { container } = render(
      <WorkbenchVisualDocument
        originalDocument={doc}
        findings={[earlierPending, emojiFinding, overlapping, mismatched]}
        selectedFindingId={null}
        onSelectFinding={vi.fn()}
        t={t}
      />,
    )

    expect(screen.getByRole('heading', { name: '🎉 特別企画' })).toBeInTheDocument()
    const line = container.querySelector('#wb-visual-line-2') as HTMLElement
    expect(line.querySelector('del')).toHaveTextContent('最安値')
    expect(line.querySelector('ins')).toHaveTextContent('納得価格')
    expect(line.textContent?.match(/最安値/g)).toHaveLength(1)
    expect(line.querySelector('[data-finding-id="REV-011"]')).toHaveTextContent('REV-011')
    expect(line.querySelector('[data-finding-id="REV-011"] del')).toBeNull()
    expect(line.querySelector('[data-finding-id="REV-012"]')).toHaveTextContent('REV-012')
    // 採用済みは backend の適用順で優先し、先に始まる未対応の重なりは行末チップへ回す
    expect(line.querySelector('[data-finding-id="REV-013"]')).not.toHaveTextContent('最安')
  })

  it('splits lines exactly like Python splitlines() (U+2028, CRLF, no trailing blank) with emoji offsets and overlaps', () => {
    // splitlines() → ['見出し', '🚀 業界最安値 🚀 絶対安心', '末尾の行']（U+2028 も行境界、末尾の改行は空行を作らない）
    const doc = '見出し\u2028🚀 業界最安値 🚀 絶対安心\r\n末尾の行\n'
    const accepted = finding({
      finding_id: 'REV-020',
      line_number: 2,
      match_start: 4,
      match_end: 7,
      original_excerpt: '最安値',
      custom_replacement: 'お手頃価格',
      decision: 'accepted',
    })
    const overlapping = finding({
      finding_id: 'REV-021',
      severity: 'medium',
      line_number: 2,
      match_start: 2,
      match_end: 6,
      original_excerpt: '業界最安',
    })
    const afterSecondEmoji = finding({
      finding_id: 'REV-022',
      line_number: 2,
      match_start: 10,
      match_end: 12,
      original_excerpt: '絶対',
    })
    const lastLine = finding({
      finding_id: 'REV-023',
      severity: 'low',
      line_number: 3,
      match_start: 0,
      match_end: 2,
      original_excerpt: '末尾',
    })
    const { container } = render(
      <WorkbenchVisualDocument
        originalDocument={doc}
        findings={[accepted, overlapping, afterSecondEmoji, lastLine]}
        selectedFindingId={null}
        onSelectFinding={vi.fn()}
        t={t}
      />,
    )

    expect(container.querySelector('#wb-visual-line-1')).toHaveTextContent(/^1見出し$/)
    expect(container.querySelector('#wb-visual-line-4')).toBeNull()
    expect(screen.queryByText(/行に紐付かない指摘/)).not.toBeInTheDocument()

    const line = container.querySelector('#wb-visual-line-2') as HTMLElement
    expect(line.textContent).not.toContain('\u2028')
    expect(line.querySelector('del')).toHaveTextContent('最安値')
    expect(line.querySelector('ins')).toHaveTextContent('お手頃価格')
    expect(line.textContent?.match(/最安/g)).toHaveLength(1)
    // 採用済みと重なる未対応指摘は本文を二重表示せず行末チップにする
    expect(line.querySelector('[data-finding-id="REV-021"]')).toHaveTextContent(/^REV-021/)
    // 2 つ目の絵文字の後ろでもコードポイント→UTF-16 変換で正しい位置に赤線を引く
    expect(line.querySelector('[data-finding-id="REV-022"]')).toHaveTextContent(/^絶対REV-022$/)

    const third = container.querySelector('#wb-visual-line-3') as HTMLElement
    expect(third.textContent).not.toContain('\r')
    expect(third.querySelector('[data-finding-id="REV-023"]')).toHaveTextContent(/^末尾REV-023$/)
  })

  it('previews the exact drafted replacement and never turns an accepted deletion into a replacement by quick accept', () => {
    const pending = finding({
      finding_id: 'REV-030',
      line_number: 3,
      match_start: 2,
      match_end: 5,
      original_excerpt: '最安値',
      suggested_replacement: 'お手頃価格',
    })
    const deleted = finding({
      finding_id: 'REV-031',
      line_number: 2,
      match_start: 0,
      match_end: 2,
      original_excerpt: '春の',
      suggested_replacement: '初夏の',
      custom_replacement: '',
      delete_match: true,
      decision: 'accepted',
    })
    const onQuickDecision = vi.fn()
    const renderDoc = (selected: string, drafts: Record<string, string>) => (
      <WorkbenchVisualDocument
        originalDocument={SLIDE_DOCUMENT}
        findings={[pending, deleted]}
        selectedFindingId={selected}
        onSelectFinding={vi.fn()}
        onQuickDecision={onQuickDecision}
        draftReplacements={drafts}
        t={t}
      />
    )
    const { rerender } = render(renderDoc('REV-030', { 'REV-030': '納得の価格', 'REV-031': '' }))

    const pendingStrip = screen.getByRole('group', { name: /REV-030/ })
    expect(pendingStrip).toHaveTextContent('→ 納得の価格')
    expect(pendingStrip).not.toHaveTextContent('お手頃価格')

    rerender(renderDoc('REV-031', { 'REV-030': '納得の価格', 'REV-031': '' }))
    const deletedStrip = screen.getByRole('group', { name: /REV-031/ })
    expect(within(deletedStrip).getByText('削除適用済み')).toBeInTheDocument()
    expect(deletedStrip).not.toHaveTextContent('初夏の')
    const acceptButton = within(deletedStrip).getByRole('button', { name: '採用' })
    expect(acceptButton).toBeDisabled()
    expect(acceptButton).toHaveAttribute('aria-pressed', 'true')

    // 別の置換案を下書きした場合だけ、その置換案で採用し直せる
    rerender(renderDoc('REV-031', { 'REV-030': '納得の価格', 'REV-031': '初夏限定の' }))
    const redraftedStrip = screen.getByRole('group', { name: /REV-031/ })
    expect(redraftedStrip).toHaveTextContent('→ 初夏限定の')
    fireEvent.click(within(redraftedStrip).getByRole('button', { name: '採用' }))
    expect(onQuickDecision).toHaveBeenCalledWith(deleted, 'accepted', false)
  })
})
