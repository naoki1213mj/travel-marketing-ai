import { useEffect } from 'react'
import { useI18n } from '../hooks/useI18n'
import { useTheme } from '../hooks/useTheme'
import { LanguageSwitcher } from './LanguageSwitcher'
import { MAIN_CONTENT_ID, SkipToMainLink } from './SkipToMainLink'
import { ThemeToggle } from './ThemeToggle'
import { WorkbenchReviewPortal } from './WorkbenchReviewPortal'

interface WorkbenchReviewPortalShellProps {
  caseId: string
  reviewerToken: string
}

/**
 * 審査ワークベンチの承認者専用ポータル（?review_case_id=...#reviewer_token=...）。
 * 作成者向けの審査ワークベンチや旅行ショーケースの SSE 接続は一切マウントせず、回付された 1 案件の確認と決裁だけを提供する。
 */
export function WorkbenchReviewPortalShell({ caseId, reviewerToken }: WorkbenchReviewPortalShellProps) {
  const { theme, setTheme } = useTheme()
  const { locale, setLocale, t } = useI18n()

  // 言語切替に合わせてタブタイトルを更新する (WCAG 2.4.2)
  useEffect(() => {
    document.title = `${t('workbench.portal.title')} | ${t('app.unified_title')}`
  }, [locale, t])

  return (
    <div className="min-h-screen bg-[var(--app-bg)] text-[var(--text-primary)]">
      <SkipToMainLink label={t('a11y.skip_to_main')} />
      <div className="mx-auto flex min-h-screen max-w-[1320px] flex-col px-4 py-4 sm:px-6 lg:px-8">
        <header className="relative z-20 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-6 py-3 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur">
          <div className="flex items-center justify-between gap-4">
            <div className="flex min-w-0 items-baseline gap-3">
              <h1 className="truncate text-lg font-semibold tracking-tight">{t('workbench.portal.title')}</h1>
              <span className="hidden truncate text-xs text-[var(--text-muted)] sm:inline">{t('app.unified_title')}</span>
            </div>
            <div className="flex items-center gap-2">
              <LanguageSwitcher locale={locale} onChange={setLocale} t={t} />
              <ThemeToggle theme={theme} onChange={setTheme} t={t} />
            </div>
          </div>
        </header>
        <main id={MAIN_CONTENT_ID} tabIndex={-1} className="mt-4 flex-1 focus:outline-none">
          <WorkbenchReviewPortal caseId={caseId} reviewerToken={reviewerToken} t={t} />
        </main>
      </div>
    </div>
  )
}
