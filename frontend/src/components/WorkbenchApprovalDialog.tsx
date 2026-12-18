import { AlertTriangle, ShieldCheck, X } from 'lucide-react'
import { useEffect, useId, useRef, type PointerEvent, type SyntheticEvent } from 'react'
import {
  closeTopLayerDialog,
  isPointerOutsideDialog,
  openModalDialog,
  supportsDialogClosedBy,
  supportsTopLayerExit,
} from '../lib/top-layer-dialog'
import type { ReviewCase } from '../lib/workbench-client'

export interface OfficeExceptionGroups {
  skippedFormula: string[]
  unmapped: string[]
  conflicted: string[]
}

interface WorkbenchApprovalDialogProps {
  open: boolean
  onRequestClose: () => void
  onConfirm: () => void
  approving: boolean
  activeCase: ReviewCase
  counts: { accepted: number; rejected: number; pending: number }
  openHighCount: number
  officeExceptions: OfficeExceptionGroups
  /** モーダル表示中は背景が inert になるため、承認エラーはダイアログ内に表示する */
  errorMessage?: string | null
  approverName: string
  onApproverNameChange: (value: string) => void
  approvalComment: string
  onApprovalCommentChange: (value: string) => void
  ackOpenHigh: boolean
  onAckOpenHighChange: (value: boolean) => void
  ackOfficeExceptions: boolean
  onAckOfficeExceptionsChange: (value: boolean) => void
  t: (key: string) => string
}

/**
 * 最終承認用のネイティブ <dialog> モーダル。
 * Office 書式維持出力で未反映 (数式保護・位置不明・競合) がある場合は確認チェックを必須にする (B1)。
 */
