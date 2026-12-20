import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getDelegatedApiAuth } from '../lib/api-auth'
import { resolveWorkbenchReviewPortalRequest } from '../lib/app-route'
import { translations } from '../lib/i18n'
import { WorkbenchReviewPortal } from './WorkbenchReviewPortal'

vi.mock('../lib/api-auth', () => ({
  getDelegatedApiAuth: vi.fn(async () => ({ headers: {}, status: 'unavailable' })),
}))

const mockFetch = vi.fn()
const mockAuth = vi.mocked(getDelegatedApiAuth)
const t = (key: string) => translations.ja[key] ?? key

const PORTAL_CASE = {
  case_id: 'case-portal',
  domain_id: 'real_estate',
  pack_version: '1.0.0',
  revision: 5,
  title: 'グランドメゾン 販売チラシ',
  source_filename: 'flyer.docx',
  original_document: 'グランドメゾン 4,980万円\n駅徒歩 5 分',
  revised_document: 'グランドメゾン 5,280万円\n駅徒歩 5 分',
  custom_regulations: '',
  status: 'pending_review',
  evidence_sources: [],
  findings: [
    {
      finding_id: 'MST-001',
      rule_id: 'MASTER-PRICE-MISMATCH',
      category: '正本突合',
      severity: 'high',
      title: '販売価格が正本と不一致',
      location: 'L1',
      line_number: 1,
      original_excerpt: '4,980万円',
      issue: '正本の販売価格と異なります。',
      evidence_source: 'pack_rule',
      evidence_citation: '物件台帳',
      evidence_state: 'deterministic',
      requires_evidence: false,
      suggested_replacement: '5,280万円',
      suggested_guidance: '正本の価格へ修正してください。',
      decision: 'accepted',
      custom_replacement: null,
      reviewer_comment: '',
      decided_at: '2026-12-18T00:00:00+00:00',
      detection_tier: 'master_data',
      master_citation: {
        filename: '物件台帳.xlsx',
        sheet_name: 'Sheet1',
        cell_ref: 'E4',
        record_key: 'P-001 グランドメゾン',
        field_name: '販売価格',
        expected_value: '5,280万円',
        observed_value: '4,980万円',
      },
    },
    {
      finding_id: 'LLM-001',
      rule_id: 'LLM-CONTEXT',
      category: '文脈',
      severity: 'medium',
      title: '誇大な印象を与える言い換え',
      location: 'L2',
      line_number: 2,
      original_excerpt: '駅徒歩 5 分',
      issue: '根拠の確認が必要です。',
      evidence_source: 'foundry_llm',
      evidence_citation: 'AI 確認候補',
      evidence_state: 'llm_contextual',
      requires_evidence: true,
      suggested_replacement: null,
      suggested_guidance: '根拠を確認してください。',
      decision: 'pending',
      custom_replacement: null,
      reviewer_comment: '',
      decided_at: null,
      detection_tier: 'llm_candidate',
      confidence: 'low',
    },
  ],
  last_diff: '--- original\n+++ revised\n@@ -1 +1 @@\n-グランドメゾン 4,980万円\n+グランドメゾン 5,280万円',
  apply_audit: null,
  coverage: {
    source_format: 'docx',
    source_size_bytes: 1024,
    total_chars: 40,
    total_lines: 2,
    unit_label: '段落',
    total_units: 2,
    extracted_units: 2,
    empty_or_image_only_units: 0,
    preserved_original_available: true,
    preserved_original_reason: '',
    custom_rule_total: 0,
    custom_rule_auto_evaluated: 0,
    custom_rule_manual_count: 0,
    exclusions: ['画像内の文字'],
  },
  review_request: {
    request_id: 'req-9',
    requested_by_name: '作成者 太郎',
    reviewer_email: 'reviewer@example.com',
    submitted_revision: 5,
    submitted_document_sha256: 'c'.repeat(64),
    request_comment: '価格の修正を確認してください',
    requested_at: '2026-12-18T01:00:00+00:00',
    expires_at: '2026-12-25T01:00:00+00:00',
    delivery_mode: 'manual',
    round_trip_count: 2,
    expired: false,
  },
  review_decisions: [
    {
      decision_id: 'dec-1',
      decision: 'returned',
      revision: 3,
      reviewer_name: '審査部 花子',
      reviewer_auth_mode: 'reviewer_link_demo',
      comment: '価格表記を正本と一致させてください',
      decided_at: '2026-12-17T09:30:00+00:00',
    },
  ],
  created_at: '2026-12-16T00:00:00+00:00',
  updated_at: '2026-12-18T01:00:00+00:00',
}

