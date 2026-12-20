import { CircleAlert, CircleCheck, Info, X, type LucideIcon } from 'lucide-react'
import { useEffect, useRef, useState, type FocusEvent as ReactFocusEvent } from 'react'

export type WorkbenchToastTone = 'success' | 'error' | 'info'

export interface WorkbenchToast {
  id: number
  message: string
  tone: WorkbenchToastTone
  /** false のときは読み上げない（同じ内容を別のライブリージョンで通知済みの場合など） */
  announce: boolean
  /** 自動で閉じるまでのミリ秒。null は閉じるボタンで閉じるまで残す */
  durationMs: number | null
}

interface WorkbenchToastStackProps {
  toasts: readonly WorkbenchToast[]
  onDismiss: (id: number) => void
  regionLabel: string
  closeLabel: string
}

type AriaNotifyDocument = Document & {
  ariaNotify?: (announcement: string, options?: { priority?: 'normal' | 'high' }) => void
}

const TONE_ICONS: Record<WorkbenchToastTone, LucideIcon> = {
  success: CircleCheck,
  error: CircleAlert,
  info: Info,
}

const TONE_STYLES: Record<WorkbenchToastTone, string> = {
  success: 'border-emerald-600/40 text-emerald-900 dark:text-emerald-100',
  error: 'border-rose-600/45 text-rose-900 dark:text-rose-100',
  info: 'border-[var(--panel-border)] text-[var(--text-primary)]',
}

const TONE_ICON_STYLES: Record<WorkbenchToastTone, string> = {
  success: 'text-emerald-600 dark:text-emerald-300',
  error: 'text-rose-600 dark:text-rose-300',
  info: 'text-[var(--accent-strong)]',
}

const NO_TOASTS: readonly WorkbenchToast[] = []

// 属性だけを認識して showPopover / hidePopover を持たない不完全な実装では、固定配置の CSS へフォールバックする
function supportsPopover(): boolean {
  if (typeof HTMLElement === 'undefined') return false
  const proto = HTMLElement.prototype
  return 'popover' in proto && typeof proto.showPopover === 'function' && typeof proto.hidePopover === 'function'
}

function isModalDialogOpen(): boolean {
  return typeof document !== 'undefined' && document.querySelector('dialog[open]') !== null
}

interface ToastCardProps {
  toast: WorkbenchToast
  closeLabel: string
  onClose: (toast: WorkbenchToast, closeButton: HTMLButtonElement) => void
  onExpire: (id: number) => void
}

