import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { bootstrapDelegatedApiAuth, getDelegatedApiAuth, resetDelegatedApiAuthCache } from './api-auth'
import { MSAL_CONFIG_CACHE_KEY } from './msal-config-cache'

const originalFetch = global.fetch
const {
  getWorkIqFoundryAuth,
  getWorkIqGraphAuth,
  getWorkIqMcpAuth,
  initMsal,
} = vi.hoisted(() => ({
  getWorkIqFoundryAuth: vi.fn(),
  getWorkIqGraphAuth: vi.fn(),
  getWorkIqMcpAuth: vi.fn(),
  initMsal: vi.fn(async () => {}),
}))

vi.mock('./msal-auth', () => ({
  getWorkIqFoundryAuth,
  getWorkIqGraphAuth,
  getWorkIqMcpAuth,
  initMsal,
}))

describe('getDelegatedApiAuth', () => {
  beforeEach(() => {
    resetDelegatedApiAuthCache()
    window.sessionStorage.clear()
    global.fetch = vi.fn(async () =>
      new Response(JSON.stringify({ client_id: 'client-id', tenant_id: 'tenant-id' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    ) as typeof fetch
    initMsal.mockReset()
    initMsal.mockResolvedValue(undefined)
    getWorkIqFoundryAuth.mockReset()
    getWorkIqGraphAuth.mockReset()
    getWorkIqMcpAuth.mockReset()
    getWorkIqGraphAuth.mockResolvedValue({ token: '', status: 'unavailable' })
    getWorkIqMcpAuth.mockResolvedValue({ token: '', status: 'unavailable' })
  })

  afterEach(() => {
    global.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('uses Foundry user auth and Graph fallback auth for interactive foundry_tool requests', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValue({ token: 'graph-token', status: 'ok' })
    getWorkIqMcpAuth.mockResolvedValue({ token: 'mcp-token', status: 'ok' })

    const result = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })

    expect(initMsal).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' })
    expect(getWorkIqFoundryAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, true)
    expect(getWorkIqMcpAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(getWorkIqGraphAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, true)
    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
        'X-Work-IQ-MCP-Authorization': 'Bearer mcp-token',
        'X-Work-IQ-Graph-Authorization': 'Bearer graph-token',
      },
      status: 'ok',
    })
  })

  it('does not block foundry_tool requests when optional Work IQ MCP auth is unavailable', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqMcpAuth.mockResolvedValue({ token: '', status: 'auth_required' })

    const result = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })

    expect(getWorkIqMcpAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
  })

  it('does not block interactive foundry_tool requests when optional Graph fallback auth is unavailable', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValue({ token: '', status: 'auth_required' })

    const result = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })

    expect(getWorkIqGraphAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, true)
    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
  })

  it('does not block silent foundry_tool requests when optional Graph fallback auth is unavailable', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValue({ token: '', status: 'auth_required' })

    const result = await getDelegatedApiAuth({ interactive: false, workIqRuntime: 'foundry_tool' })

    expect(getWorkIqGraphAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
  })

  it('requires retry when interactive foundry_tool Graph fallback auth redirects', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValue({ token: '', status: 'redirecting' })

    const result = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })

    expect(result).toEqual({
      headers: {},
      status: 'redirecting',
    })
  })

  it('does not block silent foundry_tool requests when optional Graph fallback auth throws', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockRejectedValue(new Error('graph cache failed'))

    const result = await getDelegatedApiAuth({ interactive: false, workIqRuntime: 'foundry_tool' })

    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
    expect(warnSpy).toHaveBeenCalledWith('Optional Work IQ Graph auth failed:', expect.any(Error))
  })

  it('does not block interactive foundry_tool requests when optional Graph fallback auth throws', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockRejectedValue(new Error('graph cache failed'))

    const result = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })

    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
    expect(warnSpy).toHaveBeenCalledWith('Optional Work IQ Graph auth failed:', expect.any(Error))
  })

  it('adds the Work IQ Graph header to foundryOnly requests only when explicitly requested, acquiring it silently', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValue({ token: 'graph-token', status: 'ok' })

    const plain = await getDelegatedApiAuth({ interactive: false, foundryOnly: true })
    expect(plain).toEqual({ headers: { Authorization: 'Bearer foundry-token' }, status: 'ok' })
    expect(getWorkIqGraphAuth).not.toHaveBeenCalled()

    const withGraph = await getDelegatedApiAuth({ interactive: true, foundryOnly: true, includeWorkIqGraph: true })
    expect(getWorkIqGraphAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(getWorkIqMcpAuth).not.toHaveBeenCalled()
    expect(withGraph).toEqual({
      headers: { Authorization: 'Bearer foundry-token', 'X-Work-IQ-Graph-Authorization': 'Bearer graph-token' },
      status: 'ok',
    })
  })

  it('keeps foundryOnly requests working without the Work IQ Graph header when it is unavailable or fails', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })
    getWorkIqGraphAuth.mockResolvedValueOnce({ token: '', status: 'consent_required' })
    getWorkIqGraphAuth.mockRejectedValueOnce(new Error('graph cache failed'))

    for (let attempt = 0; attempt < 2; attempt += 1) {
      const result = await getDelegatedApiAuth({ interactive: false, foundryOnly: true, includeWorkIqGraph: true })
      expect(result).toEqual({ headers: { Authorization: 'Bearer foundry-token' }, status: 'ok' })
    }
    expect(warnSpy).toHaveBeenCalledWith('Optional Work IQ Graph auth failed:', expect.any(Error))

    // 未サインインでは Work IQ のトークンを要求せず、Foundry の状態をそのまま返す
    getWorkIqGraphAuth.mockClear()
    getWorkIqFoundryAuth.mockResolvedValue({ token: null, status: 'auth_required' })
    const anonymous = await getDelegatedApiAuth({ interactive: false, foundryOnly: true, includeWorkIqGraph: true })
    expect(anonymous).toEqual({ headers: {}, status: 'auth_required' })
    expect(getWorkIqGraphAuth).not.toHaveBeenCalled()
  })

  it('uses graph auth for graph_prefetch runtime', async () => {
    getWorkIqGraphAuth.mockResolvedValue({ token: 'graph-token', status: 'ok' })

    const result = await getDelegatedApiAuth({ interactive: false, workIqRuntime: 'graph_prefetch' })

    expect(initMsal).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' })
    expect(getWorkIqGraphAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(result).toEqual({
      headers: { Authorization: 'Bearer graph-token' },
      status: 'ok',
    })
  })

  it('defaults to graph auth when runtime is omitted', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })

    const result = await getDelegatedApiAuth({ interactive: false })

    expect(initMsal).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' })
    expect(getWorkIqFoundryAuth).toHaveBeenCalledWith({ clientId: 'client-id', tenantId: 'tenant-id' }, false)
    expect(result).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
  })

  it('bootstraps redirect handling only once for repeated calls', async () => {
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })

    await getDelegatedApiAuth({ interactive: false })
    await getDelegatedApiAuth({ interactive: false })

    expect(initMsal).toHaveBeenCalledTimes(1)
  })

  it('retries loading MSAL config after an initial bootstrap fetch failure', async () => {
    global.fetch = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValue(new Response(JSON.stringify({ client_id: 'client-id', tenant_id: 'tenant-id' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })

    const firstResult = await getDelegatedApiAuth({ interactive: false })
    const secondResult = await getDelegatedApiAuth({ interactive: false })

    expect(firstResult).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
    expect(secondResult).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
    expect(global.fetch).toHaveBeenCalledTimes(2)
  })

  it('retries bootstrap on a later call when startup config loading initially returns unavailable', async () => {
    global.fetch = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce(new Response(JSON.stringify({ client_id: 'client-id', tenant_id: 'tenant-id' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch

    await bootstrapDelegatedApiAuth()
    await bootstrapDelegatedApiAuth()

    expect(global.fetch).toHaveBeenCalledTimes(2)
    expect(initMsal).toHaveBeenCalledTimes(1)
  })

  it('retries bootstrap after an initial MSAL initialization failure', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    initMsal
      .mockRejectedValueOnce(new Error('redirect bridge failed'))
      .mockResolvedValue(undefined)
    getWorkIqFoundryAuth.mockResolvedValue({ token: 'foundry-token', status: 'ok' })

    const firstResult = await getDelegatedApiAuth({ interactive: false })
    const secondResult = await getDelegatedApiAuth({ interactive: false })

    expect(firstResult).toEqual({
      headers: {
        Authorization: 'Bearer foundry-token',
      },
      status: 'ok',
    })
    expect(secondResult).toEqual(firstResult)
    expect(initMsal).toHaveBeenCalledTimes(2)
    expect(warnSpy).toHaveBeenCalledWith('Delegated auth bootstrap failed:', expect.any(Error))
  })

  it('reuses the cached MSAL config from sessionStorage without refetching voice-config', async () => {
    window.sessionStorage.setItem(MSAL_CONFIG_CACHE_KEY, JSON.stringify({
      clientId: 'cached-client-id',
      tenantId: 'cached-tenant-id',
    }))

    await bootstrapDelegatedApiAuth()

    expect(global.fetch).not.toHaveBeenCalled()
    expect(initMsal).toHaveBeenCalledWith({
      clientId: 'cached-client-id',
      tenantId: 'cached-tenant-id',
    })
  })
})