const portalPayload = (overrides: Record<string, unknown> = {}) => ({
  case: PORTAL_CASE,
  requires_entra_auth: false,
  open_high_count: 0,
  office_exception_count: 0,
  ...overrides,
})

const jsonResponse = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const decisionCalls = () => mockFetch.mock.calls.filter((c) => String(c[0]).endsWith('/review-portal/decision'))
const decisionBody = (index = 0) =>
  JSON.parse(String((decisionCalls()[index]?.[1] as RequestInit).body)) as Record<string, unknown>

const renderPortal = (reviewerToken = 'tok-secret') =>
  render(<WorkbenchReviewPortal caseId="case-portal" reviewerToken={reviewerToken} t={t} />)

describe('WorkbenchReviewPortal', () => {
  beforeEach(() => {
    mockFetch.mockReset()
    mockAuth.mockReset()
    mockAuth.mockResolvedValue({ headers: {}, status: 'unavailable' })
    vi.stubGlobal('fetch', mockFetch)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/')
  })

  it('loads the submitted case with the reviewer token only in a no-store header and shows request, history, redline and tier evidence', async () => {
    mockAuth.mockResolvedValue({ headers: { Authorization: 'Bearer reviewer-entra' }, status: 'ok' })
    mockFetch.mockResolvedValue(jsonResponse(portalPayload()))

    renderPortal()

    expect(await screen.findByRole('heading', { name: 'グランドメゾン 販売チラシ' })).toBeInTheDocument()
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/workbench/cases/case-portal/review-portal')
    expect(url).not.toContain('tok-secret')
    expect(init.cache).toBe('no-store')
    expect(init.headers).toMatchObject({ 'X-Reviewer-Token': 'tok-secret', Authorization: 'Bearer reviewer-entra' })

    const meta = screen.getByRole('group', { name: '承認依頼の概要' })
    expect(meta).toHaveTextContent('作成者 太郎')
    expect(meta).toHaveTextContent('第 5 版')
    expect(meta).toHaveTextContent('2 回目')
    expect(screen.getByText('価格の修正を確認してください')).toBeInTheDocument()

    const history = screen.getByRole('region', { name: '過去の差し戻し履歴' })
    expect(history).toHaveTextContent('審査部 花子 · 2026-12-17 09:30 · 第 3 版')
    expect(history).toHaveTextContent('価格表記を正本と一致させてください')

    // 赤入れ（既定）と修正前後の差分を切り替えられる
    expect(screen.getByTestId('wb-visual-document')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '修正前後の差分' }))
    expect(screen.getByText('+グランドメゾン 5,280万円')).toBeInTheDocument()

    expect(screen.getByRole('region', { name: '審査範囲の開示' })).toHaveTextContent('画像内の文字')
    const findings = screen.getByRole('region', { name: '指摘と作成者の採否（2 件）' })
    expect(within(findings).getByText('マスターと不一致')).toBeInTheDocument()
    expect(within(findings).getByText('AI確認候補')).toBeInTheDocument()
    expect(within(findings).getByRole('group', { name: 'マスターのセル' })).toHaveTextContent('物件台帳.xlsx / Sheet1!E4')
    expect(findings).toHaveTextContent('→ 5,280万円')
    // 例外がない承認依頼では再確認ボックスを出さない
    expect(screen.queryByText('承認者による例外の再確認が必要です')).not.toBeInTheDocument()
  })

  it("requires the reviewer's own exception re-confirmation and a reason before approving, then shows the pinned SHA-256", async () => {
    const approvedSha = 'f'.repeat(64)
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/review-portal/decision') && init?.method === 'POST') {
        return jsonResponse({
          case: {
            ...PORTAL_CASE,
            status: 'approved',
            approved_artifact_sha256: approvedSha,
            approved_artifact_filename: 'patched-review.docx',
          },
          decision: {
            decision_id: 'dec-2',
            decision: 'approved',
            revision: 5,
            reviewer_name: '審査部 次郎',
            reviewer_auth_mode: 'reviewer_link_demo',
            comment: '数式セルは手動で確認済み',
            decided_at: '2026-12-18T02:00:00+00:00',
          },
        })
      }
      return jsonResponse(portalPayload({ open_high_count: 1, office_exception_count: 2 }))
    })

    renderPortal()
    const exceptions = await screen.findByRole('group', { name: '承認者による例外の再確認が必要です' })
    expect(exceptions).toHaveTextContent('未対応の重大指摘 1 件')
    expect(exceptions).toHaveTextContent('Office 原本への未反映 2 件')
    const approve = screen.getByRole('button', { name: 'この内容で承認' })

    // デモ（非 Entra）案件では承認者名が必須
    fireEvent.click(approve)
    expect(screen.getByRole('alert')).toHaveTextContent('承認者の氏名を入力してください。')
    expect(screen.getByLabelText('承認者の氏名')).toHaveFocus()
    fireEvent.change(screen.getByLabelText('承認者の氏名'), { target: { value: '審査部 次郎' } })

    fireEvent.click(approve)
    expect(screen.getByRole('alert')).toHaveTextContent('例外の再確認チェックをすべて入れてください。')
    fireEvent.click(within(exceptions).getByLabelText('未対応の重大指摘を承認者として確認した'))
    fireEvent.click(approve)
    expect(screen.getByRole('alert')).toHaveTextContent('例外の再確認チェックをすべて入れてください。')
    fireEvent.click(within(exceptions).getByLabelText('Office 原本への未反映箇所を承認者として確認した'))

    fireEvent.click(approve)
    expect(screen.getByRole('alert')).toHaveTextContent('例外を含む承認では理由をコメントに記入してください。')
    expect(decisionCalls()).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('コメント'), { target: { value: '数式セルは手動で確認済み' } })
    fireEvent.click(approve)

    const resultHeading = await screen.findByRole('heading', { name: '承認しました' })
    expect(decisionCalls()).toHaveLength(1)
    expect((decisionCalls()[0][1] as RequestInit).headers).toMatchObject({ 'X-Reviewer-Token': 'tok-secret' })
    expect(decisionBody()).toEqual({
      decision: 'approve',
      reviewer_name: '審査部 次郎',
      comment: '数式セルは手動で確認済み',
      acknowledge_open_high: true,
      acknowledge_office_exceptions: true,
    })
    expect(resultHeading).toHaveFocus()
    expect(screen.getByText(approvedSha)).toBeInTheDocument()
    expect(screen.getByText('patched-review.docx')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'この内容で承認' })).not.toBeInTheDocument()
  })

  it('requires a comment to return the draft and confirms the return', async () => {
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/review-portal/decision') && init?.method === 'POST') {
        return jsonResponse({
          case: { ...PORTAL_CASE, status: 'returned' },
          decision: {
            decision_id: 'dec-3',
            decision: 'returned',
            revision: 5,
            reviewer_name: '審査部 次郎',
            reviewer_auth_mode: 'reviewer_link_demo',
            comment: '徒歩分数の根拠を添付してください',
            decided_at: '2026-12-18T02:00:00+00:00',
          },
        })
      }
      return jsonResponse(portalPayload())
    })

    renderPortal()
    const returnButton = await screen.findByRole('button', { name: '差し戻す' })
    fireEvent.change(screen.getByLabelText('承認者の氏名'), { target: { value: '審査部 次郎' } })
    fireEvent.click(returnButton)
    expect(screen.getByRole('alert')).toHaveTextContent('差し戻し時はコメントを入力してください。')
    expect(screen.getByLabelText('コメント')).toHaveFocus()
    expect(decisionCalls()).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('コメント'), { target: { value: '徒歩分数の根拠を添付してください' } })
    fireEvent.click(returnButton)

    expect(await screen.findByRole('heading', { name: '差し戻しました' })).toBeInTheDocument()
    expect(decisionBody()).toMatchObject({
      decision: 'return',
      reviewer_name: '審査部 次郎',
      comment: '徒歩分数の根拠を添付してください',
      acknowledge_open_high: false,
      acknowledge_office_exceptions: false,
    })
    expect(screen.getByText('徒歩分数の根拠を添付してください')).toBeInTheDocument()
  })

  it('keeps the form open with a clear message when the author tries to approve their own request', async () => {
    mockAuth.mockResolvedValue({ headers: { Authorization: 'Bearer author-entra' }, status: 'ok' })
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/review-portal/decision') && init?.method === 'POST') {
        return jsonResponse({ detail: { code: 'SELF_APPROVAL_FORBIDDEN', message: 'self approval' } }, 403)
      }
      return jsonResponse(portalPayload({ requires_entra_auth: true }))
    })

    renderPortal()
    // Entra 案件では組織アカウントで記録されるため、承認者名の入力は任意
    expect(await screen.findByText('サインイン中の組織アカウントで記録されます（表示名の入力は任意）')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'この内容で承認' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('作成者本人は承認・差し戻しできません。')
    expect(decisionBody()).toMatchObject({ decision: 'approve', reviewer_name: '' })
    expect(screen.getByRole('button', { name: 'この内容で承認' })).toBeEnabled()
    expect(screen.queryByText('Microsoft Entra ID でのサインインが必要です')).not.toBeInTheDocument()
  })

  it('shows an expired-link state for HTTP 410 without the decision form', async () => {
    mockFetch.mockResolvedValue(jsonResponse({ detail: 'REVIEW_TOKEN_EXPIRED' }, 410))

    renderPortal()

    expect(await screen.findByRole('heading', { name: 'この承認リンクは有効期限切れです' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'この内容で承認' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '差し戻す' })).not.toBeInTheDocument()
  })

  it('shows an invalid / consumed-link state for HTTP 404 and never calls the API without a reviewer token', async () => {
    mockFetch.mockResolvedValue(jsonResponse({ detail: 'not found' }, 404))
    const { unmount } = renderPortal()
    expect(await screen.findByRole('heading', { name: 'この承認リンクは無効か、すでに使用済みです' })).toBeInTheDocument()
    unmount()

    mockFetch.mockClear()
    renderPortal('')
    expect(screen.getByRole('heading', { name: 'この承認リンクは無効か、すでに使用済みです' })).toBeInTheDocument()
    expect(mockFetch).not.toHaveBeenCalled()
  })

  it.each([401, 403])('prompts Entra sign-in on HTTP %i and reloads the case after signing in', async (status) => {
    let signedIn = false
    mockAuth.mockImplementation(async (options) => {
      if (options?.interactive) signedIn = true
      return signedIn
        ? { headers: { Authorization: 'Bearer reviewer-entra' }, status: 'ok' }
        : { headers: {}, status: 'auth_required' }
    })
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ detail: 'Entra sign-in required' }, status))
      .mockResolvedValueOnce(jsonResponse(portalPayload({ requires_entra_auth: true })))

    renderPortal()

    expect(await screen.findByRole('heading', { name: 'Microsoft Entra ID でのサインインが必要です' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'この内容で承認' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'サインインして続ける' }))

    expect(await screen.findByRole('heading', { name: 'グランドメゾン 販売チラシ' })).toBeInTheDocument()
    expect(mockAuth).toHaveBeenCalledWith(expect.objectContaining({ interactive: true }))
    expect(mockFetch).toHaveBeenCalledTimes(2)
    // redirect に備えて退避した承認リンクは、サインインが完了した時点で消す
    expect(window.sessionStorage.getItem('workbenchReviewPortalReturn')).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: 'この内容で承認' })).toBeEnabled())
  })

  it('keeps the reviewer handoff while MSAL redirects to Entra ID, then restores it once on the base path', async () => {
    mockAuth.mockImplementation(async (options) =>
      options?.interactive ? { headers: {}, status: 'redirecting' } : { headers: {}, status: 'auth_required' },
    )
    mockFetch.mockResolvedValue(jsonResponse({ detail: 'Entra sign-in required' }, 401))

    const { unmount } = renderPortal()
    fireEvent.click(await screen.findByRole('button', { name: 'サインインして続ける' }))

    expect(await screen.findByText('Microsoft Entra ID へリダイレクト中…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'サインインして続ける' })).toBeDisabled()
    // ページが Entra ID へ離れるまで、戻り先で復元する承認リンクを消さない
    expect(JSON.parse(window.sessionStorage.getItem('workbenchReviewPortalReturn') ?? 'null')).toMatchObject({
      caseId: 'case-portal',
      reviewerToken: 'tok-secret',
    })
    expect(mockFetch).toHaveBeenCalledTimes(1)
    unmount()

    // Entra ID から既定パス（クエリ・ハッシュなし）へ戻った直後のマウント
    window.history.replaceState({}, '', '/')
    expect(resolveWorkbenchReviewPortalRequest(window.location)).toEqual({
      caseId: 'case-portal',
      reviewerToken: 'tok-secret',
    })
    expect(window.location.search).toBe('?review_case_id=case-portal')
    expect(window.location.hash).toBe('#reviewer_token=tok-secret')
    expect(window.sessionStorage.getItem('workbenchReviewPortalReturn')).toBeNull()
  })

  it('clears the reviewer handoff and explains the failure when interactive sign-in does not complete', async () => {
    mockAuth.mockResolvedValue({ headers: {}, status: 'auth_required' })
    mockFetch.mockResolvedValue(jsonResponse({ detail: 'Entra sign-in required' }, 401))

    renderPortal()
    fireEvent.click(await screen.findByRole('button', { name: 'サインインして続ける' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('サインインできませんでした。もう一度お試しください。')
    expect(window.sessionStorage.getItem('workbenchReviewPortalReturn')).toBeNull()
    expect(screen.getByRole('button', { name: 'サインインして続ける' })).toBeEnabled()
    expect(screen.queryByText('Microsoft Entra ID へリダイレクト中…')).not.toBeInTheDocument()
  })

  it('lists the actual open High findings (including 2nd-draft recheck) and Office exception IDs before re-confirmation', async () => {
    const exceptionCase = {
      ...PORTAL_CASE,
      findings: [{ ...PORTAL_CASE.findings[0], decision: 'pending' }, PORTAL_CASE.findings[1]],
      recheck_summary: {
        target_source: 'revised',
        previous_finding_count: 2,
        resolved_count: 1,
        remaining_count: 1,
        new_count: 1,
        resolved_finding_ids: [],
        remaining_finding_ids: [],
        new_finding_ids: ['REV2-009'],
        excluded_llm_finding_count: 0,
        checked_at: '2026-12-18T01:30:00+00:00',
      },
      revised_recheck_findings: [
        { ...PORTAL_CASE.findings[0], finding_id: 'REV2-009', title: '2 稿目で追加された最安値表現', severity: 'high' },
      ],
      has_preserved_source_binary: true,
      office_patch_audit: {
        patched_finding_ids: [],
        conflicted_finding_ids: ['LLM-001'],
        skipped_formula_finding_ids: ['MST-002'],
        unmapped_finding_ids: [],
        appended_notes: 0,
        source_binary_sha256: 'e'.repeat(64),
        checked_at: '2026-12-18T01:00:00+00:00',
      },
    }
    mockFetch.mockResolvedValue(
      jsonResponse(portalPayload({ case: exceptionCase, open_high_count: 2, office_exception_count: 2 })),
    )

    renderPortal()
    const exceptions = await screen.findByRole('group', { name: '承認者による例外の再確認が必要です' })

    const highList = within(exceptions).getByRole('list', { name: '未対応の重大指摘の内訳' })
    expect(within(highList).getAllByRole('listitem')).toHaveLength(2)
    expect(highList).toHaveTextContent('MST-001')
    expect(highList).toHaveTextContent('販売価格が正本と不一致')
    expect(highList).toHaveTextContent('REV2-009')
    expect(highList).toHaveTextContent('2 稿目で新規')
    expect(highList).toHaveTextContent('2 稿目で追加された最安値表現')

    const officeList = within(exceptions).getByRole('list', { name: 'Office 原本へ未反映の指摘' })
    expect(officeList).toHaveTextContent('数式セル保護 1 件')
    expect(officeList).toHaveTextContent('MST-002')
    expect(officeList).toHaveTextContent('競合 1 件')
    expect(officeList).toHaveTextContent('LLM-001')
    expect(officeList).toHaveTextContent('誇大な印象を与える言い換え')
    expect(officeList).not.toHaveTextContent('位置特定不可')

    expect(within(exceptions).getByLabelText('未対応の重大指摘を承認者として確認した')).toHaveAccessibleDescription(
      /MST-001/,
    )
    // バックエンドの理由コメント上限 (500 文字) と揃え、送信時に黙って切り詰めない
    expect(screen.getByLabelText('コメント')).toHaveAttribute('maxlength', '500')
  })
})
