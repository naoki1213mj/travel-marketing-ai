import { useState } from 'react'

interface WorkbenchRoiDrawerProps {
  t: (key: string) => string
}

export function WorkbenchRoiDrawer({ t }: WorkbenchRoiDrawerProps) {
  const [monthlyCases, setMonthlyCases] = useState(120)
  const [savedMinutes, setSavedMinutes] = useState(40)
  const [hourlyRateJpy, setHourlyRateJpy] = useState(5000)

  const monthlyHours = (monthlyCases * savedMinutes) / 60
  const monthlyValueJpy = Math.round(monthlyHours * hourlyRateJpy)
  const annualValueJpy = monthlyValueJpy * 12

  return (
    <div className="mt-3 border-t border-[var(--panel-border)] pt-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-xs font-semibold text-[var(--text-primary)]">{t('workbench.roi.title')}</h3>
        <span className="text-[11px] text-[var(--text-muted)]">{t('workbench.roi.disclaimer')}</span>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        <label className="block text-xs text-[var(--text-secondary)]">
          <span>{t('workbench.roi.monthly_cases')}: </span>
          <strong className="tabular-nums text-[var(--text-primary)]">{monthlyCases}</strong>
          <input
            type="range"
            min={10}
            max={1000}
            step={10}
            value={monthlyCases}
            onChange={(e) => setMonthlyCases(Number(e.target.value))}
            className="mt-1 w-full accent-[var(--accent)]"
          />
        </label>
        <label className="block text-xs text-[var(--text-secondary)]">
          <span>{t('workbench.roi.saved_minutes')}: </span>
          <strong className="tabular-nums text-[var(--text-primary)]">{savedMinutes} min</strong>
          <input
            type="range"
            min={10}
            max={120}
            step={5}
            value={savedMinutes}
            onChange={(e) => setSavedMinutes(Number(e.target.value))}
            className="mt-1 w-full accent-[var(--accent)]"
          />
        </label>
        <label className="block text-xs text-[var(--text-secondary)]">
          <span>{t('workbench.roi.hourly_rate')}: </span>
          <strong className="tabular-nums text-[var(--text-primary)]">¥{hourlyRateJpy.toLocaleString()}</strong>
          <input
            type="range"
            min={3000}
            max={12000}
            step={500}
            value={hourlyRateJpy}
            onChange={(e) => setHourlyRateJpy(Number(e.target.value))}
            className="mt-1 w-full accent-[var(--accent)]"
          />
        </label>
      </div>

      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
          <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.roi.monthly_hours')}</div>
          <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
            {monthlyHours.toFixed(1)} h / 月
          </div>
        </div>
        <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
          <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.roi.monthly_value')}</div>
          <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--text-primary)]">
            ¥{monthlyValueJpy.toLocaleString()}
          </div>
        </div>
        <div className="rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
          <div className="text-[11px] text-[var(--text-muted)]">{t('workbench.roi.annual_value')}</div>
          <div className="mt-0.5 text-base font-bold tabular-nums text-[var(--accent-strong)]">
            ¥{annualValueJpy.toLocaleString()} / 年
          </div>
        </div>
      </div>

      <div className="mt-3 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-[11px] leading-relaxed text-[var(--text-secondary)]">
        <strong className="text-[var(--text-primary)]">{t('workbench.roi.poc_kit_title')}:</strong>{' '}
        {t('workbench.roi.poc_kit_body')}
      </div>
    </div>
  )
}
