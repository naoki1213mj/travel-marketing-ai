/**
 * SSE クライアント。POST /api/chat に接続し、イベントをハンドラに振り分ける。
 */

import {
  normalizeMarketingPlanRuntime,
  normalizeWorkIqRuntime,
  type ConversationSettings,
  type ModelSettings,
} from '../components/SettingsPanel'
import { getDelegatedApiAuth } from './api-auth'
import { apiUrl } from './api-base'

/** SSE タイムアウト（15 分 — 画像生成と動画待機を考慮） */
const SSE_TIMEOUT_MS = 900_000
const MANAGER_EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

function buildNetworkError(err: unknown): { message: string; code: string } {
  const detail = err instanceof Error && err.message ? `: ${err.message}` : ''
  return { message: `ネットワークエラーが発生しました${detail}`, code: 'NETWORK_ERROR' }
}

function isAbortError(err: unknown, signal?: AbortSignal): boolean {
  return signal?.aborted === true || (err instanceof DOMException && err.name === 'AbortError')
}

function buildWorkIqAuthError(status: string): { message: string; code: string } {
  switch (status) {
    case 'auth_required':
      return { message: 'Work IQ の利用にはサインインが必要です', code: 'WORKIQ_AUTH_REQUIRED' }
    case 'consent_required':
      return { message: 'Work IQ の利用には管理者の同意が必要です', code: 'WORKIQ_CONSENT_REQUIRED' }
    default:
      return { message: 'Work IQ の委任認証を確認できませんでした', code: 'WORKIQ_AUTH_UNAVAILABLE' }
  }
}

export type SSEEventType =
  | 'agent_progress'
  | 'tool_event'
  | 'text'
  | 'image'
  | 'approval_request'
  | 'error'
  | 'done'

export type SSEHandlers = Partial<Record<SSEEventType, (data: unknown) => void>>

export interface RefineContext {
  source?: 'evaluation' | 'post_completion'
  artifactVersion?: number
}

export interface ChatRequestOptions {
  refineContext?: RefineContext
  authInteractionMode?: 'default' | 'silent'
  conversationIsNew?: boolean
}

export type ConnectSSEStartResult = 'started' | 'redirecting' | 'blocked'

interface ParsedSSEBlock {
  type: SSEEventType | null
  rawData: string | null
}

function parseSSEBlock(block: string): ParsedSSEBlock {
  let type: SSEEventType | null = null
  const dataLines: string[] = []

  for (const rawLine of block.split('\n')) {
    const line = rawLine.trimEnd()
    if (!line) continue

    if (line.startsWith('event:')) {
      type = line.slice('event:'.length).trim() as SSEEventType
      continue
    }

    if (line.startsWith('data:')) {
      const value = line.slice('data:'.length)
      dataLines.push(value.startsWith(' ') ? value.slice(1) : value)
    }
  }

  return {
    type,
    rawData: dataLines.length > 0 ? dataLines.join('\n') : null,
  }
}

/**
 * SSE ストリームを読み取る共通処理
 */
