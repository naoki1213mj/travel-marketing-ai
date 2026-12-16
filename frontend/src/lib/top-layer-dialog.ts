/**
 * ネイティブ <dialog> の開閉ヘルパー。
 *
 * - showModal() でトップレイヤーに表示（inert・フォーカス封じ込め・Esc はブラウザ任せ）
 * - closedby="any" 非対応ブラウザ (Safari) 向けに、押下と離上が両方ダイアログ外のときだけ閉じる light-dismiss フォールバック
 * - overlay / display の離散トランジション非対応ブラウザでは data-closing 属性で退場アニメーションを待ってから close()
 * - jsdom など showModal / close 未実装の環境では open 属性の付け外しで代替する
 */

let displayTransitionSupport: boolean | undefined

function canTransitionDisplay(): boolean {
  if (displayTransitionSupport !== undefined) return displayTransitionSupport
  if (typeof window === 'undefined' || !window.CSS?.supports?.('transition-behavior', 'allow-discrete') || !document.body) {
    return false
  }
  const probe = document.createElement('div')
  // allow-discrete を解釈できないブラウザでは宣言ごと破棄され display: none が即時適用されるため false になる
  probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;'
  document.body.appendChild(probe)
  void getComputedStyle(probe).display
  probe.style.display = 'none'
  displayTransitionSupport = getComputedStyle(probe).display === 'block'
  probe.remove()
  return displayTransitionSupport
}

export function supportsTopLayerExit(): boolean {
  return typeof window !== 'undefined' && Boolean(window.CSS?.supports?.('overlay', 'auto')) && canTransitionDisplay()
}

export function supportsDialogClosedBy(): boolean {
  return typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype
}

export function openModalDialog(dialog: HTMLDialogElement): void {
  dialog.removeAttribute('data-closing')
  if (dialog.hasAttribute('open')) return
  if (typeof dialog.showModal === 'function') {
    dialog.showModal()
  } else {
    dialog.setAttribute('open', '')
  }
}

function finishClose(dialog: HTMLDialogElement): void {
  if (typeof dialog.close === 'function') {
    dialog.close()
  } else {
    dialog.removeAttribute('open')
  }
}

export function closeTopLayerDialog(dialog: HTMLDialogElement): void {
  if (!dialog.hasAttribute('open')) return
  if (!supportsTopLayerExit()) {
    dialog.setAttribute('data-closing', '')
    const animations = typeof dialog.getAnimations === 'function' ? dialog.getAnimations({ subtree: true }) : []
    if (animations.length > 0) {
      void Promise.race([
        Promise.allSettled(animations.map((animation) => animation.finished)),
        new Promise((resolve) => window.setTimeout(resolve, 2000)),
      ]).then(() => {
        // 退場中に再オープンされた場合は閉じない
        if (!dialog.hasAttribute('data-closing')) return
        dialog.removeAttribute('data-closing')
        finishClose(dialog)
      })
      return
    }
    dialog.removeAttribute('data-closing')
  }
  finishClose(dialog)
}

/** event.target ではなくポインタ座標で判定する（dialog 自身の padding 上のクリックを誤判定しないため） */
export function isPointerOutsideDialog(event: { clientX: number; clientY: number }, dialog: HTMLDialogElement): boolean {
  const rect = dialog.getBoundingClientRect()
  return event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom
}
