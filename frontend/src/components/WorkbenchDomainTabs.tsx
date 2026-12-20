import { Fragment, useEffect, useId, useRef, type CSSProperties, type KeyboardEvent } from 'react'
import { prefersReducedMotion, scrollElementIntoView } from '../lib/dom-motion'
import type { DomainPackSummary } from '../lib/workbench-client'
import { groupPacksByTier, type PackTier } from '../lib/workbench-packs'

interface WorkbenchDomainTabsProps {
  domains: DomainPackSummary[]
  selectedDomainId: string
  onSelect: (domainId: string) => void
  ariaLabel: string
  tabId: (domainId: string) => string
  /** タブが切り替える審査ペイン（tabpanel）の id。描画中のときだけ渡す */
  panelId?: string
  /** 重点パック / 組織共有基準 / 業種テンプレート / カスタム基準の見出し。指定したグループの先頭に区切りとして表示する */
  groupLabels?: Partial<Record<PackTier, string>>
  /** 組織共有 Pack のタブに付けるバッジ文言 */
  organizationBadgeLabel?: string
  /** タブのツールチップに添える Pack の版の表示（例: 「ルール版 1.0.1」）。生のバージョン文字列はタブに出さない */
  versionLabel?: (version: string) => string
}

const HEX_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i

const GROUP_CAPTION_CLASS: Record<PackTier, string> = {
  primary: 'border-[var(--accent)]/45 bg-[var(--accent-soft)] text-[var(--accent-strong)]',
  organization: 'border-indigo-500/40 bg-indigo-500/10 text-indigo-800 dark:text-indigo-200',
  template: 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-muted)]',
  custom: 'border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-muted)]',
}

/**
 * Domain Pack の 1 行横スクロール tablist。重点パック・組織共有基準・業種テンプレート・カスタム基準の順に並べ、グループの境目に見出しを置く。
 * タブ選択は進行中の案件を切り替える副作用を持つため「選択は明示的な有効化 (Enter / Space / クリック)」とし、
 * 矢印キー・Home・End はフォーカス移動のみ行う。
 */
