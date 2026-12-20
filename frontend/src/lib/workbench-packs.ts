import type { DomainPackSummary } from './workbench-client'

export type PackTier = NonNullable<DomainPackSummary['pack_tier']>

/** 不動産広告審査。画像マイソク PDF・デモ会議メモ付きの本格サンプルを同梱する唯一の Pack */
export const REAL_ESTATE_DOMAIN_ID = 'real_estate'

/** 日常ビューの既定パック（不動産広告審査） */
export const DEFAULT_DOMAIN_ID = REAL_ESTATE_DOMAIN_ID

/** pack_tier を返さない旧 API 応答でも重点パックを判別できるよう、既知の ID で補う */
const PRIMARY_DOMAIN_IDS: ReadonlySet<string> = new Set([DEFAULT_DOMAIN_ID, 'legal_regulatory'])

export const PACK_TIER_ORDER: readonly PackTier[] = ['primary', 'organization', 'template', 'custom']

/** 組織共有 Pack（Entra 認証済み利用者だけに返る org-* の共有基準）か */
function isOrganizationPack(pack: Pick<DomainPackSummary, 'pack_tier' | 'scope'>): boolean {
  return pack.pack_tier === 'organization' || pack.scope === 'organization'
}

export function packTier(pack: DomainPackSummary): PackTier {
  if (isOrganizationPack(pack)) return 'organization'
  if (pack.is_custom || pack.pack_tier === 'custom') return 'custom'
  if (pack.pack_tier) return pack.pack_tier
  return PRIMARY_DOMAIN_IDS.has(pack.id) ? 'primary' : 'template'
}

/** 重点パック → 組織共有基準 → 業種テンプレート → カスタム基準の順に分類する（各グループ内は API の推奨順を保つ） */
export function groupPacksByTier(domains: readonly DomainPackSummary[]): { tier: PackTier; packs: DomainPackSummary[] }[] {
  return PACK_TIER_ORDER.map((tier) => ({ tier, packs: domains.filter((pack) => packTier(pack) === tier) })).filter(
    (group) => group.packs.length > 0,
  )
}
