import { describe, expect, it } from 'vitest'
import type { EvidenceItem } from './event-schemas'
import type { ToolEvent } from './tool-events'
import { classifyEvidence, classifyToolEvent, collectActiveIQBrands, collectIQBrandStates, hasIQAttempted } from './iq-brand'

function ev(overrides: Partial<EvidenceItem> = {}): EvidenceItem {
  return {
    id: 'e1',
    title: 't',
    source: 'fabric',
    ...overrides,
  } as EvidenceItem
}

function te(overrides: Partial<ToolEvent> = {}): ToolEvent {
  return {
    id: 't1',
    tool: 'query_data_agent',
    status: 'completed',
    agent: 'data-search-agent',
    version: 1,
    ...overrides,
  } as ToolEvent
}

describe('classifyEvidence', () => {
  it('returns fabric_iq for fabric source', () => {
    expect(classifyEvidence(ev({ source: 'fabric' }))).toBe('fabric_iq')
    expect(classifyEvidence(ev({ source: 'fabric_data_agent' }))).toBe('fabric_iq')
    expect(classifyEvidence(ev({ source: 'fabric_sql' }))).toBe('fabric_iq')
  })

  it('returns foundry_iq for foundry/azure_ai_search source', () => {
    expect(classifyEvidence(ev({ source: 'foundry_iq' }))).toBe('foundry_iq')
    expect(classifyEvidence(ev({ source: 'azure_ai_search' }))).toBe('foundry_iq')
    expect(classifyEvidence(ev({ source: 'foundry' }))).toBe('foundry_iq')
  })

  it('returns work_iq for workiq source (B2 evidence cards)', () => {
    expect(classifyEvidence(ev({ source: 'workiq' }))).toBe('work_iq')
    expect(classifyEvidence(ev({ source: 'work_iq' }))).toBe('work_iq')
  })

  it('returns web_iq for explicit web_iq or Foundry-grounded web evidence only', () => {
    expect(classifyEvidence(ev({ source: 'web_iq' }))).toBe('web_iq')
    expect(
      classifyEvidence(ev({ source: 'web', metadata: { provider: 'foundry_web_search' } })),
    ).toBe('web_iq')
  })

  it('returns null for local / fallback / unattributed web (silent fallback signals)', () => {
    expect(classifyEvidence(ev({ source: 'local' }))).toBeNull()
    expect(classifyEvidence(ev({ source: 'local-check' }))).toBeNull()
    expect(classifyEvidence(ev({ source: 'fallback' }))).toBeNull()
    expect(classifyEvidence(ev({ source: 'web' }))).toBeNull()
  })
})

