import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ReviewWorkbench } from './ReviewWorkbench'

const mockFetch = vi.fn()
globalThis.fetch = mockFetch

vi.mock('../lib/api-auth', () => ({
  getDelegatedApiAuth: vi.fn(async () => ({ headers: { Authorization: 'Bearer test-token' }, status: 'ok' })),
}))

const t = (key: string) => key

const SAMPLE_DOMAINS = {
  default_domain_id: 'proposal_review',
  domains: [
    {
      id: 'proposal_review',
      version: '1.0.0',
      name: '顧客提案書レビュー',
      short_name: '社内提案レビュー',
      audience: 'SE・営業',
      description: '提案書の事前審査',
      accent_color: '#0f6cbd',
      rule_count: 6,
      required_item_count: 3,
      sample_title: '提案書ドラフト',
      sample_document: 'Azure AI Foundry を導入します。\n変更禁止の契約条件。',
      sample_custom_regulation: 'Japan East 外へのデータ送信禁止',
      sample_change_scenario: '',
    },
    {
      id: 'retail_cpg',
      version: '1.0.0',
      name: '小売・EC 審査',
      short_name: '小売・EC 審査',
      audience: '商品企画・販促',
      description: '販促 POP 審査',
      accent_color: '#0d9488',
      rule_count: 4,
      required_item_count: 2,
      sample_title: '春キャンペーン POP',
      sample_document: '業界No.1 の保湿力！',
      sample_custom_regulation: '',
      sample_change_scenario: '',
    },
  ],
}

const SAMPLE_CASE = {
  case_id: 'case-123',
  domain_id: 'proposal_review',
  pack_version: '1.0.0',
  revision: 2,
  title: '提案書ドラフト',
  source_filename: '',
  original_document: 'Azure AI Foundry を導入します。\n変更禁止の契約条件。',
  revised_document: 'Azure AI Foundry を導入します。\n変更禁止の契約条件。',
  custom_regulations: 'Japan East 外へのデータ送信禁止',
  status: 'reviewed',
  evidence_sources: [
    {
      source: 'pack_rule',
      state: 'deterministic',
      title: '提案レビュー基準 v1.0.0',
      excerpt: '旧製品名の置換',
    },
  ],
  findings: [
    {
      finding_id: 'REV-001',
      rule_id: 'PROP-001',
      category: '製品名称',
      severity: 'medium',
      title: '旧製品名が残存',
      location: 'L1',
      line_number: 1,
      original_excerpt: 'Azure AI Foundry',
      issue: '旧名称が含まれています。',
      evidence_source: 'pack_rule',
      evidence_citation: '提案レビュー基準 §1.1',
      evidence_state: 'deterministic',
      requires_evidence: false,
      suggested_replacement: 'Microsoft Foundry',
      suggested_guidance: 'Microsoft Foundry へ置換してください。',
      decision: 'pending',
      custom_replacement: null,
      reviewer_comment: '',
      decided_at: null,
    },
  ],
  last_diff: '',
  apply_audit: null,
  created_at: '2026-12-16T00:00:00+00:00',
  updated_at: '2026-12-16T00:00:00+00:00',
}

