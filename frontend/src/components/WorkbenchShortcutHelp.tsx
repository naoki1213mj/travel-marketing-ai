import { Keyboard, X } from 'lucide-react'
import { useEffect, useId, useImperativeHandle, useRef, useState, type Ref } from 'react'

export interface WorkbenchShortcutHelpHandle {
  /** 「?」キーから開閉する */
  toggle: () => void
}

interface WorkbenchShortcutHelpProps {
  ref?: Ref<WorkbenchShortcutHelpHandle>
  t: (key: string) => string
}

type PopoverPanel = HTMLDivElement & { togglePopover?: (force?: boolean) => boolean; hidePopover?: () => void }

interface ShortcutRow {
  keys: readonly (readonly string[])[]
  labelKey: string
  fallback: string
}

const SHORTCUTS: readonly ShortcutRow[] = [
  { keys: [['j'], ['Alt', '↓']], labelKey: 'workbench.shortcuts.next', fallback: '次の指摘' },
  { keys: [['k'], ['Alt', '↑']], labelKey: 'workbench.shortcuts.prev', fallback: '前の指摘' },
  { keys: [['a']], labelKey: 'workbench.shortcuts.accept', fallback: '選択中の指摘を採用' },
  { keys: [['r']], labelKey: 'workbench.shortcuts.reject', fallback: '選択中の指摘を却下' },
  { keys: [['e']], labelKey: 'workbench.shortcuts.edit', fallback: '修正案の編集欄を開閉' },
  { keys: [['/']], labelKey: 'workbench.shortcuts.search', fallback: '指摘を検索' },
  { keys: [['?']], labelKey: 'workbench.shortcuts.help', fallback: 'このヘルプを開閉' },
]

const KBD_CLASS =
  'inline-flex min-w-5 items-center justify-center rounded border border-[var(--panel-border)] bg-[var(--panel-bg)] px-1 font-mono text-[10px] font-semibold text-[var(--text-primary)]'

// 属性だけを認識して開閉 API を持たない不完全な実装では、ボタンの下に出す独自のパネルへフォールバックする
function supportsPopover(): boolean {
  if (typeof HTMLElement === 'undefined') return false
  const proto = HTMLElement.prototype
  return (
    'popover' in proto &&
    typeof proto.showPopover === 'function' &&
    typeof proto.hidePopover === 'function' &&
    typeof proto.togglePopover === 'function'
  )
}

/**
 * キーボードショートカットの一覧を開く「?」ボタンと popover="auto" のパネル（Esc・外側の押下で閉じる）。
 * Popover API 非対応環境では同じ見た目のパネルをボタンの下に出し、Esc と外側の押下で閉じる。
 */
export function WorkbenchShortcutHelp({ ref, t }: WorkbenchShortcutHelpProps) {
  const tx = (key: string, fallback: string): string => {
    const value = t(key)
    return value && value !== key ? value : fallback
  }
  const [native] = useState(supportsPopover)
  const [open, setOpen] = useState(false)
  const panelRef = useRef<PopoverPanel>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const uid = useId()
  const panelId = `${uid}-shortcuts`
  const titleId = `${uid}-shortcuts-title`

  // ネイティブの popover は Esc・外側の押下でもブラウザが閉じるため、開閉状態は toggle イベントから受け取る
  useEffect(() => {
    const panel = panelRef.current
    if (!native || !panel) return
    const handleToggle = (event: Event) => setOpen((event as ToggleEvent).newState === 'open')
    panel.addEventListener('toggle', handleToggle)
    return () => panel.removeEventListener('toggle', handleToggle)
  }, [native])

  // 非対応環境の light dismiss: Esc と外側の押下で閉じる
  useEffect(() => {
    if (native || !open) return
    const handlePointerDown = (event: PointerEvent) => {
      const container = containerRef.current
      if (container && event.target instanceof Node && !container.contains(event.target)) setOpen(false)
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      setOpen(false)
      triggerRef.current?.focus()
    }
    document.addEventListener('pointerdown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [native, open])

  const toggle = () => {
    const panel = panelRef.current
    if (native && panel?.togglePopover) {
      try {
        panel.togglePopover()
      } catch {
        // 切断済みの要素では例外になるため無視する
      }
      return
    }
    setOpen((value) => !value)
  }

  const close = () => {
    const panel = panelRef.current
    if (native && panel?.hidePopover) {
      try {
        panel.hidePopover()
      } catch {
        // 既に閉じている場合は無視する
      }
    } else {
      setOpen(false)
    }
    triggerRef.current?.focus()
  }

  useImperativeHandle(ref, () => ({ toggle }))

  const label = tx('workbench.shortcuts.open', 'キーボードショートカット')
  const invoker = native ? ({ popoverTarget: panelId } as Record<string, string>) : {}
  const panelPopover = native ? ({ popover: 'auto' } as Record<string, string>) : {}

  return (
    <div ref={containerRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        title={label}
        aria-expanded={open}
        aria-controls={panelId}
        {...invoker}
        onClick={native ? undefined : toggle}
        className="wb-shortcuts-trigger inline-flex min-h-7 min-w-7 items-center justify-center rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] text-[var(--text-secondary)] transition hover:border-[var(--accent)]/45 hover:text-[var(--text-primary)] motion-safe:active:scale-[0.96]"
      >
        <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <div
        ref={panelRef}
        id={panelId}
        role="group"
        aria-labelledby={titleId}
        {...panelPopover}
        hidden={native ? undefined : !open}
        className={`wb-shortcuts-panel wb-opaque-surface w-[min(19rem,calc(100vw-2rem))] rounded-2xl border border-[var(--panel-border)] p-3 text-left text-xs text-[var(--text-primary)] shadow-[0_18px_44px_rgba(15,23,42,0.18)] ${
          native ? '' : 'absolute right-0 top-full z-30 mt-1.5'
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <h3 id={titleId} className="text-xs font-semibold">
            {tx('workbench.shortcuts.title', 'キーボードショートカット')}
          </h3>
          <button
            type="button"
            aria-label={tx('workbench.shortcuts.close', '閉じる')}
            onClick={close}
            className="inline-flex min-h-6 min-w-6 items-center justify-center rounded-full text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
        <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-1.5">
          {SHORTCUTS.map((row) => (
            <div key={row.labelKey} className="contents">
              <dt className="flex flex-wrap items-center gap-1 text-[var(--text-muted)]">
                {row.keys.map((combo, index) => (
                  <span key={combo.join('+')} className="inline-flex items-center gap-0.5">
                    {index > 0 && <span className="px-0.5 text-[10px]">{tx('workbench.shortcuts.or', 'または')}</span>}
                    {combo.map((key) => (
                      <kbd key={key} className={KBD_CLASS}>
                        {key}
                      </kbd>
                    ))}
                  </span>
                ))}
              </dt>
              <dd className="min-w-0 text-[var(--text-secondary)]">{tx(row.labelKey, row.fallback)}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
          {tx(
            'workbench.shortcuts.scope_note',
            'a・r・e・j・k は指摘一覧にフォーカスがあるときだけ使えます。入力中は反応しません。',
          )}
        </p>
      </div>
    </div>
  )
}
