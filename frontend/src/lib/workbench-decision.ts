import type { ReviewFinding } from './workbench-client'

export type DraftReplacements = Readonly<Record<string, string>>

/** 指摘に保存済みの置換案（画面の下書きが同期される基準値） */
export function storedReplacement(finding: ReviewFinding): string {
  return finding.custom_replacement ?? finding.suggested_replacement ?? ''
}

/** 通常の「採用」で custom_replacement として送信する文字列（画面で編集中の下書きを優先する） */
export function submittedReplacement(finding: ReviewFinding, drafts: DraftReplacements | undefined): string {
  return drafts?.[finding.finding_id] ?? storedReplacement(finding)
}

/** backend `apply_accepted_findings_to_document` と同じ優先順位で、採用後に本文へ入る置換文字列を決める */
export function effectiveReplacement(customReplacement: string | null | undefined, suggested: string | null | undefined): string {
  return (customReplacement ?? '').trim() || (suggested ?? '').trim()
}

/** 削除として採用済みの指摘（本文から該当箇所を消す） */
export function isAcceptedDeletion(finding: ReviewFinding): boolean {
  return finding.decision === 'accepted' && finding.delete_match === true
}

/** 保存済みの置換案と異なる、空でない置換案が下書きされているか */
export function hasReplacementDraftChange(finding: ReviewFinding, drafts: DraftReplacements | undefined): boolean {
  const draft = drafts?.[finding.finding_id]
  return draft !== undefined && draft.trim() !== '' && draft !== storedReplacement(finding)
}
