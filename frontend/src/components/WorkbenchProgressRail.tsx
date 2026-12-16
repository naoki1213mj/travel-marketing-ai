import { Check } from 'lucide-react'
import { useId } from 'react'

const STEPS = ['intake', 'review', 'apply', 'approve'] as const

interface WorkbenchProgressRailProps {
  /** 完了済みステップ数 (0〜4)。4 は承認まで完了 */
  stage: number
  decided: number
  total: number
  t: (key: string) => string
}

export function WorkbenchProgressRail({ stage, decided, total, t }: WorkbenchProgressRailProps) {
  const progressId = useId()
  const currentIndex = Math.min(Math.max(stage, 0), STEPS.length - 1)

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
      {/* Safari は display:flex の ol からリスト意味を外すため role="list" を明示 */}
      <ol role="list" aria-label={t('workbench.progress.label')} className="flex flex-wrap items-center gap-y-1">
        {STEPS.map((key, index) => {
          const done = index < stage
          const current = index === currentIndex
          return (
            <li key={key} aria-current={current ? 'step' : undefined} className="flex items-center">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                  current
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-strong)]'
                    : done
                      ? 'border-transparent text-[var(--text-primary)]'
                      : 'border-transparent text-[var(--text-muted)]'
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] tabular-nums ${
                    done
                      ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                      : current
                        ? 'border border-[var(--accent)]'
                        : 'border border-[var(--panel-border)]'
                  }`}
                >
                  {done ? <Check className="h-2.5 w-2.5" strokeWidth={3} /> : index + 1}
                </span>
                <span className="whitespace-nowrap">{t(`workbench.progress.step.${key}`)}</span>
                {done && <span className="visually-hidden">{t('workbench.progress.done_suffix')}</span>}
              </span>
              {index < STEPS.length - 1 && (
                <span
                  aria-hidden="true"
                  className={`mx-0.5 h-px w-3 sm:w-4 ${done ? 'bg-[var(--accent)]' : 'bg-[var(--panel-border)]'}`}
                />
              )}
            </li>
          )
        })}
      </ol>
      {total > 0 && (
        <div className="flex items-center gap-2 text-[11px] font-medium tabular-nums text-[var(--text-secondary)]">
          <label htmlFor={progressId}>
            {t('workbench.progress.decided').replace('{done}', String(decided)).replace('{total}', String(total))}
          </label>
          <progress id={progressId} className="wb-progress" max={total} value={decided} />
        </div>
      )}
    </div>
  )
}
