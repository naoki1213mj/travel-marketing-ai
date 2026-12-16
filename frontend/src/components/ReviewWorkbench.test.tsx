import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getDelegatedApiAuth } from '../lib/api-auth'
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

const makePack = (id: string, shortName: string, audience: string) => ({
  ...SAMPLE_DOMAINS.domains[1],
  id,
  name: shortName,
  short_name: shortName,
  audience,
  description: `${shortName} の事前審査`,
  sample_title: `${shortName} サンプル`,
  sample_document: `${shortName} の審査対象原稿`,
})

const PHASE3_DOMAINS = {
  default_domain_id: 'proposal_review',
  domains: [
    SAMPLE_DOMAINS.domains[0],
    SAMPLE_DOMAINS.domains[1],
    makePack('manufacturing', '製造・品質文書', '品質保証'),
    makePack('travel', '旅行・観光販促', '旅行マーケ'),
    makePack('insurance_fin', '保険・金融募集', '募集文書審査'),
    makePack('real_estate', '不動産広告', '不動産広告審査'),
  ],
  review_models: [
    { id: 'gpt-5-4-mini', role: 'standard', is_default: 'true' },
    { id: 'gpt-5.4', role: 'deep_reasoning', is_default: 'false' },
    { id: 'Microsoft-Decision-1.1', role: 'decision_specialist', is_default: 'false' },
    { id: 'model-router', role: 'auto_router', is_default: 'false' },
  ],
}

type FetchHandler = (url: string, init?: RequestInit) => Response | undefined

const mockWorkbenchApi = (domains: unknown, handler?: FetchHandler) => {
  mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const handled = handler?.(url, init)
    if (handled) return handled
    if (url.endsWith('/api/domains')) {
      return new Response(JSON.stringify(domains), { status: 200 })
    }
    if (url.endsWith('/api/workbench/cases') && init?.method !== 'POST') {
      return new Response(JSON.stringify({ cases: [] }), { status: 200 })
    }
    return new Response('{}', { status: 200 })
  })
}

