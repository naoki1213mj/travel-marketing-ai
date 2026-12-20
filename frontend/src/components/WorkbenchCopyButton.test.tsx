import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WorkbenchCopyButton } from './WorkbenchCopyButton'

const FEEDBACK_MS = 2000

// クリック後の非同期処理（クリップボードへの書き込み → 結果の反映）を進める
const click = async (button: HTMLElement) => {
  await act(async () => {
    fireEvent.click(button)
    for (let i = 0; i < 5; i += 1) await Promise.resolve()
  })
}

describe('WorkbenchCopyButton', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    Reflect.deleteProperty(navigator, 'clipboard')
  })

  it('restarts the feedback timer on rapid clicks and cancels frames and timers only with their own APIs (N3)', async () => {
    vi.useFakeTimers()
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn(async () => undefined) },
    })
    const requestFrame = vi.spyOn(window, 'requestAnimationFrame')
    const cancelFrame = vi.spyOn(window, 'cancelAnimationFrame')
    const setTimer = vi.spyOn(globalThis, 'setTimeout')
    const clearTimer = vi.spyOn(globalThis, 'clearTimeout')
    const { unmount } = render(
      <WorkbenchCopyButton getText={() => '審査結果'} label="コピー" copiedLabel="コピーしました" failedLabel="失敗" />,
    )
    const button = screen.getByRole('button', { name: 'コピー' })
    const frameIds = () => requestFrame.mock.results.map((result) => result.value as number)
    const feedbackTimerIds = () =>
      setTimer.mock.calls.flatMap((call, index) => (call[1] === FEEDBACK_MS ? [setTimer.mock.results[index].value] : []))

    await click(button)
    act(() => vi.advanceTimersByTime(20))
    expect(button).toHaveAttribute('data-copied')

    // 1 回目の表示中にもう一度押すと、終了タイマーを取り消して 2 回目から数え直す
    act(() => vi.advanceTimersByTime(1500))
    await click(button)
    expect(clearTimer).toHaveBeenCalledWith(feedbackTimerIds()[0])
    // 次のフレームを待たずに 3 回目を押すと、予約済みのフレームは cancelAnimationFrame だけで取り消す
    await click(button)
    expect(cancelFrame).toHaveBeenCalledWith(frameIds()[1])
    expect(clearTimer).toHaveBeenCalledWith(feedbackTimerIds()[1])

    // フレームの ID を clearTimeout に、タイマーの ID を cancelAnimationFrame に渡さない
    for (const id of frameIds()) expect(clearTimer).not.toHaveBeenCalledWith(id)
    for (const id of feedbackTimerIds()) expect(cancelFrame).not.toHaveBeenCalledWith(id)

    act(() => vi.advanceTimersByTime(20))
    expect(button).toHaveAttribute('data-copied')
    act(() => vi.advanceTimersByTime(FEEDBACK_MS - 100))
    expect(button).toHaveAttribute('data-copied')
    act(() => vi.advanceTimersByTime(100))
    expect(button).not.toHaveAttribute('data-copied')

    // 表示中に外しても、それぞれの API で後片付けする
    await click(button)
    const pendingFrame = frameIds().at(-1)
    const pendingTimer = feedbackTimerIds().at(-1)
    unmount()
    expect(cancelFrame).toHaveBeenLastCalledWith(pendingFrame)
    expect(clearTimer).toHaveBeenCalledWith(pendingTimer)
  })
})
