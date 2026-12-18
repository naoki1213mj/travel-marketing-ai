import { BadgeCheck, Database, Sparkles, type LucideIcon } from 'lucide-react'
import type { DetectionTier, ReviewFinding } from '../lib/workbench-client'
import { fillTemplate, findingConfidence, findingTier } from '../lib/workbench-format'

const TIER_STYLES: Record<DetectionTier, string> = {
  deterministic: 'border-slate-500/40 bg-slate-500/10 text-slate-700 dark:text-slate-200',
  master_data: 'border-teal-600/45 bg-teal-500/12 text-teal-800 dark:text-teal-200',
  llm_candidate: 'border-violet-500/45 bg-violet-500/12 text-violet-800 dark:text-violet-200',
}

const TIER_ICONS: Record<DetectionTier, LucideIcon> = {
  deterministic: BadgeCheck,
  master_data: Database,
  llm_candidate: Sparkles,
}

interface WorkbenchTierBadgeProps {
  finding: Pick<ReviewFinding, 'detection_tier' | 'confidence'>
  t: (key: string) => string
}

/** 二層審査の検出層バッジ: 確定（決定的ルール）/ 正本不一致（構造化正本突合）/ AI確認候補（LLM・確度付き） */
export function WorkbenchTierBadge({ finding, t }: WorkbenchTierBadgeProps) {
  const tier = findingTier(finding)
  const confidence = findingConfidence(finding)
  const Icon = TIER_ICONS[tier]
  return (
    <span
      data-detection-tier={tier}
      title={t(`workbench.tier.${tier}_hint`)}
      className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${TIER_STYLES[tier]}`}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{t(`workbench.tier.${tier}`)}</span>
      {confidence && (
        <span className="font-medium opacity-80">
          · {fillTemplate(t('workbench.tier.confidence'), { level: t(`workbench.tier.confidence.${confidence}`) })}
        </span>
      )}
    </span>
  )
}