const findJsonBody = (suffix: string): Record<string, unknown> | undefined => {
  const call = mockFetch.mock.calls.find(
    (c) => String(c[0]).endsWith(suffix) && (c[1] as RequestInit | undefined)?.method === 'POST',
  )
  return call ? (JSON.parse(String((call[1] as RequestInit).body)) as Record<string, unknown>) : undefined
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

  it('renders all six Domain Packs and switches between them cleanly', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: { ...SAMPLE_CASE, domain_id: 'real_estate' } }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getAllByRole('tab')).toHaveLength(6))

    for (const pack of PHASE3_DOMAINS.domains) {
      const tab = screen.getByRole('tab', { name: pack.short_name })
      fireEvent.click(tab)
      expect(tab).toHaveAttribute('aria-selected', 'true')
      expect(screen.getAllByRole('tab', { selected: true })).toHaveLength(1)
      expect(screen.getByText(`${pack.audience} · v${pack.version}`)).toBeInTheDocument()
      expect(screen.getByText(pack.description)).toBeInTheDocument()
    }

    // 最後に選んだ Pack (real_estate) で審査が送信されること
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))
    await waitFor(() => expect(findJsonBody('/api/workbench/cases')?.domain_id).toBe('real_estate'))
  })

  it('offers format-preserving original export only for preserved Office binaries and summarizes X-Workbench headers', async () => {
    const preservedCase = {
      ...SAMPLE_CASE,
      source_filename: 'deck.pptx',
      has_preserved_source_binary: true,
      source_binary_ext: 'pptx',
      source_binary_sha256: 'e'.repeat(64),
      source_binary_note: '',
    }
    const templates: Record<string, string> = {
      'workbench.export.original_button': 'Preserve format (.{ext})',
      'workbench.export.original_summary': 'Applied {n} directly',
      'workbench.export.skipped_formula': '{n} formula cells skipped',
      'workbench.export.unmapped': '{n} unmapped',
      'workbench.export.conflicted': '{n} conflicted',
      'workbench.export.appended_notes': '{n} notes appended',
    }
    const templatedT = (key: string) => templates[key] ?? key
    const downloads: string[] = []
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:original'), revokeObjectURL: vi.fn() })
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloads.push(this.download)
      })

    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: preservedCase }), { status: 201 })
      }
      if (url.includes('/export?format=original')) {
        return new Response(new Blob(['pptx-bytes']), {
          status: 200,
          headers: {
            'Content-Disposition': 'attachment; filename="patched-deck.pptx"',
            'X-Workbench-Patched-Count': '3',
            'X-Workbench-Conflicted-Count': '1',
            'X-Workbench-Skipped-Formula-Count': '2',
            'X-Workbench-Unmapped-Count': '0',
            'X-Workbench-Appended-Notes': '1',
            'X-Workbench-Preserved-Format': 'pptx',
          },
        })
      }
      return undefined
    })

    try {
      render(<ReviewWorkbench t={templatedT} />)
      await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

      fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
      fireEvent.click(screen.getByText('workbench.action.run_review'))

      const originalButton = await screen.findByRole('button', { name: 'Preserve format (.PPTX)' })
      expect(screen.queryByRole('button', { name: /workbench\.export\.original_unavailable/ })).not.toBeInTheDocument()
      fireEvent.click(originalButton)

      const summary = await screen.findByRole('group', { name: 'workbench.export.summary_label' })
      expect(summary).toHaveTextContent('Applied 3 directly')
      expect(summary).toHaveTextContent('.PPTX')
      expect(summary).toHaveTextContent('2 formula cells skipped')
      expect(summary).toHaveTextContent('1 conflicted')
      expect(summary).toHaveTextContent('1 notes appended')
      expect(summary).not.toHaveTextContent('unmapped')
      // 結果は集中ライブリージョン (role=status) からも読み上げられる
      expect(screen.getByRole('status')).toHaveTextContent('Applied 3 directly')

      const exportCall = mockFetch.mock.calls.find((c) => String(c[0]).includes('/export?format=original'))
      expect((exportCall?.[1] as RequestInit)?.headers).toMatchObject({ Authorization: 'Bearer test-token' })
      expect(downloads).toEqual(['patched-review-case-123.pptx'])

      fireEvent.click(screen.getByRole('button', { name: 'workbench.export.dismiss' }))
      expect(screen.queryByRole('group', { name: 'workbench.export.summary_label' })).not.toBeInTheDocument()
    } finally {
      clickSpy.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('hides original export and explains why when the source binary was not preserved', async () => {
    const note = 'Cosmos モードでは 1.2 MB を超える原本 Office は保管されません'
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(
            JSON.stringify({
              case: { ...SAMPLE_CASE, has_preserved_source_binary: false, source_binary_ext: '', source_binary_note: note },
            }),
            { status: 201 },
          )
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    const noteToggle = await screen.findByRole('button', { name: /workbench\.export\.original_unavailable/ })
    expect(screen.queryByRole('button', { name: /workbench\.export\.original_button/ })).not.toBeInTheDocument()
    expect(noteToggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(noteToggle)
    expect(noteToggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(note)).toBeInTheDocument()
  })

  it('reveals the Web IQ data-boundary notice and sends enable_web_iq on review submission', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

    const webIqToggle = screen.getByRole('button', { name: /workbench\.action\.web_iq_toggle/ })
    expect(webIqToggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByText('workbench.webiq.notice')).not.toBeInTheDocument()

    fireEvent.click(webIqToggle)
    expect(webIqToggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('workbench.webiq.notice')).toBeInTheDocument()

    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))
    await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())
    const body = findJsonBody('/api/workbench/cases')
    expect(body?.enable_web_iq).toBe(true)
    expect(body?.enable_llm_review).toBe(false)
    expect(body).not.toHaveProperty('review_model')
  })

  it('shows the verification model selector with AI context assist and passes the chosen review_model', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      return undefined
    })

    const { container } = render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

    expect(screen.queryByRole('combobox', { name: 'workbench.model.select_label' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ }))

    const modelSelect = screen.getByRole('combobox', { name: 'workbench.model.select_label' })
    expect(modelSelect).toHaveValue('gpt-5-4-mini')
    expect(screen.getAllByRole('option')).toHaveLength(4)
    expect(
      screen.getByRole('option', { name: 'Microsoft-Decision-1.1 · workbench.model.role.decision_specialist' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('option', { name: 'gpt-5-4-mini · workbench.model.role.standard (workbench.model.default_suffix)' }),
    ).toBeInTheDocument()

    fireEvent.change(modelSelect, { target: { value: 'Microsoft-Decision-1.1' } })
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())
    const body = findJsonBody('/api/workbench/cases')
    expect(body?.review_model).toBe('Microsoft-Decision-1.1')
    expect(body?.enable_llm_review).toBe(true)
    expect(body?.enable_web_iq).toBe(false)

    // ファイル取込経路でも同じモデル選択と Web IQ 指定が FormData に載ること
    await waitFor(() => expect(screen.getByText('REV-001')).toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.web_iq_toggle/ }))
    const docInput = container.querySelector('input[type="file"].hidden') as HTMLInputElement
    fireEvent.change(docInput, { target: { files: [new File(['原稿'], 'draft.docx')] } })

    await waitFor(() => {
      const uploadCall = mockFetch.mock.calls.find((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))
      expect(uploadCall).toBeTruthy()
      const fd = (uploadCall?.[1] as RequestInit)?.body as FormData
      expect(fd.get('review_model')).toBe('Microsoft-Decision-1.1')
      expect(fd.get('enable_web_iq')).toBe('true')
      expect(fd.get('enable_llm_review')).toBe('true')
    })
  })
})

const PRESERVED_PPTX_CASE = {
  ...SAMPLE_CASE,
  source_filename: 'deck.pptx',
  has_preserved_source_binary: true,
  source_binary_ext: 'pptx',
  source_binary_sha256: 'e'.repeat(64),
  source_binary_note: '',
}

