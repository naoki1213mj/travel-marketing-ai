import { FileSpreadsheet } from 'lucide-react'
import type { MasterCellCitation } from '../lib/workbench-client'
import { fillTemplate, formatMasterCellRef } from '../lib/workbench-format'

interface WorkbenchMasterCitationProps {
  citation: MasterCellCitation
  t: (key: string) => string
}

/** マスター照合の指摘の根拠セル（ファイル / シート!セル）と、マスターの値・資料の値の対比 */
export function WorkbenchMasterCitation({ citation, t }: WorkbenchMasterCitationProps) {
  const cellRef = formatMasterCellRef(citation)
  return (
    <div
      role="group"
      aria-label={t('workbench.master.citation_label')}
      className="mt-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 rounded-xl border border-teal-600/30 bg-teal-500/[0.06] px-3 py-2 text-xs"
    >
      {cellRef && (
        <span
          title={t('workbench.master.citation_label')}
          className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-full border border-teal-600/45 bg-teal-500/12 px-2 py-0.5 font-mono text-[11px] font-semibold text-teal-800 dark:text-teal-200"
        >
          <FileSpreadsheet className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span className="min-w-0 break-all">{cellRef}</span>
        </span>
      )}
      {citation.field_name && (
        <span className="shrink-0 font-semibold text-[var(--text-primary)]">{citation.field_name}</span>
      )}
      {citation.record_key && (
        <span className="min-w-0 break-words text-[var(--text-muted)]">{citation.record_key}</span>
      )}
      <span className="min-w-0 basis-full break-words text-[var(--text-secondary)]">
        {fillTemplate(t('workbench.master.citation_values'), {
          expected: citation.expected_value,
          observed: citation.observed_value,
        })}
      </span>
    </div>
  )
}