describe('ReviewWorkbench', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('loads packs, runs sample review, accepts a finding, applies local patch, and downloads Office export with auth', async () => {
    const acceptedCase = {
      ...SAMPLE_CASE,
      revision: 3,
      findings: [{ ...SAMPLE_CASE.findings[0], decision: 'accepted' }],
    }
    const appliedCase = {
      ...acceptedCase,
      revision: 4,
      status: 'applied',
      revised_document: 'Microsoft Foundry を導入します。\n変更禁止の契約条件。',
      last_diff: '--- original\n+++ revised\n@@ -1,2 +1,2 @@\n-Azure AI Foundry を導入します。\n+Microsoft Foundry を導入します。\n 変更禁止の契約条件。',
      apply_audit: {
        applied_finding_ids: ['REV-001'],
        conflicted_finding_ids: [],
        skipped_finding_ids: [],
        total_original_lines: 2,
        changed_lines: 1,
        unchanged_lines: 1,
        appended_notes: 0,
        applied_at: '2026-12-16T00:01:00+00:00',
      },
    }

    const createObjectURL = vi.fn(() => 'blob:mock-url')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL })

    mockFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        return new Response(JSON.stringify(SAMPLE_DOMAINS), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases')) {
        return new Response(JSON.stringify({ cases: [], case: SAMPLE_CASE }), { status: 201 })
      }
      if (url.includes('/findings/REV-001')) {
        return new Response(JSON.stringify({ case: acceptedCase }), { status: 200 })
      }
      if (url.endsWith('/apply')) {
        return new Response(JSON.stringify({ case: appliedCase }), { status: 200 })
      }
      if (url.includes('/export?format=xlsx')) {
        return new Response(new Blob(['xlsx-bytes']), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })

    render(<ReviewWorkbench t={t} />)

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument()
    })

    // サンプル読込 -> 審査実行
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    await waitFor(() => {
      expect(screen.getByText('REV-001')).toBeInTheDocument()
    })

    // 1件採用 -> 採用分のみ局所反映
    fireEvent.click(screen.getByText('workbench.decision.accept'))
    await waitFor(() => {
      expect(screen.getByText('workbench.action.apply_accepted'.replace('{n}', '1'))).not.toBeDisabled()
    })

    fireEvent.click(screen.getByText('workbench.action.apply_accepted'.replace('{n}', '1')))
    await waitFor(() => {
      expect(screen.getByText('+Microsoft Foundry を導入します。')).toBeInTheDocument()
    })

    // 認証付き fetch で Excel ダウンロードが実行されること
    fireEvent.click(screen.getByRole('button', { name: /Excel/i }))
    await waitFor(() => {
      const exportCall = mockFetch.mock.calls.find((call) => String(call[0]).includes('/export?format=xlsx'))
      expect(exportCall).toBeTruthy()
      expect((exportCall?.[1] as RequestInit)?.headers).toMatchObject({ Authorization: 'Bearer test-token' })
    })
  })

  it('supports atomic bulk-accept (excluding requires_evidence), approval banner, integrity-failure warning, and benchmark', async () => {
    const mixedCase = {
      ...SAMPLE_CASE,
      findings: [
        SAMPLE_CASE.findings[0],
        {
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-002',
          rule_id: 'BYOD-TAX-INCL',
          title: '税別表記を検出',
          requires_evidence: true,
          suggested_replacement: null,
        },
      ],
    }
    const bulkUpdated = {
      ...mixedCase,
      revision: 3,
      findings: [{ ...mixedCase.findings[0], decision: 'accepted' }, mixedCase.findings[1]],
    }
    const approvedTamperedCase = {
      ...bulkUpdated,
      revision: 4,
      status: 'approved',
      approval_chain_valid: false,
      approval_chain_message: '原文ハッシュ不一致',
      approval_history: [
        {
          approval_id: 'APR-0001',
          approved_revision: 4,
          approver_id: 'u1',
          approver_name: '審査部長',
          approver_auth_mode: 'local_demo',
          approval_comment: '承認',
          approved_at: '2026-12-16T00:05:00+00:00',
          original_doc_sha256: 'a'.repeat(64),
          revised_doc_sha256: 'b'.repeat(64),
          findings_sha256: 'c'.repeat(64),
          previous_chain_hash: 'GENESIS',
          chain_hash: 'd'.repeat(64),
          valid: true,
          invalidated_reason: '',
        },
      ],
    }

    mockFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        return new Response(JSON.stringify(SAMPLE_DOMAINS), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases')) {
        return new Response(JSON.stringify({ cases: [], case: mixedCase }), { status: 201 })
      }
      if (url.endsWith('/findings/bulk-decision')) {
        return new Response(JSON.stringify({ case: bulkUpdated }), { status: 200 })
      }
      if (url.endsWith('/approve')) {
        return new Response(JSON.stringify({ case: approvedTamperedCase }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/benchmark')) {
        return new Response(
          JSON.stringify({
            report: {
              domain_id: 'proposal_review',
              pack_version: '1.0.0',
              total_cases: 5,
              clean_control_cases: 1,
              true_positives: 9,
              false_negatives: 0,
              false_positives: 0,
              recall: 1,
              precision: 1,
              false_positive_rate: 0,
              clean_control_pass_rate: 1,
              case_results: [],
              missed_summary: [],
              disclaimer: 'test disclaimer',
            },
          }),
          { status: 200 },
        )
      }
      return new Response('{}', { status: 200 })
    })

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))
    await waitFor(() => expect(screen.getByText('REV-002')).toBeInTheDocument())

    // requires_evidence=false の 1 件のみが一括採用カウントに含まれること
    const bulkBtn = screen.getByRole('button', { name: /workbench\.action\.accept_auto_fixable \(1\)/ })
    fireEvent.click(bulkBtn)
    await waitFor(() => {
      const bulkCall = mockFetch.mock.calls.find((c) => String(c[0]).endsWith('/findings/bulk-decision'))
      expect(bulkCall).toBeTruthy()
      const body = JSON.parse(String((bulkCall?.[1] as RequestInit)?.body))
      expect(body.finding_ids).toEqual(['REV-001'])
    })

    // サーバーが approval_chain_valid=false を返したら赤の警告バナーが表示され、緑の OK バッジは出ないこと
    fireEvent.click(screen.getByRole('button', { name: /workbench\.approval\.button/ }))
    const approveButtons = screen.getAllByRole('button', { name: /workbench\.approval\.button/ })
    fireEvent.click(approveButtons[0])
    await waitFor(() => {
      expect(screen.getByText(/workbench\.approval\.tampered_badge/)).toBeInTheDocument()
      expect(screen.queryByText(/workbench\.approval\.valid_badge/)).not.toBeInTheDocument()
    })

    // ベンチマークドロワー実行
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.benchmark/ }))
    fireEvent.click(screen.getByRole('button', { name: /workbench\.benchmark\.run/ }))
    await waitFor(() => {
      expect(screen.getByText('test disclaimer')).toBeInTheDocument()
    })
  })

  it('preserves selected policy file when switching drawers and excludes dirty findings from bulk-accept', async () => {
    mockFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        return new Response(JSON.stringify(SAMPLE_DOMAINS), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases')) {
        return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })

    const { container } = render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    const regInput = container.querySelector('input[type="file"][accept*=".pdf"]:not(.hidden)') as HTMLInputElement
    const policyFile = new File(['割引は10%まで'], 'policy.txt', { type: 'text/plain' })
    fireEvent.change(regInput, { target: { files: [policyFile] } })

    // 別ドロワー（ROI）へ切り替えてファイル input がアンマウントされても規程ファイルが保持され upload 経路で送信される
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.roi/ }))
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    await waitFor(() => {
      const uploadCall = mockFetch.mock.calls.find((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))
      expect(uploadCall).toBeTruthy()
      const fd = (uploadCall?.[1] as RequestInit)?.body as FormData
      expect(fd.get('regulation_file')).toBeTruthy()
    })

    // 置換案を手動編集すると自動一括採用ボタンの対象から外れること
    const repInput = screen.getByLabelText('REV-001 replacement')
    fireEvent.change(repInput, { target: { value: '手動編集済み名称' } })
    expect(screen.queryByRole('button', { name: /workbench\.action\.accept_auto_fixable/ })).not.toBeInTheDocument()
  })
})
