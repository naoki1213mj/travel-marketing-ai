/**
 * 画面読み上げ向けの集中アナウンサー。
 * document.ariaNotify() が使える環境ではそれを使い、未対応環境では事前にマウント済みの
 * role="status" ライブリージョンへメッセージを差し込む。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

type AriaNotifyDocument = Document & {
  ariaNotify?: (announcement: string, options?: { priority?: 'normal' | 'high' }) => void
}

export function useLiveAnnouncer() {
  const [message, setMessage] = useState('')
  const timersRef = useRef<number[]>([])

  const announce = useCallback((text: string, delayMs = 0) => {
    const trimmed = text.trim()
    if (!trimmed) return
    const run = () => {
      const doc = document as AriaNotifyDocument
      if (typeof doc.ariaNotify === 'function') {
        doc.ariaNotify(trimmed)
        return
      }
      // 同一文言の連続通知でも DOM が変化して再読み上げされるよう末尾の不可視スペースを切り替える
      setMessage((prev) => (prev === trimmed ? `${trimmed}\u00a0` : trimmed))
    }
    if (delayMs > 0) {
      timersRef.current.push(window.setTimeout(run, delayMs))
    } else {
      run()
    }
  }, [])

  useEffect(() => {
    const timers = timersRef.current
    return () => {
      for (const id of timers) window.clearTimeout(id)
    }
  }, [])

  return { message, announce }
}