export function WorkbenchDomainTabs({
  domains,
  selectedDomainId,
  onSelect,
  ariaLabel,
  tabId,
  panelId,
  groupLabels,
  organizationBadgeLabel = '組織共有',
  versionLabel,
}: WorkbenchDomainTabsProps) {
  const scrollerRef = useRef<HTMLDivElement>(null)
  const groupIdPrefix = useId()
  const groups = groupPacksByTier(domains)
  const orderedDomains = groups.flatMap((group) => group.packs)
  const hasSelected = domains.some((d) => d.id === selectedDomainId)
  const firstTabId = orderedDomains[0]?.id

  useEffect(() => {
    const tab = scrollerRef.current?.querySelector('[role="tab"][aria-selected="true"]')
    scrollElementIntoView(tab, {
      block: 'nearest',
      inline: 'nearest',
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    })
  }, [selectedDomainId, domains.length])

  // scroll-driven animations 非対応ブラウザ向け: 端のタブが見切れているかを監視してフェードを出す
  useEffect(() => {
    const scroller = scrollerRef.current
    if (!scroller || domains.length === 0) return
    if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('animation-timeline: scroll()')) {
      return
    }
    if (typeof IntersectionObserver === 'undefined') return
    const tabs = scroller.querySelectorAll<HTMLElement>('[role="tab"]')
    const first = tabs[0]
    const last = tabs[tabs.length - 1]
    if (!first || !last) return
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const clipped = entry.intersectionRatio < 1
          if (entry.target === first) scroller.toggleAttribute('data-more-start', clipped)
          if (entry.target === last) scroller.toggleAttribute('data-more-end', clipped)
        }
      },
      { root: scroller, threshold: 1, rootMargin: '1px' },
    )
    observer.observe(first)
    if (last !== first) observer.observe(last)
    return () => observer.disconnect()
  }, [domains])

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const tabs = Array.from(scrollerRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? [])
    const currentIndex = tabs.findIndex((tab) => tab === document.activeElement)
    if (currentIndex < 0 || tabs.length === 0) return
    let nextIndex = -1
    if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % tabs.length
    else if (event.key === 'ArrowLeft') nextIndex = (currentIndex - 1 + tabs.length) % tabs.length
    else if (event.key === 'Home') nextIndex = 0
    else if (event.key === 'End') nextIndex = tabs.length - 1
    if (nextIndex < 0) return
    event.preventDefault()
    tabs[nextIndex].focus()
  }

  const showGroupCaptions = groups.length > 1
  const groupDescriptionId = (tier: PackTier) => `${groupIdPrefix}-group-${tier}`

  return (
    <div
      ref={scrollerRef}
      role="tablist"
      aria-label={ariaLabel}
      onKeyDown={handleKeyDown}
      className="wb-tablist-scroller min-w-0 flex-1 gap-1 px-1 pt-1"
    >
      {groups.map(({ tier, packs }) => {
        const groupLabel = showGroupCaptions ? groupLabels?.[tier] : undefined
        return (
          <Fragment key={tier}>
            {groupLabel && (
              <span
                aria-hidden="true"
                className={`ml-1 inline-flex shrink-0 snap-start items-center self-center whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-semibold first:ml-0 ${GROUP_CAPTION_CLASS[tier]}`}
              >
                {groupLabel}
              </span>
            )}
            {/* 見出しは視覚用。スクリーンリーダーには各タブの説明としてグループ名を伝える */}
            {groupLabel && (
              <span id={groupDescriptionId(tier)} hidden>
                {groupLabel}
              </span>
            )}
            {packs.map((pack) => {
              const isSelected = pack.id === selectedDomainId
              const accent = HEX_COLOR.test(pack.accent_color) ? pack.accent_color : 'var(--accent)'
              return (
                <button
                  key={pack.id}
                  id={tabId(pack.id)}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  aria-controls={panelId}
                  aria-describedby={groupLabel ? groupDescriptionId(tier) : undefined}
                  data-pack-tier={tier}
                  tabIndex={isSelected || (!hasSelected && pack.id === firstTabId) ? 0 : -1}
                  onClick={() => onSelect(pack.id)}
                  title={versionLabel ? `${pack.name}（${versionLabel(pack.version)}）` : pack.name}
                  style={{ '--pack-accent': accent } as CSSProperties}
                  className={`wb-domain-tab inline-flex items-center gap-2 rounded-t-xl px-3.5 pb-2.5 pt-2 text-xs font-semibold transition-colors ${
                    isSelected
                      ? 'text-[var(--text-primary)]'
                      : tier === 'primary'
                        ? 'text-[var(--text-primary)] hover:bg-[var(--panel-strong)]'
                        : 'text-[var(--text-secondary)] hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-[var(--pack-accent)]" />
                  <span className="whitespace-nowrap">{pack.short_name}</span>
                  {tier === 'organization' ? (
                    <span className="rounded-full border border-indigo-500/40 bg-indigo-500/10 px-1.5 text-[10px] font-semibold leading-4 text-indigo-800 dark:text-indigo-200">
                      {organizationBadgeLabel}
                    </span>
                  ) : (
                    pack.is_custom && (
                      <span className="rounded-full bg-[var(--accent-soft)] px-1.5 text-[10px] font-semibold leading-4 text-[var(--accent-strong)]">
                        Custom
                      </span>
                    )
                  )}
                </button>
              )
            })}
          </Fragment>
        )
      })}
      {/* 右端のフェード（--fade-size）と同じ幅の余白。最後のタブをスクロールしきったときにフェードの下に隠さない */}
      <span aria-hidden="true" className="w-9 shrink-0" />
    </div>
  )
}
