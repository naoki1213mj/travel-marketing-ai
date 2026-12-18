/**
 * URL から製品面（日常の審査ワークベンチ / 旅行 4IQ ショーケース / 上長承認ポータル）と表示オプションを読み取る。
 */

export type AppMode = 'pipeline' | 'workbench'

export interface ManagerPortalRequest {
  conversationId: string
  approvalToken: string
}

// 旅行 4IQ ショーケースを単独で開く ?mode= の値（pipeline は旧ブックマーク互換のエイリアス）
const SHOWCASE_MODE_VALUES: ReadonlySet<string> = new Set(['showcase', 'pipeline'])
// 管理者・SE ツールを開くクエリ（presenter / demo は旧ブックマーク互換のエイリアス）
const ADMIN_QUERY_KEYS = ['admin', 'presenter', 'demo'] as const
// Azure 構成図を初期表示するクエリ（デモ・動画共有用）
const ARCHITECTURE_QUERY_KEY = 'arch'

export function readAppMode(search: string): AppMode {
  const mode = new URLSearchParams(search).get('mode')?.trim().toLowerCase() ?? ''
  return SHOWCASE_MODE_VALUES.has(mode) ? 'pipeline' : 'workbench'
}

export function readAdminMode(search: string): boolean {
  const params = new URLSearchParams(search)
  return ADMIN_QUERY_KEYS.some((key) => params.get(key)?.trim() === '1')
}

export function readArchitectureOpenRequest(search: string): boolean {
  return new URLSearchParams(search).get(ARCHITECTURE_QUERY_KEY)?.trim().toLowerCase() === 'open'
}

export function readInitialWorkbenchDomain(search: string): string | undefined {
  return new URLSearchParams(search).get('domain')?.trim().toLowerCase() || undefined
}

// 承認 token は URL ハッシュでだけ受け取り、サーバーログや Referer に残さない
export function readManagerPortalRequest(search: string, hash: string): ManagerPortalRequest | null {
  const conversationId = new URLSearchParams(search).get('manager_conversation_id')?.trim() || ''
  const hashParams = new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash)
  const approvalToken = hashParams.get('manager_approval_token')?.trim() || ''
  return conversationId && approvalToken ? { conversationId, approvalToken } : null
}

/** 管理・提案モードを抜けた後に共有しても管理ツールや構成図が開かない URL を返す（domain などの他クエリとハッシュは残す） */
export function buildAdminExitUrl(href: string): URL {
  const url = new URL(href)
  for (const key of [...ADMIN_QUERY_KEYS, ARCHITECTURE_QUERY_KEY]) url.searchParams.delete(key)
  return url
}
