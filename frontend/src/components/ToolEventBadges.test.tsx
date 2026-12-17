import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ToolEvent } from '../hooks/useSSE'
import { ToolEventBadges } from './ToolEventBadges'

const t = (key: string) => ({
  'tool.source.foundry': 'Microsoft Foundry',
  'tool.source.workiq': 'Work IQ',
  'tool.meta.inferred': 'Inferred',
  'tool.status.auth_required': 'Sign-in required',
  'tool.status.consent_required': 'Consent required',
  'tool.status.unavailable': 'Unavailable',
  'tool.status.timeout': 'Timed out',
  'tool.status.identity_mismatch': 'Identity mismatch',
  'settings.workiq.source.meeting_notes': 'Meeting notes',
  'settings.workiq.source.emails': 'Emails',
  'settings.workiq.source.teams_chats': 'Teams chats',
  'settings.workiq.source.documents_notes': 'Documents / notes',
}[key] ?? key)

describe('ToolEventBadges', () => {
  it('highlights Foundry Web IQ tool events with a dedicated badge', () => {
    const events: ToolEvent[] = [
      {
        tool: 'web_search',
        status: 'completed',
        agent: 'marketing-plan-agent',
        source: 'web_iq',
        provider: 'foundry',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    expect(container.querySelector('[data-tool-kind="foundry-webiq"]')).not.toBeNull()
    expect(screen.getByText('Microsoft Foundry Web IQ')).toBeInTheDocument()
  })

  it('highlights canonical Foundry Work IQ tool events with a dedicated badge', () => {
    const events: ToolEvent[] = [
      {
        tool: 'workiq_foundry_tool',
        status: 'completed',
        agent: 'marketing-plan-agent',
        source: 'workiq',
        provider: 'foundry',
        display_name: 'Work IQ context tools',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    expect(screen.getByText('Work IQ context tools')).toBeInTheDocument()
    expect(screen.getByText('Microsoft Foundry Work IQ')).toBeInTheDocument()
    expect(container.querySelector('[data-tool-kind="foundry-workiq"]')).not.toBeNull()
    expect(container.querySelector('[data-tool-provider="foundry"]')).not.toBeNull()
  })

  it('shows Work IQ source and status badges', () => {
    const events: ToolEvent[] = [
      {
        tool: 'fetch_workplace_context',
        status: 'auth_required',
        agent: 'marketing-plan-agent',
        source: 'workiq',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    expect(screen.getByText('fetch workplace context')).toBeInTheDocument()
    expect(screen.getByText('Work IQ')).toBeInTheDocument()
    expect(screen.getByText('Sign-in required')).toBeInTheDocument()
    expect(container.querySelector('[data-tool-provider="workiq"]')).not.toBeNull()
  })

  it('renders Work IQ source scope labels when provided', () => {
    const events: ToolEvent[] = [
      {
        tool: 'fetch_workplace_context',
        status: 'completed',
        agent: 'marketing-plan-agent',
        source: 'workiq',
        source_scope: ['meeting_notes', 'emails'],
      },
    ]

    render(<ToolEventBadges events={events} t={t} />)

    expect(screen.getByText('Meeting notes')).toBeInTheDocument()
    expect(screen.getByText('Emails')).toBeInTheDocument()
  })

  it('collapses running and completed events for the same tool into one completed badge', () => {
    const events: ToolEvent[] = [
      {
        tool: 'fetch_workplace_context',
        status: 'running',
        agent: 'marketing-plan-agent',
        source: 'workiq',
        started_at: '2026-04-19T05:00:00Z',
      },
      {
        tool: 'fetch_workplace_context',
        status: 'completed',
        agent: 'marketing-plan-agent',
        source: 'workiq',
        started_at: '2026-04-19T05:00:00Z',
        finished_at: '2026-04-19T05:00:02Z',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    expect(container.querySelectorAll('[data-tool-name="fetch_workplace_context"]')).toHaveLength(1)
    expect(container.querySelector('[data-tool-name="fetch_workplace_context"][data-tool-status="completed"]')).not.toBeNull()
  })

  it('collapses duplicate auth badges even when display_name differs', () => {
    const events: ToolEvent[] = [
      {
        tool: 'generate_workplace_context_brief',
        status: 'auth_required',
        agent: 'marketing-plan-agent',
        source: 'workiq',
      },
      {
        tool: 'generate_workplace_context_brief',
        status: 'auth_required',
        agent: 'marketing-plan-agent',
        source: 'workiq',
        display_name: 'Work IQ context tools',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    expect(container.querySelectorAll('[data-tool-name="generate_workplace_context_brief"]')).toHaveLength(1)
    expect(screen.getByText('Sign-in required')).toBeInTheDocument()
  })

  it('settles a running/local -> completed/fabric lifecycle into one badge without a spinner', () => {
    const events: ToolEvent[] = [
      {
        invocation_id: 'inv-sales-1',
        tool: 'search_sales_history',
        status: 'running',
        agent: 'data-search-agent',
        source: 'local',
        provider: 'local',
      },
      {
        invocation_id: 'inv-sales-1',
        tool: 'search_sales_history',
        status: 'completed',
        agent: 'data-search-agent',
        source: 'fabric',
        provider: 'fabric',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    const badges = container.querySelectorAll('[data-tool-name="search_sales_history"]')
    expect(badges).toHaveLength(1)
    expect(badges[0]).toHaveAttribute('data-tool-status', 'completed')
    expect(badges[0]).toHaveAttribute('data-tool-provider', 'fabric')
    expect(container.querySelector('.animate-spin')).toBeNull()
  })

  // rubber-duck Round 4 B4.3: docs/sse-event-schema.md §2.2 の終了 status はすべて spinner を止める
  it.each([
    'completed',
    'failed',
    'timeout',
    'auth_required',
    'consent_required',
    'unavailable',
    'skipped',
    'partial',
  ])('settles running -> %s into one badge without a spinner or provisional fallback', (terminalStatus) => {
    const events: ToolEvent[] = [
      {
        invocation_id: 'inv-terminal',
        tool: 'search_sales_history',
        status: 'running',
        agent: 'data-search-agent',
        error_code: 'ProvisionalTimeout',
        error_message: 'transient retry',
        fallback: 'local-csv',
      },
      {
        invocation_id: 'inv-terminal',
        tool: 'search_sales_history',
        status: terminalStatus,
        agent: 'data-search-agent',
      },
    ]

    const { container } = render(<ToolEventBadges events={events} t={t} />)

    const badges = container.querySelectorAll('[data-tool-name="search_sales_history"]')
    expect(badges).toHaveLength(1)
    expect(badges[0]).toHaveAttribute('data-tool-status', terminalStatus)
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(badges[0].querySelector('[data-tool-status-icon="running"]')).toBeNull()
    expect(screen.queryByText('tool.fallback.local-csv')).toBeNull()
  })

  it.each([
    ['skipped', 'Skipped', 'text-[var(--text-muted)]'],
    ['partial', 'Partially completed', 'text-amber-500'],
  ])('renders %s with a settled status label and icon', (status, label, iconClass) => {
    const statusT = (key: string) => ({
      'tool.status.skipped': 'Skipped',
      'tool.status.partial': 'Partially completed',
    }[key] ?? t(key))

    const { container } = render(
      <ToolEventBadges events={[{ tool: 'generate_promo_video', status, agent: 'video-gen-agent' }]} t={statusT} />,
    )

    expect(screen.getByText(label)).toBeInTheDocument()
    const icon = container.querySelector(`[data-tool-status-icon="${status}"]`)
    expect(icon).not.toBeNull()
    expect(icon).toHaveClass(iconClass)
    expect(icon?.querySelector('svg')).not.toBeNull()
  })
})
