import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useWorkbenchToasts } from '../hooks/useWorkbenchToasts'
import { WorkbenchToastStack } from './WorkbenchToastStack'

function Harness() {
  const { toasts, pushToast, dismissToast } = useWorkbenchToasts()
  return (
    <>
      <button type="button" onClick={() => pushToast('採用した修正を反映しました')}>
        push
      </button>
      <button type="button" onClick={() => pushToast('Word を出力しました')}>
        push-second
      </button>
      <button type="button" onClick={() => pushToast('コピーできませんでした', { tone: 'error' })}>
        push-error
      </button>
      <button type="button" onClick={() => pushToast('読み上げ済みの通知', { announce: false })}>
        push-silent
      </button>
      <WorkbenchToastStack toasts={toasts} onDismiss={dismissToast} regionLabel="通知" closeLabel="通知を閉じる" />
    </>
  )
}

const region = () => screen.getByRole('region', { name: '通知' })
// 読み上げ用のライブリージョンにも同じ文言が入るため、表示中の通知は積み上げ領域の中だけで探す
const stack = () => region().querySelector('.wb-toast-stack') as HTMLElement
const liveRegion = () => region().querySelector('[aria-live="polite"]') as HTMLElement
const push = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

describe('WorkbenchToastStack', () => {
  afterEach(() => {
    vi.useRealTimers()
    Reflect.deleteProperty(document, 'ariaNotify')
    document.querySelectorAll('dialog').forEach((dialog) => dialog.remove())
  })

  it('shows toasts in one labelled region, announces them once without stealing focus, and skips silent ones', () => {
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: 'push' })
    act(() => trigger.focus())

    fireEvent.click(trigger)
    expect(within(stack()).getByText('採用した修正を反映しました')).toBeInTheDocument()
    expect(liveRegion()).toHaveTextContent('採用した修正を反映しました')
    expect(trigger).toHaveFocus()
    // 通知は role="status" を持たず、読み上げは常設のライブリージョンだけが担う
    expect(screen.queryAllByRole('status')).toHaveLength(0)

    push('push-silent')
    expect(within(stack()).getByText('読み上げ済みの通知')).toBeInTheDocument()
    expect(liveRegion()).toHaveTextContent('採用した修正を反映しました')

    // 同じ文言が続いても読み上げ直されるよう、末尾に不可視のスペースを足す
    fireEvent.click(trigger)
    expect(liveRegion().textContent).toBe('採用した修正を反映しました\u00A0')
  })

  it('uses document.ariaNotify when available instead of the fallback live region', () => {
    const ariaNotify = vi.fn()
    Object.defineProperty(document, 'ariaNotify', { configurable: true, value: ariaNotify })
    render(<Harness />)
    push('push')
    expect(ariaNotify).toHaveBeenCalledWith('採用した修正を反映しました')
    expect(liveRegion()).toBeEmptyDOMElement()
  })

  it('closes with an explicit button and moves focus to the next toast, then back to where the user was', () => {
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: 'push' })
    act(() => trigger.focus())
    fireEvent.click(trigger)
    push('push-second')
    const closeButtons = within(region()).getAllByRole('button', { name: '通知を閉じる' })
    expect(closeButtons).toHaveLength(2)

    act(() => closeButtons[0].focus())
    fireEvent.click(closeButtons[0])
    expect(within(stack()).queryByText('採用した修正を反映しました')).not.toBeInTheDocument()
    const remaining = within(region()).getByRole('button', { name: '通知を閉じる' })
    expect(remaining).toHaveFocus()

    fireEvent.click(remaining)
    expect(within(region()).queryByRole('listitem')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('auto-dismisses success toasts, pauses while hovered or focused, and keeps errors until closed', () => {
    vi.useFakeTimers()
    render(<Harness />)
    push('push')
    act(() => vi.advanceTimersByTime(5999))
    expect(within(stack()).getByText('採用した修正を反映しました')).toBeInTheDocument()
    act(() => vi.advanceTimersByTime(1))
    expect(within(stack()).queryByText('採用した修正を反映しました')).not.toBeInTheDocument()

    // キーボードフォーカスが中にある間は閉じない
    push('push')
    const close = within(region()).getByRole('button', { name: '通知を閉じる' })
    act(() => close.focus())
    act(() => vi.advanceTimersByTime(20000))
    expect(within(stack()).getByText('採用した修正を反映しました')).toBeInTheDocument()
    act(() => close.blur())
    act(() => vi.advanceTimersByTime(6000))
    expect(within(stack()).queryByText('採用した修正を反映しました')).not.toBeInTheDocument()

    // ポインターが乗っている間も閉じない
    push('push')
    const toast = within(region()).getByRole('listitem')
    fireEvent.mouseEnter(toast)
    act(() => vi.advanceTimersByTime(20000))
    expect(toast).toHaveAttribute('data-paused')
    fireEvent.mouseLeave(toast)
    act(() => vi.advanceTimersByTime(6000))
    expect(within(region()).queryByRole('listitem')).not.toBeInTheDocument()

    // エラーは閉じるボタンで閉じるまで残す
    push('push-error')
    act(() => vi.advanceTimersByTime(60000))
    expect(within(stack()).getByText('コピーできませんでした')).toBeInTheDocument()
  })

  it('holds new toasts back while a modal dialog is open and surfaces them after it closes', async () => {
    render(<Harness />)
    const dialog = document.createElement('dialog')
    dialog.setAttribute('open', '')
    document.body.append(dialog)
    await act(async () => {})

    push('push')
    expect(within(stack()).queryByText('採用した修正を反映しました')).not.toBeInTheDocument()
    expect(liveRegion()).toBeEmptyDOMElement()

    await act(async () => {
      dialog.removeAttribute('open')
    })
    await waitFor(() => {
      expect(within(stack()).getByText('採用した修正を反映しました')).toBeInTheDocument()
      expect(liveRegion()).toHaveTextContent('採用した修正を反映しました')
    })
  })

  it('falls back to the fixed-position stack when the browser only partially supports the Popover API (N4)', () => {
    // popover 属性は認識しても showPopover / hidePopover の無い環境では、属性を付けずに通知を見せる
    Object.defineProperty(HTMLElement.prototype, 'popover', { configurable: true, get: () => null, set: () => undefined })
    try {
      render(<Harness />)
      expect(region().querySelector('[popover]')).toBeNull()
      push('push')
      expect(within(stack()).getByText('採用した修正を反映しました')).toBeVisible()
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, 'popover')
    }
  })

  it('promotes the stack to the top layer with the Popover API when supported', () => {
    const showPopover = vi.fn()
    const hidePopover = vi.fn()
    const proto = HTMLElement.prototype as unknown as Record<string, unknown>
    Object.defineProperty(HTMLElement.prototype, 'popover', { configurable: true, get: () => null, set: () => undefined })
    const originalShow = proto.showPopover
    const originalHide = proto.hidePopover
    proto.showPopover = showPopover
    proto.hidePopover = hidePopover
    try {
      render(<Harness />)
      const stack = region().querySelector('[popover="manual"]') as HTMLElement
      expect(stack).not.toBeNull()
      push('push')
      expect(showPopover).toHaveBeenCalledTimes(1)
      expect(showPopover.mock.contexts[0]).toBe(stack)
      // jsdom は popover 属性付きの要素を UA スタイルで非表示にするため、閉じるボタンは属性で探す
      fireEvent.click(stack.querySelector('[data-toast-close]') as HTMLElement)
      expect(hidePopover).toHaveBeenCalledTimes(1)
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, 'popover')
      if (originalShow === undefined) Reflect.deleteProperty(proto, 'showPopover')
      else proto.showPopover = originalShow
      if (originalHide === undefined) Reflect.deleteProperty(proto, 'hidePopover')
      else proto.hidePopover = originalHide
    }
  })
})
