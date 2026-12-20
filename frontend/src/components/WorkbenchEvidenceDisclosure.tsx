import { BadgeCheck, FileSpreadsheet, MessageSquareText, Quote, Send, Sparkles } from 'lucide-react'
import { useId } from 'react'
import type {
  EvidenceCitation,
  EvidenceSourceRecord,
  IqLayerStatus,
  MasterDatasetSummary,
} from '../lib/workbench-client'
import { fillTemplate } from '../lib/workbench-format'
import { collectSentQueries } from '../lib/workbench-iq'

// 製品名のため翻訳しない
const IQ_LAYER_NAMES: Record<IqLayerStatus['layer'], string> = {
  foundry_iq: 'Foundry IQ',
  fabric_iq: 'Fabric IQ',
  work_iq: 'Work IQ',
  web_iq: 'Web IQ / e-Gov',
}

const KNOWN_IQ_STATES = new Set([
  'grounded',
  'deterministic',
  'demo_note',
  'disclosed',
  'fallback',
  'unavailable',
  'unused',
  'no_match',
  'disabled',
])

interface WorkbenchEvidenceDisclosureProps {
  sources: EvidenceSourceRecord[]
  iqStatuses: IqLayerStatus[]
  masterDataset: MasterDatasetSummary | null
  /** 案件に記録した主テーブルのシート（null / 空は自動選択） */
  masterSheetName: string | null
  meetingNoteAttached: boolean
  sheetDisabled: boolean
  onSelectSheet: (sheetName: string) => void
  /** 根拠ソースの誠実な表示名（Foundry IQ 実引用 / 添付 Excel / 会議メモ（デモ用）など） */
  sourceLabel: (source: EvidenceSourceRecord) => string
  /** 審査方式（ルール判定＋AI 確認候補 / ルール判定のみ）。指摘一覧の見出しには出さず、この折りたたみの中で示す */
  reviewMode?: { twoTier: boolean; detail?: string }
  t: (key: string) => string
}

function citationFindingIds(citation: EvidenceCitation): string {
  const ids = citation.finding_ids
  if (Array.isArray(ids)) return ids.filter((id) => typeof id === 'string' && id.trim()).join(', ')
  return typeof ids === 'string' ? ids.trim() : ''
}

