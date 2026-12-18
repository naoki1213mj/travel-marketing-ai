import { Network } from 'lucide-react'

interface ArchitectureButtonProps {
  onClick: () => void
  t: (key: string) => string
}

/** Azure 構成図モーダルを開くヘッダーボタン（ショーケースと管理・提案モードだけに出す） */
export function ArchitectureButton({ onClick, t }: ArchitectureButtonProps) {
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      onClick={onClick}
      title={t('app.architecture.open_hint')}
      className="inline-flex items-center gap-2 rounded-full border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--panel-strong)] hover:text-[var(--text-primary)]"
    >
      <Network className="h-4 w-4" aria-hidden="true" />
      <span>{t('app.architecture.open')}</span>
    </button>
  )
}
