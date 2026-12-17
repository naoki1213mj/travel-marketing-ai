import { describe, expect, it } from 'vitest'
import { collectIQBrandStates } from './iq-brand'
import { collapseToolEvents, isSuccessfulToolStatus, normalizeToolEventData, type ToolEvent } from './tool-events'

function lifecycleEvent(overrides: Partial<ToolEvent> & Pick<ToolEvent, 'tool' | 'status'>): ToolEvent {
  return {
    agent: 'data-search-agent',
    step_key: 'data-search-agent',
    version: 1,
    phase: 'tool',
    ...overrides,
  }
}

describe('normalizeToolEventData schema extensions', () => {
  it('preserves optional evidence, chart, trace, debug, source metadata, and ingestion fields', () => {
    const event = normalizeToolEventData(
      {
        tool: 'web_search',
        status: 'completed',
        agent: 'marketing-plan-agent',
        evidence: [{ source: 'web', url: 'https://example.com/report', relevance: 0.8 }],
        charts: [{ chart_type: 'bar', title: '需要' }],
        trace_events: [{ name: 'search.call', duration_ms: 20 }],
        debug_events: [{ message: 'cache hit', level: 'info' }],
        source_metadata: [{ source: 'meeting_notes', count: 2, connector: 'teams' }],
        source_ingestion: [{ source: 'fabric', status: 'completed', items_ingested: 10 }],
      },
      {
        fallbackVersion: 1,
        parseSourceScope: () => undefined,
      },
    )

    expect(event.provider).toBeUndefined()
    expect(event.evidence?.[0].url).toBe('https://example.com/report')
    expect(event.charts?.[0].chart_type).toBe('bar')
    expect(event.trace_events?.[0].name).toBe('search.call')
    expect(event.debug_events?.[0].level).toBe('info')
    expect(event.source_metadata?.[0].connector).toBe('teams')
    expect(event.source_ingestion?.[0].items_ingested).toBe(10)
  })

  // rubber-duck `bug1-fix-critique` non-blocking #1 反映:
  // 旧 backend (commit `c97b811` 以前) は `fabric_data_agent_invocation` などの
  // auxiliary telemetry event に `success` / `no_op` / `fallback` という
  // 非 canonical な status を emit していた。これらが Cosmos に persist された
  // conversation を restore した時、`toolStatusRank()` で rank 0 と判定され
  // chip が spinner のまま固定される。restore 時に canonical な terminal
  // status へ正規化することで、replay 時の stuck-spinner 退化を防ぐ。
  it('normalizes legacy success/succeeded/ok status to canonical completed', () => {
    for (const legacy of ['success', 'succeeded', 'ok']) {
      const event = normalizeToolEventData(
        { tool: 'fabric_data_agent_invocation', status: legacy, agent: 'data-search-agent' },
        { fallbackVersion: 1, parseSourceScope: () => undefined },
      )
      expect(event.status).toBe('completed')
    }
  })

  it('normalizes legacy no_op/noop/fallback status to canonical failed', () => {
    for (const legacy of ['no_op', 'noop', 'fallback']) {
      const event = normalizeToolEventData(
        { tool: 'fabric_data_agent_invocation', status: legacy, agent: 'data-search-agent' },
        { fallbackVersion: 1, parseSourceScope: () => undefined },
      )
      expect(event.status).toBe('failed')
    }
  })

  it('preserves canonical statuses unchanged', () => {
    for (const canonical of ['completed', 'running', 'failed', 'pending', 'queued', 'auth_required', 'error']) {
      const event = normalizeToolEventData(
        { tool: 'query_data_agent', status: canonical, agent: 'data-search-agent' },
        { fallbackVersion: 1, parseSourceScope: () => undefined },
      )
      expect(event.status).toBe(canonical)
    }
  })

  it('preserves a non-empty invocation_id and drops blank or non-string values', () => {
    const options = { fallbackVersion: 1, parseSourceScope: () => undefined }
    const base = { tool: 'query_data_agent', status: 'running', agent: 'data-search-agent' }

    expect(normalizeToolEventData({ ...base, invocation_id: ' inv-1 ' }, options).invocation_id).toBe('inv-1')
    expect(normalizeToolEventData({ ...base, invocation_id: '   ' }, options).invocation_id).toBeUndefined()
    expect(normalizeToolEventData({ ...base, invocation_id: 42 }, options).invocation_id).toBeUndefined()
    expect(normalizeToolEventData(base, options).invocation_id).toBeUndefined()
  })
})