/** 1 件の通知。ポインターが乗っている間とキーボードフォーカスが中にある間は自動で閉じない */
function ToastCard({ toast, closeLabel, onClose, onExpire }: ToastCardProps) {
  const [hovered, setHovered] = useState(false)
  const [focusWithin, setFocusWithin] = useState(false)
  const paused = hovered || focusWithin
  const Icon = TONE_ICONS[toast.tone]

  useEffect(() => {
    if (paused || toast.durationMs == null) return
    const timer = window.setTimeout(() => onExpire(toast.id), toast.durationMs)
    return () => window.clearTimeout(timer)
  }, [paused, toast.durationMs, toast.id, onExpire])

  const handleBlur = (event: ReactFocusEvent<HTMLLIElement>) => {
    const next = event.relatedTarget
    if (next instanceof Node && event.currentTarget.contains(next)) return
    setFocusWithin(false)
  }

  return (
    <li
      data-toast-id={toast.id}
      data-tone={toast.tone}
      data-paused={paused ? '' : undefined}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocusWithin(true)}
      onBlur={handleBlur}
      className={`wb-toast wb-opaque-surface pointer-events-auto flex w-full min-w-0 items-start gap-2 rounded-2xl border py-2 pl-3 pr-1.5 text-xs shadow-[0_14px_36px_rgba(15,23,42,0.18)] ${TONE_STYLES[toast.tone]}`}
    >
      <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${TONE_ICON_STYLES[toast.tone]}`} aria-hidden="true" />
      <p className="min-w-0 flex-1 break-words py-0.5 font-medium leading-relaxed">{toast.message}</p>
      <button
        type="button"
        data-toast-close=""
        aria-label={closeLabel}
        title={closeLabel}
        onClick={(event) => onClose(toast, event.currentTarget)}
        className="inline-flex min-h-6 min-w-6 shrink-0 items-center justify-center rounded-full text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </li>
  )
}

/**
 * 操作結果の補足を伝える通知（トースト）の置き場。いつも同じ region に積み、popover="manual" でトップレイヤーへ出す
 * （Popover API 非対応環境は固定配置の CSS で同じ位置に出す）。表示した文言は document.ariaNotify()、未対応環境では
 * 常設のライブリージョンで読み上げる。フォーカスは奪わず、モーダルの <dialog> が開いている間は表示も読み上げも保留する。
 */
export function WorkbenchToastStack({ toasts, onDismiss, regionLabel, closeLabel }: WorkbenchToastStackProps) {
  const [modalOpen, setModalOpen] = useState(isModalDialogOpen)
  // 非対応環境では popover 属性を付けない（属性だけが残ると UA スタイルで非表示になる環境があるため）
  const [nativePopover] = useState(supportsPopover)
  const stackRef = useRef<HTMLDivElement>(null)
  const liveRef = useRef<HTMLDivElement>(null)
  const announcedRef = useRef<Set<number>>(new Set())
  const lastAnnouncementRef = useRef('')
  const popoverOpenRef = useRef(false)
  const returnFocusRef = useRef<HTMLElement | null>(null)

  // モーダルの開閉は <dialog> の open 属性とマウントの変化から追う（<dialog> を含まない変化では状態を触らない）
  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return
    const touchesDialog = (node: Node): boolean =>
      node instanceof Element && (node.nodeName === 'DIALOG' || node.querySelector('dialog') !== null)
    const observer = new MutationObserver((records) => {
      const relevant = records.some((record) =>
        record.type === 'attributes'
          ? record.target.nodeName === 'DIALOG'
          : Array.from(record.addedNodes).some(touchesDialog) || Array.from(record.removedNodes).some(touchesDialog),
      )
      if (relevant) setModalOpen(isModalDialogOpen())
    })
    observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['open'] })
    return () => observer.disconnect()
  }, [])

  const visible = modalOpen ? NO_TOASTS : toasts

  // 新たに表示した通知だけを 1 回ずつ読み上げる。最初の通知の時点のフォーカス位置を、手動で閉じた後の戻り先にする
  useEffect(() => {
    const stack = stackRef.current
    for (const id of [...announcedRef.current]) {
      if (!toasts.some((toast) => toast.id === id)) announcedRef.current.delete(id)
    }
    for (const toast of visible) {
      if (announcedRef.current.has(toast.id)) continue
      announcedRef.current.add(toast.id)
      const active = document.activeElement
      if (active instanceof HTMLElement && active !== document.body && !stack?.contains(active)) {
        returnFocusRef.current = active
      }
      if (!toast.announce) continue
      const doc = document as AriaNotifyDocument
      if (typeof doc.ariaNotify === 'function') {
        doc.ariaNotify(toast.message)
        continue
      }
      const live = liveRef.current
      if (!live) continue
      // 同じ文言が続いても読み上げられるよう、直前と同じなら末尾に不可視のスペースを足す
      const message = toast.message === lastAnnouncementRef.current ? `${toast.message}\u00A0` : toast.message
      lastAnnouncementRef.current = message
      live.textContent = message
    }
  }, [visible, toasts])

  // Popover API があればトップレイヤーへ出し、通知が無くなったら閉じる
  useEffect(() => {
    const stack = stackRef.current
    if (!stack || !nativePopover) return
    const shouldOpen = visible.length > 0
    if (shouldOpen === popoverOpenRef.current) return
    try {
      if (shouldOpen) stack.showPopover?.()
      else stack.hidePopover?.()
      popoverOpenRef.current = shouldOpen
    } catch {
      // 切断済み・既に同じ状態の要素では例外になるため無視する
    }
  }, [visible.length, nativePopover])

  const handleClose = (toast: WorkbenchToast, closeButton: HTMLButtonElement) => {
    // フォーカス中の通知を閉じたら、残る通知の閉じるボタンか、通知が出る前のフォーカス位置へ戻す
    if (document.activeElement === closeButton) {
      const buttons = Array.from(stackRef.current?.querySelectorAll<HTMLButtonElement>('[data-toast-close]') ?? [])
      const index = buttons.indexOf(closeButton)
      const next = buttons[index + 1] ?? buttons[index - 1]
      const fallback = returnFocusRef.current
      if (next) next.focus()
      else if (fallback?.isConnected) fallback.focus()
    }
    onDismiss(toast.id)
  }

  return (
    <div role="region" aria-label={regionLabel} className="wb-toast-region">
      <div ref={liveRef} className="visually-hidden" aria-live="polite" aria-atomic="true" />
      <div
        ref={stackRef}
        {...(nativePopover ? ({ popover: 'manual' } as Record<string, string>) : {})}
        className="wb-toast-stack"
      >
        {visible.length > 0 && (
          <ol className="flex flex-col gap-2">
            {visible.map((toast) => (
              <ToastCard key={toast.id} toast={toast} closeLabel={closeLabel} onClose={handleClose} onExpire={onDismiss} />
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}
