import { FileSpreadsheet, PencilLine, RefreshCw, X } from 'lucide-react'
import { useId, useState } from 'react'
import type { MasterCellCitation } from '../lib/workbench-client'
import { fillTemplate } from '../lib/workbench-format'
import { initialMasterCellValue, isNumericCellKind, isPercentCellKind, isValidNumericCellInput } from '../lib/workbench-iq'

const MAX_CELL_VALUE_CHARS = 500

interface WorkbenchMasterCellEditorProps {
  citation: MasterCellCitation
  /** 処理中は送信できない（承認者へ回付中・CSV 正本では呼び出し側が表示しない） */
  disabled: boolean
  submitting: boolean
  /** 成功時に true を返すとフォームを閉じる */
  onSubmit: (input: { sheetName: string; cellRef: string; newValue: string }) => Promise<boolean>
  t: (key: string) => string
}

/**
 * 正本セル出典を持つ指摘から、添付済み正本 Excel の該当セル（例: 住戸価格!F2）をその場で書き換えて即時再審査する。
 * ライブデモで「台帳を直すと指摘が消える / 変わる」ことを目の前で示す。書き換え先のシート・セルは出典から固定する。
 * 初期値は正本セルの生値（表示用の「道路距離 640m → 徒歩 8分」などは使わない）で、未変更のままは送信できない。
 * パーセント書式のセル（内部値 0.05 = 5%）は 100 倍化事故を防ぐため書き換えず、Excel 側での編集を案内する。
 */