// rubber-duck Round 2 B2.2: backend は running を暫定 attribution で emit し、終了 event で
// 実際の source / provider / fallback に確定させる。running と終了 event が別 badge になって
// spinner が残ったり、running 側の stale な fallback が grounded な終了 event を汚染しないこと。
describe.each([
  ['with invocation_id', true],
  ['without invocation_id', false],
])('collapseToolEvents backend lifecycle sequences (%s)', (_label, withInvocationId) => {
  const invocation = (id: string) => (withInvocationId ? id : undefined)

  it('settles running/local -> completed/fabric into one grounded badge and lights Fabric IQ', () => {
    const events = [
      lifecycleEvent({
        invocation_id: invocation('inv-sales-1'),
        event_id: 'run-1',
        tool: 'search_sales_history',
        status: 'running',
        source: 'local',
        provider: 'local',
        started_at: '2026-12-01T00:00:00Z',
      }),
      lifecycleEvent({
        invocation_id: invocation('inv-sales-1'),
        event_id: 'done-1',
        tool: 'search_sales_history',
        status: 'completed',
        source: 'fabric',
        provider: 'fabric',
        started_at: '2026-12-01T00:00:00Z',
        finished_at: '2026-12-01T00:00:02Z',
        evidence: [{ source: 'fabric', title: 'Fabric SQL sales' }],
      }),
    ]

    const collapsed = collapseToolEvents(events)

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ event_id: 'done-1', status: 'completed', source: 'fabric', provider: 'fabric' })
    expect(collapsed[0].fallback).toBeUndefined()
    expect(collectIQBrandStates(collapsed).fabric_iq).toBe('active')
    expect(collectIQBrandStates(events).fabric_iq).toBe('active')
  })

  it('settles running/fabric_sql -> completed/local CSV fallback into one fallback badge', () => {
    const events = [
      lifecycleEvent({
        invocation_id: invocation('inv-sales-2'),
        tool: 'search_sales_history',
        status: 'running',
        source: 'fabric_sql',
        provider: 'fabric',
      }),
      lifecycleEvent({
        invocation_id: invocation('inv-sales-2'),
        tool: 'search_sales_history',
        status: 'completed',
        source: 'local',
        provider: 'local',
        fallback: 'local-csv',
        evidence: [{ source: 'local', title: 'CSV sales' }],
      }),
    ]

    const collapsed = collapseToolEvents(events)

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ status: 'completed', source: 'local', provider: 'local', fallback: 'local-csv' })
    expect(collectIQBrandStates(collapsed).fabric_iq).toBe('fallback')
    expect(collectIQBrandStates(events).fabric_iq).toBe('fallback')
  })

  it('does not inherit a stale running fallback, error, or evidence onto a grounded Foundry IQ winner', () => {
    const groundedEvidence = [{ source: 'foundry_iq', title: '旅行業法 第12条' }]
    const events = [
      lifecycleEvent({
        invocation_id: invocation('inv-kb-1'),
        agent: 'regulation-check-agent',
        step_key: 'regulation-check-agent',
        tool: 'foundry_iq_search',
        status: 'running',
        source: 'foundry',
        provider: 'foundry',
        fallback: 'local-regulation-rules',
        error_code: 'SearchTimeout',
        error_message: 'transient search timeout',
        evidence: [{ source: 'local-check', title: 'local rules' }],
      }),
      lifecycleEvent({
        invocation_id: invocation('inv-kb-1'),
        agent: 'regulation-check-agent',
        step_key: 'regulation-check-agent',
        tool: 'foundry_iq_search',
        status: 'completed',
        source: 'foundry',
        provider: 'foundry',
        evidence: groundedEvidence,
      }),
    ]

    const collapsed = collapseToolEvents(events)

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ status: 'completed', source: 'foundry', provider: 'foundry' })
    expect(collapsed[0].fallback).toBeUndefined()
    expect(collapsed[0].error_code).toBeUndefined()
    expect(collapsed[0].error_message).toBeUndefined()
    expect(collapsed[0].evidence).toEqual(groundedEvidence)
    expect(collectIQBrandStates(collapsed).foundry_iq).toBe('active')
    expect(collectIQBrandStates(events).foundry_iq).toBe('active')

    const withoutWinnerEvidence = collapseToolEvents([events[0], { ...events[1], evidence: undefined }])
    expect(withoutWinnerEvidence[0].evidence).toBeUndefined()
  })

  it('settles running/foundry -> completed/local-check fallback into one fallback badge', () => {
    const events = [
      lifecycleEvent({
        invocation_id: invocation('inv-kb-2'),
        agent: 'regulation-check-agent',
        step_key: 'regulation-check-agent',
        tool: 'foundry_iq_search',
        status: 'running',
        source: 'foundry',
        provider: 'foundry',
      }),
      lifecycleEvent({
        invocation_id: invocation('inv-kb-2'),
        agent: 'regulation-check-agent',
        step_key: 'regulation-check-agent',
        tool: 'foundry_iq_search',
        status: 'completed',
        source: 'local-check',
        provider: 'local',
        fallback: 'local-regulation-rules',
        evidence: [{ source: 'local-check', title: 'local rules' }],
      }),
    ]

    const collapsed = collapseToolEvents(events)

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({
      status: 'completed',
      source: 'local-check',
      provider: 'local',
      fallback: 'local-regulation-rules',
    })
    expect(collectIQBrandStates(collapsed).foundry_iq).toBe('fallback')
    expect(collectIQBrandStates(events).foundry_iq).toBe('fallback')
  })
})