describe('classifyToolEvent', () => {
  it('classifies query_data_agent → fabric_iq when completed', () => {
    expect(classifyToolEvent(te({ tool: 'query_data_agent' }))).toBe('fabric_iq')
  })

  it('returns null when query_data_agent failed or fell back', () => {
    expect(classifyToolEvent(te({ tool: 'query_data_agent', status: 'failed' }))).toBeNull()
    expect(classifyToolEvent(te({ tool: 'query_data_agent', fallback: 'csv' }))).toBeNull()
  })

  it('classifies foundry_iq_search and search_knowledge_base → foundry_iq', () => {
    expect(classifyToolEvent(te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent' }))).toBe('foundry_iq')
    expect(classifyToolEvent(te({ tool: 'search_knowledge_base', agent: 'regulation-check-agent' }))).toBe('foundry_iq')
  })

  it('classifies Foundry-grounded web_search → web_iq, but rejects local/mock or ungrounded legacy fallbacks', () => {
    expect(
      classifyToolEvent(te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' })),
    ).toBe('web_iq')
    expect(
      classifyToolEvent(te({ tool: 'web_search', agent: 'regulation-check-agent', source: 'foundry', provider: 'foundry' })),
    ).toBe('web_iq')
    expect(
      classifyToolEvent(te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'local', provider: 'local' })),
    ).toBeNull()
    expect(
      classifyToolEvent(te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'local' })),
    ).toBeNull()
    expect(
      classifyToolEvent(te({ tool: 'web_search', status: 'timeout', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' })),
    ).toBeNull()
    expect(
      classifyToolEvent(te({ tool: 'web_search', status: 'running', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' })),
    ).toBeNull()
    expect(classifyToolEvent(te({ tool: 'web_search', agent: 'marketing-plan-agent' }))).toBeNull()
    expect(classifyToolEvent(te({ tool: 'search_market_trends', agent: 'marketing-plan-agent' }))).toBeNull()
    expect(classifyToolEvent(te({ tool: 'search_safety_info', agent: 'regulation-check-agent' }))).toBeNull()
  })

  it('classifies workiq_foundry_tool → work_iq', () => {
    expect(classifyToolEvent(te({ tool: 'workiq_foundry_tool', agent: 'marketing-plan-agent' }))).toBe('work_iq')
    expect(classifyToolEvent(te({ tool: 'generate_workplace_context_brief', agent: 'marketing-plan-agent' }))).toBe('work_iq')
  })

  it('does not classify the standard foundry_prompt_agent run as Work IQ (Work IQ OFF false-positive)', () => {
    const promptAgentEvent = te({
      tool: 'foundry_prompt_agent',
      agent: 'marketing-plan-agent',
      source: 'foundry',
      provider: 'foundry',
    })
    expect(classifyToolEvent(promptAgentEvent)).toBeNull()
    expect(collectActiveIQBrands([promptAgentEvent]).has('work_iq')).toBe(false)
    expect(hasIQAttempted([promptAgentEvent], 'work_iq')).toBe(false)
    expect(collectIQBrandStates([promptAgentEvent]).work_iq).toBe('idle')
  })

  it('classifies search_sales_history based on evidence source', () => {
    const fabricEvent = te({
      tool: 'search_sales_history',
      agent: 'data-search-agent',
      evidence: [ev({ source: 'fabric' })],
    } as Partial<ToolEvent>)
    expect(classifyToolEvent(fabricEvent)).toBe('fabric_iq')

    const localEvent = te({
      tool: 'search_sales_history',
      agent: 'data-search-agent',
      evidence: [ev({ source: 'local' })],
    } as Partial<ToolEvent>)
    expect(classifyToolEvent(localEvent)).toBeNull()
  })
})

describe('collectActiveIQBrands', () => {
  it('aggregates all 4 unique IQ brands across tool and evidence', () => {
    const events: ToolEvent[] = [
      te({ tool: 'query_data_agent', agent: 'data-search-agent' }),
      te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent' }),
      te({ tool: 'workiq_foundry_tool', agent: 'marketing-plan-agent' }),
      te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' }),
    ]
    const brands = collectActiveIQBrands(events)
    expect(brands.has('fabric_iq')).toBe(true)
    expect(brands.has('foundry_iq')).toBe(true)
    expect(brands.has('work_iq')).toBe(true)
    expect(brands.has('web_iq')).toBe(true)
    expect(brands.size).toBe(4)
  })

  it('does not include IQ brands from failed/fallback/local/incomplete tools, including their evidence (rubber-duck #4)', () => {
    const events: ToolEvent[] = [
      te({ tool: 'query_data_agent', status: 'failed', evidence: [ev({ source: 'fabric' })] } as Partial<ToolEvent>),
      te({ tool: 'foundry_iq_search', fallback: 'static', evidence: [ev({ source: 'foundry_iq' })] } as Partial<ToolEvent>),
      te({ tool: 'web_search', status: 'timeout', source: 'web_iq', provider: 'foundry', evidence: [ev({ source: 'web_iq' })] } as Partial<ToolEvent>),
      te({ tool: 'web_search', status: 'completed', source: 'local', provider: 'local', evidence: [ev({ source: 'web_iq' })] } as Partial<ToolEvent>),
    ]
    const brands = collectActiveIQBrands(events)
    expect(brands.size).toBe(0)
  })
})

describe('collectIQBrandStates', () => {
  it('returns idle for all 4 IQs when nothing has run yet', () => {
    expect(collectIQBrandStates([])).toEqual({
      work_iq: 'idle',
      fabric_iq: 'idle',
      foundry_iq: 'idle',
      web_iq: 'idle',
    })
  })

  it('returns active for all 4 IQs only when each is Azure-grounded', () => {
    const states = collectIQBrandStates([
      te({ tool: 'query_data_agent', agent: 'data-search-agent' }),
      te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent', source: 'foundry', provider: 'foundry' }),
      te({ tool: 'workiq_foundry_tool', agent: 'marketing-plan-agent', source: 'workiq', provider: 'foundry' }),
      te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' }),
    ])
    expect(states).toEqual({
      work_iq: 'active',
      fabric_iq: 'active',
      foundry_iq: 'active',
      web_iq: 'active',
    })
  })

  it('marks Fabric IQ as fallback when sales/review search fell back to local CSV', () => {
    const states = collectIQBrandStates([
      te({
        tool: 'search_sales_history',
        source: 'local',
        fallback: 'local-csv',
        evidence: [ev({ source: 'local' })],
      } as Partial<ToolEvent>),
      te({ tool: 'search_customer_reviews', evidence: [ev({ source: 'local' })] } as Partial<ToolEvent>),
    ])
    expect(states.fabric_iq).toBe('fallback')
    expect(states.foundry_iq).toBe('idle')
  })

  it('marks Fabric IQ as fallback for local-csv and fabric-data-agent-unavailable query_data_agent fallbacks', () => {
    for (const fallback of ['local-csv', 'fabric-data-agent-unavailable']) {
      expect(
        collectIQBrandStates([te({ tool: 'query_data_agent', source: 'local', provider: 'local', fallback })]).fabric_iq,
      ).toBe('fallback')
    }
  })

  it('marks Fabric IQ as fallback when query_data_agent failed, but keeps it idle while still running', () => {
    expect(collectIQBrandStates([te({ tool: 'query_data_agent', status: 'failed' })]).fabric_iq).toBe('fallback')
    expect(collectIQBrandStates([te({ tool: 'query_data_agent', status: 'running' })]).fabric_iq).toBe('idle')
    expect(
      collectIQBrandStates([te({ tool: 'search_sales_history', status: 'running', source: 'local' })]).fabric_iq,
    ).toBe('idle')
  })

  it('prefers active over fallback when any Fabric event is Azure-grounded', () => {
    const states = collectIQBrandStates([
      te({ tool: 'search_sales_history', evidence: [ev({ source: 'local' })] } as Partial<ToolEvent>),
      te({ tool: 'search_customer_reviews', evidence: [ev({ source: 'fabric' })] } as Partial<ToolEvent>),
    ])
    expect(states.fabric_iq).toBe('active')
  })

  it('marks Foundry IQ as fallback for static knowledge-base fallbacks and failures', () => {
    expect(
      collectIQBrandStates([
        te({ tool: 'search_knowledge_base', agent: 'regulation-check-agent', fallback: 'static' }),
      ]).foundry_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([
        te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent', status: 'timeout', source: 'foundry' }),
      ]).foundry_iq,
    ).toBe('fallback')
  })

  it('marks Work IQ as fallback for auth/timeout failures, but idle for foundry_prompt_agent alone', () => {
    expect(
      collectIQBrandStates([
        te({ tool: 'workiq_foundry_tool', status: 'auth_required', agent: 'marketing-plan-agent', source: 'workiq', provider: 'foundry' }),
      ]).work_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([
        te({ tool: 'generate_workplace_context_brief', status: 'failed', agent: 'marketing-plan-agent', source: 'workiq' }),
      ]).work_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([
        te({ tool: 'foundry_prompt_agent', status: 'failed', agent: 'marketing-plan-agent', source: 'foundry', provider: 'foundry' }),
      ]).work_iq,
    ).toBe('idle')
  })

  // rubber-duck Round 3 B3.2: Work IQ は revision ごとに 1 回なので最新の終了 event を権威とする
  describe('latest terminal Work IQ outcome (Round 3 B3.2)', () => {
    const workIq = (overrides: Partial<ToolEvent>) => te({
      tool: 'workiq_foundry_tool',
      agent: 'marketing-plan-agent',
      source: 'workiq',
      provider: 'foundry',
      ...overrides,
    })

    it.each([
      ['unavailable legacy fallback', { status: 'unavailable', fallback: 'legacy_marketing_plan' }],
      ['failed', { status: 'failed' }],
      ['auth_required', { status: 'auth_required' }],
      ['timeout', { status: 'timeout' }],
    ])('resolves completed -> %s to fallback and drops Work IQ from active brands', (_label, latest) => {
      const events = [workIq({ status: 'completed' }), workIq(latest)]

      expect(collectIQBrandStates(events).work_iq).toBe('fallback')
      expect(collectActiveIQBrands(events).has('work_iq')).toBe(false)
    })

    it.each(['partial', 'skipped'] as const)(
      'resolves completed -> %s to fallback and drops Work IQ from active brands (Round 5 B5.3)',
      (status) => {
        const events = [workIq({ status: 'completed' }), workIq({ status })]

        expect(collectIQBrandStates(events).work_iq).toBe('fallback')
        expect(collectActiveIQBrands(events).has('work_iq')).toBe(false)
      },
    )

    it('resolves unavailable -> completed to active', () => {
      const events = [
        workIq({ status: 'unavailable', fallback: 'legacy_marketing_plan' }),
        workIq({ status: 'completed' }),
      ]

      expect(collectIQBrandStates(events).work_iq).toBe('active')
      expect(collectActiveIQBrands(events).has('work_iq')).toBe(true)
    })

    it('orders Work IQ outcomes by finished_at before arrival order', () => {
      const events = [
        workIq({ status: 'completed', finished_at: '2026-12-01T00:00:05Z' }),
        workIq({ status: 'unavailable', finished_at: '2026-12-01T00:00:01Z' }),
      ]

      expect(collectIQBrandStates(events).work_iq).toBe('active')
    })

    it('keeps multi-tool aggregation for Fabric IQ and Foundry IQ when a later tool succeeds', () => {
      const states = collectIQBrandStates([
        te({ tool: 'query_data_agent', status: 'failed' }),
        te({ tool: 'search_sales_history', evidence: [ev({ source: 'fabric_sql' })] } as Partial<ToolEvent>),
        te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent', status: 'failed', source: 'foundry' }),
        te({ tool: 'foundry_iq_search', agent: 'regulation-check-agent', source: 'foundry', provider: 'foundry' }),
      ])

      expect(states.fabric_iq).toBe('active')
      expect(states.foundry_iq).toBe('active')
    })
  })

  it('marks Web IQ as fallback for local/ungrounded searches and timeouts', () => {
    expect(
      collectIQBrandStates([
        te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'local', provider: 'local' }),
      ]).web_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([te({ tool: 'search_market_trends', agent: 'marketing-plan-agent' })]).web_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([
        te({ tool: 'web_search', status: 'timeout', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' }),
      ]).web_iq,
    ).toBe('fallback')
    expect(
      collectIQBrandStates([
        te({ tool: 'web_search', status: 'running', agent: 'marketing-plan-agent', source: 'web_iq', provider: 'foundry' }),
      ]).web_iq,
    ).toBe('idle')
  })
})

describe('hasIQAttempted (rubber-duck pr1-impl-critique non-blocking #3)', () => {
  it('returns true for fabric_iq when query_data_agent fired (even on failure)', () => {
    const events: ToolEvent[] = [
      te({ tool: 'query_data_agent', status: 'failed' } as Partial<ToolEvent>),
    ]
    expect(hasIQAttempted(events, 'fabric_iq')).toBe(true)
  })

  it('returns true for fabric_iq when search_sales_history fired (even with no Fabric evidence)', () => {
    const events: ToolEvent[] = [
      te({ tool: 'search_sales_history', status: 'completed', evidence: [] } as Partial<ToolEvent>),
    ]
    expect(hasIQAttempted(events, 'fabric_iq')).toBe(true)
  })

  it('returns true for foundry_iq when search_knowledge_base fired (even on fallback)', () => {
    const events: ToolEvent[] = [
      te({ tool: 'search_knowledge_base', fallback: 'static', agent: 'regulation-check-agent' } as Partial<ToolEvent>),
    ]
    expect(hasIQAttempted(events, 'foundry_iq')).toBe(true)
  })

  it('returns true for work_iq when workiq_foundry_tool fired', () => {
    const events: ToolEvent[] = [
      te({ tool: 'workiq_foundry_tool', status: 'completed', agent: 'marketing-plan-agent' } as Partial<ToolEvent>),
    ]
    expect(hasIQAttempted(events, 'work_iq')).toBe(true)
  })

  it('returns false when no tool from the IQ family was ever attempted', () => {
    const events: ToolEvent[] = [
      te({ tool: 'search_market_trends', status: 'completed' } as Partial<ToolEvent>),
    ]
    expect(hasIQAttempted(events, 'fabric_iq')).toBe(false)
    expect(hasIQAttempted(events, 'foundry_iq')).toBe(false)
    expect(hasIQAttempted(events, 'work_iq')).toBe(false)
  })

  it('returns true for web_iq when non-local web_search fired, and false for local mock web_search', () => {
    expect(
      hasIQAttempted([te({ tool: 'web_search', status: 'completed', source: 'web_iq', provider: 'foundry' })], 'web_iq'),
    ).toBe(true)
    expect(
      hasIQAttempted([te({ tool: 'web_search', status: 'completed', source: 'local', provider: 'local' })], 'web_iq'),
    ).toBe(false)
  })

  it('keeps fabric_iq attempted for explicit local CSV / Data Agent unavailable fallbacks (N1)', () => {
    for (const tool of ['query_data_agent', 'search_sales_history', 'search_customer_reviews']) {
      for (const fallback of ['local-csv', 'fabric-data-agent-unavailable']) {
        expect(
          hasIQAttempted([te({ tool, source: 'local', provider: 'local', fallback })], 'fabric_iq'),
        ).toBe(true)
      }
    }
    expect(
      hasIQAttempted([te({ tool: 'search_sales_history', source: 'local', provider: 'local' })], 'fabric_iq'),
    ).toBe(false)
    expect(
      hasIQAttempted([te({ tool: 'search_sales_history', source: 'local', provider: 'local', fallback: '  ' })], 'fabric_iq'),
    ).toBe(false)
  })

  it('keeps foundry_iq / work_iq / web_iq attempted only for their own explicit local fallbacks (N1)', () => {
    const foundryLocal = te({
      tool: 'foundry_iq_search',
      agent: 'regulation-check-agent',
      source: 'local-check',
      provider: 'local',
      fallback: 'local-regulation-rules',
    })
    expect(hasIQAttempted([foundryLocal], 'foundry_iq')).toBe(true)
    expect(hasIQAttempted([foundryLocal], 'fabric_iq')).toBe(false)
    expect(
      hasIQAttempted(
        [te({ tool: 'workiq_graph_prefetch', agent: 'marketing-plan-agent', source: 'local', provider: 'local', fallback: 'legacy_marketing_plan' })],
        'work_iq',
      ),
    ).toBe(true)
    expect(
      hasIQAttempted(
        [te({ tool: 'web_search', agent: 'marketing-plan-agent', source: 'local', provider: 'local', fallback: 'static' })],
        'web_iq',
      ),
    ).toBe(true)
    expect(
      hasIQAttempted(
        [te({ tool: 'search_market_trends', agent: 'marketing-plan-agent', source: 'local', provider: 'local', fallback: 'static' })],
        'web_iq',
      ),
    ).toBe(false)
  })

  it('returns false for empty event list', () => {
    expect(hasIQAttempted([], 'fabric_iq')).toBe(false)
    expect(hasIQAttempted([], 'web_iq')).toBe(false)
  })
})
