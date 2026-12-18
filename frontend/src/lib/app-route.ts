/**
 * URL から製品面（日常の審査ワークベンチ / 旅行 4IQ ショーケース / 上長承認ポータル / 審査承認者ポータル）と表示オプションを読み取る。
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

export interface WorkbenchReviewPortalRequest {
  caseId: string
  /** 空文字はリンクのハッシュ欠落（無効リンク）を表す。クエリ文字列の reviewer_token は受け付けない */
  reviewerToken: string
}

/**
 * 審査ワークベンチの承認者ポータル（?review_case_id=<id>#reviewer_token=<tok>）を読み取る。
 * reviewer_token は URL ハッシュからだけ読み、サーバーログ・Referer・クエリ文字列に残さない。
 */
export function readWorkbenchReviewPortalRequest(search: string, hash: string): WorkbenchReviewPortalRequest | null {
  const caseId = new URLSearchParams(search).get('review_case_id')?.trim() || ''
  if (!caseId) return null
  const hashParams = new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash)
  return { caseId, reviewerToken: hashParams.get('reviewer_token')?.trim() || '' }
}

export function resolveWorkbenchReviewPortalRequest(
  location: Pick<Location, 'search' | 'hash'> = window.location,
): WorkbenchReviewPortalRequest | null {
  const fromUrl = readWorkbenchReviewPortalRequest(location.search, location.hash)
  if (fromUrl) return fromUrl
  // Entra サインインの redirect は既定パス（クエリ・ハッシュなし）へ戻るため、そのときだけ退避した承認リンクを 1 回限り復元する
  if (location.search && location.search !== '?') return null
  const restored = consumeWorkbenchReviewPortalReturn()
  if (!restored) return null
  try {
    const url = new URL(window.location.href)
    url.search = `?review_case_id=${encodeURIComponent(restored.caseId)}`
    url.hash = `reviewer_token=${encodeURIComponent(restored.reviewerToken)}`
    window.history.replaceState(window.history.state, '', url)
  } catch {
    // URL を戻せなくても、この表示中は承認ページを開ける
  }
  return restored
}

const REVIEW_PORTAL_RETURN_KEY = 'workbenchReviewPortalReturn'
const REVIEW_PORTAL_RETURN_TTL_MS = 10 * 60 * 1000

/** Entra サインイン（redirect）前に承認リンクをこのタブの sessionStorage へ短時間だけ退避する */
export function saveWorkbenchReviewPortalReturn(request: WorkbenchReviewPortalRequest): void {
  try {
    window.sessionStorage.setItem(REVIEW_PORTAL_RETURN_KEY, JSON.stringify({ ...request, savedAt: Date.now() }))
  } catch {
    // ストレージを使えない環境では復元を諦める（承認リンクを開き直せば続行できる）
  }
}

export function clearWorkbenchReviewPortalReturn(): void {
  try {
    window.sessionStorage.removeItem(REVIEW_PORTAL_RETURN_KEY)
  } catch {
    // ignore
  }
}

function consumeWorkbenchReviewPortalReturn(): WorkbenchReviewPortalRequest | null {
  try {
    const raw = window.sessionStorage.getItem(REVIEW_PORTAL_RETURN_KEY)
    if (!raw) return null
    window.sessionStorage.removeItem(REVIEW_PORTAL_RETURN_KEY)
    const parsed = JSON.parse(raw) as { caseId?: unknown; reviewerToken?: unknown; savedAt?: unknown }
    const caseId = typeof parsed.caseId === 'string' ? parsed.caseId.trim() : ''
    const reviewerToken = typeof parsed.reviewerToken === 'string' ? parsed.reviewerToken.trim() : ''
    const savedAt = typeof parsed.savedAt === 'number' ? parsed.savedAt : 0
    if (!caseId || !reviewerToken || Date.now() - savedAt > REVIEW_PORTAL_RETURN_TTL_MS) return null
    return { caseId, reviewerToken }
  } catch {
    return null
  }
}

/** 管理・提案モードを抜けた後に共有しても管理ツールや構成図が開かない URL を返す（domain などの他クエリとハッシュは残す） */
export function buildAdminExitUrl(href: string): URL {
  const url = new URL(href)
  for (const key of [...ADMIN_QUERY_KEYS, ARCHITECTURE_QUERY_KEY]) url.searchParams.delete(key)
  return url
}
