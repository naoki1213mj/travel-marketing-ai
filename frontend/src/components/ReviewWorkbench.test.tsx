import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getDelegatedApiAuth } from '../lib/api-auth'
import type { PackStudioDraft } from '../lib/workbench-client'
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
  default_domain_id: 'real_estate',
  domains: [
    { ...SAMPLE_DOMAINS.domains[0], pack_tier: 'template' },
    { ...SAMPLE_DOMAINS.domains[1], pack_tier: 'template' },
    { ...makePack('manufacturing', '製造・品質文書', '品質保証'), pack_tier: 'template' },
    { ...makePack('travel', '旅行・観光販促', '旅行マーケ'), pack_tier: 'template' },
    { ...makePack('insurance_fin', '保険・金融募集', '募集文書審査'), pack_tier: 'template' },
    { ...makePack('real_estate', '不動産広告', '不動産広告審査'), pack_tier: 'primary' },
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

// 日常ビュー（Pack 選択 <select>）と管理・提案ビュー（業種タブ）のどちらでも Pack 一覧の読込完了を待てる
const waitForPacks = () => waitFor(() => expect(screen.getAllByText('社内提案レビュー').length).toBeGreaterThan(0))
const loadSample = () => fireEvent.click(screen.getByRole('button', { name: 'workbench.intake.try_sample' }))
const openMoreExports = () => fireEvent.click(screen.getByRole('button', { name: /その他の形式/ }))
const docTabButton = (tab: 'visual' | 'original' | 'revised' | 'diff') =>
  screen.getByRole('button', { name: `workbench.tab.${tab}` })
const openCaseMenu = () => fireEvent.click(screen.getByRole('button', { name: 'その他の操作' }))
const findingCard = (findingId: string) => document.getElementById(`wb-finding-${findingId}`) as HTMLElement
// 赤入れビュー（既定）にも指摘 ID のマーカーが出るため、ID の検索は指摘カードの中に限定する
const findingIdQuery = (findingId: string) => ({ selector: `#wb-finding-${findingId} *` })
const findFindingId = (findingId: string) => screen.findByText(findingId, findingIdQuery(findingId))
const getFindingId = (findingId: string) => screen.getByText(findingId, findingIdQuery(findingId))
const queryFindingId = (findingId: string) => screen.queryByText(findingId, findingIdQuery(findingId))
const openFindingEditor = (findingId: string) =>
  fireEvent.click(within(findingCard(findingId)).getByRole('button', { name: '編集して採用' }))

describe('ReviewWorkbench', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('loads packs, runs the 1-click sample review, accepts a finding, applies it, and downloads the Excel response sheet with auth', async () => {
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

    await waitForPacks()

    // 「サンプルで体験」1 クリックで取り込みから審査まで進む
    loadSample()

    await waitFor(() => {
      expect(getFindingId('REV-001')).toBeInTheDocument()
    })

    // 1件採用 -> 採用した修正を反映
    fireEvent.click(screen.getByText('workbench.decision.accept'))
    await waitFor(() => {
      expect(screen.getByText('workbench.action.apply_accepted'.replace('{n}', '1'))).not.toBeDisabled()
    })

    fireEvent.click(screen.getByText('workbench.action.apply_accepted'.replace('{n}', '1')))
    await waitFor(() => {
      expect(screen.getByText('+Microsoft Foundry を導入します。')).toBeInTheDocument()
    })

    // 認証付き fetch で Excel 指摘対応表（主出力）のダウンロードが実行されること
    fireEvent.click(screen.getByRole('button', { name: 'workbench.export.xlsx_button' }))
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

    render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    loadSample()
    await waitFor(() => expect(getFindingId('REV-002')).toBeInTheDocument())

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

    const { container } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    fireEvent.change(screen.getByLabelText('workbench.document.label'), {
      target: { value: 'Azure AI Foundry を導入します。\n変更禁止の契約条件。' },
    })
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.custom_reg/ }))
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

    // 置換案を手動編集すると自動一括採用ボタンの対象から外れること（入力欄は「編集して採用」で開く）
    openFindingEditor('REV-001')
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

    render(<ReviewWorkbench t={t} presenterMode />)
    await waitFor(() => expect(screen.getAllByRole('tab')).toHaveLength(6))

    // 重点パック（不動産）を先頭に置き、業種テンプレートとは見出しで区別する
    const tabs = screen.getAllByRole('tab')
    expect(tabs[0]).toHaveAccessibleName('不動産広告')
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(tabs[0]).toHaveAttribute('data-pack-tier', 'primary')
    expect(tabs[0]).toHaveAccessibleDescription('workbench.domains.group.primary')
    expect(tabs.slice(1).map((tab) => tab.getAttribute('data-pack-tier'))).toEqual(Array(5).fill('template'))
    expect(tabs[1]).toHaveAccessibleDescription('workbench.domains.group.template')

    for (const pack of PHASE3_DOMAINS.domains) {
      const tab = screen.getByRole('tab', { name: pack.short_name })
      fireEvent.click(tab)
      expect(tab).toHaveAttribute('aria-selected', 'true')
      expect(screen.getAllByRole('tab', { selected: true })).toHaveLength(1)
      expect(screen.getByText(`${pack.audience} · v${pack.version}`)).toBeInTheDocument()
      expect(screen.getByText(pack.description)).toBeInTheDocument()
    }

    // 最後に選んだ Pack (real_estate) で審査が送信されること
    loadSample()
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
      await waitForPacks()

      loadSample()
      await findFindingId('REV-001')

      // 主出力は Word（変更履歴付き）と Excel 指摘対応表の 2 本。書式維持のクリーン原本は「その他の形式」の中
      expect(screen.getByRole('button', { name: 'workbench.export.redline_button' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'workbench.export.xlsx_button' })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Preserve format (.PPTX)' })).not.toBeInTheDocument()
      openMoreExports()
      const originalButton = screen.getByRole('button', { name: 'Preserve format (.PPTX)' })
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
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    openMoreExports()
    const noteToggle = screen.getByRole('button', { name: /workbench\.export\.original_unavailable/ })
    expect(screen.queryByRole('button', { name: /workbench\.export\.original_button/ })).not.toBeInTheDocument()
    expect(noteToggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(noteToggle)
    expect(noteToggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(note)).toBeInTheDocument()
  })

  it('never offers a Web IQ toggle or cross-border notice, even in admin mode, and always sends enable_web_iq=false', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    expect(screen.queryByRole('button', { name: /workbench\.action\.web_iq_toggle/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.foundry_settings/ }))
    expect(screen.getByText('workbench.foundry.title')).toBeInTheDocument()
    expect(screen.queryByText('workbench.foundry.webiq_label')).not.toBeInTheDocument()
    expect(screen.queryByText('workbench.webiq.notice')).not.toBeInTheDocument()
    expect(screen.queryByRole('switch', { name: /webiq/i })).not.toBeInTheDocument()

    loadSample()
    await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())
    const body = findJsonBody('/api/workbench/cases')
    expect(body?.enable_web_iq).toBe(false)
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

    const { container } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    expect(screen.queryByRole('combobox', { name: 'workbench.model.select_label' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ }))

    const modelSelect = screen.getByRole('combobox', { name: 'workbench.model.select_label' })
    expect(modelSelect).toHaveValue('gpt-5-4-mini')
    expect(within(modelSelect).getAllByRole('option')).toHaveLength(4)
    expect(
      screen.getByRole('option', { name: 'Microsoft-Decision-1.1 · workbench.model.role.decision_specialist' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('option', { name: 'gpt-5-4-mini · workbench.model.role.standard (workbench.model.default_suffix)' }),
    ).toBeInTheDocument()

    fireEvent.change(modelSelect, { target: { value: 'Microsoft-Decision-1.1' } })
    loadSample()

    await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())
    const body = findJsonBody('/api/workbench/cases')
    expect(body?.review_model).toBe('Microsoft-Decision-1.1')
    expect(body?.enable_llm_review).toBe(true)
    expect(body?.enable_web_iq).toBe(false)

    // ファイル取込経路でも同じモデル選択が FormData に載り、Web IQ は常に OFF で送ること
    await waitFor(() => expect(getFindingId('REV-001')).toBeInTheDocument())
    const docInput = container.querySelector('input[type="file"].hidden') as HTMLInputElement
    fireEvent.change(docInput, { target: { files: [new File(['原稿'], 'draft.docx')] } })

    await waitFor(() => {
      const uploadCall = mockFetch.mock.calls.find((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))
      expect(uploadCall).toBeTruthy()
      const fd = (uploadCall?.[1] as RequestInit)?.body as FormData
      expect(fd.get('review_model')).toBe('Microsoft-Decision-1.1')
      expect(fd.get('enable_web_iq')).toBe('false')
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

  it('re-runs review on the same case (B4) so the preserved Office binary survives model changes', async () => {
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

    const { container } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    const docInput = container.querySelector('input[type="file"].hidden') as HTMLInputElement
    fireEvent.change(docInput, { target: { files: [new File(['pptx-bytes'], 'deck.pptx')] } })
    await findFindingId('REV-001')
    // 取込直後は赤入れビューを開く
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ }))
    fireEvent.change(screen.getByRole('combobox', { name: 'workbench.model.select_label' }), {
      target: { value: 'gpt-5.4' },
    })

    // 案件表示中の主ボタンは新規作成ではなく再審査
    expect(screen.queryByText('workbench.action.run_review')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.rerun_review/ }))
    await findFindingId('REV-009')
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')

    expect(findJsonBody('/api/workbench/cases/case-123/review')).toEqual({
      expected_revision: 2,
      enable_llm_review: true,
      enable_web_iq: false,
      review_model: 'gpt-5.4',
    })
    const createCalls = mockFetch.mock.calls.filter(
      (c) => String(c[0]).endsWith('/api/workbench/cases') && (c[1] as RequestInit | undefined)?.method === 'POST',
    )
    expect(createCalls).toHaveLength(0)
    expect(mockFetch.mock.calls.filter((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))).toHaveLength(1)
    openMoreExports()
    expect(screen.getByRole('button', { name: /workbench\.export\.original_button/ })).toBeInTheDocument()
    openMoreExports()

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
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')

      openMoreExports()
      fireEvent.click(screen.getByRole('button', { name: /workbench\.export\.original_button/ }))
      expect(await screen.findByRole('group', { name: 'workbench.export.summary_label' })).toBeInTheDocument()
      const originalCall = mockFetch.mock.calls.find((c) => String(c[0]).includes('/export?format=original'))
      expect(String(originalCall?.[0])).toContain('expected_revision=2')

      // 採否の更新中は全出力ボタンを無効化（「その他の形式」の中の監査用出力も含む）
      fireEvent.click(screen.getByText('workbench.decision.accept'))
      await waitFor(() => expect(mockFetch.mock.calls.some((c) => String(c[0]).includes('/findings/REV-001'))).toBe(true))
      openMoreExports()
      expect(screen.getByRole('button', { name: 'workbench.export.xlsx_button' })).toBeDisabled()
      expect(screen.getByRole('button', { name: /Markdown/ })).toBeDisabled()
      expect(screen.getByRole('button', { name: /workbench\.export\.original_button/ })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'workbench.export.redline_button' })).toBeDisabled()

      // リビジョンが進んだら旧リビジョンの書式維持サマリは表示しない
      releasePatch()
      await waitFor(() => expect(screen.getByRole('button', { name: 'workbench.export.xlsx_button' })).not.toBeDisabled())
      expect(screen.queryByRole('group', { name: 'workbench.export.summary_label' })).not.toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: 'workbench.export.xlsx_button' }))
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
    await waitForPacks()
    loadSample()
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
    await waitForPacks()
    loadSample()

    const sources = await screen.findByRole('list', { name: 'workbench.evidence.sources_label' })
    const webItem = within(sources).getByText('景表法 改正動向').closest('li') as HTMLElement
    expect(webItem).toHaveTextContent('workbench.evidence.web_iq_grounded')
    expect(webItem).not.toHaveTextContent('workbench.evidence.grounded')
    expect(webItem).toHaveTextContent('workbench.evidence.reference_only')
    const foundryItem = within(sources).getByText('社内規程 KB').closest('li') as HTMLElement
    expect(foundryItem).toHaveTextContent('workbench.evidence.grounded')
    expect(foundryItem).toHaveTextContent('workbench.evidence.used_in_verdict')

    const card = getFindingId('REV-001').closest('article') as HTMLElement
    expect(card).toHaveTextContent('workbench.evidence.web_iq_grounded')
  })

  it('renders the e-Gov official statute block with enforcement date, collapsed article text, and only safe e-Gov links', async () => {
    const statute = {
      law_id: '412AC0000000061',
      law_title: '消費者契約法',
      law_num: '平成十二年法律第六十一号',
      article_label: '第八条',
      enforcement_date: '2025-06-01',
      excerpt: '次に掲げる消費者契約の条項は、無効とする。',
      egov_url: 'https://laws.e-gov.go.jp/law/412AC0000000061',
      verification_status: 'article_verified',
      article_verified: true,
      source: 'egov_api_v2',
    }
    const statuteCase = {
      ...SAMPLE_CASE,
      evidence_sources: [
        ...SAMPLE_CASE.evidence_sources,
        { source: 'egov_law', state: 'grounded', title: '消費者契約法 第八条', excerpt: '', used_in_verdict: true },
      ],
      findings: [
        { ...SAMPLE_CASE.findings[0], statutory_reference: statute },
        {
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-002',
          line_number: 2,
          location: 'L2',
          statutory_reference: { ...statute, law_title: '個人情報の保護に関する法律', egov_url: 'javascript:alert(1)' },
        },
        {
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-003',
          line_number: 2,
          location: 'L2',
          statutory_reference: {
            ...statute,
            law_title: '特定商取引に関する法律',
            egov_url: 'https://laws.e-gov.go.jp.evil.example/law/1',
          },
        },
      ],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: statuteCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()

    const sources = await screen.findByRole('list', { name: 'workbench.evidence.sources_label' })
    const egovItem = within(sources).getByText('消費者契約法 第八条').closest('li') as HTMLElement
    expect(egovItem).toHaveTextContent('e-Gov 公式法令')
    expect(egovItem).toHaveTextContent('照合済')
    expect(egovItem).not.toHaveTextContent('施行時点確認済')
    expect(egovItem).not.toHaveTextContent('指定条文未確認')

    const card = document.getElementById('wb-finding-REV-001') as HTMLElement
    const block = within(card).getByRole('group', { name: 'e-Gov 法令 API v2 照合' })
    expect(block).toHaveAttribute('data-verification-status', 'article_verified')
    expect(block).toHaveTextContent('e-Gov 公式法令')
    expect(block).toHaveTextContent('条文確認済')
    expect(block).toHaveTextContent('消費者契約法（平成十二年法律第六十一号）')
    expect(block).toHaveTextContent('第八条')
    expect(block).toHaveTextContent('施行日: 2025-06-01')
    expect(block).not.toHaveTextContent('指定条文未確認')

    const details = block.querySelector('details') as HTMLDetailsElement
    expect(details).not.toHaveAttribute('open')
    fireEvent.click(within(block).getByText('公式条文（本則）を表示'))
    // 条文ブロック内のクリックはカード選択に伝播しない
    expect(card).not.toHaveAttribute('aria-current')
    expect(within(block).getByText('次に掲げる消費者契約の条項は、無効とする。').closest('blockquote')).toBeInTheDocument()
    const link = within(block).getByRole('link', { name: 'e-Gov 法令検索で全文を確認 ↗' })
    expect(link).toHaveAttribute('href', 'https://laws.e-gov.go.jp/law/412AC0000000061')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')

    for (const unsafeId of ['REV-002', 'REV-003']) {
      const unsafeCard = document.getElementById(`wb-finding-${unsafeId}`) as HTMLElement
      const unsafeBlock = within(unsafeCard).getByRole('group', { name: 'e-Gov 法令 API v2 照合' })
      expect(unsafeBlock).toHaveTextContent('施行日: 2025-06-01')
      expect(unsafeBlock.querySelector('a')).toBeNull()
      expect(within(unsafeBlock).queryByRole('link')).not.toBeInTheDocument()
    }
  })

  it('never claims an unverified article or a missing enforcement date as confirmed', async () => {
    const base = {
      law_id: '412AC0000000061',
      law_title: '消費者契約法',
      law_num: '平成十二年法律第六十一号',
      egov_url: 'https://laws.e-gov.go.jp/law/412AC0000000061',
      source: 'egov_api_v2',
    }
    const statuteCase = {
      ...SAMPLE_CASE,
      evidence_sources: [
        ...SAMPLE_CASE.evidence_sources,
        { source: 'egov_law', state: 'grounded', title: 'e-Gov 照合', excerpt: '', used_in_verdict: false },
      ],
      findings: [
        {
          ...SAMPLE_CASE.findings[0],
          statutory_reference: {
            ...base,
            article_label: '第十条',
            enforcement_date: '',
            excerpt: '消費者の利益を一方的に害する条項は、無効とする。',
            verification_status: 'article_verified',
            article_verified: true,
          },
        },
        {
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-002',
          line_number: 2,
          location: 'L2',
          statutory_reference: {
            ...base,
            article_label: '第九十九条',
            enforcement_date: '2025-06-01',
            excerpt: '',
            verification_status: 'article_not_found',
            article_verified: false,
          },
        },
        {
          // verification_status を持たない旧ペイロード: 条番号に「未確認」注記と説明文の excerpt が入る
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-003',
          line_number: 2,
          location: 'L2',
          statutory_reference: {
            ...base,
            article_label: '第八条（現行本則で未確認）',
            enforcement_date: '2025-06-01',
            excerpt: '引用された第八条を e-Gov の現行本則で確認できませんでした。',
          },
        },
        {
          ...SAMPLE_CASE.findings[0],
          finding_id: 'REV-004',
          line_number: 2,
          location: 'L2',
          statutory_reference: {
            ...base,
            article_label: '',
            enforcement_date: '2025-06-01',
            excerpt: '消費者契約法。条番号の引用がないため法令全体を参照しています。',
          },
        },
      ],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: statuteCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()

    const sources = await screen.findByRole('list', { name: 'workbench.evidence.sources_label' })
    const egovItem = within(sources).getByText('e-Gov 照合').closest('li') as HTMLElement
    expect(egovItem).toHaveTextContent('照合済')
    expect(egovItem).toHaveTextContent('指定条文未確認 2')
    expect(egovItem).not.toHaveTextContent('施行時点確認済')

    const blockOf = (id: string) =>
      within(document.getElementById(`wb-finding-${id}`) as HTMLElement).getByRole('group', {
        name: 'e-Gov 法令 API v2 照合',
      })

    const verified = blockOf('REV-001')
    expect(verified).toHaveAttribute('data-verification-status', 'article_verified')
    expect(verified).toHaveTextContent('条文確認済')
    expect(verified).toHaveTextContent('施行日情報なし')
    expect(verified).not.toHaveTextContent('施行日:')

    for (const [id, label] of [
      ['REV-002', '第九十九条'],
      ['REV-003', '第八条'],
    ] as const) {
      const block = blockOf(id)
      expect(block).toHaveAttribute('data-verification-status', 'article_not_found')
      expect(block.className).toContain('amber')
      expect(block).toHaveTextContent('指定条文未確認')
      expect(block).toHaveTextContent(
        `「${label}」の本則条文は e-Gov API で確認できませんでした。公式法令ページで該当条文と最新の改正状況をご確認ください。`,
      )
      expect(block).not.toHaveTextContent('条文確認済')
      expect(block).not.toHaveTextContent('施行日')
      expect(block).not.toHaveTextContent('（現行本則で未確認）')
      expect(block.querySelector('details')).toBeNull()
      expect(block.querySelector('blockquote')).toBeNull()
      expect(within(block).getByRole('link', { name: 'e-Gov 法令検索で該当条文を確認 ↗' })).toHaveAttribute(
        'href',
        'https://laws.e-gov.go.jp/law/412AC0000000061',
      )
    }

    const lawOnly = blockOf('REV-004')
    expect(lawOnly).toHaveAttribute('data-verification-status', 'law_only')
    expect(lawOnly).toHaveTextContent('法令情報のみ（条文指定なし）')
    expect(lawOnly).toHaveTextContent('施行日: 2025-06-01')
    expect(lawOnly).not.toHaveTextContent('条文確認済')
    expect(lawOnly.querySelector('details')).toBeNull()
    expect(within(lawOnly).getByRole('link', { name: 'e-Gov 法令検索で法令ページを確認 ↗' })).toHaveAttribute(
      'href',
      'https://laws.e-gov.go.jp/law/412AC0000000061',
    )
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
      await waitForPacks()
      loadSample()
      await findFindingId('REV-002')
      // 審査直後は赤入れビュー。行番号ジャンプは原稿タブ（副次表示）で行う
      expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')
      fireEvent.click(docTabButton('original'))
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
      // 入力欄は「編集して採用」で開き、入力中の j/k は指摘移動に使わない
      expect(screen.queryByLabelText('REV-002 comment')).not.toBeInTheDocument()
      openFindingEditor('REV-002')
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
    await waitForPacks()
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
    await findFindingId('REV-001')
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
      await waitForPacks()
      loadSample()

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
    await waitForPacks()
    loadSample()

    const strip = await screen.findByRole('group', { name: 'workbench.coverage.label' })
    expect(strip).toHaveTextContent('21/24 pages read')
    expect(strip).toHaveTextContent('3 image-only pages skipped')
    // 手動確認の件数は折りたたみ中も要約行のピルで必ず見える（内訳は詳細に移して重複表示しない）
    expect(within(strip).getByRole('button', { name: '手動確認 2 件' })).toBeInTheDocument()
    expect(strip).not.toHaveTextContent('auto 3 / manual 2')
    expect(within(strip).queryByText(exclusion)).not.toBeInTheDocument()
    // 修正版がまだないため 2 稿目の再チェックは出さない
    expect(screen.queryByRole('button', { name: 'workbench.action.recheck_revised' })).not.toBeInTheDocument()

    const toggle = within(strip).getByRole('button', { name: 'workbench.coverage.details' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(within(strip).getByText(exclusion)).toBeInTheDocument()
    expect(within(strip).getByText('PDF 原本への直接書き戻しは非対応です')).toBeInTheDocument()
    expect(strip).toHaveTextContent('auto 3 / manual 2')

    const checklist = within(strip).getByRole('list', { name: 'Manual checklist (2)' })
    const items = within(checklist).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent(manualRules[0])
    expect(items[1]).toHaveTextContent(manualRules[1])
    // 手動確認の条文は指摘一覧に混ぜない
    expect(document.querySelectorAll('[id^="wb-finding-"]')).toHaveLength(1)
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
    // 反映済み案件では独自規程の切替が主操作から外れるため、開いていたドロワーを残さない
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.custom_reg' }))
    expect(screen.getByLabelText('workbench.custom_reg.label')).toBeInTheDocument()
    fireEvent.change(recent, { target: { value: 'case-123' } })
    await screen.findByText('+Microsoft Foundry を導入します。')
    expect(screen.queryByLabelText('workbench.custom_reg.label')).not.toBeInTheDocument()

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
    expect(getFindingId('REV-001')).toBeInTheDocument()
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
        <ReviewWorkbench
          t={templatedT}
          presenterMode
          onActiveCaseChange={onActiveCaseChange}
          onOpenArchitecture={onOpenArchitecture}
        />,
      )
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')
      await waitFor(() => expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-123' })))

      // 根拠ソース欄から構成図（今回の判定経路）を開ける（管理・提案モードのみ）
      fireEvent.click(screen.getByRole('button', { name: 'workbench.evidence.open_architecture' }))
      expect(onOpenArchitecture).toHaveBeenCalledTimes(1)

      // 破壊的な削除は「新規案件」の隣ではなく「⋯」メニューの中にある
      expect(screen.queryByRole('button', { name: 'workbench.action.delete_case' })).not.toBeInTheDocument()
      openCaseMenu()
      fireEvent.click(screen.getByRole('button', { name: 'workbench.action.delete_case' }))
      expect(confirmSpy).toHaveBeenLastCalledWith('Delete 提案書ドラフト permanently?')
      expect(deleteCalls()).toHaveLength(0)
      expect(getFindingId('REV-001')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'その他の操作' })).toHaveFocus()

      openCaseMenu()
      fireEvent.click(screen.getByRole('button', { name: 'workbench.action.delete_case' }))
      await waitFor(() => expect(queryFindingId('REV-001')).not.toBeInTheDocument())
      expect(deleteCalls()).toHaveLength(1)
      expect(String(deleteCalls()[0][0])).toMatch(/\/api\/workbench\/cases\/case-123$/)
      expect((deleteCalls()[0][1] as RequestInit).headers).toMatchObject({ Authorization: 'Bearer test-token' })
      expect(screen.getByRole('status')).toHaveTextContent('Deleted 提案書ドラフト. Original removed.')
      // 読み上げ専用の領域だけでなく、晴眼の利用者にも見える削除の受領バナーを出す（閉じられる）
      const visibleReceipts = screen
        .getAllByText('Deleted 提案書ドラフト. Original removed.')
        .filter((el) => !el.closest('.visually-hidden'))
      expect(visibleReceipts).toHaveLength(1)
      fireEvent.click(screen.getByRole('button', { name: 'お知らせを閉じる' }))
      expect(
        screen
          .queryAllByText('Deleted 提案書ドラフト. Original removed.')
          .filter((el) => !el.closest('.visually-hidden')),
      ).toHaveLength(0)
      // 削除済み案件の原稿を画面に残さず、一覧も再取得する
      expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
      expect(screen.queryByRole('button', { name: 'workbench.action.delete_case' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'その他の操作' })).not.toBeInTheDocument()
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
const PACK_STUDIO_DRAFT: PackStudioDraft = {
  id: 'custom-ad-policy',
  version: '1.0.0',
  name: '広告審査 Pack',
  short_name: '広告審査 Pack',
  audience: 'マーケ部',
  description: '社内広告規程から生成',
  accent_color: '#6d28d9',
  regulations_summary: '広告表現の社内規程',
  base_domain_id: null,
  rules: [
    {
      rule_id: 'PS-NG-001',
      category: '禁止表現',
      severity: 'high',
      title: '禁止表現「業界No.1」の使用',
      pattern: '業界No\\.1',
      issue_template: '社内規程で禁止されている表現「{match}」が含まれています。',
      citation: '第3条 広告では「業界No.1」を使用してはならない。',
      suggested_replacement: null,
      suggested_guidance: '当該表現を削除してください。',
      requires_evidence: true,
      source_clause: '第3条 広告では「業界No.1」を使用してはならない。',
      extraction_method: 'deterministic',
      enabled: true,
    },
  ],
  required_items: [],
  unextracted_clauses: [],
  sample_title: 'サンプル原稿',
  sample_document: '当社は業界No.1の品質です。',
  sample_custom_regulation: '',
  sample_change_scenario: '',
  ai_used: false,
  ai_model: '',
  ai_note: '',
}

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

    render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()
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

  it('opens the ビジュアル赤入れ view by default after review and quick-accepts with exactly the drafted replacement', async () => {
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
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const visualTab = screen.getByRole('button', { name: 'ビジュアル赤入れ' })
    expect(visualTab).toHaveAttribute('aria-pressed', 'true')
    const visual = screen.getByTestId('wb-visual-document')

    openFindingEditor('REV-001')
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

    render(<ReviewWorkbench t={t} presenterMode />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '社内提案レビュー' })).toHaveAttribute('aria-selected', 'true'))
    expect(screen.getByText('SE・営業 · v1.0.0')).toBeInTheDocument()

    fireEvent.change(await screen.findByLabelText('workbench.recent.label'), { target: { value: 'case-orphan' } })

    expect(await screen.findByText('カスタム基準（削除済み・参照のみ）')).toBeInTheDocument()
    expect(screen.getByText('custom-deleted-pack')).toBeInTheDocument()
    expect(screen.queryAllByRole('tab', { selected: true })).toHaveLength(0)
    expect(screen.queryByText('SE・営業 · v1.0.0')).not.toBeInTheDocument()
    expect(getFindingId('REV-001')).toBeInTheDocument()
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
          expect(screen.queryByRole('option', { name: /自社広告 Pack/ })).not.toBeInTheDocument()
          // 未サインインでも常設の赤い警告バーは出さず、控えめなサインイン導線だけを出す
          expect(screen.queryByRole('alert')).not.toBeInTheDocument()

          fireEvent.click(signIn)
          const customOption = await screen.findByRole('option', { name: '自社広告 Pack' })
          expect(customOption.closest('optgroup')).toHaveAttribute('label', 'workbench.domains.group.custom')
          expect(screen.queryByRole('button', { name: 'workbench.auth.sign_in' })).not.toBeInTheDocument()
          // 既存の選択は維持し、サインインで別の Pack へ勝手に切り替えない
          expect(screen.getByRole('combobox', { name: 'workbench.domains.label' })).toHaveValue('proposal_review')
    } finally {
          vi.mocked(getDelegatedApiAuth).mockImplementation(async () => SIGNED_IN_AUTH)
    }
  })
})

