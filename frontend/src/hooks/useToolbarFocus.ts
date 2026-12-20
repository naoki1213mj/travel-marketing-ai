/**
 * role="toolbar" のキーボード操作。ネイティブの focusgroup="toolbar wrap" があればブラウザに任せ、
 * 非対応ブラウザだけ roving tabindex（Tab で 1 回だけ止まり、←/→・Home/End で移動、端で折り返す）を入れる。
 */

import { useEffect, type RefObject } from 'react'

function supportsFocusGroup(): boolean {
  return typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype
}

function toolbarItems(bar: HTMLElement): HTMLElement[] {
  return Array.from(bar.querySelectorAll<HTMLElement>('button:not([disabled])'))
}

/** 現在の選択（aria-pressed="true"）か、フォーカス中の項目だけを Tab 順に残す */
function syncTabStops(bar: HTMLElement, active?: Element | null) {
  const items = toolbarItems(bar)
  const current =
    (active && items.find((item) => item === active)) ??
    items.find((item) => item.getAttribute('aria-pressed') === 'true') ??
    items[0]
  for (const item of items) item.tabIndex = item === current ? 0 : -1
}

/**
 * @param ref toolbar 要素
 * @param itemsKey 項目の増減・選択の変化を表すキー（変わるたびに Tab で止まる項目を合わせ直す）
 */
export function useToolbarFocus(ref: RefObject<HTMLElement | null>, itemsKey: string) {
  useEffect(() => {
    const bar = ref.current
    if (!bar || supportsFocusGroup()) return
    if (!bar.contains(document.activeElement)) syncTabStops(bar)
    const handleFocusIn = (event: FocusEvent) => syncTabStops(bar, event.target as Element | null)
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.altKey || event.ctrlKey || event.metaKey) return
      const items = toolbarItems(bar)
      const index = items.indexOf(event.target as HTMLElement)
      if (index < 0) return
      const rtl = getComputedStyle(bar).direction === 'rtl'
      let next: number | null = null
      if (event.key === 'ArrowRight') next = index + (rtl ? -1 : 1)
      else if (event.key === 'ArrowLeft') next = index + (rtl ? 1 : -1)
      else if (event.key === 'Home') next = 0
      else if (event.key === 'End') next = items.length - 1
      if (next === null) return
      event.preventDefault()
      const target = items[(next + items.length) % items.length]
      target.focus()
    }
    bar.addEventListener('focusin', handleFocusIn)
    bar.addEventListener('keydown', handleKeyDown)
    return () => {
      bar.removeEventListener('focusin', handleFocusIn)
      bar.removeEventListener('keydown', handleKeyDown)
    }
  }, [ref, itemsKey])
}