describe('collapseToolEvents invocation grouping and tie-breaks', () => {
  it('keeps distinct invocations separate and preserves both evidence sets', () => {
    const evidenceA = [{ source: 'foundry_iq', title: '旅行業法' }]
    const evidenceB = [{ source: 'foundry_iq', title: '景品表示法' }]
    const regulationEvent = (overrides: Partial<ToolEvent> & Pick<ToolEvent, 'status'>) => lifecycleEvent({
      agent: 'regulation-check-agent',
      step_key: 'regulation-check-agent',
      tool: 'foundry_iq_search',
      source: 'foundry',
      provider: 'foundry',
      ...overrides,
    })

    const collapsed = collapseToolEvents([
      regulationEvent({ invocation_id: 'inv-a', status: 'running' }),
      regulationEvent({ invocation_id: 'inv-b', status: 'running' }),
      regulationEvent({ invocation_id: 'inv-a', status: 'completed', evidence: evidenceA }),
      regulationEvent({ invocation_id: 'inv-b', status: 'completed', evidence: evidenceB }),
    ])

    expect(collapsed).toHaveLength(2)
    expect(collapsed.map(event => [event.invocation_id, event.status])).toEqual([
      ['inv-a', 'completed'],
      ['inv-b', 'completed'],
    ])
    expect(collapsed[0].evidence).toEqual(evidenceA)
    expect(collapsed[1].evidence).toEqual(evidenceB)
  })

  it('prefers the later finished_at between same-rank terminal events', () => {
    const collapsed = collapseToolEvents([
      lifecycleEvent({ tool: 'search_sales_history', status: 'completed', source: 'fabric', provider: 'fabric', finished_at: '2026-12-01T00:00:01Z' }),
      lifecycleEvent({ tool: 'search_sales_history', status: 'completed', source: 'local', provider: 'local', fallback: 'local-csv', finished_at: '2026-12-01T00:00:05Z' }),
    ])

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ source: 'local', fallback: 'local-csv' })
  })

  it('prefers non-fallback, then evidence-bearing events when finished_at is missing', () => {
    const fallbackFirst = collapseToolEvents([
      lifecycleEvent({ tool: 'search_sales_history', status: 'completed', source: 'local', provider: 'local', fallback: 'local-csv', evidence: [{ source: 'local' }] }),
      lifecycleEvent({ tool: 'search_sales_history', status: 'completed', source: 'fabric', provider: 'fabric' }),
    ])
    expect(fallbackFirst[0]).toMatchObject({ source: 'fabric' })
    expect(fallbackFirst[0].fallback).toBeUndefined()
    expect(fallbackFirst[0].evidence).toBeUndefined()

    const emptyFirst = collapseToolEvents([
      lifecycleEvent({ event_id: 'empty', tool: 'search_sales_history', status: 'completed', source: 'fabric', provider: 'fabric' }),
      lifecycleEvent({ event_id: 'grounded', tool: 'search_sales_history', status: 'completed', source: 'fabric', provider: 'fabric', evidence: [{ source: 'fabric' }] }),
    ])
    expect(emptyFirst[0]).toMatchObject({ event_id: 'grounded', evidence: [{ source: 'fabric' }] })
  })
})

