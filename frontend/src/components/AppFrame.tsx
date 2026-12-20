import type { ReactNode } from 'react'
import { MAIN_CONTENT_ID, SkipToMainLink } from './SkipToMainLink'

interface AppFrameProps {
  skipLabel: string
  title: string
  titleAddon?: ReactNode
  actions: ReactNode
  children: ReactNode
  // ページ枠の外に描画するモーダルなど
  overlay?: ReactNode
}

/** 審査ワークベンチと旅行 4IQ ショーケースで共通のページ枠（スキップリンク・ヘッダー・main ランドマーク） */
export function AppFrame({ skipLabel, title, titleAddon, actions, children, overlay }: AppFrameProps) {
  return (
    <div className="min-h-screen bg-[var(--app-bg)] text-[var(--text-primary)]">
      <SkipToMainLink label={skipLabel} />
      <div className="mx-auto flex min-h-screen max-w-[1600px] flex-col px-4 py-3 sm:px-6 lg:px-8 lg:py-2.5">
        <header className="relative z-20 rounded-[24px] border border-[var(--panel-border)] bg-[var(--panel-bg)] px-4 py-2 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur sm:rounded-full sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-base font-semibold tracking-tight sm:text-lg">{title}</h1>
              {titleAddon}
            </div>
            <div className="flex flex-wrap items-center gap-2">{actions}</div>
          </div>
        </header>
        <main id={MAIN_CONTENT_ID} tabIndex={-1} className="mt-2.5 flex flex-1 flex-col focus:outline-none">
          {children}
        </main>
      </div>
      {overlay}
    </div>
  )
}
