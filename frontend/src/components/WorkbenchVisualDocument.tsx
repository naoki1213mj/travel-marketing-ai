import { Check, FileSpreadsheet, FileText, Presentation, Table2, Trash2, X, type LucideIcon } from 'lucide-react'
import { Fragment, useMemo, type ReactNode } from 'react'
import { splitPythonLines } from '../lib/python-lines'
import type { FindingDecision, ReviewFinding, SeverityLevel } from '../lib/workbench-client'
import {
  effectiveReplacement,
  hasReplacementDraftChange,
  isAcceptedDeletion,
  submittedReplacement,
  type DraftReplacements,
} from '../lib/workbench-decision'

export interface WorkbenchVisualDocumentProps {
  originalDocument: string
  sourceFilename?: string
  findings: ReviewFinding[]
  selectedFindingId: string | null
  onSelectFinding: (finding: ReviewFinding) => void
  /** クイック採否。deleteMatch は「削除として採用」を維持する場合だけ true */
  onQuickDecision?: (finding: ReviewFinding, decision: FindingDecision, deleteMatch: boolean) => void
  /** 指摘カードで編集中の置換案。クイック採用のプレビューに実際に送信される置換文字列を表示するために使う */
  draftReplacements?: DraftReplacements
  mutating?: boolean
  t: (key: string) => string
}

type Translate = (key: string, fallback: string) => string

interface DocumentLine {
  lineNo: number
  text: string
}

type MarkerKind = 'slide' | 'page' | 'sheet' | 'table'

interface MarkerLine {
  line: DocumentLine
  kind: MarkerKind
  value: string
  /** マーカー（`## [スライド 1]` 等）が占める先頭文字数。表示時はバッジに置き換える */
  prefixLength: number
}

type BlockItem =
  | { type: 'line'; line: DocumentLine }
  | { type: 'blank'; line: DocumentLine }
  | { type: 'heading'; line: DocumentLine; level: number; prefixLength: number }
  | { type: 'table'; caption: MarkerLine | null; rows: DocumentLine[] }

type BlockKind = 'slide' | 'page' | 'sheet' | 'section'

interface VisualBlock {
  kind: BlockKind
  key: string
  header: MarkerLine | null
  items: BlockItem[]
}

/** 原文行内の UTF-16 文字範囲に確定できた指摘 */
interface AnchoredSpan {
  finding: ReviewFinding
  start: number
  end: number
}

interface LineAnnotations {
  /** 重なりなく本文中にインライン描画する指摘（start 昇順） */
  spans: AnchoredSpan[]
  /** 位置不明・範囲重複のため行末チップとして表示する指摘（本文を二重表示しない） */
  floating: ReviewFinding[]
  all: ReviewFinding[]
}

interface RenderContext {
  annotations: Map<number, LineAnnotations>
  selectedFindingId: string | null
  onSelectFinding: (finding: ReviewFinding) => void
  onQuickDecision?: (finding: ReviewFinding, decision: FindingDecision, deleteMatch: boolean) => void
  draftReplacements?: DraftReplacements
  mutating: boolean
  tr: Translate
}

