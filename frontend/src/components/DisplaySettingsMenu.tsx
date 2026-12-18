import { ChevronDown, SlidersHorizontal } from 'lucide-react'
import { useEffect, useRef, type KeyboardEvent as ReactKeyboardEvent, type RefObject } from 'react'
import type { Theme } from '../hooks/useTheme'
import type { Locale } from '../lib/i18n'
import { LanguageSwitcher } from './LanguageSwitcher'
import { ThemeToggle } from './ThemeToggle'

interface DisplaySettingsMenuProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  buttonRef: RefObject<HTMLButtonElement | null>
  locale: Locale
  onLocaleChange: (locale: Locale) => void
  theme: Theme
  onThemeChange: (theme: Theme) => void
  t: (key: string) => string
}

/** 表示設定（言語・テーマ）は常時並べず、ヘッダーの小さな開閉パネルにまとめる */
export function DisplaySettingsMenu({
  open,
  onOpenChange,
  buttonRef,
  locale,
  onLocaleChange,
  theme,
  onThemeChange,
  t,
}: DisplaySettingsMenuProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: Event) => {
      if (event.target instanceof Node && containerRef.current?.contains(event.target)) return
      onOpenChange(false)
    }
    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [open, onOpenChange])

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Escape' || !open) return
    // 完了後の Esc リセット（window リスナー）まで伝播させない
    event.stopPropagation()
    onOpenChange(false)
    buttonRef.current?.focus()
  }

  return (
    <div
      ref={containerRef}
      className="relative"
      onKeyDown={handleKeyDown}
      onBlur={(e) => {
        // Tab 等でフォーカスが表示設定の外へ出たらポップオーバーを閉じる
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) onOpenChange(false)
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-expanded={open}
        aria-controls="display-settings-panel"
        onClick={() => onOpenChange(!open)}
        className="inline-flex items-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
      >
        <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />
        <span>{t('app.display_settings')}</span>
        <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
      </button>
      {open && (
        <div
          id="display-settings-panel"
          role="group"
          aria-label={t('app.display_settings')}
          className="absolute right-0 top-full z-30 mt-2 flex w-max flex-col items-stretch gap-2 rounded-[20px] border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3 shadow-[0_18px_45px_rgba(15,23,42,0.16)] backdrop-blur"
        >
          <LanguageSwitcher locale={locale} onChange={onLocaleChange} t={t} />
          <ThemeToggle theme={theme} onChange={onThemeChange} t={t} />
        </div>
      )}
    </div>
  )
}
