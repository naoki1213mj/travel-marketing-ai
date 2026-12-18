import { useEffect } from 'react'
import { useI18n } from '../hooks/useI18n'
import { useTheme } from '../hooks/useTheme'
import type { ManagerPortalRequest } from '../lib/app-route'
import { LanguageSwitcher } from './LanguageSwitcher'
import { ManagerApprovalPage } from './ManagerApprovalPage'
import { MAIN_CONTENT_ID, SkipToMainLink } from './SkipToMainLink'
import { ThemeToggle } from './ThemeToggle'

interface ManagerApprovalShellProps {
  request: ManagerPortalRequest
}

/** 上長承認ポータル。旅行ショーケースの SSE 接続や審査ワークベンチはマウントしない */
export function ManagerApprovalShell({ request }: ManagerApprovalShellProps) {
  const { theme, setTheme } = useTheme()
  const { locale, setLocale, t } = useI18n()

  // 言語切替に合わせてタブタイトルを更新する (WCAG 2.4.2)
  useEffect(() => {
    document.title = `${t('approval.manager.portal.title')} | ${t('app.showcase_title')}`
  }, [locale, t])

  return (
    <div className="min-h-screen bg-[var(--app-bg)] text-[var(--text-primary)]">
      <SkipToMainLink label={t('a11y.skip_to_main')} />
      <div className="mx-auto flex min-h-screen max-w-[1120px] flex-col px-4 py-4 sm:px-6 lg:px-8">
        <header className="relative z-20 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-6 py-3 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <h1 className="text-lg font-semibold tracking-tight">{t('approval.manager.portal.title')}</h1>
            </div>
            <div className="flex items-center gap-2">
              <LanguageSwitcher locale={locale} onChange={setLocale} t={t} />
              <ThemeToggle theme={theme} onChange={setTheme} t={t} />
            </div>
          </div>
        </header>
        <main id={MAIN_CONTENT_ID} tabIndex={-1} className="mt-4 flex-1 focus:outline-none">
          <ManagerApprovalPage conversationId={request.conversationId} approvalToken={request.approvalToken} t={t} />
        </main>
      </div>
    </div>
  )
}
