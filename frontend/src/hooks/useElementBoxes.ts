/**
 * 登録した要素の位置を、基準コンテナからの相対座標で測るフック。
 *
 * 構成図の SVG 線や番号バッジをカードのレイアウトに追従させるために使う。
 * ResizeObserver があればコンテナと各要素の大きさの変化で測り直し、
 * ない環境（jsdom など）ではウィンドウのリサイズで測り直す。
 */
import { useCallback, useLayoutEffect, useRef, useState } from 'react'

export interface ElementBox {
  left: number
  right: number
  top: number
  bottom: number
}

export type ElementBoxes<Id extends string> = Partial<Record<Id, ElementBox>>

function sameBoxes<Id extends string>(previous: ElementBoxes<Id>, next: ElementBoxes<Id>): boolean {
  const previousKeys = Object.keys(previous) as Id[]
  const nextKeys = Object.keys(next) as Id[]
  if (previousKeys.length !== nextKeys.length) return false
  return nextKeys.every((key) => {
    const a = previous[key]
    const b = next[key]
    return (
      a !== undefined &&
      b !== undefined &&
      a.left === b.left &&
      a.right === b.right &&
      a.top === b.top &&
      a.bottom === b.bottom
    )
  })
}

export function useElementBoxes<Id extends string>() {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const elementsRef = useRef(new Map<Id, HTMLElement>())
  const observerRef = useRef<ResizeObserver | null>(null)
  const callbacksRef = useRef(new Map<Id, (element: HTMLElement | null) => void>())
  const [boxes, setBoxes] = useState<ElementBoxes<Id>>({})

  const measure = useCallback(() => {
    const container = containerRef.current
    if (!container) return
    const origin = container.getBoundingClientRect()
    // 開閉アニメーションの transform: scale() 中に測っても、レイアウト上の座標に戻す
    const scaleX = container.offsetWidth > 0 && origin.width > 0 ? origin.width / container.offsetWidth : 1
    const scaleY = container.offsetHeight > 0 && origin.height > 0 ? origin.height / container.offsetHeight : 1
    const next: ElementBoxes<Id> = {}
    for (const [id, node] of elementsRef.current) {
      const rect = node.getBoundingClientRect()
      next[id] = {
        left: (rect.left - origin.left) / scaleX,
        right: (rect.right - origin.left) / scaleX,
        top: (rect.top - origin.top) / scaleY,
        bottom: (rect.bottom - origin.top) / scaleY,
      }
    }
    setBoxes((previous) => (sameBoxes(previous, next) ? previous : next))
  }, [])

  useLayoutEffect(() => {
    const container = containerRef.current
    if (!container) return
    if (typeof ResizeObserver === 'undefined') {
      const schedule = window.requestAnimationFrame?.bind(window) ?? ((callback: () => void) => window.setTimeout(callback, 0))
      const cancel = window.cancelAnimationFrame?.bind(window) ?? window.clearTimeout.bind(window)
      const frame = schedule(measure)
      window.addEventListener('resize', measure)
      return () => {
        cancel(frame)
        window.removeEventListener('resize', measure)
      }
    }
    // observe() 直後の初回通知で最初の計測も行われる
    const observer = new ResizeObserver(() => measure())
    observerRef.current = observer
    observer.observe(container)
    for (const node of elementsRef.current.values()) observer.observe(node)
    return () => {
      observer.disconnect()
      observerRef.current = null
    }
  }, [measure])

  /** id ごとに安定した ref コールバックを返す（再レンダーで付け外しが起きないようにする） */
  const register = useCallback((id: Id) => {
    const cached = callbacksRef.current.get(id)
    if (cached) return cached
    const callback = (element: HTMLElement | null) => {
      const previous = elementsRef.current.get(id)
      if (previous && previous !== element) observerRef.current?.unobserve(previous)
      if (element) {
        elementsRef.current.set(id, element)
        observerRef.current?.observe(element)
      } else {
        elementsRef.current.delete(id)
      }
    }
    callbacksRef.current.set(id, callback)
    return callback
  }, [])

  /** 登録済みの要素を返す（イベントハンドラーやエフェクトの中で使う） */
  const elementFor = useCallback((id: Id): HTMLElement | undefined => elementsRef.current.get(id), [])

  return { containerRef, boxes, register, elementFor, measure }
}