function citationText(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

/**
 * 「根拠・外部送信クエリ・マスターシート」折りたたみの中身。審査方式、4IQ の実行状況、外部へ実際に送信したクエリ
 * （根拠ソースと 4IQ 各レイヤーの実行状況の両方から重複なく集める。原稿本文は送っていないことの開示）、
 * Foundry IQ の引用条項、複数シートのマスターで照合するシートの切替を示す。
 */
export function WorkbenchEvidenceDisclosure({
  sources,
  iqStatuses,
  masterDataset,
  masterSheetName,
  meetingNoteAttached,
  sheetDisabled,
  onSelectSheet,
  sourceLabel,
  reviewMode,
  t,
}: WorkbenchEvidenceDisclosureProps) {
  const uid = useId()
  const sheetSelectId = `${uid}-sheet`
  const queriesTitleId = `${uid}-queries`
  const citationsTitleId = `${uid}-citations`
  const statusTitleId = `${uid}-iq-status`

  const sentQueries = collectSentQueries(
    sources,
    iqStatuses,
    sourceLabel,
    (status) => IQ_LAYER_NAMES[status.layer] ?? status.layer,
  )
  const citations = sources.flatMap((source) =>
    source.source === 'foundry_iq' && source.state === 'grounded' ? (source.citations ?? []) : [],
  )
  const sheets = masterDataset?.available_sheets ?? []
  const showSheetSelector = sheets.length > 1
  const iqStateLabel = (state: string): string =>
    KNOWN_IQ_STATES.has(state) ? t(`workbench.sources.iq_state.${state}`) : state

  return (
    <div className="grid gap-3 text-[11px] leading-relaxed text-[var(--text-secondary)]">
      {reviewMode && (
        <p className="m-0">
          <span
            data-review-mode={reviewMode.twoTier ? 'two_tier' : 'deterministic_only'}
            title={reviewMode.detail}
            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
              reviewMode.twoTier
                ? 'border-violet-500/40 bg-violet-500/10 text-violet-800 dark:text-violet-200'
                : 'border-slate-500/35 bg-slate-500/10 text-slate-700 dark:text-slate-200'
            }`}
          >
            {reviewMode.twoTier ? (
              <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
            ) : (
              <BadgeCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
            )}
            {t(reviewMode.twoTier ? 'workbench.review_mode.two_tier' : 'workbench.review_mode.deterministic_only')}
          </span>
        </p>
      )}
      {iqStatuses.length > 0 && (
        <section aria-labelledby={statusTitleId}>
          <h3 id={statusTitleId} className="font-semibold text-[var(--text-primary)]">
            {t('workbench.sources.iq_status_title')}
          </h3>
          <ul className="mt-1 grid gap-1">
            {iqStatuses.map((status) => (
              <li
                key={status.layer}
                data-iq-layer={status.layer}
                className={`flex min-w-0 flex-wrap items-baseline gap-x-1.5 ${status.enabled ? '' : 'opacity-60'}`}
              >
                <span className="shrink-0 font-semibold text-[var(--text-primary)]">
                  {IQ_LAYER_NAMES[status.layer] ?? status.layer}
                </span>
                <span className="shrink-0 rounded-full border border-[var(--panel-border)] px-1.5 text-[10px] font-semibold">
                  {iqStateLabel(status.enabled ? status.state : 'disabled')}
                </span>
                {status.used_in_verdict && (
                  <span className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-emerald-500/12 px-1.5 text-[10px] font-semibold text-emerald-800 dark:text-emerald-300">
                    <BadgeCheck className="h-3 w-3" aria-hidden="true" />
                    {t('workbench.evidence.used_in_verdict')}
                  </span>
                )}
                {status.enabled && status.note && <span className="min-w-0 break-words">{status.note}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby={queriesTitleId}>
        <h3 id={queriesTitleId} className="flex items-center gap-1 font-semibold text-[var(--text-primary)]">
          <Send className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t('workbench.sources.queries_title')}
        </h3>
        {sentQueries.length > 0 ? (
          <>
            <p className="mt-0.5">{t('workbench.sources.queries_note')}</p>
            <ul aria-label={t('workbench.sources.queries_title')} className="mt-1 grid gap-1">
              {sentQueries.map((item) => (
                <li key={`${item.label}-${item.query}`} className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                  <span className="shrink-0 font-semibold text-[var(--text-primary)]">{item.label}</span>
                  <code className="min-w-0 break-all rounded bg-[var(--panel-strong)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-primary)]">
                    {item.query}
                  </code>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="mt-0.5">{t('workbench.sources.queries_none')}</p>
        )}
      </section>

      {citations.length > 0 && (
        <section aria-labelledby={citationsTitleId}>
          <h3 id={citationsTitleId} className="flex items-center gap-1 font-semibold text-[var(--text-primary)]">
            <Quote className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {t('workbench.sources.citations_title')}
          </h3>
          <ul className="mt-1 grid gap-1.5">
            {citations.map((citation, index) => {
              const title = citationText(citation.title)
              const sourceFile = citationText(citation.source_file)
              const excerpt = citationText(citation.excerpt)
              const findingIds = citationFindingIds(citation)
              return (
                <li key={`${title}-${sourceFile}-${index}`} className="min-w-0 border-l-2 border-[var(--accent)]/45 pl-2">
                  <p className="break-words font-semibold text-[var(--text-primary)]">
                    {title || sourceFile}
                    {title && sourceFile ? `（${sourceFile}）` : ''}
                  </p>
                  {excerpt && <p className="break-words">{excerpt}</p>}
                  {findingIds && (
                    <p className="text-[10px] text-[var(--text-muted)]">
                      {fillTemplate(t('workbench.sources.citation_findings'), { ids: findingIds })}
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {showSheetSelector && (
        <section className="flex min-w-0 flex-wrap items-center gap-2">
          <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-teal-700 dark:text-teal-300" aria-hidden="true" />
          <label htmlFor={sheetSelectId} className="font-semibold text-[var(--text-primary)]">
            {t('workbench.sources.sheet_label')}
          </label>
          <select
            id={sheetSelectId}
            value={masterSheetName ?? ''}
            disabled={sheetDisabled}
            onChange={(event) => onSelectSheet(event.target.value)}
            className="wb-field-auto-select min-w-0 max-w-full truncate rounded-full border border-teal-600/40 bg-[var(--panel-bg)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-50"
          >
            <option value="">{t('workbench.sources.sheet_auto')}</option>
            {sheets.map((sheet) => (
              <option key={sheet.name} value={sheet.name}>
                {`${fillTemplate(t('workbench.sources.sheet_option'), { name: sheet.name, n: sheet.row_count })}${
                  sheet.selected ? ` · ${t('workbench.sources.sheet_primary')}` : ''
                }`}
              </option>
            ))}
          </select>
        </section>
      )}

      {meetingNoteAttached && (
        <p className="flex items-start gap-1.5 rounded-lg border border-amber-500/35 bg-amber-500/[0.07] px-2 py-1 text-amber-900 dark:text-amber-200">
          <MessageSquareText className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 break-words">{t('workbench.sources.meeting_note')}</span>
        </p>
      )}
    </div>
  )
}
