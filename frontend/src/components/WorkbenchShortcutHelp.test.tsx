import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { WorkbenchShortcutHelp } from './WorkbenchShortcutHelp'

const t = (key: string) => key

describe('WorkbenchShortcutHelp', () => {
  it('uses its own panel when the browser lacks togglePopover, so the help still opens (N4)', () => {
    // popover と showPopover / hidePopover はあっても togglePopover の無い不完全な実装
    const proto = HTMLElement.prototype as unknown as Record<string, unknown>
    Object.defineProperty(HTMLElement.prototype, 'popover', { configurable: true, get: () => null, set: () => undefined })
    proto.showPopover = vi.fn()
    proto.hidePopover = vi.fn()
    try {
      render(<WorkbenchShortcutHelp t={t} />)
      const trigger = screen.getByRole('button', { name: 'キーボードショートカット' })
      expect(trigger).not.toHaveAttribute('popovertarget')
      expect(document.querySelector('[popover]')).toBeNull()

      fireEvent.click(trigger)
      expect(trigger).toHaveAttribute('aria-expanded', 'true')
      expect(screen.getByRole('group', { name: 'キーボードショートカット' })).toBeVisible()
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, 'popover')
      Reflect.deleteProperty(proto, 'showPopover')
      Reflect.deleteProperty(proto, 'hidePopover')
    }
  })
})