describe('ReviewWorkbench Phase 3 hardening', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('re-runs review on the same case (B4) so the preserved Office binary survives Web IQ / model changes', async () => {
    const rereviewed = {
      ...PRESERVED_PPTX_CASE,
      revision: 3,
      findings: [{ ...SAMPLE_CASE.findings[0], finding_id: 'REV-009' }],
    }
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: PRESERVED_PPTX_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/review') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: rereviewed }), { status: 200 })
      }
      return undefined
    })

    const { container } = render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())

    const docInput = container.querySelector('input[type="file"].hidden') as HTMLInputElement
    fireEvent.change(docInput, { target: { files: [new File(['pptx-bytes'], 'deck.pptx')] } })
    await screen.findByText('REV-001')

    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.web_iq_toggle/ }))
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ }))
    fireEvent.change(screen.getByRole('combobox', { name: 'workbench.model.select_label' }), {
      target: { value: 'gpt-5.4' },
    })

    // 案件表示中の主ボタンは新規作成ではなく再審査
    expect(screen.queryByText('workbench.action.run_review')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.rerun_review/ }))
    await screen.findByText('REV-009')

    expect(findJsonBody('/api/workbench/cases/case-123/review')).toEqual({
      expected_revision: 2,
      enable_llm_review: true,
      enable_web_iq: true,
      review_model: 'gpt-5.4',
    })
    const createCalls = mockFetch.mock.calls.filter(
      (c) => String(c[0]).endsWith('/api/workbench/cases') && (c[1] as RequestInit | undefined)?.method === 'POST',
    )
    expect(createCalls).toHaveLength(0)
    expect(mockFetch.mock.calls.filter((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))).toHaveLength(1)
    expect(screen.getByRole('button', { name: /workbench\.export\.original_button/ })).toBeInTheDocument()

    // 独自規程を変えた場合は、原稿を保持したまま再編集へ戻れる
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.custom_reg/ }))
    fireEvent.change(screen.getByLabelText('workbench.custom_reg.label'), { target: { value: '割引は10%まで' } })
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.edit_original/ }))
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue(PRESERVED_PPTX_CASE.original_document)
    expect(screen.getByText('workbench.action.run_review')).toBeInTheDocument()
  })

  it('binds exports to the viewed revision (B8): sends expected_revision, locks during mutation, hides stale summaries', async () => {
    const acceptedCase = {
      ...PRESERVED_PPTX_CASE,
      revision: 3,
      findings: [{ ...SAMPLE_CASE.findings[0], decision: 'accepted' }],
    }
    let releasePatch: () => void = () => undefined
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:b8'), revokeObjectURL: vi.fn() })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) return new Response(JSON.stringify(SAMPLE_DOMAINS), { status: 200 })
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: PRESERVED_PPTX_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      if (url.includes('/findings/REV-001')) {
        await new Promise<void>((resolve) => {
          releasePatch = resolve
        })
        return new Response(JSON.stringify({ case: acceptedCase }), { status: 200 })
      }
      if (url.includes('/export?format=')) {
        return new Response(new Blob(['bytes']), {
          status: 200,
          headers: {
            'X-Workbench-Patched-Count': '1',
            'X-Workbench-Preserved-Format': 'pptx',
            'X-Workbench-Case-Revision': '2',
          },
        })
      }
      return new Response('{}', { status: 200 })
    })

    try {
      render(<ReviewWorkbench t={t} />)
      await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
      fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
      fireEvent.click(screen.getByText('workbench.action.run_review'))

      fireEvent.click(await screen.findByRole('button', { name: /workbench\.export\.original_button/ }))
      expect(await screen.findByRole('group', { name: 'workbench.export.summary_label' })).toBeInTheDocument()
      const originalCall = mockFetch.mock.calls.find((c) => String(c[0]).includes('/export?format=original'))
      expect(String(originalCall?.[0])).toContain('expected_revision=2')

      // 採否の更新中は全出力ボタンを無効化
      fireEvent.click(screen.getByText('workbench.decision.accept'))
      await waitFor(() => expect(mockFetch.mock.calls.some((c) => String(c[0]).includes('/findings/REV-001'))).toBe(true))
      expect(screen.getByRole('button', { name: /Excel/ })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'MD' })).toBeDisabled()
      expect(screen.getByRole('button', { name: /workbench\.export\.original_button/ })).toBeDisabled()

      // リビジョンが進んだら旧リビジョンの書式維持サマリは表示しない
      releasePatch()
      await waitFor(() => expect(screen.getByRole('button', { name: /Excel/ })).not.toBeDisabled())
      expect(screen.queryByRole('group', { name: 'workbench.export.summary_label' })).not.toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: /Excel/ }))
      await waitFor(() =>
        expect(
          mockFetch.mock.calls.some((c) => String(c[0]).includes('/export?format=xlsx&expected_revision=3')),
        ).toBe(true),
      )
    } finally {
      clickSpy.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('gates approval on Office exceptions inside a native <dialog> and sends acknowledge_office_exceptions (B1)', async () => {
    const auditedCase = {
      ...SAMPLE_CASE,
      has_preserved_source_binary: true,
      source_binary_ext: 'xlsx',
      office_patch_audit: {
        patched_finding_ids: [],
        conflicted_finding_ids: [],
        skipped_formula_finding_ids: ['REV-001'],
        unmapped_finding_ids: ['REV-007'],
        appended_notes: 0,
        source_binary_sha256: 'f'.repeat(64),
        checked_at: '2026-12-16T00:02:00+00:00',
      },
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: auditedCase }), { status: 201 })
      }
      if (url.endsWith('/approve')) {
        return new Response(JSON.stringify({ case: { ...auditedCase, revision: 3, status: 'approved' } }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))
    const approveOpener = await screen.findByRole('button', { name: /workbench\.approval\.button/ })

    const dialog = document.querySelector('dialog.wb-modal') as HTMLDialogElement
    expect(dialog).not.toHaveAttribute('open')
    expect(dialog).not.toHaveAttribute('role')
    expect(dialog).not.toHaveAttribute('aria-modal')
    expect(dialog).toHaveAttribute('closedby', 'any')

    fireEvent.click(approveOpener)
    expect(dialog).toHaveAttribute('open')
    const modal = screen.getByRole('dialog', { name: 'workbench.approval.heading' })
    expect(within(modal).getByRole('heading', { level: 1, name: 'workbench.approval.heading' })).toBeInTheDocument()
    expect(within(modal).getByText('workbench.approval.office_warning_title')).toBeInTheDocument()
    expect(within(modal).getByText('REV-001')).toBeInTheDocument()
    expect(within(modal).getByText('REV-007')).toBeInTheDocument()

    const confirm = within(modal).getByRole('button', { name: /workbench\.approval\.button/ })
    expect(confirm).toBeDisabled()
    fireEvent.click(within(modal).getByLabelText('workbench.approval.ack_office'))
    expect(confirm).toBeEnabled()
    fireEvent.change(within(modal).getByLabelText('workbench.approval.name_label'), { target: { value: '審査部長' } })
    fireEvent.click(confirm)

    await waitFor(() => expect(findJsonBody('/approve')).toBeTruthy())
    expect(findJsonBody('/approve')).toMatchObject({
      approver_name: '審査部長',
      acknowledge_office_exceptions: true,
      expected_revision: 2,
    })
    await waitFor(() => expect(dialog).not.toHaveAttribute('open'))
  })

  it('labels Web IQ grounded evidence as Web IQ (N7) and separates verdict sources from reference-only ones', async () => {
    const groundedCase = {
      ...SAMPLE_CASE,
      evidence_sources: [
        { source: 'foundry_iq', state: 'grounded', title: '社内規程 KB', excerpt: '規程本文', used_in_verdict: true },
        { source: 'web_iq', state: 'grounded', title: '景表法 改正動向', excerpt: '外部検索', used_in_verdict: false },
      ],
      findings: [{ ...SAMPLE_CASE.findings[0], evidence_source: 'web_iq', evidence_state: 'grounded' }],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: groundedCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    const sources = await screen.findByRole('list', { name: 'workbench.evidence.sources_label' })
    const webItem = within(sources).getByText('景表法 改正動向').closest('li') as HTMLElement
    expect(webItem).toHaveTextContent('workbench.evidence.web_iq_grounded')
    expect(webItem).not.toHaveTextContent('workbench.evidence.grounded')
    expect(webItem).toHaveTextContent('workbench.evidence.reference_only')
    const foundryItem = within(sources).getByText('社内規程 KB').closest('li') as HTMLElement
    expect(foundryItem).toHaveTextContent('workbench.evidence.grounded')
    expect(foundryItem).toHaveTextContent('workbench.evidence.used_in_verdict')

    const card = screen.getByText('REV-001').closest('article') as HTMLElement
    expect(card).toHaveTextContent('workbench.evidence.web_iq_grounded')
  })

  it('syncs finding cards with document lines and steps findings with j / k', async () => {
    const twoFindingCase = {
      ...SAMPLE_CASE,
      findings: [
        SAMPLE_CASE.findings[0],
        { ...SAMPLE_CASE.findings[0], finding_id: 'REV-002', line_number: 2, location: 'L2', title: '契約条件の確認' },
      ],
    }
    const templatedT = (key: string) =>
      key === 'workbench.announce.finding_selected' ? '{index}/{total} {id}' : key
    const scrollSpy = vi.fn()
    const originalScrollIntoView = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scrollSpy
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: twoFindingCase }), { status: 201 })
        : undefined,
    )

    try {
      render(<ReviewWorkbench t={templatedT} />)
      await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
      fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
      fireEvent.click(screen.getByText('workbench.action.run_review'))
      await screen.findByText('REV-002')
      const firstCard = document.getElementById('wb-finding-REV-001') as HTMLElement
      const secondCard = document.getElementById('wb-finding-REV-002') as HTMLElement

      // 指摘カード → 原稿の該当行を中央へスクロール
      fireEvent.click(screen.getByText('旧製品名が残存'))
      expect(firstCard).toHaveAttribute('aria-current', 'true')
      expect(scrollSpy.mock.contexts.at(-1)).toBe(document.getElementById('wb-doc-line-1'))
      expect(scrollSpy).toHaveBeenLastCalledWith(expect.objectContaining({ block: 'center' }))

      // 原稿の行番号 → 対応する指摘カードを選択してスクロール
      fireEvent.click(screen.getAllByRole('button', { name: 'workbench.doc.jump_to_finding' })[1])
      expect(secondCard).toHaveAttribute('aria-current', 'true')
      expect(firstCard).not.toHaveAttribute('aria-current')
      expect(scrollSpy.mock.contexts.at(-1)).toBe(secondCard)

      // WCAG 2.1.4 準拠: ペイン外の単一文字 k/j は反応せず、指摘ペイン内の j/k と全体 Alt+ArrowUp/Down が動作する
      fireEvent.keyDown(document.body, { key: 'k' })
      expect(secondCard).toHaveAttribute('aria-current', 'true')
      fireEvent.keyDown(secondCard, { key: 'k' })
      expect(firstCard).toHaveAttribute('aria-current', 'true')
      fireEvent.keyDown(firstCard, { key: 'j' })
      expect(secondCard).toHaveAttribute('aria-current', 'true')
      expect(screen.getByRole('status')).toHaveTextContent('2/2 REV-002')
      fireEvent.keyDown(document.body, { key: 'ArrowUp', altKey: true })
      expect(firstCard).toHaveAttribute('aria-current', 'true')
      fireEvent.keyDown(document.body, { key: 'ArrowDown', altKey: true })
      expect(secondCard).toHaveAttribute('aria-current', 'true')
      fireEvent.keyDown(screen.getByLabelText('REV-002 comment'), { key: 'k' })
      expect(secondCard).toHaveAttribute('aria-current', 'true')
    } finally {
      Element.prototype.scrollIntoView = originalScrollIntoView
    }
  })

  it('imports a dropped file from the intake pane and rejects unsupported types', async () => {
    mockWorkbenchApi(SAMPLE_DOMAINS, (url) =>
      url.endsWith('/api/workbench/cases/upload')
        ? new Response(JSON.stringify({ case: PRESERVED_PPTX_CASE }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    const pane = screen.getByLabelText('workbench.document.label').closest('section') as HTMLElement
    const transfer = (files: File[]) => ({ files, types: ['Files'], dropEffect: 'none' })

    fireEvent.dragEnter(pane, { dataTransfer: transfer([]) })
    expect(screen.getByText('workbench.intake.drop_active')).toBeInTheDocument()

    // テキストのドロップはブラウザ既定動作（原稿欄への挿入）を妨げない
    const textarea = screen.getByLabelText('workbench.document.label')
    expect(fireEvent.drop(textarea, { dataTransfer: { files: [], types: ['text/plain'] } })).toBe(true)

    fireEvent.drop(pane, { dataTransfer: transfer([new File(['x'], 'macro.exe')]) })
    expect(screen.getByRole('alert')).toHaveTextContent('workbench.error.unsupported_file')
    expect(screen.queryByText('workbench.intake.drop_active')).not.toBeInTheDocument()

    fireEvent.drop(pane, { dataTransfer: transfer([new File(['pptx-bytes'], 'deck.pptx')]) })
    await screen.findByText('REV-001')
    const uploadCall = mockFetch.mock.calls.find((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))
    expect(((uploadCall?.[1] as RequestInit).body as FormData).get('file')).toHaveProperty('name', 'deck.pptx')
  })
})

const APPLIED_CASE = {
  ...SAMPLE_CASE,
  revision: 4,
  status: 'applied',
  revised_document: 'Microsoft Foundry を導入します。\n変更禁止の契約条件。',
  last_diff:
    '--- original\n+++ revised\n@@ -1,2 +1,2 @@\n-Azure AI Foundry を導入します。\n+Microsoft Foundry を導入します。\n 変更禁止の契約条件。',
  findings: [{ ...SAMPLE_CASE.findings[0], decision: 'accepted' }],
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

const CASE_LIST_ITEM = {
  case_id: 'case-123',
  domain_id: 'proposal_review',
  pack_version: '1.0.0',
  title: '提案書ドラフト',
  status: 'applied',
  finding_count: 1,
  high_count: 0,
  accepted_count: 1,
  updated_at: '2026-12-16T00:01:00+00:00',
}

describe('ReviewWorkbench Phase 3.5 practitioner upgrades', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('downloads a Word tracked-changes redline for a text case as redline-review-<id>.docx and summarizes it', async () => {
    const templates: Record<string, string> = {
      'workbench.export.redline_summary': 'Redline {n} applied',
      'workbench.export.redline_mode.generated_docx': 'from text',
      'workbench.export.unmapped': '{n} unmapped',
    }
    const templatedT = (key: string) => templates[key] ?? key
    const downloads: string[] = []
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:redline'), revokeObjectURL: vi.fn() })
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloads.push(this.download)
      })
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      if (url.includes('/export?format=docx_redline')) {
        return new Response(new Blob(['docx-bytes']), {
          status: 200,
          headers: {
            'X-Workbench-Patched-Count': '2',
            'X-Workbench-Conflicted-Count': '0',
            'X-Workbench-Unmapped-Count': '1',
            'X-Workbench-Redline-Mode': 'generated_docx',
            'X-Workbench-Case-Revision': '2',
          },
        })
      }
      return undefined
    })

    try {
      render(<ReviewWorkbench t={templatedT} />)
      await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
      fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
      fireEvent.click(screen.getByText('workbench.action.run_review'))

      // 原本バイナリのないテキスト案件でも Word 赤入れは出力できる
      const redlineButton = await screen.findByRole('button', { name: 'workbench.export.redline_button' })
      expect(screen.queryByRole('button', { name: /workbench\.export\.original_button/ })).not.toBeInTheDocument()
      fireEvent.click(redlineButton)

      const summary = await screen.findByRole('group', { name: 'workbench.export.redline_summary_label' })
      expect(summary).toHaveTextContent('Redline 2 applied')
      expect(summary).toHaveTextContent('from text')
      expect(summary).toHaveTextContent('1 unmapped')
      expect(screen.getByRole('status')).toHaveTextContent('Redline 2 applied (from text) / 1 unmapped')

      const exportCall = mockFetch.mock.calls.find((c) => String(c[0]).includes('/export?format=docx_redline'))
      expect(String(exportCall?.[0])).toContain('/export?format=docx_redline&expected_revision=2')
      expect((exportCall?.[1] as RequestInit)?.headers).toMatchObject({ Authorization: 'Bearer test-token' })
      expect(downloads).toEqual(['redline-review-case-123.docx'])
    } finally {
      clickSpy.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('shows honest review coverage and expands to exclusions plus the manual custom-rule checklist', async () => {
    const exclusion = 'スキャン画像のみのページは OCR 未実行のため審査対象外です'
    const manualRules = ['第12条 申込金の返金条件を明示すること', '第48条 写真はイメージである旨を併記すること']
    const coveredCase = {
      ...SAMPLE_CASE,
      source_filename: 'brochure.pdf',
      unverified_custom_rules: manualRules,
      coverage: {
        source_format: 'pdf',
        source_size_bytes: 20480,
        total_chars: 1200,
        total_lines: 80,
        unit_label: 'ページ',
        total_units: 24,
        extracted_units: 21,
        empty_or_image_only_units: 3,
        preserved_original_available: false,
        preserved_original_reason: 'PDF 原本への直接書き戻しは非対応です',
        custom_rule_total: 5,
        custom_rule_auto_evaluated: 3,
        custom_rule_manual_count: 2,
        exclusions: [exclusion],
      },
    }
    const templates: Record<string, string> = {
      'workbench.coverage.read_range': '{extracted}/{total} {unit} read',
      'workbench.coverage.image_only': '{n} image-only {unit} skipped',
      'workbench.coverage.custom_rules': 'auto {auto} / manual {manual}',
      'workbench.coverage.unit.pdf': 'pages',
      'workbench.coverage.manual_title': 'Manual checklist ({n})',
    }
    const templatedT = (key: string) => templates[key] ?? key
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: coveredCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={templatedT} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))

    const strip = await screen.findByRole('group', { name: 'workbench.coverage.label' })
    expect(strip).toHaveTextContent('21/24 pages read')
    expect(strip).toHaveTextContent('3 image-only pages skipped')
    expect(strip).toHaveTextContent('auto 3 / manual 2')
    expect(within(strip).queryByText(exclusion)).not.toBeInTheDocument()
    // 修正版がまだないため 2 稿目の再チェックは出さない
    expect(screen.queryByRole('button', { name: 'workbench.action.recheck_revised' })).not.toBeInTheDocument()

    const toggle = within(strip).getByRole('button', { name: 'workbench.coverage.details' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(within(strip).getByText(exclusion)).toBeInTheDocument()
    expect(within(strip).getByText('PDF 原本への直接書き戻しは非対応です')).toBeInTheDocument()

    const checklist = within(strip).getByRole('list', { name: 'Manual checklist (2)' })
    const items = within(checklist).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent(manualRules[0])
    expect(items[1]).toHaveTextContent(manualRules[1])
    // 手動確認の条文は指摘一覧に混ぜない
    expect(screen.getAllByRole('article')).toHaveLength(1)
  })

  it('re-checks the revised draft with target_source=revised and shows resolved / remaining / new counts non-destructively', async () => {
    const rechecked = {
      ...APPLIED_CASE,
      revision: 5,
      recheck_summary: {
        target_source: 'revised',
        previous_finding_count: 2,
        resolved_count: 1,
        remaining_count: 1,
        new_count: 1,
        resolved_finding_ids: ['REV-001'],
        remaining_finding_ids: ['REV-002'],
        new_finding_ids: ['RCK-002'],
        excluded_llm_finding_count: 1,
        checked_at: '2026-12-16T00:02:00+00:00',
      },
      revised_recheck_findings: [
        { ...SAMPLE_CASE.findings[0], finding_id: 'RCK-001', title: '残存する旧表記' },
        { ...SAMPLE_CASE.findings[0], finding_id: 'RCK-002', severity: 'high', location: 'L2', title: '修正で生じた新規リスク' },
      ],
    }
    const templates: Record<string, string> = {
      'workbench.recheck.summary': 'resolved {resolved} / remaining {remaining} / new {new}',
      'workbench.recheck.excluded_llm': '{n} AI findings excluded',
    }
    const templatedT = (key: string) => templates[key] ?? key
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases') && init?.method !== 'POST') {
        return new Response(JSON.stringify({ cases: [CASE_LIST_ITEM] }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases/case-123') && !init?.method) {
        return new Response(JSON.stringify({ case: APPLIED_CASE }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/review') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: rechecked }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={templatedT} />)
    const recent = await screen.findByLabelText('workbench.recent.label')
    fireEvent.change(recent, { target: { value: 'case-123' } })
    await screen.findByText('+Microsoft Foundry を導入します。')

    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.recheck_revised' }))
    const banner = await screen.findByRole('group', { name: 'workbench.recheck.label' })
    expect(banner).toHaveTextContent('resolved 1 / remaining 1 / new 1')
    expect(banner).toHaveTextContent('1 AI findings excluded')
    const newFindings = within(banner).getByRole('list', { name: 'workbench.recheck.new_findings_label' })
    expect(newFindings).toHaveTextContent('修正で生じた新規リスク')
    expect(newFindings).not.toHaveTextContent('残存する旧表記')
    expect(screen.getByRole('status')).toHaveTextContent('resolved 1 / remaining 1 / new 1')

    expect(findJsonBody('/api/workbench/cases/case-123/review')).toMatchObject({
      expected_revision: 4,
      target_source: 'revised',
    })
    // 原文の差分・指摘カードはそのまま残る
    expect(screen.getByText('+Microsoft Foundry を導入します。')).toBeInTheDocument()
    expect(screen.getByText('REV-001')).toBeInTheDocument()
    expect(screen.queryByText('RCK-001')).not.toBeInTheDocument()
  })

  it('deletes the case and its stored original only after confirmation, then clears and reports the active case', async () => {
    const templates: Record<string, string> = {
      'workbench.delete.confirm': 'Delete {title} permanently?',
      'workbench.announce.case_deleted': 'Deleted {title}.',
      'workbench.announce.case_deleted_binary': 'Original removed.',
    }
    const templatedT = (key: string) => templates[key] ?? key
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    const onActiveCaseChange = vi.fn()
    const onOpenArchitecture = vi.fn()
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: PRESERVED_PPTX_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123') && init?.method === 'DELETE') {
        return new Response(
          JSON.stringify({
            deleted: true,
            case_id: 'case-123',
            binary_deleted: true,
            deleted_at: '2026-12-16T00:03:00+00:00',
          }),
          { status: 200 },
        )
      }
      return undefined
    })
    const deleteCalls = () => mockFetch.mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === 'DELETE')

    try {
      render(
        <ReviewWorkbench t={templatedT} onActiveCaseChange={onActiveCaseChange} onOpenArchitecture={onOpenArchitecture} />,
      )
      await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
      fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
      fireEvent.click(screen.getByText('workbench.action.run_review'))
      await screen.findByText('REV-001')
      await waitFor(() => expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-123' })))

      // 根拠ソース欄から構成図（今回の判定経路）を開ける
      fireEvent.click(screen.getByRole('button', { name: 'workbench.evidence.open_architecture' }))
      expect(onOpenArchitecture).toHaveBeenCalledTimes(1)

      const deleteButton = screen.getByRole('button', { name: 'workbench.action.delete_case' })
      fireEvent.click(deleteButton)
      expect(confirmSpy).toHaveBeenLastCalledWith('Delete 提案書ドラフト permanently?')
      expect(deleteCalls()).toHaveLength(0)
      expect(screen.getByText('REV-001')).toBeInTheDocument()

      fireEvent.click(deleteButton)
      await waitFor(() => expect(screen.queryByText('REV-001')).not.toBeInTheDocument())
      expect(deleteCalls()).toHaveLength(1)
      expect(String(deleteCalls()[0][0])).toMatch(/\/api\/workbench\/cases\/case-123$/)
      expect((deleteCalls()[0][1] as RequestInit).headers).toMatchObject({ Authorization: 'Bearer test-token' })
      expect(screen.getByRole('status')).toHaveTextContent('Deleted 提案書ドラフト. Original removed.')
      // 削除済み案件の原稿を画面に残さず、一覧も再取得する
      expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
      expect(screen.queryByRole('button', { name: 'workbench.action.delete_case' })).not.toBeInTheDocument()
      expect(onActiveCaseChange).toHaveBeenLastCalledWith(null)
      const deleteIndex = mockFetch.mock.calls.findIndex((c) => (c[1] as RequestInit | undefined)?.method === 'DELETE')
      expect(
        mockFetch.mock.calls
          .slice(deleteIndex + 1)
          .some((c) => String(c[0]).endsWith('/api/workbench/cases') && !(c[1] as RequestInit | undefined)?.method),
      ).toBe(true)
    } finally {
      confirmSpy.mockRestore()
    }
  })
})

const PACK_STUDIO_TITLE = 'Rule Pack Studio — 規程から5分で専用ルールパックを生成'
const SIGNED_IN_AUTH = { headers: { Authorization: 'Bearer test-token' }, status: 'ok' as const }

describe('ReviewWorkbench Phase 4 UI', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('mounts Pack Studio only while it is open from the toolbar (no hidden dialog, file input or pack fetch when closed)', async () => {
    mockWorkbenchApi(SAMPLE_DOMAINS, (url) =>
          url.endsWith('/api/workbench/pack-studio/packs')
            ? new Response(JSON.stringify({ packs: [] }), { status: 200 })
            : undefined,
    )
    const packListCalls = () =>
          mockFetch.mock.calls.filter((c) => String(c[0]).endsWith('/api/workbench/pack-studio/packs'))

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    expect(document.querySelector('dialog')).toBeNull()
    expect(document.querySelector('input[type="file"][hidden]')).toBeNull()
    expect(packListCalls()).toHaveLength(0)

    const opener = screen.getByRole('button', { name: 'workbench.action.pack_studio' })
    fireEvent.click(opener)
    const studio = screen.getByRole('dialog', { name: PACK_STUDIO_TITLE })
    expect(studio).toHaveAttribute('open')
    expect(await within(studio).findByText(/まだ保存済みのカスタム Pack はありません/)).toBeInTheDocument()
    expect(packListCalls()).toHaveLength(1)

    fireEvent.click(within(studio).getByRole('button', { name: 'Rule Pack Studio を閉じる' }))
    expect(document.querySelector('dialog')).toBeNull()
    expect(opener).toHaveFocus()
  })

  it('switches to the ビジュアル赤入れ tab and quick-accepts with exactly the drafted replacement', async () => {
    const labels: Record<string, string> = { 'workbench.tab.visual': 'ビジュアル赤入れ' }
    const templatedT = (key: string) => labels[key] ?? key
    const drafted = 'Microsoft Foundry（正式名称）'
    const acceptedCase = {
          ...SAMPLE_CASE,
          revision: 3,
          findings: [{ ...SAMPLE_CASE.findings[0], decision: 'accepted', custom_replacement: drafted }],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
          if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
            return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
          }
          if (url.includes('/findings/REV-001')) {
            return new Response(JSON.stringify({ case: acceptedCase }), { status: 200 })
          }
          return undefined
    })

    render(<ReviewWorkbench t={templatedT} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toBeInTheDocument())
    fireEvent.click(screen.getAllByText('workbench.action.load_sample')[0])
    fireEvent.click(screen.getByText('workbench.action.run_review'))
    await screen.findByText('REV-001')

    const visualTab = screen.getByRole('button', { name: 'ビジュアル赤入れ' })
    fireEvent.click(visualTab)
    expect(visualTab).toHaveAttribute('aria-pressed', 'true')
    const visual = screen.getByTestId('wb-visual-document')

    fireEvent.change(screen.getByLabelText('REV-001 replacement'), { target: { value: drafted } })
    fireEvent.click(within(visual).getByRole('button', { name: /Azure AI Foundry\s*REV-001/ }))
    const strip = within(visual).getByRole('group', { name: /REV-001/ })
    expect(strip).toHaveTextContent(`→ ${drafted}`)
    fireEvent.click(within(strip).getByRole('button', { name: '採用' }))

    await waitFor(() => expect(within(visual).getByText(drafted, { selector: 'ins' })).toBeInTheDocument())
    const patchCall = mockFetch.mock.calls.find((c) => String(c[0]).includes('/findings/REV-001'))
    expect(JSON.parse(String((patchCall?.[1] as RequestInit).body))).toMatchObject({
          decision: 'accepted',
          custom_replacement: drafted,
          delete_match: false,
          expected_revision: 2,
    })
    expect(within(visual).getByText('Azure AI Foundry', { selector: 'del' })).toBeInTheDocument()
  })

  it('marks a resumed case whose custom Pack was deleted as read-only instead of showing another Pack as active', async () => {
    const orphanCase = { ...SAMPLE_CASE, case_id: 'case-orphan', domain_id: 'custom-deleted-pack' }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
          if (url.endsWith('/api/workbench/cases') && !init?.method) {
            return new Response(
              JSON.stringify({
                cases: [{ ...CASE_LIST_ITEM, case_id: 'case-orphan', domain_id: 'custom-deleted-pack', title: '削除済み Pack の案件' }],
              }),
              { status: 200 },
            )
          }
          if (url.endsWith('/api/workbench/cases/case-orphan')) {
            return new Response(JSON.stringify({ case: orphanCase }), { status: 200 })
          }
          return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toHaveAttribute('aria-selected', 'true'))
    expect(screen.getByText('SE・営業 · v1.0.0')).toBeInTheDocument()

    fireEvent.change(await screen.findByLabelText('workbench.recent.label'), { target: { value: 'case-orphan' } })

    expect(await screen.findByText('カスタム Pack（削除済み・参照のみ）')).toBeInTheDocument()
    expect(screen.getByText('custom-deleted-pack')).toBeInTheDocument()
    expect(screen.queryAllByRole('tab', { selected: true })).toHaveLength(0)
    expect(screen.queryByText('SE・営業 · v1.0.0')).not.toBeInTheDocument()
    expect(screen.getByText('REV-001')).toBeInTheDocument()
  })

  it('reloads Domain Packs (including owner custom packs) when the user signs in', async () => {
    let signedIn = false
    const customPack = { ...makePack('custom-ad', '自社広告 Pack', '広告審査'), is_custom: true }
    vi.mocked(getDelegatedApiAuth).mockImplementation(async (options) => {
          if (options?.interactive) signedIn = true
          return signedIn ? SIGNED_IN_AUTH : { headers: {}, status: 'auth_required' }
    })
    mockWorkbenchApi(SAMPLE_DOMAINS, (url) =>
          url.endsWith('/api/domains') && signedIn
            ? new Response(JSON.stringify({ ...SAMPLE_DOMAINS, domains: [...SAMPLE_DOMAINS.domains, customPack] }), {
                status: 200,
              })
            : undefined,
    )

    try {
          render(<ReviewWorkbench t={t} />)
          const signIn = await screen.findByRole('button', { name: 'workbench.auth.sign_in' })
          expect(screen.queryByRole('tab', { name: /自社広告 Pack/ })).not.toBeInTheDocument()

          fireEvent.click(signIn)
          expect(await screen.findByRole('tab', { name: /自社広告 Pack/ })).toBeInTheDocument()
          expect(screen.queryByRole('button', { name: 'workbench.auth.sign_in' })).not.toBeInTheDocument()
          // 既存の選択は維持し、サインインで別の Pack へ勝手に切り替えない
          expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toHaveAttribute('aria-selected', 'true')
    } finally {
          vi.mocked(getDelegatedApiAuth).mockImplementation(async () => SIGNED_IN_AUTH)
    }
  })
})
