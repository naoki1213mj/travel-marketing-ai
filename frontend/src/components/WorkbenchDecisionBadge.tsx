import { Ban, CircleAlert, CircleCheck, Info, CirclePause, type LucideIcon } from 'lucide-react'
import type { DecisionBucket, FindingDecision } from '../lib/workbench-client'

const BUCKET_STYLES: Record<DecisionBucket, string> = {
  block_publish: 'border-rose-700 bg-rose-600 text-white dark:border-rose-400 dark:bg-rose-500 dark:text-white',
  needs_review: 'border-amber-500/60 bg-amber-400/20 text-amber-900 dark:text-amber-200',
  reference: 'border-slate-400/50 bg-slate-500/10 text-slate-700 dark:text-slate-300',
}

const BUCKET_ICONS: Record<DecisionBucket, LucideIcon> = {
  block_publish: Ban,
  needs_review: CircleAlert,
  reference: Info,
}

interface WorkbenchDecisionBadgeProps {
  bucket: DecisionBucket
  /** 会議合意と正本台帳の矛盾（Work IQ）。自動修正せず公開保留であることを明示する */
  workIqHold?: boolean
  /** 指摘の採否。却下済み（確認済み）の Work IQ 矛盾は「公開保留」のまま残さない */
  decision?: FindingDecision
  t: (key: string) => string
}

/** 指摘カード左上の意思決定バッジ: 公開阻止（赤）/ 要確認（アンバー）/ 参考（スレート） */
export function WorkbenchDecisionBadge({ bucket, workIqHold = false, decision, t }: WorkbenchDecisionBadgeProps) {
  const Icon = BUCKET_ICONS[bucket]
  const holdReviewed = workIqHold && decision === 'rejected'
  return (
    <>
      <span
        data-decision-bucket={bucket}
        title={t(`workbench.decision_bucket.${bucket}_hint`)}
        className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-bold ${BUCKET_STYLES[bucket]}`}
      >
        <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span>{t(`workbench.decision_bucket.${bucket}`)}</span>
      </span>
      {workIqHold &&
        (holdReviewed ? (
          <span
            data-work-iq-hold="reviewed"
            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-slate-400/50 bg-slate-500/10 px-2 py-0.5 text-[11px] font-semibold text-slate-700 dark:text-slate-300"
          >
            <CircleCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span>{t('workbench.decision_bucket.work_iq_hold_rejected')}</span>
          </span>
        ) : (
          <span
            data-work-iq-hold="on_hold"
            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-500/50 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold text-amber-900 dark:text-amber-200"
          >
            <CirclePause className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span>{t('workbench.decision_bucket.work_iq_hold')}</span>
          </span>
        ))}
    </>
  )
}
