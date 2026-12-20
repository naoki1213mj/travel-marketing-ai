/**
 * 審査ワークベンチの通知（トースト）キュー。表示は WorkbenchToastStack が担う。
 */

import { useCallback, useRef, useState } from 'react'
import type { WorkbenchToast, WorkbenchToastTone } from '../components/WorkbenchToastStack'

const DEFAULT_DURATION_MS = 6000
const MAX_TOASTS = 3

export interface PushToastOptions {
  tone?: WorkbenchToastTone
  /** 同じ内容を別のライブリージョンで読み上げ済みなら false にして二重に読み上げない */
  announce?: boolean
  /** 自動で閉じるまでのミリ秒。null は手動で閉じるまで残す（既定: エラーは null、それ以外は 6 秒） */
  durationMs?: number | null
}

export function useWorkbenchToasts() {
  const [toasts, setToasts] = useState<WorkbenchToast[]>([])
  const seqRef = useRef(0)

  const pushToast = useCallback((message: string, options: PushToastOptions = {}) => {
    const text = message.trim()
    if (!text) return
    seqRef.current += 1
    const tone = options.tone ?? 'success'
    const toast: WorkbenchToast = {
      id: seqRef.current,
      message: text,
      tone,
      announce: options.announce ?? true,
      durationMs: options.durationMs !== undefined ? options.durationMs : tone === 'error' ? null : DEFAULT_DURATION_MS,
    }
    // 古い通知から押し出し、画面を通知で埋めない
    setToasts((prev) => [...prev, toast].slice(-MAX_TOASTS))
  }, [])

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((toast) => toast.id !== id))
  }, [])

  return { toasts, pushToast, dismissToast }
}