async function readSSEStream(
  response: Response,
  handlers: SSEHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const reader = response.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    while (true) {
      if (signal?.aborted) break
      const { done, value } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true }).replace(/\r/g, '')
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''

      for (const block of blocks) {
        if (signal?.aborted) break
        if (!block.trim()) continue
        const { type, rawData } = parseSSEBlock(block)
        if (!type || !rawData) continue

        try {
          const data: unknown = JSON.parse(rawData)
          handlers[type]?.(data)
        } catch {
          handlers.error?.({
            message: 'SSE イベントの解析に失敗しました',
            code: 'INVALID_SSE_EVENT',
          })
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
}

/**
 * タイムアウト付きの AbortSignal を生成する。ユーザー提供の signal があれば合成する。
 */
function buildSignal(userSignal?: AbortSignal): AbortSignal {
  const timeoutSignal = AbortSignal.timeout(SSE_TIMEOUT_MS)
  if (userSignal) {
    return AbortSignal.any([userSignal, timeoutSignal])
  }
  return timeoutSignal
}

/**
 * POST リクエストで SSE ストリームに接続する
 */
export async function connectSSE(
  message: string,
  handlers: SSEHandlers,
  conversationId?: string,
  signal?: AbortSignal,
  settings?: ModelSettings,
  conversationSettings?: ConversationSettings,
  options?: ChatRequestOptions,
): Promise<ConnectSSEStartResult> {
  const combinedSignal = buildSignal(signal)
  const isWorkIqEnabled = conversationSettings?.workIqEnabled === true

  const body: Record<string, unknown> = { message, conversation_id: conversationId }
  if (options?.refineContext) {
    body.refine_context = {
      source: options.refineContext.source,
      artifact_version: options.refineContext.artifactVersion,
    }
  }
  if (settings) {
    const marketingPlanRuntime = normalizeMarketingPlanRuntime(settings.marketingPlanRuntime)
    const workIqRuntime = normalizeWorkIqRuntime(settings.workIqRuntime)
    const trimmedManagerEmail = settings.managerEmail.trim()
    if (settings.managerApprovalEnabled && !MANAGER_EMAIL_PATTERN.test(trimmedManagerEmail)) {
      handlers.error?.({ message: '有効な上司メールアドレスを入力してください', code: 'INVALID_MANAGER_EMAIL' })
      return 'blocked'
    }

    body.settings = {
      model: settings.model,
      temperature: settings.temperature,
      max_tokens: settings.maxTokens,
      top_p: settings.topP,
      iq_search_results: settings.iqSearchResults,
      iq_score_threshold: settings.iqScoreThreshold,
      image_settings: {
        image_model: settings.imageModel,
        image_quality: settings.imageQuality,
        image_width: settings.imageWidth,
        image_height: settings.imageHeight,
      },
    }
    const workflowSettings: Record<string, unknown> = {
      manager_approval_enabled: settings.managerApprovalEnabled,
      manager_email: trimmedManagerEmail,
      marketing_plan_runtime: marketingPlanRuntime,
    }
    if (isWorkIqEnabled) {
      workflowSettings.work_iq_runtime = workIqRuntime
    }
    body.workflow_settings = workflowSettings
  }
  const hasExistingConversation = Boolean(conversationId) && options?.conversationIsNew !== true
  if (conversationSettings && !hasExistingConversation) {
    body.conversation_settings = {
      work_iq_enabled: conversationSettings.workIqEnabled,
      source_scope: conversationSettings.workIqSourceScope,
      work_iq_source_scope: conversationSettings.workIqSourceScope,
    }
  }

  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (isWorkIqEnabled) {
    const workIqRuntime = settings ? normalizeWorkIqRuntime(settings.workIqRuntime) : 'foundry_tool'
    const interactiveAuth = options?.authInteractionMode !== 'silent'
    const delegatedAuth = await getDelegatedApiAuth({
      interactive: interactiveAuth,
      workIqRuntime,
    })
    if (delegatedAuth.status === 'redirecting') {
      return 'redirecting'
    }
    if (delegatedAuth.status !== 'ok') {
      handlers.tool_event?.({
        tool: workIqRuntime === 'foundry_tool' ? 'workiq_foundry_tool' : 'generate_workplace_context_brief',
        status: delegatedAuth.status,
        agent: 'marketing-plan-agent',
        source: 'workiq',
        provider: workIqRuntime === 'foundry_tool' ? 'foundry' : 'workiq',
        source_scope: conversationSettings.workIqSourceScope,
      })
      handlers.error?.(buildWorkIqAuthError(delegatedAuth.status))
      return 'blocked'
    }
    Object.assign(headers, delegatedAuth.headers)
    headers['X-User-Timezone'] = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } else {
    // Work IQ が OFF でもサインイン済みユーザーならサイレントに委任トークンを付与し、
    // Agent1 の Fabric Data Agent OBO が Work IQ トグルに引きずられて降格するのを防ぐ
    try {
      const silentAuth = await getDelegatedApiAuth({
        interactive: false,
        workIqRuntime: 'foundry_tool',
      })
      if (silentAuth.status === 'ok' && silentAuth.headers.Authorization) {
        headers.Authorization = silentAuth.headers.Authorization
      }
    } catch {
      // 匿名利用や未設定時はブロックせず続行
    }
  }

  let response: Response
  try {
    response = await fetch(apiUrl('/api/chat'), {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: combinedSignal,
    })
  } catch (err: unknown) {
    if (isAbortError(err, combinedSignal)) {
      handlers.error?.({ message: 'リクエストがタイムアウトまたはキャンセルされました', code: 'ABORT' })
      return 'blocked'
    }
    handlers.error?.(buildNetworkError(err))
    return 'blocked'
  }

  if (!response.ok) {
    handlers.error?.({ message: `HTTP ${response.status}`, code: 'HTTP_ERROR' })
    return 'blocked'
  }

  try {
    await readSSEStream(response, handlers, combinedSignal)
  } catch (err: unknown) {
    if (isAbortError(err, combinedSignal)) {
      handlers.error?.({ message: 'リクエストがタイムアウトまたはキャンセルされました', code: 'ABORT' })
      return 'blocked'
    }
    handlers.error?.(buildNetworkError(err))
    return 'blocked'
  }
  return 'started'
}

/**
 * 承認レスポンスを送信する
 */
export async function sendApproval(
  threadId: string,
  response: string,
  handlers: SSEHandlers,
  signal?: AbortSignal,
  useDelegatedAuth = false,
  approvalToken?: string,
): Promise<ConnectSSEStartResult> {
  const combinedSignal = buildSignal(signal)
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (useDelegatedAuth) {
    const delegatedAuth = await getDelegatedApiAuth({ interactive: true, workIqRuntime: 'foundry_tool' })
    if (delegatedAuth.status === 'redirecting') {
      return 'redirecting'
    }
    if (delegatedAuth.status !== 'ok') {
      handlers.error?.(buildWorkIqAuthError(delegatedAuth.status))
      return 'blocked'
    }
    Object.assign(headers, delegatedAuth.headers)
  } else {
    try {
      const silentAuth = await getDelegatedApiAuth({ interactive: false, workIqRuntime: 'foundry_tool' })
      if (silentAuth.status === 'ok' && silentAuth.headers.Authorization) {
        headers.Authorization = silentAuth.headers.Authorization
      }
    } catch {
      // 匿名利用や未設定時はブロックせず続行
    }
  }

  const requestBody: Record<string, unknown> = { conversation_id: threadId, response }
  if (approvalToken) {
    requestBody.approval_token = approvalToken
  }

  let res: Response
  try {
    res = await fetch(apiUrl(`/api/chat/${threadId}/approve`), {
      method: 'POST',
      headers,
      body: JSON.stringify(requestBody),
      signal: combinedSignal,
    })
  } catch (err: unknown) {
    if (isAbortError(err, combinedSignal)) {
      handlers.error?.({ message: 'リクエストがタイムアウトまたはキャンセルされました', code: 'ABORT' })
      return 'blocked'
    }
    handlers.error?.(buildNetworkError(err))
    return 'blocked'
  }

  if (!res.ok) {
    handlers.error?.({ message: `HTTP ${res.status}`, code: 'HTTP_ERROR' })
    return 'blocked'
  }

  try {
    await readSSEStream(res, handlers, combinedSignal)
  } catch (err: unknown) {
    if (isAbortError(err, combinedSignal)) {
      handlers.error?.({ message: 'リクエストがタイムアウトまたはキャンセルされました', code: 'ABORT' })
      return 'blocked'
    }
    handlers.error?.(buildNetworkError(err))
    return 'blocked'
  }
  return 'started'
}
