import { useEffect, useRef, type CSSProperties, type KeyboardEvent } from 'react'
import { prefersReducedMotion, scrollElementIntoView } from '../lib/dom-motion'
import type { DomainPackSummary } from '../lib/workbench-client'

interface WorkbenchDomainTabsProps {
  domains: DomainPackSummary[]
  selectedDomainId: string
  onSelect: (domainId: string) => void
  ariaLabel: string
  tabId: (domainId: string) => string
  /** タブが切り替える審査ペイン（tabpanel）の id。描画中のときだけ渡す */
  panelId?: string
}

const HEX_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i

/**
 * Domain Pack の 1 行横スクロール tablist。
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
}: WorkbenchDomainTabsProps) {
  const scrollerRef = useRef<HTMLDivElement>(null)
  const hasSelected = domains.some((d) => d.id === selectedDomainId)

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

  return (
    <div
      ref={scrollerRef}
      role="tablist"
      aria-label={ariaLabel}
      onKeyDown={handleKeyDown}
      className="wb-tablist-scroller min-w-0 flex-1 gap-1 px-1 pt-1"
    >
      {domains.map((pack, index) => {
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
            tabIndex={isSelected || (!hasSelected && index === 0) ? 0 : -1}
            onClick={() => onSelect(pack.id)}
            style={{ '--pack-accent': accent } as CSSProperties}
            className={`wb-domain-tab inline-flex items-center gap-2 rounded-t-xl px-3.5 pb-2.5 pt-2 text-xs font-semibold transition-colors ${
              isSelected
                ? 'text-[var(--text-primary)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]'
            }`}
          >
            <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-[var(--pack-accent)]" />
            <span className="whitespace-nowrap">{pack.short_name}</span>
            {pack.is_custom && (
              <span className="rounded-full bg-[var(--accent-soft)] px-1.5 text-[10px] font-semibold leading-4 text-[var(--accent-strong)]">
                Custom
              </span>
            )}
            <span
              aria-hidden="true"
              className="rounded-full border border-[var(--panel-border)] px-1.5 font-mono text-[10px] font-medium leading-4 text-[var(--text-muted)]"
            >
              v{pack.version}
            </span>
          </button>
        )
      })}
    </div>
  )
}