export function WorkbenchMasterCellEditor({ citation, disabled, submitting, onSubmit, t }: WorkbenchMasterCellEditorProps) {
  const uid = useId()
  const formId = `${uid}-form`
  const valueId = `${uid}-value`
  const targetId = `${uid}-target`
  const hintId = `${uid}-hint`
  const guideId = `${uid}-guide`
  const unchangedId = `${uid}-unchanged`
  const errorId = `${uid}-error`
  const percentNoteId = `${uid}-percent`
  const initialValue = initialMasterCellValue(citation)
  const numeric = isNumericCellKind(citation.cell_kind)
  const percent = isPercentCellKind(citation.cell_kind)
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState(initialValue)
  const [validationError, setValidationError] = useState<string | null>(null)
  const sheetName = (citation.sheet_name ?? '').trim()
  const cellRef = (citation.cell_ref ?? '').trim()
  const target = `${sheetName}!${cellRef}`
  const targetDetail = [citation.field_name, citation.record_key].map((part) => (part ?? '').trim()).filter(Boolean).join(' · ')
  const unchanged = initialValue !== '' && value.trim() === initialValue
  const describedBy = [targetId, numeric ? guideId : null, hintId, unchanged ? unchangedId : null, validationError ? errorId : null]
    .filter(Boolean)
    .join(' ')

  const toggle = () => {
    if (!open) {
      setValue(initialValue)
      setValidationError(null)
    }
    setOpen(!open)
  }

  const submit = async () => {
    if (percent) return
    const newValue = value.trim()
    if (!newValue) {
      setValidationError(t('workbench.master_cell.empty'))
      return
    }
    if (newValue === initialValue) return
    if (numeric && !isValidNumericCellInput(newValue)) {
      setValidationError(t('workbench.master_cell.number_invalid'))
      return
    }
    setValidationError(null)
    const ok = await onSubmit({ sheetName, cellRef, newValue })
    if (ok) setOpen(false)
  }

  if (percent) {
    return (
      <div className="mt-2" onClick={(event) => event.stopPropagation()}>
        <button
          type="button"
          disabled
          aria-describedby={percentNoteId}
          className="inline-flex items-center gap-1 rounded-full border border-teal-600/35 bg-[var(--panel-bg)] px-2.5 py-1 text-[11px] font-semibold text-teal-800 opacity-50 dark:text-teal-200"
        >
          <PencilLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{t('workbench.master_cell.open')}</span>
        </button>
        <p id={percentNoteId} className="mt-1 text-[11px] text-amber-800 dark:text-amber-200">
          {t('workbench.master_cell.percent_locked')}
        </p>
      </div>
    )
  }

  return (
    <div className="mt-2" onClick={(event) => event.stopPropagation()}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? formId : undefined}
        disabled={disabled && !open}
        onClick={toggle}
        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition disabled:opacity-50 ${
          open
            ? 'border-teal-600/55 bg-teal-500/15 text-teal-900 dark:text-teal-100'
            : 'border-teal-600/35 bg-[var(--panel-bg)] text-teal-800 hover:bg-teal-500/10 dark:text-teal-200'
        }`}
      >
        <PencilLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>{t('workbench.master_cell.open')}</span>
      </button>
      {open && (
        <form
          id={formId}
          aria-label={t('workbench.master_cell.form_label')}
          noValidate
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
          className="mt-2 flex flex-wrap items-end gap-2 rounded-xl border border-teal-600/30 bg-teal-500/[0.06] px-3 py-2 text-xs"
        >
          <div id={targetId} className="flex min-w-0 flex-col gap-0.5">
            <span className="text-[11px] font-semibold text-[var(--text-secondary)]">
              {t('workbench.master_cell.target')}
            </span>
            <span className="inline-flex min-w-0 items-center gap-1 rounded-full border border-teal-600/45 bg-teal-500/12 px-2 py-0.5 font-mono text-[11px] font-semibold text-teal-800 dark:text-teal-200">
              <FileSpreadsheet className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-all">{target}</span>
            </span>
            {targetDetail && <span className="min-w-0 break-words text-[10px] text-[var(--text-muted)]">{targetDetail}</span>}
          </div>
          <div className="flex min-w-0 flex-1 basis-[160px] flex-col gap-0.5">
            <label htmlFor={valueId} className="text-[11px] font-semibold text-[var(--text-secondary)]">
              {t('workbench.master_cell.value_label')}
            </label>
            <input
              id={valueId}
              type="text"
              inputMode={numeric ? 'decimal' : undefined}
              value={value}
              maxLength={MAX_CELL_VALUE_CHARS}
              disabled={submitting}
              aria-describedby={describedBy}
              aria-invalid={validationError ? true : undefined}
              onChange={(event) => {
                setValue(event.target.value)
                if (validationError) setValidationError(null)
              }}
              className="min-w-0 rounded-lg border border-[var(--input-border)] bg-[var(--input-bg)] px-2.5 py-1 text-xs text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-60"
            />
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="submit"
              disabled={disabled || submitting || unchanged}
              className="inline-flex items-center gap-1 rounded-full bg-teal-700 px-3 py-1 text-[11px] font-semibold text-white transition hover:bg-teal-800 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${submitting ? 'motion-safe:animate-spin' : ''}`} aria-hidden="true" />
              <span>{submitting ? t('workbench.master_cell.submitting') : t('workbench.master_cell.submit')}</span>
            </button>
            <button
              type="button"
              aria-label={t('workbench.master_cell.cancel')}
              title={t('workbench.master_cell.cancel')}
              disabled={submitting}
              onClick={() => setOpen(false)}
              className="inline-flex items-center rounded-full p-1 text-[var(--text-muted)] transition hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)] disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
          {numeric && (
            <p id={guideId} className="basis-full text-[11px] font-semibold text-teal-800 dark:text-teal-200">
              {t('workbench.master_cell.number_guide')}
            </p>
          )}
          <p id={hintId} className="basis-full text-[11px] text-[var(--text-muted)]">
            {fillTemplate(t('workbench.master_cell.value_hint'), { observed: citation.observed_value ?? '' })}
          </p>
          {unchanged && (
            <p id={unchangedId} className="basis-full text-[11px] text-amber-800 dark:text-amber-200">
              {fillTemplate(t('workbench.master_cell.unchanged'), { current: initialValue })}
            </p>
          )}
          {validationError && (
            <p id={errorId} role="alert" className="basis-full text-[11px] font-semibold text-rose-700 dark:text-rose-300">
              {validationError}
            </p>
          )}
        </form>
      )}
    </div>
  )
}
