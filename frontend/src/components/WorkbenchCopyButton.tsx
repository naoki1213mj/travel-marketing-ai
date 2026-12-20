import { Check, CircleAlert, Copy } from 'lucide-react'
import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react'
import { copyTextToClipboard } from '../lib/workbench-copy'

interface WorkbenchCopyButtonProps {
  /** 押した時点の内容をコピーする（描画時に組み立てない） */
  getText: () => string
  /** 表示テキスト（iconOnly のときはアクセシブルネーム） */
  label: string
  copiedLabel: string
  failedLabel: string
  iconOnly?: boolean
  /** 吹き出しの位置: ボタンの下（ペインのヘッダー）/ ボタンの手前（カード内） */
  tipPlacement?: 'below' | 'start'
  title?: string
  className?: string
  onResult?: (ok: boolean) => void
}

type CopyState = 'idle' | 'copied' | 'failed'

const FEEDBACK_MS = 2000

// VoiceOver は同じ領域から直前と同じ文言が続くと読み上げないため、ページ全体で直前の文言を覚えておく
let lastCopyMessage = ''

/**
 * コピーボタン。結果はボタン横の吹き出し（role="status" のライブリージョン）で見た目と読み上げの両方に伝え、
 * アイコンもチェックに切り替える。連打・再試行できるよう、フィードバック中もボタンは無効にしない。
 */
export function WorkbenchCopyButton({
  getText,
  label,
  copiedLabel,
  failedLabel,
  iconOnly = false,
  tipPlacement = 'below',
  title,
  className = '',
  onResult,
}: WorkbenchCopyButtonProps) {
  const [state, setState] = useState<CopyState>('idle')
  const [tip, setTip] = useState('')
  // 予約の種類ごとに ID を分けて持ち、それぞれ対応する API だけで取り消す（RAF の ID を clearTimeout に渡さない）
  const rafRef = useRef<number | null>(null)
  // requestAnimationFrame の無い環境で次のフレームの代わりに使うタイマー
  const frameTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const cancelPending = () => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    if (frameTimerRef.current !== null) {
      clearTimeout(frameTimerRef.current)
      frameTimerRef.current = null
    }
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }

  useEffect(
    () => () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current)
      if (frameTimerRef.current !== null) clearTimeout(frameTimerRef.current)
      if (timerRef.current !== null) clearTimeout(timerRef.current)
    },
    [],
  )

  const report = (ok: boolean) => {
    cancelPending()
    setState('idle')
    setTip('')
    let message = ok ? copiedLabel : failedLabel
    if (message === lastCopyMessage) message += '\u00A0'
    lastCopyMessage = message
    // 一度空にしてから次のフレームで書き込み、同じ結果の連続でも状態の切り替えと読み上げをやり直す
    const reveal = () => {
      rafRef.current = null
      frameTimerRef.current = null
      setState(ok ? 'copied' : 'failed')
      setTip(message)
    }
    if (typeof window.requestAnimationFrame === 'function') rafRef.current = window.requestAnimationFrame(reveal)
    else frameTimerRef.current = setTimeout(reveal, 0)
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      setState('idle')
      setTip('')
    }, FEEDBACK_MS)
  }

  const handleClick = async (event: ReactMouseEvent<HTMLButtonElement>) => {
    event.stopPropagation()
    const ok = await copyTextToClipboard(getText())
    report(ok)
    onResult?.(ok)
  }

  const Icon = state === 'copied' ? Check : state === 'failed' ? CircleAlert : Copy

  return (
    <span className="wb-copy">
      <button
        type="button"
        aria-label={iconOnly ? label : undefined}
        title={title ?? (iconOnly ? label : undefined)}
        data-copied={state === 'copied' ? '' : undefined}
        data-failed={state === 'failed' ? '' : undefined}
        onClick={(event) => void handleClick(event)}
        className={`wb-copy-button ${className}`}
      >
        <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        {!iconOnly && <span>{label}</span>}
      </button>
      <span role="status" className="wb-copy-tip" data-placement={tipPlacement}>
        {tip}
      </span>
    </span>
  )
}
