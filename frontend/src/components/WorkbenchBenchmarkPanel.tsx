import { CheckCircle2, Play, XCircle } from 'lucide-react'
import { useState } from 'react'
import { runWorkbenchBenchmark, type BenchmarkReport } from '../lib/workbench-client'

interface WorkbenchBenchmarkPanelProps {
  domainId: string
  packName: string
  t: (key: string) => string
}

export function WorkbenchBenchmarkPanel({ domainId, packName, t }: WorkbenchBenchmarkPanelProps) {
  const [report, setReport] = useState<BenchmarkReport | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [lastDomainId, setLastDomainId] = useState(domainId)

  if (lastDomainId !== domainId) {
    setLastDomainId(domainId)
    setError(null)
  }

  const handleRun = async () => {
    setRunning(true)
    setError(null)
    try {
      const next = await runWorkbenchBenchmark(domainId)
      setReport(next)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : t('workbench.error.review_failed'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="mt-3 border-t border-[var(--panel-border)] pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-[var(--text-primary)]">
            {t('workbench.benchmark.title')} — {packName}
          </h3>
          <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.subtitle')}</p>
        </div>
        <button
          type="button"
          onClick={() => void handleRun()}
          disabled={running}
          className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-ink)] transition hover:opacity-90 disabled:opacity-50"
        >
          <Play className="h-3.5 w-3.5" />
          <span>{running ? t('workbench.status.reviewing') : t('workbench.benchmark.run')}</span>
        </button>
      </div>

      {error && <p className="mt-2 text-xs text-rose-700 dark:text-rose-300">{error}</p>}

      {report && report.domain_id === domainId && (
        <div className="mt-3 space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
              <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.recall')}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
                {Math.round(report.recall * 100)}%
              </div>
            </div>
            <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
              <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.precision')}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
                {Math.round(report.precision * 100)}%
              </div>
            </div>
            <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
              <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.fpr')}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
                {Math.round(report.false_positive_rate * 100)}%
              </div>
            </div>
            <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
              <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.benchmark.clean_pass')}</div>
              <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
                {Math.round(report.clean_control_pass_rate * 100)}%
              </div>
            </div>
          </div>

          <div className="overflow-x-auto rounded-xl border border-[var(--panel-border)]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[var(--panel-border)] bg-[var(--panel-strong)] text-[11px] text-[var(--text-muted)]">
                <tr>
                  <th className="px-3 py-2 font-semibold">Case</th>
                  <th className="px-3 py-2 font-semibold">{t('workbench.benchmark.col_expected')}</th>
                  <th className="px-3 py-2 font-semibold">{t('workbench.benchmark.col_missed')}</th>
                  <th className="px-3 py-2 font-semibold">{t('workbench.benchmark.col_result')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--panel-border)]">
                {report.case_results.map((c) => (
                  <tr key={c.case_id} className="bg-[var(--panel-bg)]">
                    <td className="px-3 py-1.5 font-medium text-[var(--text-primary)]">
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">{c.case_id}</span>{' '}
                      {c.title}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-[var(--text-secondary)]">
                      {c.expected_rule_ids.length > 0 ? c.expected_rule_ids.join(', ') : '0 (Clean)'}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-rose-700 dark:text-rose-300">
                      {c.missed_rule_ids.length > 0 ? c.missed_rule_ids.join(', ') : '-'}
                    </td>
                    <td className="px-3 py-1.5">
                      {c.passed ? (
                        <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-300">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          <span>PASS</span>
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-rose-700 dark:text-rose-300">
                          <XCircle className="h-3.5 w-3.5" />
                          <span>FAIL</span>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-[11px] text-[var(--text-muted)]">{report.disclaimer}</p>
        </div>
      )}
    </div>
  )
}