// 抽出器 (src/workbench.py) が出力する構造マーカー。行全体がマーカーの場合だけ構造として扱い、本文中の言及は誤検出しない
const MARKER_PATTERNS: ReadonlyArray<readonly [MarkerKind, RegExp]> = [
  ['slide', /^[ \t]*(?:#{1,6}[ \t]*)?\[スライド[ \t]*(\d+)\][ \t]*$/],
  ['page', /^[ \t]*(?:#{1,6}[ \t]*)?\[ページ[ \t]*(\d+)\][ \t]*$/],
  ['sheet', /^[ \t]*(?:#{1,6}[ \t]*)?\[シート[ \t]*[:：][ \t]*([^\]]*)\][ \t]*$/],
  ['table', /^[ \t]*(?:#{1,6}[ \t]*)?\[表[ \t]*(\d+)\][ \t]*$/],
]
const HEADING_RE = /^(#{1,6})[ \t]+(?=\S)/
const CELL_DELIMITER = ' | '
const SURROGATE_RE = /[\uD800-\uDFFF]/
const SEVERITY_RANK: Record<SeverityLevel, number> = { high: 0, medium: 1, low: 2 }

const PENDING_SEGMENT_STYLES: Record<SeverityLevel, string> = {
  high: 'border-rose-600 bg-rose-500/12 hover:bg-rose-500/22 dark:border-rose-400',
  medium: 'border-amber-500 bg-amber-500/12 hover:bg-amber-500/22 dark:border-amber-400',
  low: 'border-sky-600 bg-sky-500/12 hover:bg-sky-500/22 dark:border-sky-400',
}

const SEVERITY_CHIP_STYLES: Record<SeverityLevel, string> = {
  high: 'bg-rose-700 text-white dark:bg-rose-300 dark:text-rose-950',
  medium: 'bg-amber-700 text-white dark:bg-amber-300 dark:text-amber-950',
  low: 'bg-sky-700 text-white dark:bg-sky-300 dark:text-sky-950',
}

const DEL_CLASS =
  'rounded bg-rose-500/15 px-1 text-rose-800 line-through decoration-rose-600/80 dark:text-rose-300'
const INS_CLASS =
  'ml-0.5 rounded bg-emerald-500/18 px-1.5 py-0.5 font-medium text-emerald-900 no-underline dark:text-emerald-200'
const SEGMENT_BASE =
  'inline min-h-0 cursor-pointer whitespace-pre-wrap break-words rounded-sm text-left align-baseline transition-colors'
const CHIP_BASE =
  'ml-1 inline-flex select-none items-center rounded px-1 align-[0.12em] font-mono text-[10px] font-semibold leading-4'

function matchMarker(text: string): Omit<MarkerLine, 'line'> | null {
  for (const [kind, pattern] of MARKER_PATTERNS) {
    const match = pattern.exec(text)
    if (match) return { kind, value: (match[1] ?? '').trim(), prefixLength: text.length }
  }
  return null
}

function isPipeRow(text: string): boolean {
  // Markdown 表 (`| a | b |`) は区切り位置が抽出器と異なるため通常行として原文どおり表示する。
  // 抽出器の先頭セルが空の行は ` | 大人 | 子供` のように空白始まりになるため表の行として扱う
  return text.includes(CELL_DELIMITER) && !text.startsWith('|')
}

/** 行番号を 1 行も欠落・並べ替えせずに、スライド / シート / 表 / 文書セクションへ分ける */
function buildVisualBlocks(lines: readonly string[]): VisualBlock[] {
  const blocks: VisualBlock[] = []
  const startBlock = (kind: BlockKind, lineNo: number, header: MarkerLine | null): VisualBlock => {
    const block: VisualBlock = { kind, key: `${kind}-${lineNo}`, header, items: [] }
    blocks.push(block)
    return block
  }
  // シートは表専用のブロックなので、後続の本文は新しい文書セクションへ入れる
  const contentBlock = (lineNo: number): VisualBlock => {
    const last = blocks.at(-1)
    return last && last.kind !== 'sheet' ? last : startBlock('section', lineNo, null)
  }

  let index = 0
  while (index < lines.length) {
    const line: DocumentLine = { lineNo: index + 1, text: lines[index] }
    const marker = matchMarker(line.text)

    if (marker && marker.kind !== 'table') {
      const block = startBlock(marker.kind, line.lineNo, { line, ...marker })
      index += 1
      if (marker.kind === 'sheet') {
        const rows: DocumentLine[] = []
        while (index < lines.length && lines[index].trim() !== '' && !matchMarker(lines[index])) {
          rows.push({ lineNo: index + 1, text: lines[index] })
          index += 1
        }
        if (rows.length > 0) block.items.push({ type: 'table', caption: null, rows })
      }
      continue
    }

    if (marker) {
      const rows: DocumentLine[] = []
      index += 1
      while (index < lines.length && isPipeRow(lines[index])) {
        rows.push({ lineNo: index + 1, text: lines[index] })
        index += 1
      }
      contentBlock(line.lineNo).items.push({ type: 'table', caption: { line, ...marker }, rows })
      continue
    }

    if (line.text.trim() === '') {
      const block = blocks.at(-1) ?? startBlock('section', line.lineNo, null)
      block.items.push({ type: 'blank', line })
      index += 1
      continue
    }

    const heading = HEADING_RE.exec(line.text)
    if (heading) {
      const level = heading[1].length
      const last = blocks.at(-1)
      const reuseSection = last?.kind === 'section' && last.items.every((item) => item.type === 'blank')
      const block = level <= 2 && !reuseSection ? startBlock('section', line.lineNo, null) : contentBlock(line.lineNo)
      block.items.push({ type: 'heading', line, level, prefixLength: heading[0].length })
      index += 1
      continue
    }

    if (isPipeRow(line.text) && index + 1 < lines.length && isPipeRow(lines[index + 1])) {
      const rows: DocumentLine[] = []
      while (index < lines.length && isPipeRow(lines[index])) {
        rows.push({ lineNo: index + 1, text: lines[index] })
        index += 1
      }
      contentBlock(line.lineNo).items.push({ type: 'table', caption: null, rows })
      continue
    }

    contentBlock(line.lineNo).items.push({ type: 'line', line })
    index += 1
  }
  return blocks
}

/** バックエンド (Python) のコードポイント単位オフセットを JS の UTF-16 インデックスへ変換する */
function codePointToUtf16Index(text: string, codePointIndex: number): number | null {
  if (!SURROGATE_RE.test(text)) return codePointIndex <= text.length ? codePointIndex : null
  let utf16Index = 0
  for (let count = 0; count < codePointIndex; count += 1) {
    if (utf16Index >= text.length) return null
    utf16Index += (text.codePointAt(utf16Index) ?? 0) > 0xffff ? 2 : 1
  }
  return utf16Index
}

/**
 * 原文行上の確定範囲を返す。`original_excerpt` と一致しない範囲は採用せず（誤った箇所を赤線にしない）、
 * オフセットのない旧データは backend の局所適用と同じく「行内に 1 回だけ出現」の場合だけ位置を解決する。
 */
function locateSpan(text: string, finding: ReviewFinding): { start: number; end: number } | null {
  const excerpt = finding.original_excerpt ?? ''
  const { match_start: matchStart, match_end: matchEnd } = finding
  if (typeof matchStart === 'number' && typeof matchEnd === 'number') {
    if (!Number.isInteger(matchStart) || !Number.isInteger(matchEnd) || matchStart < 0 || matchEnd <= matchStart) {
      return null
    }
    const start = codePointToUtf16Index(text, matchStart)
    const end = codePointToUtf16Index(text, matchEnd)
    const candidates: Array<[number, number]> = []
    if (start !== null && end !== null) candidates.push([start, end])
    candidates.push([matchStart, matchEnd])
    for (const [candidateStart, candidateEnd] of candidates) {
      if (candidateEnd > text.length) continue
      if (!excerpt || text.slice(candidateStart, candidateEnd) === excerpt) {
        return { start: candidateStart, end: candidateEnd }
      }
    }
    return null
  }
  if (!excerpt) return null
  const first = text.indexOf(excerpt)
  if (first < 0 || text.indexOf(excerpt, first + 1) !== -1) return null
  return { start: first, end: first + excerpt.length }
}

function buildLineAnnotations(lines: readonly string[], findings: readonly ReviewFinding[]): Map<number, LineAnnotations> {
  const grouped = new Map<number, ReviewFinding[]>()
  for (const finding of findings) {
    const lineNo = finding.line_number
    if (lineNo == null || !Number.isInteger(lineNo) || lineNo < 1 || lineNo > lines.length) continue
    const list = grouped.get(lineNo)
    if (list) list.push(finding)
    else grouped.set(lineNo, [finding])
  }

  const result = new Map<number, LineAnnotations>()
  for (const [lineNo, list] of grouped) {
    const text = lines[lineNo - 1]
    const located: AnchoredSpan[] = []
    const floating: ReviewFinding[] = []
    for (const finding of list) {
      const span = locateSpan(text, finding)
      if (span) located.push({ finding, ...span })
      else floating.push(finding)
    }
    result.set(lineNo, { spans: resolveInlineSpans(located, floating), floating, all: list })
  }
  return result
}

const overlaps = (a: AnchoredSpan, b: AnchoredSpan): boolean => a.start < b.end && b.start < a.end

/**
 * 本文へインライン描画する範囲を重なりなく決める（重なった側は floating へ回し、本文を二重表示しない）。
 * 採用済みは backend `apply_accepted_findings_to_document` と同じく右→左に適用し、実際に反映される側だけを赤線にする。
 * 未対応・却下は採用済みの範囲を避けて start 昇順（同位置は重大度の高い順）で配置する。
 */
function resolveInlineSpans(located: AnchoredSpan[], floating: ReviewFinding[]): AnchoredSpan[] {
  const kept: AnchoredSpan[] = []
  const accepted = located
    .filter((span) => span.finding.decision === 'accepted')
    .sort((a, b) => b.start - a.start || b.end - a.end)
  let lastAppliedStart = Number.POSITIVE_INFINITY
  for (const span of accepted) {
    if (span.end > lastAppliedStart) {
      floating.push(span.finding)
      continue
    }
    kept.push(span)
    lastAppliedStart = span.start
  }

  const others = located
    .filter((span) => span.finding.decision !== 'accepted')
    .sort(
      (a, b) =>
        a.start - b.start ||
        SEVERITY_RANK[a.finding.severity] - SEVERITY_RANK[b.finding.severity] ||
        b.end - a.end,
    )
  for (const span of others) {
    if (kept.some((existing) => overlaps(existing, span))) {
      floating.push(span.finding)
      continue
    }
    kept.push(span)
  }
  return kept.sort((a, b) => a.start - b.start)
}

function splitCells(text: string): Array<{ start: number; end: number }> {
  const cells: Array<{ start: number; end: number }> = []
  let start = 0
  let delimiter = text.indexOf(CELL_DELIMITER)
  while (delimiter !== -1) {
    cells.push({ start, end: delimiter })
    start = delimiter + CELL_DELIMITER.length
    delimiter = text.indexOf(CELL_DELIMITER, start)
  }
  cells.push({ start, end: text.length })
  return cells
}

/** backend `apply_accepted_findings_to_document` と同じ優先順位で採用済みの置換文字列を決める */
function acceptedReplacement(finding: ReviewFinding): string {
  return effectiveReplacement(finding.custom_replacement, finding.suggested_replacement)
}

function evidenceMarker(finding: ReviewFinding): string {
  return `【要根拠確認 ${finding.finding_id}: ${finding.reviewer_comment || '審査確認待ち'}】`
}

function selectedFindingOnLine(annotations: LineAnnotations | undefined, ctx: RenderContext): ReviewFinding | null {
  if (!annotations || !ctx.selectedFindingId) return null
  return annotations.all.find((finding) => finding.finding_id === ctx.selectedFindingId) ?? null
}

function lineId(lineNo: number): string {
  return `wb-visual-line-${lineNo}`
}

function RedlineSegment({ original, finding, ctx }: { original: string; finding: ReviewFinding; ctx: RenderContext }) {
  const selected = ctx.selectedFindingId === finding.finding_id
  const selectedRing = selected ? 'ring-2 ring-[var(--accent)] ring-offset-1 ring-offset-[var(--panel-strong)]' : ''
  const common = {
    type: 'button' as const,
    onClick: () => ctx.onSelectFinding(finding),
    'aria-current': selected ? ('true' as const) : undefined,
    title: `${finding.finding_id} · ${finding.title}`,
    'data-finding-id': finding.finding_id,
    'data-decision': finding.decision,
  }

  if (finding.decision === 'accepted') {
    const replacement = finding.delete_match ? '' : acceptedReplacement(finding)
    return (
      <button {...common} className={`${SEGMENT_BASE} ${selectedRing}`}>
        {finding.delete_match || replacement ? (
          <>
            <del className={DEL_CLASS}>{original}</del>
            {replacement && <ins className={INS_CLASS}>{replacement}</ins>}
          </>
        ) : (
          <>
            {original}
            <ins className={INS_CLASS}>{evidenceMarker(finding)}</ins>
          </>
        )}
        <span className="sr-only">
          {' '}
          ({finding.finding_id} {ctx.tr('workbench.visual.accepted_sr', '採用済み')})
        </span>
      </button>
    )
  }

  if (finding.decision === 'rejected') {
    return (
      <button
        {...common}
        className={`${SEGMENT_BASE} border-b border-dashed border-slate-400/70 hover:bg-slate-500/10 dark:border-slate-500/70 ${selectedRing}`}
      >
        {original}
        <span className={`${CHIP_BASE} bg-slate-500/15 font-sans text-[var(--text-muted)]`}>
          {ctx.tr('workbench.visual.rejected_chip', '却下済')}
        </span>
      </button>
    )
  }

  return (
    <button
      {...common}
      className={`${SEGMENT_BASE} border-b-2 text-[var(--text-primary)] ${PENDING_SEGMENT_STYLES[finding.severity]} ${selectedRing}`}
    >
      {original}
      <span className={`${CHIP_BASE} ${SEVERITY_CHIP_STYLES[finding.severity]}`}>{finding.finding_id}</span>
    </button>
  )
}

function renderRange(
  text: string,
  from: number,
  to: number,
  spans: readonly AnchoredSpan[],
  ctx: RenderContext,
): ReactNode[] {
  const nodes: ReactNode[] = []
  let cursor = from
  for (const span of spans) {
    if (span.start < from || span.end > to) continue
    if (span.start > cursor) nodes.push(<Fragment key={`t-${cursor}`}>{text.slice(cursor, span.start)}</Fragment>)
    nodes.push(
      <RedlineSegment
        key={`f-${span.finding.finding_id}`}
        original={text.slice(span.start, span.end)}
        finding={span.finding}
        ctx={ctx}
      />,
    )
    cursor = span.end
  }
  if (cursor < to) nodes.push(<Fragment key={`t-${cursor}`}>{text.slice(cursor, to)}</Fragment>)
  return nodes
}

/** 接頭辞（見出し記号・構造マーカー）を隠す。指摘範囲が接頭辞に掛かる場合は原文を全文表示する */
function displayStart(annotations: LineAnnotations | undefined, prefixLength: number): number {
  return annotations?.spans.some((span) => span.start < prefixLength) ? 0 : prefixLength
}

function FloatingFindingChips({ findings, ctx }: { findings: readonly ReviewFinding[]; ctx: RenderContext }) {
  if (findings.length === 0) return null
  return (
    <>
      {findings.map((finding) => {
        const selected = ctx.selectedFindingId === finding.finding_id
        const tone =
          finding.decision === 'accepted'
            ? 'bg-emerald-600/15 text-emerald-900 dark:text-emerald-200'
            : finding.decision === 'rejected'
              ? 'bg-slate-500/15 text-[var(--text-muted)]'
              : SEVERITY_CHIP_STYLES[finding.severity]
        return (
          <button
            key={finding.finding_id}
            type="button"
            onClick={() => ctx.onSelectFinding(finding)}
            aria-current={selected ? 'true' : undefined}
            title={`${finding.title} — ${ctx.tr('workbench.visual.unanchored', '文字位置を特定できないため行単位で表示しています')}`}
            data-finding-id={finding.finding_id}
            data-decision={finding.decision}
            className={`${CHIP_BASE} min-h-0 cursor-pointer gap-0.5 ${tone} ${
              selected ? 'ring-2 ring-[var(--accent)] ring-offset-1 ring-offset-[var(--panel-strong)]' : ''
            }`}
          >
            {finding.decision === 'accepted' && <Check className="h-2.5 w-2.5" aria-hidden="true" />}
            {finding.decision === 'rejected' && <X className="h-2.5 w-2.5" aria-hidden="true" />}
            {finding.finding_id}
            <span className="sr-only"> {ctx.tr('workbench.visual.line_level_sr', '行単位の指摘')}</span>
          </button>
        )
      })}
    </>
  )
}

function QuickDecisionStrip({ finding, ctx }: { finding: ReviewFinding; ctx: RenderContext }) {
  const onQuickDecision = ctx.onQuickDecision
  if (!onQuickDecision) return null
  // 削除として採用済みの指摘は、別の置換案を下書きしない限りクイック採用で置換へ変えない
  const deletionApplied = isAcceptedDeletion(finding) && !hasReplacementDraftChange(finding, ctx.draftReplacements)
  // プレビューは採用ボタンで実際に送信される置換案と backend の適用優先順位から決める
  const replacement = deletionApplied
    ? ''
    : effectiveReplacement(submittedReplacement(finding, ctx.draftReplacements), finding.suggested_replacement)
  const acceptLabel = ctx.tr('workbench.decision.accept', '採用')
  const rejectLabel = ctx.tr('workbench.decision.reject', '却下')
  const deletionLabel = ctx.tr('workbench.visual.deletion_applied', '削除適用済み')
  return (
    <div
      role="group"
      aria-label={`${finding.finding_id} ${ctx.tr('workbench.visual.quick_label', 'クイック採否')}`}
      className="mx-1.5 mb-1.5 mt-1 flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border border-[var(--accent)]/45 bg-[var(--panel-strong)] px-2.5 py-1.5 font-sans text-[11px] font-normal not-italic text-[var(--text-secondary)] shadow-sm"
    >
      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${SEVERITY_CHIP_STYLES[finding.severity]}`}>
        {finding.finding_id}
      </span>
      <span className="min-w-0 flex-1 basis-40 break-words text-[var(--text-primary)]">
        {finding.title}
        {deletionApplied ? (
          <span className="ml-1.5 inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-rose-800 dark:text-rose-200">
            <Trash2 className="h-3 w-3" aria-hidden="true" />
            {deletionLabel}
          </span>
        ) : (
          replacement && (
            <span className="ml-1.5 text-[var(--text-muted)]">
              → <span className="font-medium text-emerald-800 dark:text-emerald-300">{replacement}</span>
            </span>
          )
        )}
      </span>
      <span className="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          disabled={ctx.mutating || deletionApplied}
          aria-pressed={finding.decision === 'accepted'}
          title={deletionApplied ? deletionLabel : undefined}
          onClick={() => onQuickDecision(finding, 'accepted', deletionApplied)}
          className="inline-flex items-center gap-1 rounded-full border border-emerald-600/45 bg-emerald-500/12 px-2.5 py-0.5 font-semibold text-emerald-800 transition hover:bg-emerald-500/22 disabled:cursor-not-allowed disabled:opacity-50 aria-pressed:border-emerald-700 aria-pressed:bg-emerald-700 aria-pressed:text-white dark:text-emerald-200 dark:aria-pressed:bg-emerald-500 dark:aria-pressed:text-emerald-950"
        >
          <Check className="h-3 w-3" aria-hidden="true" />
          {acceptLabel}
        </button>
        <button
          type="button"
          disabled={ctx.mutating}
          aria-pressed={finding.decision === 'rejected'}
          onClick={() => onQuickDecision(finding, 'rejected', false)}
          className="inline-flex items-center gap-1 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-2.5 py-0.5 font-medium text-[var(--text-secondary)] transition hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50 aria-pressed:border-slate-600 aria-pressed:bg-slate-600 aria-pressed:text-white"
        >
          <X className="h-3 w-3" aria-hidden="true" />
          {rejectLabel}
        </button>
      </span>
    </div>
  )
}

function LineGutter({ lineNo }: { lineNo: number }) {
  return (
    <span
      aria-hidden="true"
      className="w-8 shrink-0 select-none pt-[0.2em] text-right font-mono text-[10px] font-normal leading-5 tabular-nums text-[var(--text-muted)]"
    >
      {lineNo}
    </span>
  )
}

function lineShellClass(selected: boolean): string {
  return `scroll-my-6 rounded-lg ${selected ? 'bg-[var(--accent-soft)] ring-1 ring-[var(--accent)]/55' : ''}`
}

const HEADING_STYLES: Record<number, string> = {
  1: 'text-lg font-bold leading-snug text-[var(--text-primary)] sm:text-xl',
  2: 'text-base font-bold leading-snug text-[var(--text-primary)]',
  3: 'text-sm font-bold text-[var(--text-primary)]',
}

function TextLine({
  line,
  ctx,
  prefixLength = 0,
  textClassName,
  headingLevel,
}: {
  line: DocumentLine
  ctx: RenderContext
  prefixLength?: number
  textClassName: string
  headingLevel?: number
}) {
  const annotations = ctx.annotations.get(line.lineNo)
  const selected = selectedFindingOnLine(annotations, ctx)
  const from = displayStart(annotations, prefixLength)
  const content = (
    <>
      {renderRange(line.text, from, line.text.length, annotations?.spans ?? [], ctx)}
      <FloatingFindingChips findings={annotations?.floating ?? []} ctx={ctx} />
    </>
  )
  const contentClass = `min-w-0 flex-1 whitespace-pre-wrap break-words ${textClassName}`
  const HeadingTag = headingLevel ? (`h${Math.min(6, headingLevel + 2)}` as 'h3' | 'h4' | 'h5' | 'h6') : null
  return (
    <div id={lineId(line.lineNo)} data-line-no={line.lineNo} className={lineShellClass(Boolean(selected))}>
      <div className="flex gap-2 px-1.5 py-0.5">
        <LineGutter lineNo={line.lineNo} />
        {HeadingTag ? (
          <HeadingTag className={contentClass}>{content}</HeadingTag>
        ) : (
          <div className={contentClass}>{content}</div>
        )}
      </div>
      {selected && <QuickDecisionStrip finding={selected} ctx={ctx} />}
    </div>
  )
}

function BlankLine({ line }: { line: DocumentLine }) {
  return <div id={lineId(line.lineNo)} data-line-no={line.lineNo} aria-hidden="true" className="h-2" />
}

function MarkerHeader({
  marker,
  label,
  icon: Icon,
  ctx,
  className,
}: {
  marker: MarkerLine
  label: string
  icon: LucideIcon
  ctx: RenderContext
  className: string
}) {
  const annotations = ctx.annotations.get(marker.line.lineNo)
  const selected = selectedFindingOnLine(annotations, ctx)
  const from = displayStart(annotations, marker.prefixLength)
  return (
    <div
      id={lineId(marker.line.lineNo)}
      data-line-no={marker.line.lineNo}
      title={marker.line.text}
      className={`${className} ${selected ? 'bg-[var(--accent-soft)]' : ''}`}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent-strong)]">
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
          {label}
        </span>
        <span className="font-mono text-[10px] tabular-nums text-[var(--text-muted)]">L{marker.line.lineNo}</span>
        {(from < marker.line.text.length || (annotations?.floating.length ?? 0) > 0) && (
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-xs text-[var(--text-secondary)]">
            {renderRange(marker.line.text, from, marker.line.text.length, annotations?.spans ?? [], ctx)}
            <FloatingFindingChips findings={annotations?.floating ?? []} ctx={ctx} />
          </span>
        )}
      </div>
      {selected && <QuickDecisionStrip finding={selected} ctx={ctx} />}
    </div>
  )
}

function TableRowLine({
  line,
  columnCount,
  emphasize,
  ctx,
}: {
  line: DocumentLine
  columnCount: number
  emphasize: boolean
  ctx: RenderContext
}) {
  const annotations = ctx.annotations.get(line.lineNo)
  const selected = selectedFindingOnLine(annotations, ctx)
  const spans = annotations?.spans ?? []
  const cells = splitCells(line.text)
  // セル区切りをまたぐ指摘があれば、原文を切り刻まずに行全体を 1 セルで表示する
  const fitsCells = spans.every((span) => cells.some((cell) => span.start >= cell.start && span.end <= cell.end))
  const ranges = fitsCells ? cells : [{ start: 0, end: line.text.length }]
  return (
    <>
      <tr
        id={lineId(line.lineNo)}
        data-line-no={line.lineNo}
        className={`scroll-my-6 ${
          selected ? 'bg-[var(--accent-soft)]' : emphasize ? 'bg-[var(--panel-bg)] font-semibold text-[var(--text-primary)]' : ''
        }`}
      >
        <th
          scope="row"
          className="w-9 border border-[var(--panel-border)] px-1.5 py-1.5 text-right align-top font-mono text-[10px] font-normal tabular-nums text-[var(--text-muted)]"
        >
          {line.lineNo}
        </th>
        {ranges.map((range, index) => {
          const isLast = index === ranges.length - 1
          const colSpan = isLast ? columnCount - ranges.length + 1 : 1
          return (
            <td
              key={range.start}
              colSpan={colSpan > 1 ? colSpan : undefined}
              className="border border-[var(--panel-border)] px-2.5 py-1.5 align-top whitespace-pre-wrap break-words"
            >
              {renderRange(line.text, range.start, range.end, spans, ctx)}
              {isLast && <FloatingFindingChips findings={annotations?.floating ?? []} ctx={ctx} />}
            </td>
          )
        })}
      </tr>
      {selected && ctx.onQuickDecision && (
        <tr>
          <td colSpan={columnCount + 1} className="border border-[var(--panel-border)] p-0">
            <QuickDecisionStrip finding={selected} ctx={ctx} />
          </td>
        </tr>
      )}
    </>
  )
}

function VisualTable({
  caption,
  rows,
  label,
  ctx,
}: {
  caption: MarkerLine | null
  rows: DocumentLine[]
  label?: string
  ctx: RenderContext
}) {
  const columnCount = Math.max(1, ...rows.map((row) => splitCells(row.text).length))
  const captionLabel = caption ? ctx.tr('workbench.visual.table_badge', '表 {n}').replace('{n}', caption.value) : undefined
  return (
    <div className="my-1.5 min-w-0 overflow-x-auto rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)]">
      {caption && (
        <MarkerHeader
          marker={caption}
          label={captionLabel ?? ''}
          icon={Table2}
          ctx={ctx}
          className="border-b border-[var(--panel-border)] px-3 py-1.5"
        />
      )}
      {rows.length > 0 && (
        <table
          aria-label={captionLabel ?? label}
          className="w-full border-collapse text-left text-xs leading-relaxed text-[var(--text-secondary)]">
          <tbody>
            {rows.map((row, index) => (
              <TableRowLine
                key={row.lineNo}
                line={row}
                columnCount={columnCount}
                emphasize={index === 0 && rows.length > 1}
                ctx={ctx}
              />
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function BlockItems({
  items,
  ctx,
  slide,
  tableLabel,
}: {
  items: BlockItem[]
  ctx: RenderContext
  slide: boolean
  tableLabel?: string
}) {
  const titleIndex = slide ? items.findIndex((item) => item.type === 'line') : -1
  return (
    <>
      {items.map((item, index) => {
        switch (item.type) {
          case 'blank':
            return <BlankLine key={item.line.lineNo} line={item.line} />
          case 'heading':
            return (
              <TextLine
                key={item.line.lineNo}
                line={item.line}
                ctx={ctx}
                prefixLength={item.prefixLength}
                headingLevel={item.level}
                textClassName={`${HEADING_STYLES[item.level] ?? 'text-sm font-semibold text-[var(--text-primary)]'} ${
                  item.level <= 2 ? 'pb-1 pt-1.5' : 'pt-1'
                }`}
              />
            )
          case 'table':
            return (
              <VisualTable
                key={`table-${item.caption?.line.lineNo ?? item.rows[0]?.lineNo ?? index}`}
                caption={item.caption}
                rows={item.rows}
                label={tableLabel}
                ctx={ctx}
              />
            )
          default:
            return (
              <TextLine
                key={item.line.lineNo}
                line={item.line}
                ctx={ctx}
                textClassName={
                  index === titleIndex
                    ? 'text-base font-semibold leading-snug text-[var(--text-primary)] sm:text-lg'
                    : 'text-sm leading-relaxed text-[var(--text-primary)]'
                }
              />
            )
        }
      })}
    </>
  )
}

function blockLabel(block: VisualBlock, tr: Translate): string {
  const value = block.header?.value ?? ''
  switch (block.kind) {
    case 'slide':
      return tr('workbench.visual.slide_badge', 'Slide {n}').replace('{n}', value)
    case 'page':
      return tr('workbench.visual.page_badge', 'Page {n}').replace('{n}', value)
    case 'sheet':
      return `${tr('workbench.visual.sheet_badge', 'シート')}: ${value}`
    default:
      return tr('workbench.visual.section_label', '文書セクション')
  }
}

function VisualBlockCard({ block, ctx }: { block: VisualBlock; ctx: RenderContext }) {
  const label = blockLabel(block, ctx.tr)
  const headerClass = 'flex flex-col border-b border-[var(--panel-border)] bg-[var(--panel-bg)] px-4 py-2 sm:px-5'

  if (block.kind === 'slide') {
    return (
      <article
        aria-label={label}
        data-block-kind="slide"
        className="overflow-hidden rounded-2xl border border-[var(--panel-border)] bg-[var(--surface)] shadow-sm"
      >
        {block.header && (
          <MarkerHeader marker={block.header} label={label} icon={Presentation} ctx={ctx} className={headerClass} />
        )}
        <div className="flex aspect-[16/9] min-w-0 flex-col justify-center gap-0.5 px-3 py-4 sm:px-6 sm:py-6">
          <BlockItems items={block.items} ctx={ctx} slide />
        </div>
      </article>
    )
  }

  if (block.kind === 'sheet') {
    return (
      <article
        aria-label={label}
        data-block-kind="sheet"
        className="overflow-hidden rounded-2xl border border-[var(--panel-border)] bg-[var(--surface)] shadow-sm"
      >
        {block.header && (
          <MarkerHeader marker={block.header} label={label} icon={FileSpreadsheet} ctx={ctx} className={headerClass} />
        )}
        <div className="min-w-0 px-3 py-3 sm:px-4">
          <BlockItems items={block.items} ctx={ctx} slide={false} tableLabel={label} />
        </div>
      </article>
    )
  }

  const firstHeading = block.items.find((item) => item.type === 'heading')
  const sectionLabel =
    block.kind === 'section' && firstHeading
      ? firstHeading.line.text.slice(firstHeading.prefixLength).trim() || label
      : label
  return (
    <article
      aria-label={sectionLabel}
      data-block-kind={block.kind}
      className="overflow-hidden rounded-2xl border border-[var(--panel-border)] bg-[var(--surface)] shadow-sm"
    >
      {block.header && <MarkerHeader marker={block.header} label={label} icon={FileText} ctx={ctx} className={headerClass} />}
      <div className="min-w-0 space-y-0.5 px-3 py-4 sm:px-6 sm:py-5">
        <BlockItems items={block.items} ctx={ctx} slide={false} />
      </div>
    </article>
  )
}

function SourceIcon({ filename }: { filename: string | undefined }) {
  const lower = (filename ?? '').toLowerCase()
  const className = 'h-4 w-4 shrink-0 text-[var(--accent-strong)]'
  if (lower.endsWith('.pptx')) return <Presentation className={className} aria-hidden="true" />
  if (lower.endsWith('.xlsx')) return <FileSpreadsheet className={className} aria-hidden="true" />
  return <FileText className={className} aria-hidden="true" />
}

/**
 * 原稿を構造（スライド / シート / 表 / 見出し付きセクション）ごとに整形し、指摘をインライン赤線で重ねるプレビュー。
 * 原文は backend と同じ Python `str.splitlines()` 境界の行番号と文字オフセットのまま描画し、文字を書き換えない。
 */
export function WorkbenchVisualDocument({
  originalDocument,
  sourceFilename,
  findings,
  selectedFindingId,
  onSelectFinding,
  onQuickDecision,
  draftReplacements,
  mutating = false,
  t,
}: WorkbenchVisualDocumentProps) {
  const lines = useMemo(() => splitPythonLines(originalDocument), [originalDocument])
  const blocks = useMemo(() => buildVisualBlocks(lines), [lines])
  const annotations = useMemo(() => buildLineAnnotations(lines, findings), [lines, findings])

  const tr: Translate = (key, fallback) => {
    const value = t(key)
    return value && value !== key ? value : fallback
  }
  const ctx: RenderContext = {
    annotations,
    selectedFindingId,
    onSelectFinding,
    onQuickDecision,
    draftReplacements,
    mutating,
    tr,
  }

  const counts = useMemo(() => {
    const tally: Record<FindingDecision, number> = { pending: 0, accepted: 0, rejected: 0 }
    for (const finding of findings) tally[finding.decision] += 1
    return tally
  }, [findings])
  const unplacedCount = useMemo(
    () =>
      findings.filter(
        (finding) =>
          finding.line_number == null ||
          !Number.isInteger(finding.line_number) ||
          finding.line_number < 1 ||
          finding.line_number > lines.length,
      ).length,
    [findings, lines.length],
  )
  const isEmpty = originalDocument.trim() === ''

  return (
    <div className="wb-visual-document min-w-0 space-y-3" data-testid="wb-visual-document">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-xs text-[var(--text-secondary)]">
          <SourceIcon filename={sourceFilename} />
          <span className="min-w-0 truncate font-semibold text-[var(--text-primary)]">
            {sourceFilename || tr('workbench.visual.untitled', '貼り付け原稿')}
          </span>
        </div>
        <p className="text-[11px] tabular-nums text-[var(--text-muted)]">
          {tr('workbench.visual.count_pending', '未対応')} {counts.pending} · {tr('workbench.visual.count_accepted', '採用')}{' '}
          {counts.accepted} · {tr('workbench.visual.count_rejected', '却下')} {counts.rejected}
        </p>
      </div>

      <ul
        aria-label={tr('workbench.visual.legend_label', '凡例')}
        className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-[11px] text-[var(--text-secondary)]"
      >
        <li className="flex items-center gap-1.5">
          <del aria-hidden="true" className={DEL_CLASS}>
            Aa
          </del>
          <span>{tr('workbench.visual.legend_deleted', '赤取消線=削除・置換前')}</span>
        </li>
        <li className="flex items-center gap-1.5">
          <ins aria-hidden="true" className={INS_CLASS.replace('ml-0.5 ', '')}>
            Aa
          </ins>
          <span>{tr('workbench.visual.legend_inserted', '緑ハイライト=採用後の修正')}</span>
        </li>
        <li className="flex items-center gap-1.5">
          <span aria-hidden="true" className="border-b-2 border-rose-600 bg-rose-500/12 px-1 dark:border-rose-400">
            Aa
          </span>
          <span>{tr('workbench.visual.legend_pending', '下線=未対応（クリックで選択）')}</span>
        </li>
      </ul>

      {unplacedCount > 0 && (
        <p className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-900 dark:text-amber-200">
          {tr('workbench.visual.unplaced', '行に紐付かない指摘 {n} 件は指摘一覧で確認してください。').replace(
            '{n}',
            String(unplacedCount),
          )}
        </p>
      )}

      {isEmpty ? (
        <p className="rounded-2xl border border-dashed border-[var(--panel-border)] px-4 py-8 text-center text-xs text-[var(--text-muted)]">
          {tr('workbench.visual.empty', '表示できる原稿がありません。')}
        </p>
      ) : (
        <div className="space-y-3">
          {blocks.map((block) => (
            <VisualBlockCard key={block.key} block={block} ctx={ctx} />
          ))}
        </div>
      )}
    </div>
  )
}
