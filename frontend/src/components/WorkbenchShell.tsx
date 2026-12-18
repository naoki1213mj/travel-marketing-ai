import { Presentation, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useArchitectureModal } from '../hooks/useArchitectureModal'
import { useI18n } from '../hooks/useI18n'
import { useTheme } from '../hooks/useTheme'
import { buildAdminExitUrl, readAdminMode, readArchitectureOpenRequest } from '../lib/app-route'
import type { ReviewCase } from '../lib/workbench-client'
import { AppFrame } from './AppFrame'
import { ArchitectureButton } from './ArchitectureButton'
import { AzureArchitectureModal } from './AzureArchitectureModal'
import { DisplaySettingsMenu } from './DisplaySettingsMenu'
import { ReviewWorkbench } from './ReviewWorkbench'

interface WorkbenchShellProps {
  initialDomainId?: string
}

/**
 * 既定 / の日常の審査ワークベンチ。
 * 旅行 4IQ ショーケースの SSE 接続（保留中の Work IQ チャット・承認の自動再開を含む）は一切マウントしない。
 */
export function WorkbenchShell({ initialDomainId }: WorkbenchShellProps) {
  const { theme, setTheme } = useTheme()
  const { locale, setLocale, t } = useI18n()
  // 管理・提案モード（?admin=1）: 業界切替・Pack Studio・PoC 評価・Azure 構成などの SE・管理者向け導線。既定 / には出さない
  const [adminMode, setAdminMode] = useState(() => readAdminMode(window.location.search))
  // ?arch=open は管理・提案モードでだけ受け付け、日常の審査画面に構成図を開かない
  const architecture = useArchitectureModal(adminMode && readArchitectureOpenRequest(window.location.search))
  const [activeCase, setActiveCase] = useState<ReviewCase | null>(null)
  const [displaySettingsOpen, setDisplaySettingsOpen] = useState(false)
  const displaySettingsButtonRef = useRef<HTMLButtonElement | null>(null)

  // 言語切替に合わせてタブタイトルを更新する (WCAG 2.4.2)
  useEffect(() => {
    document.title = t('app.unified_title')
  }, [locale, t])

  const exitAdminMode = () => {
    setAdminMode(false)
    architecture.closeModal()
    window.history.replaceState(window.history.state, '', buildAdminExitUrl(window.location.href))
    // 押したボタンは消えるため、残るヘッダー操作へフォーカスを移して body へ落とさない
    displaySettingsButtonRef.current?.focus()
  }

  return (
    <AppFrame
      skipLabel={t('a11y.skip_to_main')}
      title={t('app.unified_title')}
      actions={
        <>
          {/* 管理・提案モードは ?admin=1 で開いたときだけ表示し、通常表示へ戻る導線を添える */}
          {adminMode && (
            <div
              title={t('app.admin.badge_hint')}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] py-1 pl-3 pr-1 text-xs font-medium text-[var(--accent-strong)]"
            >
              <Presentation className="h-4 w-4" aria-hidden="true" />
              <span>{t('app.admin.badge')}</span>
              <button
                type="button"
                onClick={exitAdminMode}
                className="ml-1 inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-semibold transition hover:bg-[var(--panel-bg)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('app.admin.exit')}</span>
              </button>
            </div>
          )}
          {/* Azure 構成図は管理・提案モードだけに出し、日常の審査画面には並べない */}
          {adminMode && <ArchitectureButton onClick={architecture.openModal} t={t} />}
          <DisplaySettingsMenu
            open={displaySettingsOpen}
            onOpenChange={setDisplaySettingsOpen}
            buttonRef={displaySettingsButtonRef}
            locale={locale}
            onLocaleChange={setLocale}
            theme={theme}
            onThemeChange={setTheme}
            t={t}
          />
        </>
      }
      overlay={
        <AzureArchitectureModal
          open={adminMode && architecture.open}
          onClose={architecture.closeModal}
          appMode="workbench"
          activeCase={activeCase}
          architectureSummary={architecture.summary}
          locale={locale}
        />
      }
    >
      <div className="flex flex-1 flex-col">
        <ReviewWorkbench
          initialDomainId={initialDomainId}
          t={t}
          onActiveCaseChange={setActiveCase}
          onOpenArchitecture={architecture.openModal}
          presenterMode={adminMode}
        />
      </div>
    </AppFrame>
  )
}
