/**
 * 4IQ (Work IQ / Fabric IQ / Foundry IQ / Web IQ) のブランドチップ + 上部ステータスストリップ。
 *
 * デモで「どの IQ が使われたか」を視覚的にアピールするためのコンポーネント:
 * - `IQBadge` — 1 つの IQ ブランドを色付きチップで表示
 * - `IQStatusStrip` — 4 つの IQ ブランドの使用状況 (使用済み / ローカル代替 / 未使用) を一目で見せる top-level header
 */

import { BookOpen, Database, Globe, Sparkles, type LucideIcon } from 'lucide-react'
import { type IQBrand, type IQBrandStatus, IQ_BRANDS, IQ_BRAND_ORDER, collectIQBrandStates } from '../lib/iq-brand'
import type { ToolEvent } from '../lib/tool-events'

const ICONS: Record<IQBrand, LucideIcon> = {
  work_iq: Sparkles,
  fabric_iq: Database,
  foundry_iq: BookOpen,
  web_iq: Globe,
}

const INACTIVE_TILE_CLASS: Record<Exclude<IQBrandStatus, 'active'>, string> = {
  fallback:
    'border-amber-300/80 bg-amber-50/80 text-amber-900 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-200',
  idle: 'border-[var(--panel-border)] bg-[var(--surface)] text-[var(--text-secondary)]',
}

const STATUS_LABEL_KEYS: Record<IQBrandStatus, string> = {
  active: 'iq.status.active',
  fallback: 'iq.status.fallback',
  idle: 'iq.status.idle',
}

const STATUS_LABEL_FALLBACKS: Record<IQBrandStatus, string> = {
  active: 'Used',
  fallback: 'Fallback',
  idle: 'Not yet used',
}

interface IQBadgeProps {
  brand: IQBrand
  t: (key: string) => string
  size?: 'sm' | 'md'
}

/** 1 つの IQ ブランドを色付きチップで表示する。 */
export function IQBadge({ brand, t, size = 'sm' }: IQBadgeProps) {
  const meta = IQ_BRANDS[brand]
  const Icon = ICONS[brand]
  const labelKey = `iq.${brand}.label`
  const translated = t(labelKey)
  const label = translated === labelKey ? meta.defaultLabel : translated
  const padding = size === 'sm' ? 'px-2 py-0.5 text-[10px]' : 'px-2.5 py-1 text-xs'
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border font-semibold tracking-wide ${padding} ${meta.chipClass}`}
      title={t(meta.descriptionKey) === meta.descriptionKey ? meta.defaultLabel : t(meta.descriptionKey)}
    >
      <Icon className={size === 'sm' ? 'h-3 w-3' : 'h-3.5 w-3.5'} aria-hidden />
      <span>{label}</span>
    </span>
  )
}

interface IQStatusStripProps {
  toolEvents: ToolEvent[]
  t: (key: string) => string
}

/**
 * Workflow 上部に常設する "4IQ Status" インジケータ。
 *
 * 各 IQ (Work IQ / Fabric IQ / Foundry IQ / Web IQ) について:
 * - Azure 由来の根拠で使われていれば色付きチップ + 「使用済み」badge
 * - 実行されたがローカル代替 / 失敗で終わった場合は amber + 「ローカル代替」
 * - まだ使われていなければ淡いグレーアウト + 「未使用」
 *
 * `{n} / 4` のカウントは `active` のみを数える。
 */
export function IQStatusStrip({ toolEvents, t }: IQStatusStripProps) {
  const brandStates = collectIQBrandStates(toolEvents)
  const activeCount = IQ_BRAND_ORDER.filter(brand => brandStates[brand] === 'active').length
  const translateOr = (key: string, fallback: string) => {
    const value = t(key)
    return value === key ? fallback : value
  }
  return (
    <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3" data-testid="iq-status-strip">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--text-muted)]">
          {translateOr('iq.status_strip.title', 'Microsoft 4IQ usage')}
        </h4>
        <span className="text-[10px] text-[var(--text-muted)]">
          {translateOr('iq.status_strip.active_count', '{n} / 4 used in this run').replace('{n}', String(activeCount))}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {IQ_BRAND_ORDER.map(brand => {
          const meta = IQ_BRANDS[brand]
          const status = brandStates[brand]
          const Icon = ICONS[brand]
          const label = translateOr(`iq.${brand}.label`, meta.defaultLabel)
          const description = translateOr(meta.descriptionKey, '')
          return (
            <div
              key={brand}
              data-testid={`iq-status-${brand}`}
              data-iq-active={status === 'active' ? 'true' : 'false'}
              data-iq-status={status}
              className={`rounded-xl border p-2.5 transition ${status === 'active' ? meta.tileClass : INACTIVE_TILE_CLASS[status]}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-x-1.5 gap-y-0.5">
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
                  <span className="text-xs font-semibold">{label}</span>
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
                  {status !== 'idle' ? <span className="h-1.5 w-1.5 rounded-full bg-current" /> : null}
                  <span className="text-[10px] uppercase tracking-wide">
                    {translateOr(STATUS_LABEL_KEYS[status], STATUS_LABEL_FALLBACKS[status])}
                  </span>
                </span>
              </div>
              {description ? (
                <p className={`mt-1 text-[10px] leading-snug ${status === 'idle' ? 'text-[var(--text-muted)]' : ''}`}>{description}</p>
              ) : null}
            </div>
          )
        })}
      </div>
      <p className="mt-2 text-[10px] text-[var(--text-muted)]">
        {translateOr(
          'iq.status_strip.legend',
          '"Used" = Azure-grounded source confirmed · "Fallback" = ran but fell back to local data or failed',
        )}
      </p>
    </div>
  )
}
