/** モーション設定とスクロール補助（jsdom など matchMedia / scrollIntoView 未実装環境でも安全に no-op） */

export function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

/** container: 'nearest' は最も近いスクロールコンテナだけを動かし、ページ全体のジャンプを防ぐ（未対応ブラウザでは無視される） */
type ScrollIntoViewWithContainer = ScrollIntoViewOptions & { container?: 'all' | 'nearest' }

export function scrollElementIntoView(element: Element | null | undefined, options: ScrollIntoViewWithContainer): void {
  if (!element || typeof element.scrollIntoView !== 'function') return
  element.scrollIntoView({ container: 'nearest', ...options } as ScrollIntoViewOptions)
}