// rubber-duck Round 3 B3.2 / N7: 同一 version・invocation_id なしの Work IQ revision では、
// 終了 status の rank ではなく最後に届いた終了 event を正とし、古い終了 event の error / metadata を引き継がない。
describe('collapseToolEvents terminal transitions (Round 3 B3.2 / N7)', () => {
  const workIqEvent = (overrides: Partial<ToolEvent> & Pick<ToolEvent, 'status'>) => lifecycleEvent({
    agent: 'marketing-plan-agent',
    step_key: 'marketing-plan-agent',
    tool: 'workiq_foundry_tool',
    source: 'workiq',
    provider: 'foundry',
    ...overrides,
  })

  it('settles unavailable -> completed to completed when timestamps are absent', () => {
    const collapsed = collapseToolEvents([
      workIqEvent({ event_id: 'old', status: 'unavailable', fallback: 'legacy_marketing_plan' }),
      workIqEvent({ event_id: 'new', status: 'completed' }),
    ])

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ event_id: 'new', status: 'completed' })
    expect(collapsed[0].fallback).toBeUndefined()
  })

  it('settles completed -> unavailable to unavailable without inheriting stale source_metadata', () => {
    const collapsed = collapseToolEvents([
      workIqEvent({ event_id: 'old', status: 'completed', source_metadata: [{ source: 'emails', status: 'connector_used' }] }),
      workIqEvent({ event_id: 'new', status: 'unavailable' }),
    ])

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0]).toMatchObject({ event_id: 'new', status: 'unavailable' })
    expect(collapsed[0].source_metadata).toBeUndefined()
  })

  it('still prefers the later finished_at over arrival order between terminal events', () => {
    const collapsed = collapseToolEvents([
      workIqEvent({ event_id: 'late', status: 'completed', finished_at: '2026-12-01T00:00:05Z' }),
      workIqEvent({ event_id: 'early', status: 'unavailable', finished_at: '2026-12-01T00:00:01Z' }),
    ])

    expect(collapsed[0]).toMatchObject({ event_id: 'late', status: 'completed' })
  })

  it.each(['failed', 'unavailable'])('does not let a %s winner inherit stale error fields from a provisional event', (status) => {
    const collapsed = collapseToolEvents([
      workIqEvent({ status: 'running', error_code: 'ProvisionalTimeout', error_message: 'transient retry' }),
      workIqEvent({ status }),
    ])

    expect(collapsed).toHaveLength(1)
    expect(collapsed[0].status).toBe(status)
    expect(collapsed[0].error_code).toBeUndefined()
    expect(collapsed[0].error_message).toBeUndefined()
  })
})

// rubber-duck Round 4 B4.3: docs/sse-event-schema.md §2.2 の終了 status はすべて running を上書きして確定させる
const DOCUMENTED_TERMINAL_TOOL_STATUSES = [
  'completed',
  'failed',
  'timeout',
  'auth_required',
  'consent_required',
  'unavailable',
  'skipped',
  'partial',
] as const

describe('collapseToolEvents documented terminal statuses (Round 4 B4.3)', () => {
  it.each(DOCUMENTED_TERMINAL_TOOL_STATUSES)(
    'collapses running -> %s to the terminal status and drops provisional error / fallback fields',
    (terminalStatus) => {
      const collapsed = collapseToolEvents([
        lifecycleEvent({
          invocation_id: 'inv-terminal',
          tool: 'search_sales_history',
          status: 'running',
          error_code: 'ProvisionalTimeout',
          error_message: 'transient retry',
          fallback: 'local-csv',
        }),
        lifecycleEvent({ invocation_id: 'inv-terminal', tool: 'search_sales_history', status: terminalStatus }),
      ])

      expect(collapsed).toHaveLength(1)
      expect(collapsed[0].status).toBe(terminalStatus)
      expect(collapsed[0].error_code).toBeUndefined()
      expect(collapsed[0].error_message).toBeUndefined()
      expect(collapsed[0].fallback).toBeUndefined()
    },
  )

  it.each(['skipped', 'partial'])('does not treat %s as a successful status that lights an IQ tile', (status) => {
    expect(isSuccessfulToolStatus(status)).toBe(false)
    expect(collectIQBrandStates([
      lifecycleEvent({ tool: 'query_data_agent', status, source: 'fabric', provider: 'fabric' }),
    ]).fabric_iq).not.toBe('active')
  })
})