const createCaseCalls = () =>
  mockFetch.mock.calls.filter(
    (c) => String(c[0]).endsWith('/api/workbench/cases') && (c[1] as RequestInit | undefined)?.method === 'POST',
  )

describe('ReviewWorkbench Phase 5 daily view / presenter mode', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('keeps the daily view to the core review flow while never hiding coverage and manual-check warnings', async () => {
    const coveredCase = {
      ...SAMPLE_CASE,
      domain_id: 'travel',
      source_filename: 'brochure.pdf',
      unverified_custom_rules: ['第12条 申込金の返金条件を明示すること', '第48条 写真はイメージである旨を併記すること'],
      coverage: {
        source_format: 'pdf',
        source_size_bytes: 20480,
        total_chars: 1200,
        total_lines: 80,
        unit_label: 'ページ',
        total_units: 24,
        extracted_units: 20,
        empty_or_image_only_units: 4,
        preserved_original_available: false,
        preserved_original_reason: '',
        custom_rule_total: 5,
        custom_rule_auto_evaluated: 3,
        custom_rule_manual_count: 2,
        exclusions: [],
      },
    }
    const templates: Record<string, string> = {
      'workbench.coverage.image_only': '画像のみ {n} {unit}対象外',
      'workbench.coverage.unit.pdf': 'ページ',
      'workbench.coverage.manual_title': '手動確認チェックリスト（{n} 条）',
    }
    const templatedT = (key: string) => templates[key] ?? key
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: coveredCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={templatedT} onOpenArchitecture={vi.fn()} />)
    await waitForPacks()

    // 管理・提案ツールと常設の赤いサインイン警告は日常ビューに出さない
    expect(screen.queryAllByRole('tab')).toHaveLength(0)
    for (const name of [
      'workbench.action.pack_studio',
      'workbench.action.benchmark',
      'workbench.action.roi',
      'workbench.action.llm_toggle',
      'workbench.action.web_iq_toggle',
      '3分デモ台本・URL',
      'Azure 構成図',
      '管理・提案ツール',
    ]) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByRole('combobox', { name: 'workbench.model.select_label' })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'workbench.auth.sign_in' })).not.toBeInTheDocument()

    // Pack は 1 行ヘッダーのコンパクトな選択で切り替える（既定は重点パックの不動産）
    const packSelect = screen.getByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    expect(within(packSelect).getAllByRole('option')).toHaveLength(6)
    fireEvent.change(packSelect, { target: { value: 'travel' } })
    expect(packSelect).toHaveValue('travel')

    // 原稿が空の間はドロップ欄が取込を担うため、ヘッダーにファイル取込を重複させない
    expect(screen.queryByRole('button', { name: 'workbench.action.upload_file' })).not.toBeInTheDocument()
    const docField = screen.getByLabelText('workbench.document.label')
    fireEvent.change(docField, { target: { value: '手入力の原稿' } })
    expect(screen.getByRole('button', { name: 'workbench.action.upload_file' })).toBeInTheDocument()
    fireEvent.change(docField, { target: { value: '' } })
    loadSample()
    await findFindingId('REV-001')
    expect(findJsonBody('/api/workbench/cases')?.domain_id).toBe('travel')

    // 審査後の主操作は再審査。削除は「新規案件」の隣に置かない
    expect(screen.getByRole('button', { name: 'workbench.action.rerun_review' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'workbench.action.new_case' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'workbench.action.delete_case' })).not.toBeInTheDocument()

    // 要約 1 行でも、審査対象外ページと手動確認の件数は折りたたまずに見せ、押すとチェックリストを開く
    const coverageGroup = screen.getByRole('group', { name: 'workbench.coverage.label' })
    const imageOnlyPill = within(coverageGroup).getByRole('button', { name: '画像のみ 4 ページ対象外' })
    const manualPill = within(coverageGroup).getByRole('button', { name: '手動確認 2 件' })
    expect(within(coverageGroup).queryByRole('list', { name: '手動確認チェックリスト（2 条）' })).not.toBeInTheDocument()
    fireEvent.click(manualPill)
    expect(within(coverageGroup).getAllByRole('listitem')).toHaveLength(2)
    expect(within(coverageGroup).getByRole('list', { name: '手動確認チェックリスト（2 条）' })).toBeInTheDocument()
    expect(imageOnlyPill).toHaveAttribute('aria-expanded', 'true')

    // 指摘カードは日本語の重要度・修正案のプレビューを示し、入力欄は「編集して採用」で開く
    const card = findingCard('REV-001')
    expect(within(card).getByText('注意')).toBeInTheDocument()
    expect(card).not.toHaveTextContent('MEDIUM')
    expect(within(card).getByText('REV-001')).toBeInTheDocument()
    expect(card).toHaveTextContent('→ Microsoft Foundry')
    expect(within(card).queryByLabelText('REV-001 replacement')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'workbench.evidence.open_architecture' })).not.toBeInTheDocument()
    const editToggle = within(card).getByRole('button', { name: '編集して採用' })
    expect(editToggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(editToggle)
    expect(editToggle).toHaveAttribute('aria-expanded', 'true')
    expect(within(card).getByLabelText('REV-001 replacement')).toHaveValue('Microsoft Foundry')

    // 主出力は Word（変更履歴付き）と Excel 指摘対応表の 2 本だけを常時表示し、
    // 審査記録・PPTX・Markdown は「その他の形式」にまとめる（Esc・外側クリックで閉じる）
    const exportGroup = screen.getByRole('group', { name: 'workbench.export.group_label' })
    expect(
      within(exportGroup)
        .getAllByRole('button')
        .map((button) => button.textContent?.trim()),
    ).toEqual(['workbench.export.redline_button', 'workbench.export.xlsx_button', 'その他の形式'])
    expect(screen.queryByRole('button', { name: 'Word 審査記録' })).not.toBeInTheDocument()
    const moreTrigger = screen.getByRole('button', { name: /その他の形式/ })
    fireEvent.click(moreTrigger)
    expect(moreTrigger).toHaveAttribute('aria-expanded', 'true')
    for (const name of ['Word 審査記録', '報告 PPTX', 'Markdown']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument()
    }
    expect(screen.queryByRole('button', { name: 'Excel 指摘対応表' })).not.toBeInTheDocument()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('button', { name: 'Word 審査記録' })).not.toBeInTheDocument()
    expect(moreTrigger).toHaveFocus()
    fireEvent.click(moreTrigger)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('button', { name: 'Word 審査記録' })).not.toBeInTheDocument()
  })

  it('reveals every sales / SE tool in admin mode, starts an industry demo from the 3-minute guide, and closes admin drawers when leaving it', async () => {
    const onOpenArchitecture = vi.fn()
    mockWorkbenchApi(PHASE3_DOMAINS)

    const { rerender } = render(<ReviewWorkbench t={t} presenterMode onOpenArchitecture={onOpenArchitecture} />)
    await waitFor(() => expect(screen.getAllByRole('tab')).toHaveLength(6))

    const toolsToggle = screen.getByRole('button', { name: '管理・提案ツール' })
    expect(toolsToggle).toHaveAttribute('aria-expanded', 'true')
    for (const name of [
      'workbench.action.pack_studio',
      'workbench.action.benchmark',
      'workbench.action.roi',
      'workbench.action.llm_toggle',
      'workbench.action.foundry_settings',
      '3分デモ台本・URL',
      'Azure 構成図',
    ]) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument()
    }
    expect(screen.queryByRole('button', { name: 'workbench.action.web_iq_toggle' })).not.toBeInTheDocument()
    // 業種タブは審査ペイン（tabpanel）を制御する。既定は重点パックの不動産
    const selectedTab = screen.getByRole('tab', { name: '不動産広告' })
    const panel = screen.getByRole('tabpanel')
    expect(panel).toHaveAttribute('aria-labelledby', selectedTab.id)
    expect(selectedTab).toHaveAttribute('aria-controls', panel.id)

    fireEvent.click(screen.getByRole('button', { name: 'Azure 構成図' }))
    expect(onOpenArchitecture).toHaveBeenCalledTimes(1)

    // 3 分デモ台本から業種を選んで「今すぐ開始」→ Pack 選択とサンプル読込まで進み、審査は台本どおり手動で始める
    fireEvent.click(screen.getByRole('button', { name: '3分デモ台本・URL' }))
    const guide = screen.getByRole('dialog', { name: '3 分デモ台本・顧客共有 URL' })
    expect(guide).toHaveAttribute('open')
    expect(within(guide).getByRole('radio', { name: '不動産' })).toBeChecked()
    fireEvent.click(within(guide).getByRole('radio', { name: '製造業 B2B' }))
    fireEvent.click(within(guide).getByRole('button', { name: 'この業種のデモを今すぐ開始' }))
    expect(screen.queryByRole('dialog', { name: '3 分デモ台本・顧客共有 URL' })).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: '製造・品質文書' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('製造・品質文書 の審査対象原稿')
    expect(screen.getByRole('button', { name: 'workbench.action.run_review' })).toHaveFocus()
    expect(createCaseCalls()).toHaveLength(0)

    // 管理・提案ツールは折りたためる
    fireEvent.click(toolsToggle)
    expect(toolsToggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryAllByRole('tab')).toHaveLength(0)
    expect(screen.queryByRole('tabpanel')).not.toBeInTheDocument()
    fireEvent.click(toolsToggle)

    // 管理・提案モードを抜けたら、開いていた管理者向けドロワーは閉じ、戻しても再表示しない
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.roi' }))
    expect(screen.getByText('workbench.roi.title')).toBeInTheDocument()
    rerender(<ReviewWorkbench t={t} presenterMode={false} onOpenArchitecture={onOpenArchitecture} />)
    expect(screen.queryByText('workbench.roi.title')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '管理・提案ツール' })).not.toBeInTheDocument()
    rerender(<ReviewWorkbench t={t} presenterMode onOpenArchitecture={onOpenArchitecture} />)
    expect(screen.queryByText('workbench.roi.title')).not.toBeInTheDocument()
  })

  it('defaults to the real estate pack and groups primary packs, industry templates and custom criteria in the selector', async () => {
    mockWorkbenchApi({
      ...PHASE3_DOMAINS,
      domains: [
        ...PHASE3_DOMAINS.domains,
        // pack_tier を返さない旧 API でも、法令・規程・約款は重点パックとして扱う
        makePack('legal_regulatory', '法令・規程・約款', '企業法務'),
        { ...makePack('custom-ad', '自社広告基準', '広告審査'), is_custom: true, pack_tier: 'custom' },
      ],
    })

    render(<ReviewWorkbench t={t} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))

    const groups = within(packSelect).getAllByRole('group')
    expect(groups.map((group) => group.getAttribute('label'))).toEqual([
      'workbench.domains.group.primary',
      'workbench.domains.group.template',
      'workbench.domains.group.custom',
    ])
    const optionValues = (group: HTMLElement) =>
      within(group)
        .getAllByRole('option')
        .map((option) => option.getAttribute('value'))
    expect(optionValues(groups[0])).toEqual(['real_estate', 'legal_regulatory'])
    expect(optionValues(groups[1])).toEqual(['proposal_review', 'retail_cpg', 'manufacturing', 'travel', 'insurance_fin'])
    expect(optionValues(groups[2])).toEqual(['custom-ad'])
    expect(within(groups[2]).getByRole('option')).toHaveTextContent(/^自社広告基準$/)
  })

  it('runs the sample review in one click, ignores a stale response after a pack switch, and opens the redline view', async () => {
    const gates: { domainId: string; release: () => void; response?: Response }[] = []
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) return new Response(JSON.stringify(PHASE3_DOMAINS), { status: 200 })
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { domain_id: string; title: string }
        const gate: { domainId: string; release: () => void; response?: Response } = {
          domainId: body.domain_id,
          release: () => undefined,
        }
        await new Promise<void>((resolve) => {
          gate.release = resolve
          gates.push(gate)
        })
        gate.response = new Response(
          JSON.stringify({
            case: { ...SAMPLE_CASE, case_id: `case-${body.domain_id}`, domain_id: body.domain_id, title: body.title },
          }),
          { status: 201 },
        )
        return gate.response
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    render(<ReviewWorkbench t={t} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))

    // 「サンプルで体験」だけで審査 API まで進む（「審査を実行」は押さない）
    loadSample()
    await waitFor(() => expect(gates).toHaveLength(1))
    expect(findJsonBody('/api/workbench/cases')).toMatchObject({
      domain_id: 'real_estate',
      title: '不動産広告 サンプル',
      document: '不動産広告 の審査対象原稿',
      auto_review: true,
      enable_llm_review: false,
      enable_web_iq: false,
    })
    // 入力欄は審査 API の応答が確定するまで書き換えず、応答待ちの間は編集もロックする
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
    expect(screen.getByLabelText('workbench.document.label')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'workbench.intake.try_sample' })).toBeDisabled()

    // 応答前に Pack を切り替えて別のサンプルを審査すると、古い不動産の応答では画面を上書きしない
    fireEvent.change(packSelect, { target: { value: 'travel' } })
    loadSample()
    await waitFor(() => expect(gates).toHaveLength(2))
    expect(gates.map((gate) => gate.domainId)).toEqual(['real_estate', 'travel'])

    gates[0].release()
    await waitFor(() => expect(gates[0].response?.bodyUsed).toBe(true))
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
    expect(onActiveCaseChange).not.toHaveBeenCalledWith(expect.objectContaining({ case_id: 'case-real_estate' }))

    gates[1].release()
    await findFindingId('REV-001')
    expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-travel' }))
    expect(packSelect).toHaveValue('travel')
    // 審査完了直後は赤入れビューを開く
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('wb-visual-document')).toBeInTheDocument()
    expect(createCaseCalls()).toHaveLength(2)
  })

  it('never leaks a pending sample draft or its custom rules into another pack, even when the stale response arrives later (B4)', async () => {
    const realEstateRegulation = '不動産 独自規程: 徒歩所要時間は 80m=1分で算出する'
    const domains = {
      ...PHASE3_DOMAINS,
      domains: [
        ...PHASE3_DOMAINS.domains.map((pack) =>
          pack.id === 'real_estate' ? { ...pack, sample_custom_regulation: realEstateRegulation } : pack,
        ),
        makePack('legal_regulatory', '法令・規程・約款', '企業法務'),
      ],
    }
    const gate: { release: () => void; response?: Response } = { release: () => undefined }
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) return new Response(JSON.stringify(domains), { status: 200 })
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        await new Promise<void>((resolve) => {
          gate.release = resolve
        })
        gate.response = new Response(
          JSON.stringify({
            case: {
              ...SAMPLE_CASE,
              case_id: 'case-real_estate',
              domain_id: 'real_estate',
              custom_regulations: realEstateRegulation,
            },
          }),
          { status: 201 },
        )
        return gate.response
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    render(<ReviewWorkbench t={t} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.custom_reg' }))
    const documentInput = screen.getByLabelText('workbench.document.label')
    const customRegInput = screen.getByLabelText('workbench.custom_reg.label')

    // 不動産のサンプル審査は、独自規程を含めて審査 API へ送るが、応答が確定するまで入力欄には反映しない
    loadSample()
    await waitFor(() => expect(createCaseCalls()).toHaveLength(1))
    expect(findJsonBody('/api/workbench/cases')).toMatchObject({
      domain_id: 'real_estate',
      custom_regulations: realEstateRegulation,
    })
    expect(documentInput).toHaveValue('')
    expect(customRegInput).toHaveValue('')
    expect(documentInput).toBeDisabled()
    expect(customRegInput).toBeDisabled()

    // 応答待ちのまま Pack を切り替えても、不動産の原稿・独自規程は法令 Pack に持ち越さない
    fireEvent.change(packSelect, { target: { value: 'legal_regulatory' } })
    expect(packSelect).toHaveValue('legal_regulatory')
    expect(documentInput).toHaveValue('')
    expect(customRegInput).toHaveValue('')
    expect(documentInput).toBeEnabled()
    expect(customRegInput).toBeEnabled()
    expect(screen.getByRole('button', { name: 'workbench.intake.try_sample' })).toBeEnabled()

    // 古い不動産の応答が後から届いても、法令 Pack の画面を上書きしない
    gate.release()
    await waitFor(() => expect(gate.response?.bodyUsed).toBe(true))
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(packSelect).toHaveValue('legal_regulatory')
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
    expect(screen.getByLabelText('workbench.custom_reg.label')).toHaveValue('')
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
    expect(onActiveCaseChange).not.toHaveBeenCalledWith(expect.objectContaining({ case_id: 'case-real_estate' }))
  })

  it('keeps the daily real-estate sample review when a Pack Studio refresh started in admin mode arrives late (B3)', async () => {
    const customPack = { ...makePack('custom-ad-policy', '広告審査 Pack', 'マーケ部'), is_custom: true, pack_tier: 'custom' }
    const refreshGate: { release: () => void; response?: Response } = { release: () => undefined }
    let packPublished = false
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        if (!packPublished) return new Response(JSON.stringify(PHASE3_DOMAINS), { status: 200 })
        // Pack Studio の公開直後に始まる Pack 一覧の再取得は遅れて届く
        await new Promise<void>((resolve) => {
          refreshGate.release = resolve
        })
        refreshGate.response = new Response(
          JSON.stringify({ ...PHASE3_DOMAINS, domains: [...PHASE3_DOMAINS.domains, customPack] }),
          { status: 200 },
        )
        return refreshGate.response
      }
      if (url.endsWith('/api/workbench/pack-studio/draft')) {
        return new Response(JSON.stringify({ draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs') && init?.method === 'POST') {
        packPublished = true
        return new Response(JSON.stringify({ pack: customPack, draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs')) {
        return new Response(JSON.stringify({ packs: [] }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    const { rerender } = render(<ReviewWorkbench t={t} presenterMode onActiveCaseChange={onActiveCaseChange} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '不動産広告' })).toHaveAttribute('aria-selected', 'true'))

    // 管理・提案モードの Pack Studio から専用 Pack を公開する（公開後の Pack 一覧の再取得は保留中のまま）
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.pack_studio' }))
    const studio = screen.getByRole('dialog', { name: PACK_STUDIO_TITLE })
    fireEvent.change(within(studio).getByLabelText('規程テキストを貼り付け'), {
      target: { value: '第3条 広告では「業界No.1」を使用してはならない。' },
    })
    fireEvent.click(within(studio).getByRole('button', { name: 'ルール候補を抽出' }))
    await within(studio).findByText('ルール候補 1 件')
    fireEvent.click(within(studio).getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(packPublished).toBe(true))
    await waitFor(() =>
      expect(mockFetch.mock.calls.filter((c) => String(c[0]).endsWith('/api/domains'))).toHaveLength(2),
    )

    // 通常表示へ戻り、不動産のサンプル審査を 1 クリックで完了させる
    rerender(<ReviewWorkbench t={t} presenterMode={false} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = screen.getByRole('combobox', { name: 'workbench.domains.label' })
    expect(packSelect).toHaveValue('real_estate')
    loadSample()
    await findFindingId('REV-001')
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')

    // 管理・提案モードで始まった再取得が後から届いても、専用 Pack へ自動で切り替えて審査結果を消さない
    refreshGate.release()
    await waitFor(() => expect(refreshGate.response?.bodyUsed).toBe(true))
    await screen.findByRole('option', { name: '広告審査 Pack' })
    expect(packSelect).toHaveValue('real_estate')
    expect(getFindingId('REV-001')).toBeInTheDocument()
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')
    expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-real_estate' }))
  })

  it('clears a completed sample draft when switching to another pack, while keeping manually edited drafts intact (Round 2 B4)', async () => {
    const realEstateRegulation = '不動産 独自規程: 徒歩所要時間は 80m=1分で算出する'
    const domains = {
      ...PHASE3_DOMAINS,
      domains: [
        ...PHASE3_DOMAINS.domains.map((pack) =>
          pack.id === 'real_estate' ? { ...pack, sample_custom_regulation: realEstateRegulation } : pack,
        ),
        makePack('legal_regulatory', '法令・規程・約款', '企業法務'),
      ],
    }
    mockWorkbenchApi(domains, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(
            JSON.stringify({
              case: {
                ...SAMPLE_CASE,
                case_id: 'case-real_estate-done',
                domain_id: 'real_estate',
                custom_regulations: realEstateRegulation,
              },
            }),
            { status: 201 },
          )
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))

    // 1. サンプル完了後に別パックへ切り替えると、旧サンプルのタイトル・本文・独自規程はクリアされる
    loadSample()
    await findFindingId('REV-001')
    fireEvent.change(packSelect, { target: { value: 'legal_regulatory' } })
    expect(packSelect).toHaveValue('legal_regulatory')
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
    expect(screen.getByLabelText('workbench.title.label')).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.custom_reg' }))
    expect(screen.getByLabelText('workbench.custom_reg.label')).toHaveValue('')

    // 2. 利用者が手動入力した原稿は、別パックへ切り替えても消えない
    fireEvent.change(screen.getByLabelText('workbench.document.label'), { target: { value: '自社で手入力した利用規約ドラフト' } })
    fireEvent.change(packSelect, { target: { value: 'real_estate' } })
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('自社で手入力した利用規約ドラフト')

    // 3. サンプル完了 → 新規案件 → 規程ファイル添付 → 別パック切替でも添付が消えない (Round 3 B4)
    loadSample()
    await findFindingId('REV-001')
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.new_case' }))
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.custom_reg' }))
    const regFile = new File(['自社規程テスト'], 'policy.txt', { type: 'text/plain' })
    fireEvent.change(screen.getByLabelText('workbench.custom_reg.file_label'), { target: { files: [regFile] } })
    expect(screen.getByText(/policy\.txt/)).toBeInTheDocument()
    fireEvent.change(packSelect, { target: { value: 'legal_regulatory' } })
    expect(screen.getByText(/policy\.txt/)).toBeInTheDocument()
  })

  it('does not auto-select a custom pack when Pack Studio was closed, sample completed, and Pack Studio reopened before the original POST resolved (Round 3 B3)', async () => {
    const customPack = { ...makePack('custom-ad-policy', '広告審査 Pack', 'マーケ部'), is_custom: true, pack_tier: 'custom' }
    const postGate: { release: () => void } = { release: () => undefined }
    let packPublished = false
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        return new Response(
          JSON.stringify(
            packPublished ? { ...PHASE3_DOMAINS, domains: [...PHASE3_DOMAINS.domains, customPack] } : PHASE3_DOMAINS,
          ),
          { status: 200 },
        )
      }
      if (url.endsWith('/api/workbench/pack-studio/draft')) {
        return new Response(JSON.stringify({ draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs') && init?.method === 'POST') {
        await new Promise<void>((resolve) => {
          postGate.release = resolve
        })
        packPublished = true
        return new Response(JSON.stringify({ pack: customPack, draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs')) {
        return new Response(JSON.stringify({ packs: [] }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    render(<ReviewWorkbench t={t} presenterMode onActiveCaseChange={onActiveCaseChange} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '不動産広告' })).toHaveAttribute('aria-selected', 'true'))

    // 1. Pack Studio で公開 POST を開始（保留）→ 閉じる
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.pack_studio' }))
    const studio1 = screen.getByRole('dialog', { name: PACK_STUDIO_TITLE })
    fireEvent.change(within(studio1).getByLabelText('規程テキストを貼り付け'), {
      target: { value: '第3条 広告では「業界No.1」を使用してはならない。' },
    })
    fireEvent.click(within(studio1).getByRole('button', { name: 'ルール候補を抽出' }))
    await within(studio1).findByText('ルール候補 1 件')
    fireEvent.click(within(studio1).getByRole('button', { name: '専用 Pack として公開' }))
    fireEvent.click(within(studio1).getByRole('button', { name: 'Rule Pack Studio を閉じる' }))

    // 2. 不動産サンプル審査を完了 → 別の Pack Studio セッションを開き直す
    loadSample()
    await findFindingId('REV-001')
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.pack_studio' }))

    // 3. 初回セッションの遅延 POST が完了しても、セッション ID 不一致のため自動切替しない
    postGate.release()
    await waitFor(() => expect(packPublished).toBe(true))
    await screen.findByRole('tab', { name: /広告審査 Pack/ })
    expect(screen.getByRole('tab', { name: '不動産広告' })).toHaveAttribute('aria-selected', 'true')
    expect(getFindingId('REV-001')).toBeInTheDocument()
    expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-real_estate' }))
  })

  it('keeps the daily real-estate sample review when a delayed Pack Studio POST finishes after closing Pack Studio and exiting admin mode (Round 2 B3)', async () => {
    const customPack = { ...makePack('custom-ad-policy', '広告審査 Pack', 'マーケ部'), is_custom: true, pack_tier: 'custom' }
    const postGate: { release: () => void } = { release: () => undefined }
    let packPublished = false
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/domains')) {
        return new Response(
          JSON.stringify(
            packPublished ? { ...PHASE3_DOMAINS, domains: [...PHASE3_DOMAINS.domains, customPack] } : PHASE3_DOMAINS,
          ),
          { status: 200 },
        )
      }
      if (url.endsWith('/api/workbench/pack-studio/draft')) {
        return new Response(JSON.stringify({ draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs') && init?.method === 'POST') {
        await new Promise<void>((resolve) => {
          postGate.release = resolve
        })
        packPublished = true
        return new Response(JSON.stringify({ pack: customPack, draft: PACK_STUDIO_DRAFT }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/pack-studio/packs')) {
        return new Response(JSON.stringify({ packs: [] }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (url.endsWith('/api/workbench/cases')) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    const { rerender } = render(<ReviewWorkbench t={t} presenterMode onActiveCaseChange={onActiveCaseChange} />)
    await waitFor(() => expect(screen.getByRole('tab', { name: '不動産広告' })).toHaveAttribute('aria-selected', 'true'))

    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.pack_studio' }))
    const studio = screen.getByRole('dialog', { name: PACK_STUDIO_TITLE })
    fireEvent.change(within(studio).getByLabelText('規程テキストを貼り付け'), {
      target: { value: '第3条 広告では「業界No.1」を使用してはならない。' },
    })
    fireEvent.click(within(studio).getByRole('button', { name: 'ルール候補を抽出' }))
    await within(studio).findByText('ルール候補 1 件')
    fireEvent.click(within(studio).getByRole('button', { name: '専用 Pack として公開' }))

    // POST が完了する前に管理・提案モードを抜け、日常画面で不動産サンプルを完了させる
    rerender(<ReviewWorkbench t={t} presenterMode={false} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = screen.getByRole('combobox', { name: 'workbench.domains.label' })
    loadSample()
    await findFindingId('REV-001')

    // 遅延していた Pack 公開 POST が後から完了しても、不動産の赤入れ審査を巻き戻さない
    postGate.release()
    await waitFor(() => expect(packPublished).toBe(true))
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(packSelect).toHaveValue('real_estate')
    expect(getFindingId('REV-001')).toBeInTheDocument()
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')
    expect(onActiveCaseChange).toHaveBeenLastCalledWith(expect.objectContaining({ case_id: 'case-real_estate' }))
  })

  it('resets AI rephrasing & context check when leaving admin mode so daily reviews never send it', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
        : undefined,
    )
    const { rerender } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.llm_toggle' }))
    expect(screen.getByRole('button', { name: 'workbench.action.llm_toggle' })).toHaveAttribute('aria-pressed', 'true')

    rerender(<ReviewWorkbench t={t} presenterMode={false} />)
    expect(screen.queryByRole('button', { name: 'workbench.action.llm_toggle' })).not.toBeInTheDocument()

    loadSample()
    await findFindingId('REV-001')
    const dailyBody = findJsonBody('/api/workbench/cases')
    expect(dailyBody).toMatchObject({ enable_llm_review: false, enable_web_iq: false })
    expect(dailyBody?.review_model).toBeUndefined()

    // 管理・提案モードへ戻しても、前回 ON にした AI 詳細設定は OFF のまま
    rerender(<ReviewWorkbench t={t} presenterMode />)
    expect(screen.getByRole('button', { name: 'workbench.action.llm_toggle' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('always flags 審査対象外あり for a DOCX case with exclusions but no empty units, and reminds manual checks at approval', async () => {
    const exclusions = ['ヘッダー・フッターの文字列', 'テキストボックス・画像内の文字']
    const docxCase = {
      ...SAMPLE_CASE,
      source_filename: 'proposal.docx',
      unverified_custom_rules: ['第7条 見積有効期限を明記すること'],
      coverage: {
        source_format: 'docx',
        source_size_bytes: 10240,
        total_chars: 800,
        total_lines: 40,
        unit_label: '段落',
        total_units: 40,
        extracted_units: 40,
        empty_or_image_only_units: 0,
        preserved_original_available: true,
        preserved_original_reason: '',
        custom_rule_total: 1,
        custom_rule_auto_evaluated: 0,
        custom_rule_manual_count: 1,
        exclusions,
      },
    }
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: docxCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const coverageGroup = screen.getByRole('group', { name: 'workbench.coverage.label' })
    expect(within(coverageGroup).queryByText(/workbench\.coverage\.image_only/)).not.toBeInTheDocument()
    const exclusionPill = within(coverageGroup).getByRole('button', { name: '審査対象外あり' })
    expect(exclusionPill).toHaveAttribute('aria-expanded', 'false')
    expect(within(coverageGroup).queryByText(exclusions[0])).not.toBeInTheDocument()
    fireEvent.click(exclusionPill)
    expect(exclusionPill).toHaveAttribute('aria-expanded', 'true')
    expect(within(coverageGroup).getByText(exclusions[0])).toBeInTheDocument()
    expect(within(coverageGroup).getByText(exclusions[1])).toBeInTheDocument()

    // 承認ボタンの横にも未解決の手動確認件数を添え、承認時に見落とさないようにする
    const approve = screen.getByRole('button', { name: 'workbench.approval.button' })
    expect(approve).toHaveAccessibleDescription('承認前に手動確認 1 件をご確認ください')
  })
})
