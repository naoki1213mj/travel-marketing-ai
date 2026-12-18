/**
 * Azure 構成図モーダルの開閉と構成サマリの取得を管理するフック。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { ArchitectureSummary } from '../lib/architecture-data'
import { fetchArchitectureSummary } from '../lib/workbench-client'

export function useArchitectureModal(initialOpen: boolean) {
  const [open, setOpen] = useState(initialOpen)
  const [summary, setSummary] = useState<ArchitectureSummary | null>(null)
  const summaryRequestRef = useRef<Promise<void> | null>(null)
  const openModal = useCallback(() => setOpen(true), [])
  const closeModal = useCallback(() => setOpen(false), [])

  // 構成サマリは初回表示時に 1 度だけ取得する
  useEffect(() => {
    if (!open || summaryRequestRef.current) return
    summaryRequestRef.current = fetchArchitectureSummary().then((next) => {
      setSummary(next)
      // 取得できなかった場合は次回表示時に再試行する
      if (!next) summaryRequestRef.current = null
    })
  }, [open])

  return { open, openModal, closeModal, summary }
}