export function WorkbenchApprovalDialog({
  open,
  onRequestClose,
  onConfirm,
  approving,
  activeCase,
  counts,
  openHighCount,
  officeExceptions,
  errorMessage,
  approverName,
  onApproverNameChange,
  approvalComment,
  onApprovalCommentChange,
  ackOpenHigh,
  onAckOpenHighChange,
  ackOfficeExceptions,
  onAckOfficeExceptionsChange,
  t,
}: WorkbenchApprovalDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const nameInputRef = useRef<HTMLInputElement>(null)
  const pressedOutsideRef = useRef(false)
  const baseId = useId()
  const titleId = `${baseId}-title`
  const descId = `${baseId}-desc`
  const officeWarningId = `${baseId}-office-warning`
  const nameId = `${baseId}-name`
  const commentId = `${baseId}-comment`
  const ackHighId = `${baseId}-ack-high`
  const ackOfficeId = `${baseId}-ack-office`

  const officeExceptionCount =
    officeExceptions.skippedFormula.length + officeExceptions.unmapped.length + officeExceptions.conflicted.length
  const hasOfficeExceptions = officeExceptionCount > 0
  const confirmDisabled =
    approving || (openHighCount > 0 && !ackOpenHigh) || (hasOfficeExceptions && !ackOfficeExceptions)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open) {
      if (!dialog.hasAttribute('open') || dialog.hasAttribute('data-closing')) {
        openModalDialog(dialog)
        nameInputRef.current?.focus()
      }
    } else {
      closeTopLayerDialog(dialog)
    }
  }, [open])

  const handleCancel = (event: SyntheticEvent<HTMLDialogElement>) => {
    // 退場アニメーションをネイティブに扱えないブラウザでは Esc も同じアニメーション付きクローズへ流す
    if (!supportsTopLayerExit()) {
      event.preventDefault()
      onRequestClose()
    }
  }

  const handleClose = (event: SyntheticEvent<HTMLDialogElement>) => {
    // Esc や light-dismiss では returnValue が設定されないため、前回値の持ち越しを防ぐ
    event.currentTarget.returnValue = ''
    onRequestClose()
  }

  const handlePointerDown = (event: PointerEvent<HTMLDialogElement>) => {
    if (supportsDialogClosedBy()) return
    pressedOutsideRef.current = isPointerOutsideDialog(event, event.currentTarget)
  }

  const handlePointerUp = (event: PointerEvent<HTMLDialogElement>) => {
    if (supportsDialogClosedBy()) return
    // 押下と離上の両方が外側のときだけ閉じる（テキスト選択ドラッグの終点で閉じない）
    if (pressedOutsideRef.current && isPointerOutsideDialog(event, event.currentTarget)) {
      onRequestClose()
    }
    pressedOutsideRef.current = false
  }

  const officeGroups: Array<{ key: keyof OfficeExceptionGroups; labelKey: string }> = [
    { key: 'skippedFormula', labelKey: 'workbench.approval.office_skipped_formula' },
    { key: 'unmapped', labelKey: 'workbench.approval.office_unmapped' },
    { key: 'conflicted', labelKey: 'workbench.approval.office_conflicted' },
  ]

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={descId}
      {...({ closedby: 'any' } as Record<string, string>)}
      onCancel={handleCancel}
      onClose={handleClose}
      onPointerDown={handlePointerDown}
      onPointerUp={handlePointerUp}
      className="wb-modal m-auto w-[min(92vw,580px)] overflow-hidden rounded-[28px] border border-[var(--panel-border)] p-0 text-[var(--text-primary)] shadow-[0_30px_80px_rgba(15,23,42,0.35)]"
    >
      <form
        className="flex max-h-[min(88vh,760px)] flex-col"
        onSubmit={(event) => {
          event.preventDefault()
          if (!confirmDisabled) onConfirm()
        }}
      >
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--panel-border)] px-6 pb-4 pt-6">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--accent-strong)]">
              {t('workbench.approval.dialog_kicker')}
            </p>
            <h1 id={titleId} className="mt-1 text-lg font-semibold leading-snug">
              {t('workbench.approval.heading')}
            </h1>
            <p id={descId} className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              {t('workbench.approval.dialog_desc')}
            </p>
          </div>
          <button
            type="button"
            onClick={onRequestClose}
            aria-label={t('workbench.approval.close')}
            className="inline-flex shrink-0 items-center justify-center rounded-full p-1.5 text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain px-6 py-5">
          {open && errorMessage && (
            <p
              role="alert"
              className="flex items-start gap-2 rounded-2xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">{errorMessage}</span>
            </p>
          )}
          <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
            {[
              {
                label: t('workbench.approval.audit_revision'),
                value: t('workbench.revision_label').replace('{n}', String(activeCase.revision)),
              },
              { label: t('workbench.approval.audit_pack'), value: `v${activeCase.pack_version}` },
              { label: t('workbench.count.accepted'), value: String(counts.accepted) },
              { label: t('workbench.count.rejected'), value: String(counts.rejected) },
              { label: t('workbench.count.pending'), value: String(counts.pending) },
            ].map((item) => (
              <div
                key={item.label}
                className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2"
              >
                <dt className="text-[11px] text-[var(--text-muted)]">{item.label}</dt>
                <dd className="mt-0.5 font-mono text-sm font-semibold tabular-nums">{item.value}</dd>
              </div>
            ))}
          </dl>

          <p className="flex items-start gap-2 rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-bg)] px-3 py-2.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
            <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
            <span className="min-w-0 break-words">
              {t('workbench.approval.hash_note')}
              {activeCase.source_binary_sha256 && (
                <span className="mt-1 block font-mono text-[10px] text-[var(--text-muted)]">
                  {t('workbench.approval.audit_source_sha')}: {activeCase.source_binary_sha256.slice(0, 16)}…
                </span>
              )}
            </span>
          </p>

          {hasOfficeExceptions && (
            <div className="space-y-2 rounded-2xl border border-amber-500/45 bg-amber-500/10 px-3.5 py-3 text-xs text-amber-900 dark:text-amber-200">
              <div id={officeWarningId} className="space-y-1.5">
                <p className="flex items-center gap-1.5 font-semibold">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {t('workbench.approval.office_warning_title')}
                </p>
                <p className="leading-relaxed">{t('workbench.approval.office_warning_body')}</p>
                <ul className="space-y-1">
                  {officeGroups
                    .filter((group) => officeExceptions[group.key].length > 0)
                    .map((group) => (
                      <li key={group.key} className="break-words">
                        <span className="font-semibold">
                          {t(group.labelKey).replace('{n}', String(officeExceptions[group.key].length))}
                        </span>
                        <span className="ml-1.5 font-mono text-[11px]">{officeExceptions[group.key].join(', ')}</span>
                      </li>
                    ))}
                </ul>
              </div>
              <div className="flex items-start gap-2 border-t border-amber-500/30 pt-2">
                <input
                  id={ackOfficeId}
                  type="checkbox"
                  checked={ackOfficeExceptions}
                  onChange={(event) => onAckOfficeExceptionsChange(event.target.checked)}
                  aria-describedby={officeWarningId}
                  className="mt-0.5 accent-[var(--accent)]"
                />
                <label htmlFor={ackOfficeId} className="font-semibold">
                  {t('workbench.approval.ack_office')}
                </label>
              </div>
            </div>
          )}

          {openHighCount > 0 && (
            <div className="flex items-start gap-2 rounded-2xl border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-800 dark:text-rose-200">
              <input
                id={ackHighId}
                type="checkbox"
                checked={ackOpenHigh}
                onChange={(event) => onAckOpenHighChange(event.target.checked)}
                className="mt-0.5 accent-[var(--accent)]"
              />
              <label htmlFor={ackHighId} className="font-semibold">
                {t('workbench.approval.ack_high')} ({openHighCount})
              </label>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3">
            <div className="space-y-1">
              <label htmlFor={nameId} className="text-xs font-semibold">
                {t('workbench.approval.name_label')}
              </label>
              <input
                ref={nameInputRef}
                id={nameId}
                type="text"
                autoComplete="name"
                value={approverName}
                onChange={(event) => onApproverNameChange(event.target.value)}
                placeholder={t('workbench.approval.name_placeholder')}
                className="w-full rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
              />
            </div>
            <div className="space-y-1">
              <label htmlFor={commentId} className="text-xs font-semibold">
                {t('workbench.approval.comment_label')}
              </label>
              <textarea
                id={commentId}
                rows={3}
                maxLength={500}
                value={approvalComment}
                onChange={(event) => onApprovalCommentChange(event.target.value)}
                placeholder={t('workbench.approval.comment_placeholder')}
                className="wb-field-auto-textarea resize-none rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-sm leading-relaxed text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
              />
            </div>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-[var(--panel-border)] px-6 py-4">
          <button
            type="button"
            onClick={onRequestClose}
            className="rounded-full border border-[var(--panel-border)] px-4 py-2 text-xs font-medium text-[var(--text-secondary)] transition hover:text-[var(--text-primary)]"
          >
            {t('workbench.approval.cancel')}
          </button>
          <button
            type="submit"
            disabled={confirmDisabled}
            className="inline-flex items-center gap-1.5 rounded-full bg-[var(--approval-approve-bg)] px-4 py-2 text-xs font-semibold text-[var(--approval-approve-text)] shadow-[0_10px_24px_var(--approval-approve-shadow)] transition hover:bg-[var(--approval-approve-hover)] disabled:cursor-not-allowed disabled:opacity-45 disabled:shadow-none"
          >
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{approving ? t('workbench.status.approving') : t('workbench.approval.button')}</span>
          </button>
        </div>
      </form>
    </dialog>
  )
}
