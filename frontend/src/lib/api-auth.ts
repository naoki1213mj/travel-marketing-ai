import { getWorkIqFoundryAuth, getWorkIqGraphAuth, getWorkIqMcpAuth, initMsal, type DelegatedAuthStatus } from './msal-auth'
import { apiUrl } from './api-base'
import {
  normalizeMsalConfig,
  readCachedMsalConfig,
  writeCachedMsalConfig,
  type MsalConfig,
} from './msal-config-cache'

let cachedMsalConfig: MsalConfig | null = null
let cachedMsalConfigPromise: Promise<MsalConfig | null> | null = null
let delegatedAuthBootstrapped = false
let delegatedAuthBootstrapPromise: Promise<void> | null = null

async function getMsalConfig(): Promise<MsalConfig | null> {
  if (cachedMsalConfig) {
    return cachedMsalConfig
  }

  const cachedStoredConfig = readCachedMsalConfig()
  if (cachedStoredConfig) {
    cachedMsalConfig = cachedStoredConfig
    return cachedStoredConfig
  }

  if (!cachedMsalConfigPromise) {
    cachedMsalConfigPromise = (async () => {
      try {
        const response = await fetch(apiUrl('/api/voice-config'))
        if (!response.ok) return null
        const config = normalizeMsalConfig(await response.json())
        if (config) {
          cachedMsalConfig = config
          writeCachedMsalConfig(config)
        }
        return config
      } catch {
        return null
      } finally {
        cachedMsalConfigPromise = null
      }
    })()
  }
  return cachedMsalConfigPromise
}

export async function bootstrapDelegatedApiAuth(): Promise<void> {
  if (delegatedAuthBootstrapped) {
    return
  }
  if (!delegatedAuthBootstrapPromise) {
    delegatedAuthBootstrapPromise = (async () => {
      const config = await getMsalConfig()
      if (!config) return
      await initMsal(config)
      delegatedAuthBootstrapped = true
    })()
  }

  try {
    await delegatedAuthBootstrapPromise
  } finally {
    delegatedAuthBootstrapPromise = null
  }
}

export interface DelegatedApiAuthResult {
  headers: Record<string, string>
  status: DelegatedAuthStatus
}

/**
 * `foundryOnly` は Foundry 向けの Authorization だけを返す（Work IQ MCP / Graph のトークンは取得しない）。
 * `includeWorkIqGraph` を併用すると、サインイン済みで同意済みの場合に限り Work IQ（Microsoft Graph）委任トークンを
 * 非対話で取得して `X-Work-IQ-Graph-Authorization` に載せる（未サインイン・未同意・失敗時は付けずに続行し、リダイレクトしない）。
 */
export async function getDelegatedApiAuth(
  options?: {
    interactive?: boolean
    workIqRuntime?: 'graph_prefetch' | 'foundry_tool'
    foundryOnly?: boolean
    includeWorkIqGraph?: boolean
  },
): Promise<DelegatedApiAuthResult> {
  try {
    await bootstrapDelegatedApiAuth()
  } catch (error) {
    console.warn('Delegated auth bootstrap failed:', error)
  }
  const config = await getMsalConfig()
  if (!config) {
    return { headers: {}, status: 'unavailable' }
  }

  const runtime = options?.workIqRuntime === 'graph_prefetch' ? 'graph_prefetch' : 'foundry_tool'
  if (runtime === 'graph_prefetch' && !options?.foundryOnly) {
    const result = await getWorkIqGraphAuth(config, options?.interactive === true)
    return {
      headers: result.token ? { Authorization: `Bearer ${result.token}` } : {},
      status: result.status,
    }
  }

  const foundryResult = await getWorkIqFoundryAuth(config, options?.interactive === true)
  if (foundryResult.status !== 'ok') {
    return {
      headers: foundryResult.token ? { Authorization: `Bearer ${foundryResult.token}` } : {},
      status: foundryResult.status,
    }
  }
  const headers: Record<string, string> = foundryResult.token ? { Authorization: `Bearer ${foundryResult.token}` } : {}
  if (options?.foundryOnly) {
    if (options.includeWorkIqGraph) {
      try {
        const graphResult = await getWorkIqGraphAuth(config, false)
        if (graphResult.status === 'ok' && graphResult.token) {
          headers['X-Work-IQ-Graph-Authorization'] = `Bearer ${graphResult.token}`
        }
      } catch (error) {
        console.warn('Optional Work IQ Graph auth failed:', error)
      }
    }
    return { headers, status: 'ok' }
  }
  try {
    const mcpResult = await getWorkIqMcpAuth(config, false)
    if (mcpResult.status === 'ok' && mcpResult.token) {
      headers['X-Work-IQ-MCP-Authorization'] = `Bearer ${mcpResult.token}`
    }
  } catch (error) {
    console.warn('Optional Work IQ MCP auth failed:', error)
  }
  try {
    const graphResult = await getWorkIqGraphAuth(config, options?.interactive === true)
    if (graphResult.status === 'ok' && graphResult.token) {
      headers['X-Work-IQ-Graph-Authorization'] = `Bearer ${graphResult.token}`
    } else if (graphResult.status === 'redirecting') {
      return {
        headers: {},
        status: graphResult.status,
      }
    }
  } catch (error) {
    console.warn('Optional Work IQ Graph auth failed:', error)
  }
  return {
    headers,
    status: 'ok',
  }
}

export async function getDelegatedApiHeaders(options?: { interactive?: boolean }): Promise<Record<string, string>> {
  return (await getDelegatedApiAuth(options)).headers
}

export function resetDelegatedApiAuthCache(): void {
  cachedMsalConfig = null
  cachedMsalConfigPromise = null
  delegatedAuthBootstrapped = false
  delegatedAuthBootstrapPromise = null
}
