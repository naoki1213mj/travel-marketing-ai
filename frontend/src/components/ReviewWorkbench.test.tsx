import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getDelegatedApiAuth } from '../lib/api-auth'
import { translations } from '../lib/i18n'
import type { PackStudioDraft } from '../lib/workbench-client'
import { ReviewWorkbench } from './ReviewWorkbench'

const mockFetch = vi.fn()
globalThis.fetch = mockFetch

vi.mock('../lib/api-auth', () => ({
  getDelegatedApiAuth: vi.fn(async () => ({ headers: { Authorization: 'Bearer test-token' }, status: 'ok' })),
}))

// Web IQ 付きで審査した案件の記憶は端末（localStorage）に残るため、テスト間で持ち越さない
beforeEach(() => {
  window.localStorage.clear()
})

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

// 案件一覧 (GET /api/workbench/cases)・手入力の審査 (POST /api/workbench/cases)・「サンプルで体験」(POST /api/workbench/cases/sample)
const SAMPLE_CASE_URL = '/api/workbench/cases/sample'
const isCasesEndpoint = (url: string) =>
  url.endsWith('/api/workbench/cases') || url.endsWith(SAMPLE_CASE_URL)

type FetchHandler = (url: string, init?: RequestInit) => Response | undefined

const mockWorkbenchApi = (domains: unknown, handler?: FetchHandler) => {
  mockFetch.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const handled = handler?.(url, init)
    if (handled) return handled
    if (url.endsWith('/api/domains')) {
      return new Response(JSON.stringify(domains), { status: 200 })
    }
    if (isCasesEndpoint(url) && init?.method !== 'POST') {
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
// 不動産広告は「販売図面 Word（全4ページ）で試す」が主導線（それ以外の Pack は「サンプルで体験」）
const sampleButton = () => screen.getByRole('button', { name: /^workbench\.intake\.try_sample(_word)?$/ })
const loadSample = () => fireEvent.click(sampleButton())
// 不動産広告のサンプルは販売図面 Word（全4ページ）・デモ会議メモ付きの全 4IQ で審査する
const REAL_ESTATE_SAMPLE_BODY = {
  domain_id: 'real_estate',
  enable_llm_review: true,
  sample_variant: 'docx',
  include_demo_meeting_note: true,
  iq_layer_mode: 'full_4iq',
}
const openMoreExports = () => fireEvent.click(screen.getByRole('button', { name: /その他の形式/ }))
const docTabButton = (tab: 'visual' | 'original' | 'revised' | 'diff') =>
  screen.getByRole('button', { name: `workbench.tab.${tab}` })
const openCaseMenu = () => fireEvent.click(screen.getByRole('button', { name: 'その他の操作' }))
// 読み上げ用のライブリージョン。コピーボタンの吹き出しも role="status" のため、それ以外のちょうど 1 つを返す
const liveStatus = () => {
  const regions = screen.getAllByRole('status').filter((element) => !element.classList.contains('wb-copy-tip'))
  expect(regions).toHaveLength(1)
  return regions[0]
}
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
      if (isCasesEndpoint(url)) {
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
      if (isCasesEndpoint(url)) {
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
    // 単独承認（デモ・例外）は主操作の「承認を依頼」ではなく「⋯」メニューから開く
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.dual.single_approve' }))
    fireEvent.click(screen.getByRole('button', { name: /workbench\.approval\.button/ }))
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
      if (isCasesEndpoint(url)) {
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      // 生のバージョン文字列（v1.0.0）はタブに出さず、落ち着いた日本語ラベルで添える
      expect(screen.getByText(`${pack.audience} · ルール版 ${pack.version}`)).toBeInTheDocument()
      expect(within(tab).queryByText(`v${pack.version}`)).not.toBeInTheDocument()
      expect(tab).toHaveAttribute('title', `${pack.name}（ルール版 ${pack.version}）`)
    }
    // 空状態の右ペインは法務用語の長文ではなく、業務メリットを 3 行で示す
    const benefits = screen.getByRole('list', { name: 'workbench.empty.benefits_label' })
    expect(within(benefits).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.queryByText(PHASE3_DOMAINS.domains[5].description)).not.toBeInTheDocument()

    // 最後に選んだ Pack (real_estate) で審査が送信されること
    loadSample()
    await waitFor(() => expect(findJsonBody(SAMPLE_CASE_URL)?.domain_id).toBe('real_estate'))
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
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
      expect(liveStatus()).toHaveTextContent('Applied 3 directly')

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
      isCasesEndpoint(url) && init?.method === 'POST'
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

  it('never offers a Web IQ toggle or cross-border notice, even in admin mode, and never requests Web IQ', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      isCasesEndpoint(url) && init?.method === 'POST'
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
    await waitFor(() => expect(findJsonBody(SAMPLE_CASE_URL)).toBeTruthy())
    // 「サンプルで体験」は Web IQ を指定する項目自体を送らない。二層審査（AI確認候補）は既定 ON で、
    // 管理・提案モードでは AI 詳細設定の検証モデル（既定）も送る
    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual({ ...REAL_ESTATE_SAMPLE_BODY, review_model: 'gpt-5-4-mini' })
  })

  it('shows the verification model selector with AI context assist and passes the chosen review_model', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
      }
      return undefined
    })

    const { container } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()

    // 二層審査は既定 ON のため、検証モデルの選択は最初から表示される
    expect(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ })).toHaveAttribute('aria-pressed', 'true')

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

    await waitFor(() => expect(findJsonBody(SAMPLE_CASE_URL)).toBeTruthy())
    const body = findJsonBody(SAMPLE_CASE_URL)
    expect(body?.review_model).toBe('Microsoft-Decision-1.1')
    expect(body?.enable_llm_review).toBe(true)
    expect(body).not.toHaveProperty('enable_web_iq')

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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: PRESERVED_PPTX_CASE }), { status: 201 })
      }
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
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
    await findFindingId('REV-001')

    const dialog = document.querySelector('dialog.wb-modal') as HTMLDialogElement
    expect(dialog).not.toHaveAttribute('open')
    expect(dialog).not.toHaveAttribute('role')
    expect(dialog).not.toHaveAttribute('aria-modal')
    expect(dialog).toHaveAttribute('closedby', 'any')

    // 単独承認（デモ・例外）は「⋯」メニューから開く
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.dual.single_approve' }))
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      expect(liveStatus()).toHaveTextContent('2/2 REV-002')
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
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
      expect(liveStatus()).toHaveTextContent('Redline 2 applied (from text) / 1 unmapped')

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
      isCasesEndpoint(url) && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: coveredCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={templatedT} />)
    await waitForPacks()
    loadSample()

    const strip = await screen.findByRole('group', { name: 'workbench.coverage.label' })
    expect(strip).toHaveTextContent('21/24 pages read')
    expect(strip).toHaveTextContent('3 image-only pages skipped')
    // 空・画像のみの件数ピルが出ているときは「審査対象外あり」を重ねて出さず、件数ピルから内訳を開く
    expect(within(strip).queryByRole('button', { name: '審査対象外あり' })).not.toBeInTheDocument()
    expect(within(strip).getByRole('button', { name: '3 image-only pages skipped' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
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
      if (isCasesEndpoint(url) && init?.method !== 'POST') {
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
    expect(liveStatus()).toHaveTextContent('resolved 1 / remaining 1 / new 1')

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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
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
      expect(liveStatus()).toHaveTextContent('Deleted 提案書ドラフト. Original removed.')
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

  it('opens the 赤入れプレビュー view by default after review and quick-accepts with exactly the drafted replacement', async () => {
    const labels: Record<string, string> = { 'workbench.tab.visual': '赤入れプレビュー' }
    const templatedT = (key: string) => labels[key] ?? key
    const drafted = 'Microsoft Foundry（正式名称）'
    const acceptedCase = {
          ...SAMPLE_CASE,
          revision: 3,
          findings: [{ ...SAMPLE_CASE.findings[0], decision: 'accepted', custom_replacement: drafted }],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
          if (isCasesEndpoint(url) && init?.method === 'POST') {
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

    const visualTab = screen.getByRole('button', { name: '赤入れプレビュー' })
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
          if (isCasesEndpoint(url) && !init?.method) {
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
    expect(screen.getByText('SE・営業 · ルール版 1.0.0')).toBeInTheDocument()

    fireEvent.change(await screen.findByLabelText('workbench.recent.label'), { target: { value: 'case-orphan' } })

    expect(await screen.findByText('カスタム基準（削除済み・参照のみ）')).toBeInTheDocument()
    expect(screen.getByText('custom-deleted-pack')).toBeInTheDocument()
    expect(screen.queryAllByRole('tab', { selected: true })).toHaveLength(0)
    expect(screen.queryByText('SE・営業 · ルール版 1.0.0')).not.toBeInTheDocument()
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
    (c) => isCasesEndpoint(String(c[0])) && (c[1] as RequestInit | undefined)?.method === 'POST',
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
    expect(findJsonBody(SAMPLE_CASE_URL)?.domain_id).toBe('travel')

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
      '3分デモ台本・URL',
    ]) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument()
    }
    // Azure 構成はアプリのヘッダー（WorkbenchShell）に 1 つだけ置き、管理・提案ツールに重複させない
    expect(screen.queryByRole('button', { name: 'Azure 構成図' })).not.toBeInTheDocument()
    expect(screen.getByText('営業・SE・管理者向けの設定です。日常の審査画面には表示されません。')).toBeInTheDocument()
    expect(screen.queryByText(/\?admin=1/)).not.toBeInTheDocument()
    // 二層審査は既定 ON のため、Foundry 拡張設定ボタンには有効件数が添えられる
    expect(screen.getByRole('button', { name: /^workbench\.action\.foundry_settings/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'workbench.action.web_iq_toggle' })).not.toBeInTheDocument()
    // 業種タブは審査ペイン（tabpanel）を制御する。既定は重点パックの不動産
    const selectedTab = screen.getByRole('tab', { name: '不動産広告' })
    const panel = screen.getByRole('tabpanel')
    expect(panel).toHaveAttribute('aria-labelledby', selectedTab.id)
    expect(selectedTab).toHaveAttribute('aria-controls', panel.id)
    expect(onOpenArchitecture).not.toHaveBeenCalled()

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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { domain_id: string }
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
            case: { ...SAMPLE_CASE, case_id: `case-${body.domain_id}`, domain_id: body.domain_id },
            used_office_sample: false,
            used_master_sample: false,
          }),
          { status: 201 },
        )
        return gate.response
      }
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    render(<ReviewWorkbench t={t} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))

    // 「サンプルで体験」だけで審査 API まで進む（「審査を実行」は押さない）。原稿はサーバー同梱のサンプルを使う
    loadSample()
    await waitFor(() => expect(gates).toHaveLength(1))
    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual(REAL_ESTATE_SAMPLE_BODY)
    // 入力欄は審査 API の応答が確定するまで書き換えず、応答待ちの間は編集もロックする
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue('')
    expect(screen.getByLabelText('workbench.document.label')).toBeDisabled()
    expect(sampleButton()).toBeDisabled()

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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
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
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
      return new Response('{}', { status: 200 })
    })
    const onActiveCaseChange = vi.fn()

    render(<ReviewWorkbench t={t} onActiveCaseChange={onActiveCaseChange} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.custom_reg' }))
    const documentInput = screen.getByLabelText('workbench.document.label')
    const customRegInput = screen.getByLabelText('workbench.custom_reg.label')

    // 不動産のサンプル審査はサーバー同梱の原稿・独自規程で行い、応答が確定するまで入力欄には反映しない
    loadSample()
    await waitFor(() => expect(createCaseCalls()).toHaveLength(1))
    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual(REAL_ESTATE_SAMPLE_BODY)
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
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
      isCasesEndpoint(url) && init?.method === 'POST'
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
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
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-real_estate', domain_id: 'real_estate' } }),
          { status: 201 },
        )
      }
      if (isCasesEndpoint(url)) return new Response(JSON.stringify({ cases: [] }), { status: 200 })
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

  it('defaults two-tier review ON, and resets the admin AI setting to ON (without a review_model) when leaving admin mode', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      isCasesEndpoint(url) && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
        : undefined,
    )
    const { rerender } = render(<ReviewWorkbench t={t} presenterMode />)
    await waitForPacks()
    // 管理・提案モードでは決定的審査だけのデモのために OFF にできる
    expect(screen.getByRole('button', { name: 'workbench.action.llm_toggle' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.llm_toggle' }))
    expect(screen.getByRole('button', { name: 'workbench.action.llm_toggle' })).toHaveAttribute('aria-pressed', 'false')

    rerender(<ReviewWorkbench t={t} presenterMode={false} />)
    expect(screen.queryByRole('button', { name: 'workbench.action.llm_toggle' })).not.toBeInTheDocument()

    // 日常ビューは常に既定の二層審査で送り、検証モデルは指定しない
    loadSample()
    await findFindingId('REV-001')
    const dailyBody = findJsonBody(SAMPLE_CASE_URL)
    expect(dailyBody).toMatchObject({ enable_llm_review: true })
    expect(dailyBody?.review_model).toBeUndefined()

    // 管理・提案モードへ戻すと、前回 OFF にした AI 詳細設定は既定の ON に戻っている
    rerender(<ReviewWorkbench t={t} presenterMode />)
    expect(screen.getByRole('button', { name: 'workbench.action.llm_toggle' })).toHaveAttribute('aria-pressed', 'true')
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
      isCasesEndpoint(url) && init?.method === 'POST'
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

    // 主承認操作（承認者へ回付）の横にも未解決の手動確認件数を添え、回付・承認時に見落とさないようにする
    const approve = screen.getByRole('button', { name: 'workbench.dual.request_button' })
    expect(approve).toHaveAccessibleDescription('承認前に手動確認 1 件をご確認ください')
  })
})

const PHASE7B_TEMPLATES: Record<string, string> = {
  'workbench.master.citation_values': 'マスター「{expected}」／資料「{observed}」',
  'workbench.tier.confidence': 'confidence {level}',
  'workbench.master.selected': 'マスター: {name}',
  'workbench.master.matched': 'マスター照合済み: {filename} ({key})',
  'workbench.master.ambiguous': '候補 {n} 件から選択',
  'workbench.dual.pending_title': '承認依頼中（{n} 回目）',
  'workbench.dual.returned_meta': '{name} · {at} · 第 {rev} 版',
  'workbench.artifact.mismatched_detail': '照合 SHA-256: {sha}',
  'workbench.export.approved_artifact_summary': '承認版を取得（SHA-256: {sha}）',
}
const t7b = (key: string) => PHASE7B_TEMPLATES[key] ?? key

const MASTER_CITATION = {
  filename: '物件台帳.xlsx',
  sheet_name: 'Sheet1',
  cell_ref: 'E4',
  record_key: 'P-001 グランドメゾン',
  field_name: '販売価格',
  expected_value: '5,280万円',
  observed_value: '4,980万円',
}

const TIERED_CASE = {
  ...SAMPLE_CASE,
  evidence_sources: [
    ...SAMPLE_CASE.evidence_sources,
    { source: 'foundry_llm', state: 'llm_contextual', title: 'Foundry AI 文脈審査', excerpt: '', used_in_verdict: false },
  ],
  findings: [
    { ...SAMPLE_CASE.findings[0], detection_tier: 'deterministic' },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'MST-001',
      rule_id: 'MASTER-PRICE-MISMATCH',
      severity: 'high',
      title: '販売価格が正本と不一致',
      line_number: 2,
      original_excerpt: '4,980万円',
      suggested_replacement: '5,280万円',
      detection_tier: 'master_data',
      master_citation: MASTER_CITATION,
    },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'LLM-001',
      rule_id: 'LLM-CONTEXT',
      title: '誇大な印象を与える言い換え',
      // 事実確認フラグが無くても、AI確認候補は一括採用の対象にしない
      requires_evidence: false,
      suggested_replacement: '控えめな表現',
      detection_tier: 'llm_candidate',
      confidence: 'medium',
    },
  ],
}

const PENDING_REQUEST = {
  request_id: 'req-1',
  requested_by_name: '作成者 太郎',
  reviewer_email: 'reviewer@example.com',
  submitted_revision: 5,
  submitted_document_sha256: 'c'.repeat(64),
  request_comment: '価格表記を確認してください',
  requested_at: '2026-12-18T01:00:00+00:00',
  expires_at: '2026-12-25T01:00:00+00:00',
  delivery_mode: 'manual',
  round_trip_count: 1,
  expired: false,
}

const formDataOf = (suffix: string, index = 0): FormData => {
  const calls = mockFetch.mock.calls.filter((c) => String(c[0]).endsWith(suffix))
  return (calls[index]?.[1] as RequestInit).body as FormData
}

describe('ReviewWorkbench Phase 7B workbench core', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('shows 確定 / マスターと不一致 (with the master cell citation) / AI確認候補 tier badges, filters by tier, and never bulk-accepts AI candidates', async () => {
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: TIERED_CASE }), { status: 201 })
      }
      if (url.endsWith('/findings/bulk-decision')) {
        return new Response(JSON.stringify({ case: TIERED_CASE }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('LLM-001')

    expect(screen.getByText('workbench.review_mode.two_tier')).toBeInTheDocument()

    const confirmedCard = findingCard('REV-001')
    expect(confirmedCard).toHaveAttribute('data-detection-tier', 'deterministic')
    expect(within(confirmedCard).getByText('workbench.tier.deterministic')).toBeInTheDocument()

    const masterCard = findingCard('MST-001')
    expect(within(masterCard).getByText('workbench.tier.master_data')).toBeInTheDocument()
    const citation = within(masterCard).getByRole('group', { name: 'workbench.master.citation_label' })
    expect(citation).toHaveTextContent('物件台帳.xlsx / Sheet1!E4')
    expect(citation).toHaveTextContent('販売価格')
    expect(citation).toHaveTextContent('マスター「5,280万円」／資料「4,980万円」')

    const llmCard = findingCard('LLM-001')
    expect(within(llmCard).getByText('workbench.tier.llm_candidate')).toBeInTheDocument()
    expect(llmCard).toHaveTextContent('confidence workbench.tier.confidence.medium')

    // 一括採用は確定・マスターの 2 件だけ（AI確認候補は人が個別に判断する）
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.accept_auto_fixable \(2\)/ }))
    await waitFor(() => expect(findJsonBody('/findings/bulk-decision')).toBeTruthy())
    expect(findJsonBody('/findings/bulk-decision')?.finding_ids).toEqual(['REV-001', 'MST-001'])

    const filters = screen.getByRole('group', { name: 'workbench.filter.group_label' })
    expect(
      within(filters)
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual([
      'workbench.filter.all3',
      'workbench.decision_bucket.block_publish1',
      'workbench.decision_bucket.needs_review2',
      'workbench.decision_bucket.reference0',
    ])
    // 検出層・採否による従来の絞り込みは、ファーストビューを占有しない「詳細条件」の選択に収める
    const detailFilter = within(filters).getByRole('combobox', { name: 'workbench.filter.more_label' })
    expect(within(detailFilter).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'workbench.filter.more_placeholder',
      'workbench.filter.confirmed (2)',
      'workbench.filter.llm_candidate (1)',
      'workbench.filter.pending',
      'workbench.filter.high',
      'workbench.filter.accepted',
    ])
    fireEvent.change(detailFilter, { target: { value: 'llm_candidate' } })
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
    expect(queryFindingId('MST-001')).not.toBeInTheDocument()
    expect(getFindingId('LLM-001')).toBeInTheDocument()

    fireEvent.change(detailFilter, { target: { value: 'confirmed' } })
    expect(getFindingId('REV-001')).toBeInTheDocument()
    expect(getFindingId('MST-001')).toBeInTheDocument()
    expect(queryFindingId('LLM-001')).not.toBeInTheDocument()

    fireEvent.change(detailFilter, { target: { value: 'high' } })
    expect(getFindingId('MST-001')).toBeInTheDocument()
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
  })

  it('labels a Foundry-offline review as deterministic-only', async () => {
    const fallbackCase = {
      ...SAMPLE_CASE,
      evidence_sources: [
        ...SAMPLE_CASE.evidence_sources,
        { source: 'foundry_llm', state: 'fallback', title: '未接続のため決定的ルール審査のみ', excerpt: '', used_in_verdict: false },
      ],
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      isCasesEndpoint(url) && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: fallbackCase }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const mode = screen.getByText('workbench.review_mode.deterministic_only').closest('[data-review-mode]')
    expect(mode).toHaveAttribute('data-review-mode', 'deterministic_only')
    expect(mode).toHaveAttribute('title', '未接続のため決定的ルール審査のみ')
    expect(findJsonBody(SAMPLE_CASE_URL)?.enable_llm_review).toBe(true)
  })

  it('sends the master data file with the draft, re-reviews with the chosen row when ambiguous, and attaches master data to an open case', async () => {
    const ambiguousCase = {
      ...SAMPLE_CASE,
      master_dataset: {
        filename: '物件台帳.xlsx',
        sheet_name: 'Sheet1',
        headers: ['物件ID', '物件名', '販売価格'],
        row_count: 12,
        matched_row_index: null,
        matched_record_key: '',
        match_status: 'ambiguous',
        candidate_rows: [
          { row_index: 2, key: 'P-002 パークハウス', preview: '販売価格 4,980万円' },
          { row_index: 3, key: 'P-003 パークタワー', preview: '販売価格 5,280万円' },
        ],
        matched_row_values: {},
      },
    }
    const matchedCase = {
      ...ambiguousCase,
      revision: 3,
      selected_master_row_index: 3,
      master_dataset: {
        ...ambiguousCase.master_dataset,
        matched_row_index: 3,
        matched_record_key: 'P-003 パークタワー',
        match_status: 'manual',
        candidate_rows: [],
        matched_row_values: { 販売価格: '5,280万円' },
      },
    }
    const reattachedCase = {
      ...matchedCase,
      revision: 4,
      master_dataset: { ...matchedCase.master_dataset, filename: '価格表.csv', match_status: 'matched' },
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: ambiguousCase }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/review') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: matchedCase }), { status: 200 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/master-data') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: reattachedCase }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()

    fireEvent.change(screen.getByLabelText('workbench.document.label'), { target: { value: 'グランドメゾン 4,980万円' } })
    // 正本は .xlsx / .csv だけを受け付ける
    fireEvent.change(screen.getByLabelText('workbench.master.intake_label'), {
      target: { files: [new File(['x'], 'notes.pdf')] },
    })
    expect(screen.getByRole('alert')).toHaveTextContent('workbench.error.unsupported_file')
    fireEvent.change(screen.getByLabelText('workbench.master.intake_label'), {
      target: { files: [new File(['xlsx-bytes'], '物件台帳.xlsx')] },
    })
    expect(screen.getByText('マスター: 物件台帳.xlsx')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    // 正本を添付した原稿はファイル取込 API で送り、二層審査も既定 ON で送る
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.run_review' }))
    await findFindingId('REV-001')
    const uploadForm = formDataOf('/api/workbench/cases/upload')
    expect(uploadForm.get('master_file')).toHaveProperty('name', '物件台帳.xlsx')
    expect(uploadForm.get('file')).toHaveProperty('name', 'draft.md')
    expect(uploadForm.get('enable_llm_review')).toBe('true')
    expect(mockFetch.mock.calls.some((c) => String(c[0]).endsWith('/api/workbench/cases') && (c[1] as RequestInit)?.method === 'POST')).toBe(false)

    // 対象行が曖昧なときは置換せず、候補行から選ぶと選んだ行で再審査する
    const masterStatus = screen.getByRole('group', { name: 'workbench.master.status_label' })
    expect(masterStatus).toHaveTextContent('候補 2 件から選択')
    const rowSelect = within(masterStatus).getByRole('combobox', { name: 'workbench.master.row_select_label' })
    expect(within(rowSelect).getAllByRole('option')).toHaveLength(3)
    fireEvent.change(rowSelect, { target: { value: '3' } })

    await waitFor(() => expect(findJsonBody('/api/workbench/cases/case-123/review')).toBeTruthy())
    expect(findJsonBody('/api/workbench/cases/case-123/review')).toMatchObject({
      expected_revision: 2,
      selected_master_row_index: 3,
      enable_llm_review: true,
    })
    await waitFor(() =>
      expect(screen.getByRole('group', { name: 'workbench.master.status_label' })).toHaveTextContent(
        'マスター照合済み: 物件台帳.xlsx (P-003 パークタワー)',
      ),
    )
    expect(screen.getByText('workbench.master.manual_suffix')).toBeInTheDocument()

    // 表示中の案件へは「正本を差し替え」から添付し直せる
    fireEvent.change(screen.getByLabelText('workbench.master.intake_label'), {
      target: { files: [new File(['csv'], '価格表.csv')] },
    })
    await waitFor(() =>
      expect(screen.getByRole('group', { name: 'workbench.master.status_label' })).toHaveTextContent(
        'マスター照合済み: 価格表.csv (P-003 パークタワー)',
      ),
    )
    const attachForm = formDataOf('/api/workbench/cases/case-123/master-data')
    expect(attachForm.get('master_file')).toHaveProperty('name', '価格表.csv')
    expect(attachForm.get('expected_revision')).toBe('3')
  })

  it('sends a case for approval, locks editing while pending, shares the one-time portal link, and withdraws the request', async () => {
    const pendingCase = { ...APPLIED_CASE, revision: 5, status: 'pending_review', review_request: PENDING_REQUEST }
    const withdrawnCase = { ...APPLIED_CASE, revision: 6, status: 'applied', review_request: null }
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: APPLIED_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/request-approval')) {
        return new Response(
          JSON.stringify({
            case: pendingCase,
            review_portal_url: '/?review_case_id=case-123#reviewer_token=tok-abc',
            delivery_mode: 'manual',
            expires_at: PENDING_REQUEST.expires_at,
          }),
          { status: 200 },
        )
      }
      if (url.endsWith('/api/workbench/cases/case-123/withdraw-approval')) {
        return new Response(JSON.stringify({ case: withdrawnCase }), { status: 200 })
      }
      return undefined
    })

    try {
      render(<ReviewWorkbench t={t7b} />)
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')

      fireEvent.click(screen.getByRole('button', { name: 'workbench.dual.request_button' }))
      const dialog = screen.getByRole('dialog', { name: 'workbench.dual.dialog_heading' })
      fireEvent.change(within(dialog).getByLabelText('workbench.dual.reviewer_email_label'), {
        target: { value: 'reviewer@example.com' },
      })
      fireEvent.change(within(dialog).getByLabelText('workbench.dual.request_comment_label'), {
        target: { value: '価格表記を確認してください' },
      })
      fireEvent.click(within(dialog).getByRole('button', { name: 'workbench.dual.submit' }))

      await waitFor(() => expect(findJsonBody('/request-approval')).toBeTruthy())
      expect(findJsonBody('/request-approval')).toEqual({
        expected_revision: 4,
        reviewer_email: 'reviewer@example.com',
        request_comment: '価格表記を確認してください',
        acknowledge_open_high: false,
        acknowledge_office_exceptions: false,
      })

      const banner = await screen.findByRole('group', { name: '承認依頼中（1 回目）' })
      expect(banner).toHaveTextContent('workbench.dual.pending_lock')
      const expectedUrl = `${window.location.origin}/?review_case_id=case-123#reviewer_token=tok-abc`
      expect(within(banner).getByLabelText('workbench.dual.link_label')).toHaveValue(expectedUrl)
      const portalLink = within(banner).getByRole('link', { name: 'workbench.dual.open_portal' })
      expect(portalLink).toHaveAttribute('href', expectedUrl)
      expect(portalLink).toHaveAttribute('target', '_blank')
      expect(portalLink.getAttribute('rel')).toContain('noreferrer')
      fireEvent.click(within(banner).getByRole('button', { name: 'workbench.dual.copy_link' }))
      await waitFor(() => expect(writeText).toHaveBeenCalledWith(expectedUrl))

      // 回付中はサーバーと同じく採否・反映・再審査・削除・回付を UI でもロックする
      expect(within(findingCard('REV-001')).getByRole('button', { name: 'workbench.decision.reject' })).toBeDisabled()
      expect(screen.getByRole('button', { name: /workbench\.action\.apply_accepted/ })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'workbench.action.recheck_revised' })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'workbench.dual.request_button' })).toBeDisabled()
      expect(screen.queryByRole('button', { name: 'workbench.master.replace' })).not.toBeInTheDocument()
      openCaseMenu()
      expect(screen.getByRole('button', { name: 'workbench.action.delete_case' })).toBeDisabled()
      expect(screen.getByRole('button', { name: 'workbench.dual.single_approve' })).toBeDisabled()
      openCaseMenu()

      fireEvent.click(within(banner).getByRole('button', { name: 'workbench.dual.withdraw' }))
      await waitFor(() => expect(findJsonBody('/withdraw-approval')).toEqual({ expected_revision: 5 }))
      await waitFor(() =>
        expect(screen.queryByRole('group', { name: '承認依頼中（1 回目）' })).not.toBeInTheDocument(),
      )
      expect(within(findingCard('REV-001')).getByRole('button', { name: 'workbench.decision.reject' })).toBeEnabled()
      expect(screen.getByRole('button', { name: 'workbench.dual.request_button' })).toBeEnabled()
    } finally {
      Reflect.deleteProperty(navigator, 'clipboard')
    }
  })

  it('shows the latest return comment and re-reviews an uploaded 2nd draft, rejecting unaccepted tracked changes', async () => {
    const returnedCase = {
      ...APPLIED_CASE,
      revision: 7,
      status: 'returned',
      review_request: null,
      review_decisions: [
        {
          decision_id: 'dec-1',
          decision: 'returned',
          revision: 5,
          reviewer_name: '審査部 花子',
          reviewer_auth_mode: 'reviewer_link_demo',
          comment: '古い指摘',
          decided_at: '2026-12-17T09:00:00+00:00',
        },
        {
          decision_id: 'dec-2',
          decision: 'returned',
          revision: 7,
          reviewer_name: '審査部 花子',
          reviewer_auth_mode: 'reviewer_link_demo',
          comment: '価格表記を正本と一致させてください',
          decided_at: '2026-12-18T09:30:00+00:00',
        },
      ],
    }
    const secondDraftCase = {
      ...SAMPLE_CASE,
      revision: 8,
      status: 'reviewed',
      original_document: '2 稿目の原稿',
      revision_diff: '--- 前稿\n+++ 2 稿目\n@@ -1 +1 @@\n-価格 4,980万円\n+価格 5,280万円',
      findings: [{ ...SAMPLE_CASE.findings[0], finding_id: 'REV-201' }],
    }
    let revisionAttempts = 0
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: returnedCase }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/upload-revision')) {
        revisionAttempts += 1
        return revisionAttempts === 1
          ? new Response(
              JSON.stringify({ detail: { code: 'UNACCEPTED_TRACK_CHANGES', message: 'tracked changes remain' } }),
              { status: 400 },
            )
          : new Response(JSON.stringify({ case: secondDraftCase }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const banner = screen.getByRole('group', { name: 'workbench.dual.returned_title' })
    expect(banner).toHaveTextContent('価格表記を正本と一致させてください')
    expect(banner).toHaveTextContent('審査部 花子 · 2026-12-18 09:30 · 第 7 版')
    expect(banner).not.toHaveTextContent('古い指摘')
    const uploadButton = within(banner).getByRole('button', { name: 'workbench.dual.upload_revision_rereview' })
    expect(uploadButton).toHaveAccessibleDescription('workbench.dual.revision_hint')

    const revisionInput = screen.getByLabelText('workbench.dual.revision_file_label')
    fireEvent.change(revisionInput, { target: { files: [new File(['v2'], 'draft-v2.docx')] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('workbench.error.unaccepted_track_changes')
    expect(getFindingId('REV-001')).toBeInTheDocument()

    fireEvent.change(revisionInput, { target: { files: [new File(['v2-clean'], 'draft-v2.docx')] } })
    await findFindingId('REV-201')
    const revisionForm = formDataOf('/upload-revision', 1)
    expect(revisionForm.get('file')).toHaveProperty('name', 'draft-v2.docx')
    expect(revisionForm.get('expected_revision')).toBe('7')
    expect(revisionForm.get('enable_llm_review')).toBe('true')
    expect(screen.queryByRole('group', { name: 'workbench.dual.returned_title' })).not.toBeInTheDocument()

    // 前稿との差分タブで 2 稿目の変更点を確認できる
    fireEvent.click(screen.getByRole('button', { name: 'workbench.tab.revision_diff' }))
    expect(screen.getByText('+価格 5,280万円')).toBeInTheDocument()
    expect(screen.getByText('-価格 4,980万円')).toBeInTheDocument()
  })

  it('verifies a file before submission against the SHA-256 pinned at approval (exact match and tampering)', async () => {
    const approvedSha = 'a'.repeat(64)
    const approvedCase = {
      ...APPLIED_CASE,
      revision: 9,
      status: 'approved',
      approved_artifact_sha256: approvedSha,
      approved_artifact_filename: 'patched-review.docx',
      approval_chain_valid: true,
      approval_history: [
        {
          approval_id: 'APR-0002',
          approved_revision: 9,
          approver_id: 'reviewer-1',
          approver_name: '審査部 花子',
          approver_auth_mode: 'reviewer_link_demo',
          approval_comment: '',
          approved_at: '2026-12-18T10:00:00+00:00',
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
    let verifyCalls = 0
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: approvedCase }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/verify-artifact')) {
        verifyCalls += 1
        const matched = verifyCalls === 1
        return new Response(
          JSON.stringify({
            case_id: 'case-123',
            matched,
            uploaded_sha256: matched ? approvedSha : 'b'.repeat(64),
            approved_artifact_sha256: approvedSha,
            approved_artifact_filename: 'patched-review.docx',
            message: matched ? 'match' : 'mismatch',
          }),
          { status: 200 },
        )
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const bar = screen.getByRole('group', { name: 'workbench.artifact.title' })
    expect(bar).toHaveTextContent('patched-review.docx · sha256:aaaaaaaaaaaaaaaa…')
    // 承認済みの案件は重ねて回付しない
    expect(screen.getByRole('button', { name: 'workbench.dual.request_button' })).toBeDisabled()

    const artifactInput = screen.getByLabelText('workbench.artifact.file_label')
    fireEvent.change(artifactInput, { target: { files: [new File(['approved'], 'patched-review.docx')] } })
    await waitFor(() => expect(within(bar).getByText('workbench.artifact.matched')).toBeInTheDocument())
    expect(bar.querySelector('[data-artifact-match]')).toHaveAttribute('data-artifact-match', 'true')
    expect(formDataOf('/verify-artifact').get('file')).toHaveProperty('name', 'patched-review.docx')

    fireEvent.change(artifactInput, { target: { files: [new File(['tampered'], 'patched-review.docx')] } })
    await waitFor(() => expect(within(bar).getByText('workbench.artifact.mismatched')).toBeInTheDocument())
    expect(bar.querySelector('[data-artifact-match]')).toHaveAttribute('data-artifact-match', 'false')
    expect(bar).toHaveTextContent('照合 SHA-256: bbbbbbbbbbbbbbbb…')
    expect(within(bar).queryByText('workbench.artifact.matched')).not.toBeInTheDocument()
  })

  it('downloads the approved submission of a text-only case as .md / .txt (never .bin) without fabricated patch counts (B10)', async () => {
    const approvedSha = 'a'.repeat(64)
    const textApprovedCase = {
      ...APPLIED_CASE,
      revision: 9,
      status: 'approved',
      source_filename: 'チラシ.md',
      has_preserved_source_binary: false,
      source_binary_ext: '',
      approved_artifact_sha256: approvedSha,
      approved_artifact_filename: 'チラシ-approved.md',
    }
    const downloads: string[] = []
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:approved'), revokeObjectURL: vi.fn() })
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloads.push(this.download)
      })
    let exportCalls = 0
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: textApprovedCase }), { status: 201 })
      }
      if (url.includes('/export?format=original')) {
        exportCalls += 1
        return exportCalls === 1
          ? new Response(new Blob(['# 承認版']), {
              status: 200,
              headers: {
                'Content-Disposition': `attachment; filename="approved.md"; filename*=UTF-8''${encodeURIComponent('チラシ-approved.md')}`,
                'X-Workbench-Approved-Artifact': 'true',
                'X-Workbench-Artifact-Sha256': approvedSha,
                'X-Workbench-Preserved-Format': 'md',
                'X-Workbench-Case-Revision': '9',
              },
            })
          : new Response(new Blob(['承認版']), {
              status: 200,
              // 旧ヘッダー名（承認版の出所・SHA-256）でも承認版として扱う
              headers: {
                'Content-Disposition': 'attachment; filename="draft-approved.txt"',
                'X-Workbench-Artifact-Source': 'approved_immutable',
                'X-Workbench-Approved-Artifact-Sha256': approvedSha,
                'X-Workbench-Preserved-Format': 'txt',
              },
            })
      }
      return undefined
    })

    try {
      render(<ReviewWorkbench t={t7b} />)
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')

      // 原本バイナリを保管していないテキスト案件でも、承認済み提出版はダウンロードできる
      const bar = screen.getByRole('group', { name: 'workbench.artifact.title' })
      const download = within(bar).getByRole('button', { name: 'workbench.artifact.download' })
      fireEvent.click(download)

      const summary = await screen.findByRole('group', { name: 'workbench.export.summary_label' })
      expect(summary).toHaveTextContent(`承認版を取得（SHA-256: ${'a'.repeat(16)}…）`)
      expect(summary).toHaveTextContent(`sha256:${approvedSha}`)
      expect(summary).toHaveTextContent('.MD')
      expect(summary).not.toHaveTextContent('workbench.export.original_summary')
      expect(summary).not.toHaveTextContent('workbench.export.no_patch_counts')
      expect(downloads).toEqual(['チラシ-approved.md'])
      const exportUrl = String(mockFetch.mock.calls.find((c) => String(c[0]).includes('/export?format=original'))?.[0])
      expect(exportUrl).toContain('expected_revision=9')

      fireEvent.click(download)
      await waitFor(() => expect(downloads).toEqual(['チラシ-approved.md', 'draft-approved.txt']))
      expect(screen.getByRole('group', { name: 'workbench.export.summary_label' })).toHaveTextContent('.TXT')
    } finally {
      clickSpy.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('distinguishes a broken approval chain, a stale pinned hash and an unapproved case when verifying a submission (N7)', async () => {
    const approvedSha = 'a'.repeat(64)
    const approvedCase = {
      ...APPLIED_CASE,
      revision: 9,
      status: 'approved',
      approved_artifact_sha256: approvedSha,
      approved_artifact_filename: 'patched-review.docx',
    }
    const verifyResponses = [
      {
        matched: false,
        status: 'invalid_approval',
        uploaded_sha256: approvedSha,
        approved_artifact_sha256: approvedSha,
        message: '承認記録の整合性検証に失敗したため照合できません: chain_hash mismatch',
      },
      // サーバーが一致と返しても、照合に使った承認版 SHA-256 が画面の承認記録と違えば一致とは表示しない
      {
        matched: true,
        status: 'matched',
        uploaded_sha256: 'f'.repeat(64),
        approved_artifact_sha256: 'f'.repeat(64),
        message: 'match',
      },
      {
        matched: false,
        status: 'not_approved',
        uploaded_sha256: 'b'.repeat(64),
        approved_artifact_sha256: '',
        message: 'この案件には有効な承認版がありません。',
      },
    ]
    let verifyCalls = 0
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: approvedCase }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/verify-artifact')) {
        const body = verifyResponses[verifyCalls]
        verifyCalls += 1
        return new Response(
          JSON.stringify({ case_id: 'case-123', approved_artifact_filename: 'patched-review.docx', ...body }),
          { status: 200 },
        )
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const bar = screen.getByRole('group', { name: 'workbench.artifact.title' })
    const artifactInput = screen.getByLabelText('workbench.artifact.file_label')
    const verdict = () => bar.querySelector('[data-artifact-status]')
    const verify = () =>
      fireEvent.change(artifactInput, { target: { files: [new File(['submission'], 'patched-review.docx')] } })

    verify()
    await waitFor(() => expect(verdict()).toHaveAttribute('data-artifact-status', 'invalid_approval'))
    expect(verdict()).toHaveAttribute('data-artifact-match', 'false')
    expect(verdict()).toHaveTextContent('workbench.artifact.invalid_approval')
    expect(verdict()).toHaveTextContent('承認記録の整合性検証に失敗したため照合できません: chain_hash mismatch')

    verify()
    await waitFor(() => expect(verdict()).toHaveTextContent('workbench.artifact.pinned_sha_mismatch'))
    expect(verdict()).toHaveAttribute('data-artifact-status', 'invalid_approval')
    expect(within(bar).queryByText('workbench.artifact.matched')).not.toBeInTheDocument()

    verify()
    await waitFor(() => expect(verdict()).toHaveAttribute('data-artifact-status', 'not_approved'))
    expect(verdict()).toHaveTextContent('workbench.artifact.not_approved')
    expect(verdict()).toHaveTextContent('この案件には有効な承認版がありません。')
  })

  it('keeps the master row selector after a manual pick, accepts a 1-based row beyond the candidates, and resets to auto (N11)', async () => {
    const manualCase = {
      ...SAMPLE_CASE,
      selected_master_row_index: 3,
      master_dataset: {
        filename: '物件台帳.xlsx',
        sheet_name: 'Sheet1',
        headers: ['物件ID', '物件名', '販売価格'],
        row_count: 40,
        matched_row_index: 3,
        matched_record_key: 'P-003 パークタワー',
        match_status: 'manual',
        candidate_rows: [
          { row_index: 2, key: 'P-002 パークハウス', preview: '販売価格 4,980万円' },
          { row_index: 3, key: 'P-003 パークタワー', preview: '販売価格 5,280万円' },
        ],
        matched_row_values: { 販売価格: '5,280万円' },
      },
    }
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: manualCase }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-123/review') && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: manualCase }), { status: 200 })
      }
      return undefined
    })
    const reviewBodies = () =>
      mockFetch.mock.calls
        .filter((c) => String(c[0]).endsWith('/api/workbench/cases/case-123/review'))
        .map((c) => JSON.parse(String((c[1] as RequestInit).body)) as Record<string, unknown>)

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const masterStatus = screen.getByRole('group', { name: 'workbench.master.status_label' })
    expect(masterStatus).toHaveTextContent('マスター照合済み: 物件台帳.xlsx (P-003 パークタワー)')
    expect(within(masterStatus).getByRole('combobox', { name: 'workbench.master.row_select_label' })).toBeEnabled()
    const rowNumber = within(masterStatus).getByRole('spinbutton', { name: 'workbench.master.row_number_label' })
    expect(rowNumber).toHaveAttribute('min', '1')
    expect(rowNumber).toHaveAttribute('max', '40')
    const submitRow = within(masterStatus).getByRole('button', { name: 'workbench.master.row_number_submit' })

    fireEvent.change(rowNumber, { target: { value: '41' } })
    fireEvent.click(submitRow)
    expect(screen.getByRole('alert')).toHaveTextContent('workbench.master.row_number_invalid')
    expect(reviewBodies()).toHaveLength(0)

    fireEvent.change(rowNumber, { target: { value: '33' } })
    fireEvent.click(submitRow)
    await waitFor(() => expect(reviewBodies()).toHaveLength(1))
    expect(reviewBodies()[0]).toMatchObject({ expected_revision: 2, selected_master_row_index: 33 })

    const resetAuto = await screen.findByRole('button', { name: 'workbench.master.reset_auto' })
    await waitFor(() => expect(resetAuto).toBeEnabled())
    fireEvent.click(resetAuto)
    await waitFor(() => expect(reviewBodies()).toHaveLength(2))
    expect(reviewBodies()[1]).toMatchObject({ selected_master_row_index: 0 })
  })

  it('carries the admin AI opt-out and review model into master attach and 2nd-draft upload (N5)', async () => {
    const returnedCase = { ...APPLIED_CASE, status: 'returned', review_request: null }
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (isCasesEndpoint(url) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: returnedCase }), { status: 201 })
      }
      if (url.endsWith('/case-123/master-data') || url.endsWith('/case-123/upload-revision')) {
        return new Response(JSON.stringify({ case: returnedCase }), { status: 200 })
      }
      return undefined
    })
    const called = (suffix: string) => mockFetch.mock.calls.some((c) => String(c[0]).endsWith(suffix))

    render(<ReviewWorkbench t={t7b} presenterMode />)
    await waitForPacks()
    fireEvent.change(screen.getByRole('combobox', { name: 'workbench.model.select_label' }), {
      target: { value: 'Microsoft-Decision-1.1' },
    })
    loadSample()
    await findFindingId('REV-001')

    fireEvent.change(screen.getByLabelText('workbench.master.intake_label'), {
      target: { files: [new File(['csv'], '価格表.csv')] },
    })
    await waitFor(() => expect(called('/master-data')).toBe(true))
    const attachForm = formDataOf('/master-data')
    expect(attachForm.get('enable_llm_review')).toBe('true')
    expect(attachForm.get('review_model')).toBe('Microsoft-Decision-1.1')
    await waitFor(() => expect(screen.getByRole('button', { name: 'workbench.master.attach' })).toBeEnabled())

    // 管理者が AI 確認を OFF にしたら、2 稿目の再審査も OFF のまま送り、検証モデルは送らない
    fireEvent.click(screen.getByRole('button', { name: /workbench\.action\.llm_toggle/ }))
    fireEvent.change(screen.getByLabelText('workbench.dual.revision_file_label'), {
      target: { files: [new File(['v2'], 'draft-v2.docx')] },
    })
    await waitFor(() => expect(called('/upload-revision')).toBe(true))
    const revisionForm = formDataOf('/upload-revision')
    expect(revisionForm.get('enable_llm_review')).toBe('false')
    expect(revisionForm.get('review_model')).toBeNull()
  })

  it('starts every newly opened case with an empty reviewer email and request note (N12)', async () => {
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      isCasesEndpoint(url) && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: APPLIED_CASE }), { status: 201 })
        : undefined,
    )

    render(<ReviewWorkbench t={t7b} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    fireEvent.click(screen.getByRole('button', { name: 'workbench.dual.request_button' }))
    const firstDialog = screen.getByRole('dialog', { name: 'workbench.dual.dialog_heading' })
    fireEvent.change(within(firstDialog).getByLabelText('workbench.dual.reviewer_email_label'), {
      target: { value: 'old-reviewer@example.com' },
    })
    fireEvent.change(within(firstDialog).getByLabelText('workbench.dual.request_comment_label'), {
      target: { value: '前の案件への申し送り' },
    })
    fireEvent.click(within(firstDialog).getByRole('button', { name: 'workbench.dual.close' }))

    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.new_case' }))
    await waitFor(() => expect(queryFindingId('REV-001')).not.toBeInTheDocument())
    loadSample()
    await findFindingId('REV-001')

    fireEvent.click(screen.getByRole('button', { name: 'workbench.dual.request_button' }))
    const nextDialog = screen.getByRole('dialog', { name: 'workbench.dual.dialog_heading' })
    expect(within(nextDialog).getByLabelText('workbench.dual.reviewer_email_label')).toHaveValue('')
    expect(within(nextDialog).getByLabelText('workbench.dual.request_comment_label')).toHaveValue('')
  })
})

const OFFICE_SAMPLE_CASE = {
  ...SAMPLE_CASE,
  case_id: 'case-office-sample',
  domain_id: 'real_estate',
  title: '販売図面ドラフト（Word 原本）',
  source_filename: 'sample_brochure_draft.docx',
  original_document: 'グランドメゾン 駅徒歩5分\n販売価格 4,980万円',
  revised_document: 'グランドメゾン 駅徒歩5分\n販売価格 4,980万円',
  has_preserved_source_binary: true,
  source_binary_ext: 'docx',
  source_binary_sha256: 'f'.repeat(64),
  source_binary_note: '',
  master_dataset: {
    filename: 'sample_property_master.xlsx',
    sheet_name: '物件台帳',
    headers: ['物件ID', '物件名', '販売価格'],
    row_count: 5,
    matched_row_index: 0,
    matched_record_key: 'P-001',
    match_status: 'matched',
    candidate_rows: [],
    matched_row_values: { 物件ID: 'P-001', 物件名: 'グランドメゾン', 販売価格: '5,280万円' },
  },
}

describe('ReviewWorkbench Phase 7C real-file sample and organization packs', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('imports the bundled Word original and property master in one click through the sample API', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) =>
      url.endsWith(SAMPLE_CASE_URL) && init?.method === 'POST'
        ? new Response(
            JSON.stringify({ case: OFFICE_SAMPLE_CASE, used_office_sample: true, used_master_sample: true }),
            { status: 201 },
          )
        : undefined,
    )

    render(<ReviewWorkbench t={t7b} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    loadSample()
    await findFindingId('REV-001')

    // 原稿・正本はブラウザから送らず、サーバー同梱の Word 原本と物件台帳を実アップロード経路で取り込ませる
    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual(REAL_ESTATE_SAMPLE_BODY)
    expect(createCaseCalls()).toHaveLength(1)
    expect(mockFetch.mock.calls.some((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))).toBe(false)
    expect(liveStatus()).toHaveTextContent('Word 原本とマスターのサンプルを取り込んで審査しました。')
    expect(docTabButton('visual')).toHaveAttribute('aria-pressed', 'true')

    // 正本台帳とセル単位で突合済みで、取込済みの Word 原本は書式維持で出力できる
    expect(screen.getByRole('group', { name: 'workbench.master.status_label' })).toHaveTextContent(
      'マスター照合済み: sample_property_master.xlsx (P-001)',
    )
    openMoreExports()
    expect(screen.getByRole('button', { name: /workbench\.export\.original_button/ })).toBeInTheDocument()
    openMoreExports()

    // 再編集では Word から抽出した本文と案件名を入力欄へ戻す
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.edit_original' }))
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue(OFFICE_SAMPLE_CASE.original_document)
    expect(screen.getByLabelText('workbench.title.label')).toHaveValue(OFFICE_SAMPLE_CASE.title)
  })

  it('announces a master-only sample intake and never routes the sample through a user-selected master file (N7)', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith(SAMPLE_CASE_URL) && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ case: OFFICE_SAMPLE_CASE, used_office_sample: false, used_master_sample: true }),
          { status: 201 },
        )
      }
      if (url.endsWith('/api/workbench/cases/upload')) {
        return new Response(JSON.stringify({ case: { ...OFFICE_SAMPLE_CASE, case_id: 'case-own-master' } }), {
          status: 201,
        })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t7b} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    loadSample()
    await findFindingId('REV-001')
    expect(liveStatus()).toHaveTextContent('マスターのサンプルと照合して審査しました。')
    // Word 原本を使わないテキストのサンプルでも、再編集ではキャッシュ済みの Pack 原稿ではなく、サーバーが審査した案件の本文に戻す
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.edit_original' }))
    expect(screen.getByLabelText('workbench.document.label')).toHaveValue(OFFICE_SAMPLE_CASE.original_document)
    expect(screen.getByLabelText('workbench.title.label')).toHaveValue(OFFICE_SAMPLE_CASE.title)
    expect(screen.getByLabelText('workbench.document.label')).not.toHaveValue('不動産広告 の審査対象原稿')

    // 手元の正本を選んでいても、体験ボタン（販売図面 Word・画像 PDF）は同梱サンプル専用 API だけを呼び、sample.md へ化けない
    fireEvent.change(screen.getByLabelText('workbench.master.intake_label'), {
      target: { files: [new File(['xlsx-bytes'], '自社物件台帳.xlsx')] },
    })
    expect(screen.getByText('workbench.master.sample_ignores_selection')).toBeInTheDocument()
    loadSample()
    await waitFor(() => expect(createCaseCalls()).toHaveLength(2))
    await findFindingId('REV-001')
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.edit_original' }))
    expect(screen.getByText('マスター: 自社物件台帳.xlsx')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.intake.try_sample_pdf' }))
    await waitFor(() => expect(createCaseCalls()).toHaveLength(3))
    const sampleBodies = mockFetch.mock.calls
      .filter((c) => String(c[0]).endsWith(SAMPLE_CASE_URL))
      .map((c) => JSON.parse(String((c[1] as RequestInit).body)) as Record<string, unknown>)
    expect(sampleBodies.slice(1)).toEqual([REAL_ESTATE_SAMPLE_BODY, { ...REAL_ESTATE_SAMPLE_BODY, sample_variant: 'pdf_image' }])
    expect(mockFetch.mock.calls.some((c) => String(c[0]).endsWith('/api/workbench/cases/upload'))).toBe(false)
    // 手元の正本は「審査を実行」用に選択されたまま残る
    await findFindingId('REV-001')
    openCaseMenu()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.edit_original' }))
    expect(screen.getByText('マスター: 自社物件台帳.xlsx')).toBeInTheDocument()
  })

  it('groups organization-shared packs right after the primary packs and badges them in the admin tabs', async () => {
    const orgPack = {
      ...makePack('org-real-estate-2026', '全社 不動産広告基準', '広告審査部'),
      is_custom: true,
      pack_tier: 'organization',
      scope: 'organization',
    }
    const domains = {
      ...PHASE3_DOMAINS,
      can_manage_org_packs: false,
      domains: [
        ...PHASE3_DOMAINS.domains,
        { ...makePack('custom-ad', '自社広告基準', '広告審査'), is_custom: true, pack_tier: 'custom' },
        orgPack,
      ],
    }
    mockWorkbenchApi(domains)

    const { unmount } = render(<ReviewWorkbench t={t} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    const groups = within(packSelect).getAllByRole('group')
    expect(groups.map((group) => group.getAttribute('label'))).toEqual([
      'workbench.domains.group.primary',
      'workbench.domains.group.organization',
      'workbench.domains.group.template',
      'workbench.domains.group.custom',
    ])
    expect(within(groups[1]).getAllByRole('option').map((option) => option.getAttribute('value'))).toEqual([
      'org-real-estate-2026',
    ])
    unmount()

    render(<ReviewWorkbench t={t} presenterMode />)
    const orgTab = await screen.findByRole('tab', { name: /全社 不動産広告基準/ })
    expect(orgTab).toHaveAttribute('data-pack-tier', 'organization')
    expect(orgTab).toHaveAccessibleDescription('workbench.domains.group.organization')
    expect(within(orgTab).getByText('workbench.domains.org_badge')).toBeInTheDocument()
    expect(within(orgTab).queryByText('Custom')).not.toBeInTheDocument()
    expect(within(screen.getByRole('tab', { name: /自社広告基準/ })).getByText('Custom')).toBeInTheDocument()
  })
})

const PROPERTY_TITLE = '新築分譲マンション『パークテラス中原（仮称）』販売図面'
const PRICE_CITATION = {
  filename: 'sample_property_master.xlsx',
  sheet_name: '住戸価格',
  cell_ref: 'F2',
  record_key: '301',
  field_name: '販売価格',
  expected_value: '8980',
  observed_value: '8780',
}
const REAL_ESTATE_CASE = {
  ...SAMPLE_CASE,
  case_id: 'case-re',
  domain_id: 'real_estate',
  title: PROPERTY_TITLE,
  source_filename: 'sample_brochure_draft.docx',
  iq_layer_mode: 'full_4iq',
  meeting_context_text: '12/15 販売戦略定例: 301 号室は 8,780 万円へ値下げ（台帳反映待ち）',
  master_sheet_name: null,
  selected_master_row_index: 3,
  master_dataset: {
    filename: 'sample_property_master.xlsx',
    sheet_name: '住戸価格',
    headers: ['住戸', '販売価格', '販売状況'],
    row_count: 50,
    matched_row_index: 2,
    matched_record_key: '301',
    match_status: 'matched',
    candidate_rows: [],
    matched_row_values: {},
    available_sheets: [
      { name: '住戸価格', row_count: 50, role: 'primary', selected: true },
      { name: '物件概要', row_count: 1, role: 'reference', selected: false },
    ],
  },
  evidence_sources: [
    {
      source: 'foundry_iq',
      state: 'grounded',
      title: 'Foundry IQ 社内規程・過去差し戻しの引用 1 件',
      excerpt: '引用: 広告表示規程',
      used_in_verdict: true,
      sent_queries: ['Azure AI Search regulations-index: 価格表示 おとり広告'],
      citations: [
        {
          title: '広告表示規程 第5条',
          source_file: 'real_estate_advertising_guidelines.md',
          excerpt: '成約済みの住戸を広告に掲載してはならない',
          finding_ids: 'REV-002',
        },
      ],
    },
    { source: 'master_data', state: 'deterministic', title: '正本突合: 添付正本 Excel（50 行）', excerpt: '', used_in_verdict: true },
    {
      source: 'work_iq_demo_note',
      state: 'fallback',
      title: '添付会議メモ（デモ検証用）× 正本台帳: 矛盾 1 件（公開保留）',
      excerpt: '',
      used_in_verdict: true,
    },
    {
      source: 'egov_law',
      state: 'grounded',
      title: '宅地建物取引業法 第32条',
      excerpt: '',
      used_in_verdict: true,
      sent_queries: ['e-Gov 法令 API v2: 327AC1000000176'],
    },
  ],
  iq_layer_statuses: [
    { layer: 'foundry_iq', label: 'Foundry IQ', enabled: true, state: 'grounded', source: 'foundry_iq', used_in_verdict: true, note: '', sent_queries: [] },
    { layer: 'fabric_iq', label: 'Fabric IQ', enabled: true, state: 'deterministic', source: 'master_data', used_in_verdict: true, note: '添付正本 Excel で決定論的に突合', sent_queries: [] },
    { layer: 'work_iq', label: 'Work IQ', enabled: true, state: 'demo_note', source: 'work_iq_demo_note', used_in_verdict: true, note: '', sent_queries: [] },
    { layer: 'web_iq', label: 'Web IQ', enabled: true, state: 'disclosed', source: 'web_iq', used_in_verdict: false, note: '', sent_queries: [] },
  ],
  findings: [
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-001',
      rule_id: 'MASTER-PRICE-MISMATCH',
      severity: 'high',
      title: '301 号室の販売価格が台帳と 200 万円ずれています',
      original_excerpt: '8,780万円',
      suggested_replacement: '8,980万円',
      detection_tier: 'master_data',
      decision_bucket: 'block_publish',
      master_citation: PRICE_CITATION,
    },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-002',
      rule_id: 'MASTER-SOLD-OUT-BAIT',
      severity: 'high',
      title: '704 号室は成約済みです（おとり広告）',
      line_number: 2,
      detection_tier: 'master_data',
      decision_bucket: 'block_publish',
      master_citation: { ...PRICE_CITATION, cell_ref: 'H9', record_key: '704', field_name: '販売状況', expected_value: '成約済', observed_value: '販売中' },
    },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-003',
      rule_id: 'WORKIQ-MASTER-CONFLICT',
      title: '会議合意が正本台帳へ未反映のため公開保留（要確認）',
      line_number: 2,
      suggested_replacement: null,
      evidence_source: 'work_iq_demo_note',
      evidence_state: 'fallback',
      decision_bucket: 'needs_review',
    },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-004',
      rule_id: 'RE-NOTATION',
      severity: 'low',
      title: '表記ゆれ',
      line_number: 2,
      decision_bucket: 'reference',
    },
  ],
}

const iqLayerButton = (bar: HTMLElement, mode: string) =>
  within(bar).getByRole('button', { name: `workbench.iq_layer.${mode} workbench.iq_layer.${mode}_source` })

describe('ReviewWorkbench Phase 8 live-demo UI', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('shows a generic intake heading instead of the sample property name and runs the image-PDF real-estate sample', async () => {
    const domains = {
      ...PHASE3_DOMAINS,
      domains: PHASE3_DOMAINS.domains.map((pack) =>
        pack.id === 'real_estate' ? { ...pack, sample_title: PROPERTY_TITLE } : pack,
      ),
    }
    mockWorkbenchApi(domains, (url, init) => {
      if (init?.method !== 'POST') return undefined
      if (url.endsWith(SAMPLE_CASE_URL)) {
        return new Response(
          JSON.stringify({
            case: REAL_ESTATE_CASE,
            used_office_sample: false,
            used_master_sample: true,
            sample_variant: 'pdf_image',
            used_demo_meeting_note: true,
          }),
          { status: 201 },
        )
      }
      if (url.endsWith('/api/workbench/cases')) {
        return new Response(JSON.stringify({ case: { ...SAMPLE_CASE, case_id: 'case-own', domain_id: 'travel' } }), { status: 201 })
      }
      return undefined
    })

    const { container } = render(<ReviewWorkbench t={t} />)
    const packSelect = await screen.findByRole('combobox', { name: 'workbench.domains.label' })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))

    // 案件の作成前は汎用の見出しだけを出し、選択中 Pack のサンプル物件名を見出し・プレースホルダーに出さない
    expect(screen.getByRole('heading', { name: 'workbench.intake.heading' })).toBeInTheDocument()
    expect(screen.getByLabelText('workbench.title.label')).toHaveAttribute(
      'placeholder',
      'workbench.title.optional_placeholder',
    )
    expect(container.innerHTML).not.toContain('パークテラス中原')
    // 取込は画像（.png / .jpg）にも対応する
    const intakeInput = container.querySelector('input[type="file"].hidden') as HTMLInputElement
    expect(intakeInput.accept).toContain('.png,.jpg,.jpeg')

    // 不動産広告は販売図面 Word（全4ページ）を主導線、画像マイソク PDF（OCR）を副導線にした 1 行の体験ボタン
    expect(screen.getByRole('button', { name: 'workbench.intake.try_sample_word' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'workbench.intake.try_sample' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'workbench.intake.try_sample_pdf' }))
    await findFindingId('REV-001')
    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual({ ...REAL_ESTATE_SAMPLE_BODY, sample_variant: 'pdf_image' })
    expect(liveStatus()).toHaveTextContent('workbench.announce.sample_pdf_image')
    expect(liveStatus()).toHaveTextContent('workbench.announce.sample_meeting_note')

    // 他の業種は従来どおり「サンプルで体験」だけを出し、画像 PDF サンプルは出さない
    fireEvent.change(packSelect, { target: { value: 'travel' } })
    expect(screen.getByRole('button', { name: 'workbench.intake.try_sample' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'workbench.intake.try_sample_pdf' })).not.toBeInTheDocument()

    // 利用者が入力した原稿にサンプル物件名を案件名として流用しない
    fireEvent.change(screen.getByLabelText('workbench.document.label'), { target: { value: '自社の広告原稿' } })
    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.run_review' }))
    await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())
    expect(findJsonBody('/api/workbench/cases')?.title).toBe('workbench.title.untitled')
  })

  it('re-reviews with the clicked 4IQ layer and stacks the layers in one segmented control', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (init?.method !== 'POST') return undefined
      if (url.endsWith(SAMPLE_CASE_URL)) {
        return new Response(JSON.stringify({ case: REAL_ESTATE_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-re/review')) {
        const body = JSON.parse(String(init.body)) as { iq_layer_mode: string }
        const findings = body.iq_layer_mode === 'foundry_only' ? REAL_ESTATE_CASE.findings.slice(3) : REAL_ESTATE_CASE.findings
        return new Response(
          JSON.stringify({ case: { ...REAL_ESTATE_CASE, revision: 3, iq_layer_mode: body.iq_layer_mode, findings } }),
          { status: 200 },
        )
      }
      return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const bar = screen.getByRole('group', { name: 'workbench.iq_layer.group_label' })
    expect(within(bar).getAllByRole('button')).toHaveLength(4)
    expect(iqLayerButton(bar, 'full_4iq')).toHaveAttribute('aria-pressed', 'true')
    expect(iqLayerButton(bar, 'foundry_only')).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(iqLayerButton(bar, 'foundry_only'))
    await waitFor(() => expect(findJsonBody('/api/workbench/cases/case-re/review')).toBeTruthy())
    expect(findJsonBody('/api/workbench/cases/case-re/review')).toMatchObject({
      expected_revision: 2,
      iq_layer_mode: 'foundry_only',
      enable_llm_review: true,
      enable_web_iq: false,
    })
    await waitFor(() => expect(iqLayerButton(bar, 'foundry_only')).toHaveAttribute('aria-pressed', 'true'))
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
    expect(getFindingId('REV-004')).toBeInTheDocument()
    expect(liveStatus()).toHaveTextContent('workbench.iq_layer.announce')
  })

  it('puts decision buckets first, keeps the server order, and tucks sources, sent queries and sheets into one disclosure', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (init?.method !== 'POST') return undefined
      if (url.endsWith(SAMPLE_CASE_URL)) {
        return new Response(JSON.stringify({ case: REAL_ESTATE_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-re/review')) {
        return new Response(
          JSON.stringify({ case: { ...REAL_ESTATE_CASE, revision: 3, master_sheet_name: '物件概要', selected_master_row_index: null } }),
          { status: 200 },
        )
      }
      return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    // サーバーのソート順（公開阻止 → 要確認 → 参考）をそのまま表示し、カード左上に業務バッジを出す
    expect(Array.from(document.querySelectorAll('article[data-finding-id]')).map((el) => el.getAttribute('data-finding-id'))).toEqual([
      'REV-001',
      'REV-002',
      'REV-003',
      'REV-004',
    ])
    expect(within(findingCard('REV-001')).getByText('workbench.decision_bucket.block_publish')).toBeInTheDocument()
    expect(findingCard('REV-002')).toHaveAttribute('data-decision-bucket', 'block_publish')
    const workIqCard = findingCard('REV-003')
    expect(within(workIqCard).getByText('workbench.decision_bucket.needs_review')).toBeInTheDocument()
    expect(within(workIqCard).getByText('workbench.decision_bucket.work_iq_hold')).toBeInTheDocument()
    expect(workIqCard).toHaveTextContent('workbench.evidence.work_iq_demo_note')
    expect(within(findingCard('REV-004')).getByText('workbench.decision_bucket.reference')).toBeInTheDocument()

    // ファーストビューは「公開阻止 / 要確認 / 参考」の 3 フィルタだけ（押し直すと「すべて」に戻る）
    const filters = screen.getByRole('group', { name: 'workbench.filter.group_label' })
    const blockFilter = within(filters).getByRole('button', { name: 'workbench.decision_bucket.block_publish2' })
    fireEvent.click(blockFilter)
    expect(blockFilter).toHaveAttribute('aria-pressed', 'true')
    expect(getFindingId('REV-002')).toBeInTheDocument()
    expect(queryFindingId('REV-003')).not.toBeInTheDocument()
    fireEvent.click(within(filters).getByRole('button', { name: 'workbench.decision_bucket.needs_review1' }))
    expect(getFindingId('REV-003')).toBeInTheDocument()
    expect(queryFindingId('REV-001')).not.toBeInTheDocument()
    fireEvent.click(within(filters).getByRole('button', { name: 'workbench.decision_bucket.needs_review1' }))
    expect(getFindingId('REV-001')).toBeInTheDocument()
    expect(within(filters).getByRole('button', { name: 'workbench.filter.all4' })).toHaveAttribute('aria-pressed', 'true')

    // 根拠ソース・外部送信クエリ・正本シートは 1 行の <details> に収める（既定は閉じる）
    const summary = screen.getByText('workbench.sources.summary')
    const details = summary.closest('details') as HTMLDetailsElement
    expect(details).not.toHaveAttribute('open')
    const sources = screen.getByRole('list', { name: 'workbench.evidence.sources_label' })
    expect(details).toContainElement(sources)
    expect(details).toContainElement(screen.getByRole('group', { name: 'workbench.master.status_label' }))
    fireEvent.click(summary)
    expect(details).toHaveAttribute('open')

    // 根拠ソースは誠実な表示名（Foundry IQ 実引用 / ローカル正本 Excel / 会議メモ（デモ用）/ e-Gov）で示す
    expect(within(sources).getByText('Foundry IQ 社内規程・過去差し戻しの引用 1 件').closest('li')).toHaveTextContent(
      'workbench.evidence.grounded',
    )
    expect(within(sources).getByText('正本突合: 添付正本 Excel（50 行）').closest('li')).toHaveTextContent(
      'workbench.evidence.master_data',
    )
    expect(within(sources).getByText(/添付会議メモ/).closest('li')).toHaveTextContent('workbench.evidence.work_iq_demo_note')
    expect(within(sources).getByText('宅地建物取引業法 第32条').closest('li')).toHaveTextContent('e-Gov 公式法令')

    // 外部へ送信したクエリだけを開示し、原稿本文は送っていないことを示す
    expect(within(details).getByText('workbench.sources.queries_note')).toBeInTheDocument()
    const queries = within(details).getByRole('list', { name: 'workbench.sources.queries_title' })
    expect(within(queries).getAllByRole('listitem')).toHaveLength(2)
    expect(queries).toHaveTextContent('Azure AI Search regulations-index: 価格表示 おとり広告')
    expect(queries).toHaveTextContent('e-Gov 法令 API v2: 327AC1000000176')
    expect(queries).not.toHaveTextContent('Azure AI Foundry を導入します')
    // Foundry IQ の引用条項・4IQ の実行状況・デモ会議メモであることの明示
    expect(within(details).getByText('広告表示規程 第5条（real_estate_advertising_guidelines.md）')).toBeInTheDocument()
    expect(within(details).getByText('workbench.sources.iq_status_title')).toBeInTheDocument()
    expect(within(details).getByText('workbench.sources.iq_state.demo_note')).toBeInTheDocument()
    expect(within(details).getByText('workbench.sources.meeting_note')).toBeInTheDocument()

    // 複数シートの正本は突合するシートを切り替えて再審査できる（前のシートの手動選択行は送らない）
    const sheetSelect = within(details).getByRole('combobox', { name: 'workbench.sources.sheet_label' })
    expect(sheetSelect).toHaveValue('')
    fireEvent.change(sheetSelect, { target: { value: '物件概要' } })
    await waitFor(() => expect(findJsonBody('/api/workbench/cases/case-re/review')).toBeTruthy())
    const reviewBody = findJsonBody('/api/workbench/cases/case-re/review')
    expect(reviewBody).toMatchObject({ expected_revision: 2, master_sheet_name: '物件概要' })
    expect(reviewBody).not.toHaveProperty('selected_master_row_index')
    await waitFor(() =>
      expect(within(screen.getByText('workbench.sources.summary').closest('details') as HTMLElement).getByRole('combobox', {
        name: 'workbench.sources.sheet_label',
      })).toHaveValue('物件概要'),
    )
  })

  it('rewrites a master ledger cell from a finding card and re-reviews on the spot', async () => {
    const updatedCase = { ...REAL_ESTATE_CASE, revision: 3, findings: REAL_ESTATE_CASE.findings.slice(1) }
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith(SAMPLE_CASE_URL) && init?.method === 'POST') {
        return new Response(JSON.stringify({ case: REAL_ESTATE_CASE }), { status: 201 })
      }
      if (url.endsWith('/api/workbench/cases/case-re/master-cell') && init?.method === 'PATCH') {
        return new Response(JSON.stringify({ case: updatedCase }), { status: 200 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    // 正本セル出典を持つ指摘だけに「台帳セルを書き換えて検証」を出す
    expect(within(findingCard('REV-003')).queryByRole('button', { name: 'workbench.master_cell.open' })).not.toBeInTheDocument()
    const card = findingCard('REV-001')
    const openEditor = within(card).getByRole('button', { name: 'workbench.master_cell.open' })
    fireEvent.click(openEditor)
    expect(openEditor).toHaveAttribute('aria-expanded', 'true')
    expect(card).not.toHaveAttribute('aria-current')
    const form = within(card).getByRole('form', { name: 'workbench.master_cell.form_label' })
    expect(form).toHaveTextContent('住戸価格!F2')
    const valueInput = within(form).getByLabelText('workbench.master_cell.value_label')
    expect(valueInput).toHaveValue('8980')

    // 空の値は送らない
    fireEvent.change(valueInput, { target: { value: '  ' } })
    fireEvent.click(within(form).getByRole('button', { name: 'workbench.master_cell.submit' }))
    expect(within(form).getByRole('alert')).toHaveTextContent('workbench.master_cell.empty')

    fireEvent.change(valueInput, { target: { value: '8780' } })
    fireEvent.click(within(form).getByRole('button', { name: 'workbench.master_cell.submit' }))

    await waitFor(() => expect(queryFindingId('REV-001')).not.toBeInTheDocument())
    const patchCalls = mockFetch.mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === 'PATCH')
    expect(patchCalls).toHaveLength(1)
    expect(String(patchCalls[0][0])).toMatch(/\/api\/workbench\/cases\/case-re\/master-cell$/)
    expect(JSON.parse(String((patchCalls[0][1] as RequestInit).body))).toEqual({
      sheet_name: '住戸価格',
      cell_ref: 'F2',
      new_value: '8780',
      expected_revision: 2,
      iq_layer_mode: 'full_4iq',
      enable_llm_review: true,
      enable_web_iq: false,
    })
    expect(getFindingId('REV-002')).toBeInTheDocument()
    // 観客にも結果が伝わるよう、読み上げに加えて画面にもお知らせを残す
    expect(screen.getAllByText('workbench.master_cell.announce').length).toBeGreaterThan(0)
  })

  it('hides the ledger-cell editor for CSV masters and locks the 4IQ bar while the case is pending approval', async () => {
    let sampleCalls = 0
    const csvCase = {
      ...REAL_ESTATE_CASE,
      master_dataset: { ...REAL_ESTATE_CASE.master_dataset, filename: '価格表.csv', available_sheets: [] },
    }
    const pendingCase = { ...REAL_ESTATE_CASE, case_id: 'case-pending', status: 'pending_review', review_request: PENDING_REQUEST }
    mockWorkbenchApi(PHASE3_DOMAINS, (url, init) => {
      if (url.endsWith(SAMPLE_CASE_URL) && init?.method === 'POST') {
        sampleCalls += 1
        return new Response(JSON.stringify({ case: sampleCalls === 1 ? csvCase : pendingCase }), { status: 201 })
      }
      return undefined
    })

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')
    expect(screen.queryByRole('button', { name: 'workbench.master_cell.open' })).not.toBeInTheDocument()
    const bar = screen.getByRole('group', { name: 'workbench.iq_layer.group_label' })
    expect(iqLayerButton(bar, 'foundry_only')).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: 'workbench.action.new_case' }))
    loadSample()
    await waitFor(() => expect(sampleCalls).toBe(2))
    await findFindingId('REV-001')
    const lockedBar = screen.getByRole('group', { name: 'workbench.iq_layer.group_label' })
    for (const button of within(lockedBar).getAllByRole('button')) expect(button).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'workbench.master_cell.open' })).not.toBeInTheDocument()
    expect(mockFetch.mock.calls.some((c) => String(c[0]).includes('/review'))).toBe(false)
  })
})

const WALK_CITATION = {
  ...PRICE_CITATION,
  cell_ref: 'G5',
  field_name: '徒歩所要時間',
  expected_value: '道路距離 640m → 徒歩 8分',
  observed_value: '徒歩6分',
  raw_cell_value: '640',
  cell_kind: 'number',
}
// 生値を返さない旧サーバー: 表示用の期待値しかないため初期値にしない
const LEGACY_DISPLAY_CITATION = {
  ...PRICE_CITATION,
  cell_ref: 'F9',
  record_key: '704',
  expected_value: '8,980万円（税込）',
  observed_value: '8,780万円',
}
const CELL_EDIT_CASE = {
  ...REAL_ESTATE_CASE,
  findings: [
    {
      ...REAL_ESTATE_CASE.findings[0],
      rule_id: 'MASTER-WALK-MISMATCH',
      title: '徒歩分数が台帳の道路距離と合いません',
      evidence_source: 'master_data',
      master_citation: WALK_CITATION,
    },
    { ...REAL_ESTATE_CASE.findings[1], evidence_source: 'master_data', master_citation: LEGACY_DISPLAY_CITATION },
  ],
}
const FABRIC_QUERY = 'Fabric SQL endpoint: SELECT TOP (10001) * FROM [dbo].[property_master]'
const LIVE_4IQ_CASE = {
  ...REAL_ESTATE_CASE,
  case_id: 'case-live',
  meeting_context_text: '',
  master_dataset: null,
  selected_master_row_index: null,
  evidence_sources: [
    {
      source: 'fabric_iq',
      state: 'grounded',
      title: 'Fabric IQ 正本台帳（50 行・120ms）',
      excerpt: '',
      used_in_verdict: true,
      sent_queries: [FABRIC_QUERY],
    },
    {
      source: 'work_iq',
      state: 'grounded',
      title: 'Work IQ（会議・メールの合意）× 正本台帳: 矛盾 1 件',
      excerpt: '',
      used_in_verdict: true,
      sent_queries: ['Work IQ（Microsoft Graph Copilot Chat）: 301 号室 販売価格'],
    },
    {
      source: 'web_iq',
      state: 'grounded',
      title: 'Web IQ 最新規程照会',
      excerpt: '',
      used_in_verdict: false,
      sent_queries: ['Web IQ: 不動産広告 規制動向'],
    },
  ],
  iq_layer_statuses: [
    { layer: 'foundry_iq', label: 'Foundry IQ', enabled: true, state: 'grounded', source: 'foundry_iq', used_in_verdict: true, note: '', sent_queries: [] },
    { layer: 'fabric_iq', label: 'Fabric IQ', enabled: true, state: 'grounded', source: 'fabric_iq', used_in_verdict: true, note: '', sent_queries: [FABRIC_QUERY] },
    { layer: 'work_iq', label: 'Work IQ', enabled: true, state: 'grounded', source: 'work_iq', used_in_verdict: true, note: '', sent_queries: [] },
    { layer: 'web_iq', label: 'Web IQ', enabled: true, state: 'disclosed', source: 'web_iq', used_in_verdict: false, note: '', sent_queries: ['Web IQ: 不動産広告 規制動向'] },
  ],
  findings: [
    {
      ...REAL_ESTATE_CASE.findings[0],
      evidence_source: 'master_data',
      // 旧サーバーは source を返さない。Fabric のテーブル名と案件の取得元から Fabric IQ と判定する
      master_citation: { ...PRICE_CITATION, filename: 'Fabric:property_master', sheet_name: 'Fabric:property_master', cell_ref: 'Row 4 / Col 6' },
    },
    {
      ...REAL_ESTATE_CASE.findings[1],
      evidence_source: 'master_data',
      master_citation: { ...PRICE_CITATION, cell_ref: 'H9', source: 'master_data' },
    },
    REAL_ESTATE_CASE.findings[3],
  ],
}
const tJa = (key: string) => translations.ja[key] ?? key
const renderedFindingOrder = () =>
  Array.from(document.querySelectorAll('article[data-finding-id]')).map((el) => el.getAttribute('data-finding-id'))
const sampleReturning = (sampleCase: unknown, extra?: FetchHandler): FetchHandler => (url, init) => {
  if (url.endsWith(SAMPLE_CASE_URL) && init?.method === 'POST') {
    return new Response(JSON.stringify({ case: sampleCase }), { status: 201 })
  }
  return extra?.(url, init)
}

describe('ReviewWorkbench rubber-duck Round 1 fixes', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('prefills the raw ledger cell, blocks unchanged or non-numeric edits, and describes each cell editor uniquely (B1 / N9)', async () => {
    mockWorkbenchApi(
      PHASE3_DOMAINS,
      sampleReturning(CELL_EDIT_CASE, (url, init) =>
        url.endsWith('/api/workbench/cases/case-re/master-cell') && init?.method === 'PATCH'
          ? new Response(JSON.stringify({ case: { ...CELL_EDIT_CASE, revision: 3 } }), { status: 200 })
          : undefined,
      ),
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const walkCard = findingCard('REV-001')
    const legacyCard = findingCard('REV-002')
    fireEvent.click(within(walkCard).getByRole('button', { name: 'workbench.master_cell.open' }))
    fireEvent.click(within(legacyCard).getByRole('button', { name: 'workbench.master_cell.open' }))
    const walkForm = within(walkCard).getByRole('form', { name: 'workbench.master_cell.form_label' })
    const walkInput = within(walkForm).getByLabelText('workbench.master_cell.value_label')
    const legacyInput = within(within(legacyCard).getByRole('form', { name: 'workbench.master_cell.form_label' })).getByLabelText(
      'workbench.master_cell.value_label',
    )

    // 初期値は表示用の「道路距離 640m → 徒歩 8分」ではなく正本セルの生値。生値のない旧サーバーの表示値は初期値にしない
    expect(walkInput).toHaveValue('640')
    expect(walkInput).toHaveAttribute('inputmode', 'decimal')
    expect(legacyInput).toHaveValue('')

    // 対象シート・セル座標・入力ガイドを aria-describedby で関連付け、複数カードでもどのセルか一意に読み上げる
    expect(walkInput).toHaveAccessibleDescription(/住戸価格!G5/)
    expect(walkInput).toHaveAccessibleDescription(/workbench\.master_cell\.number_guide/)
    expect(walkInput).toHaveAccessibleDescription(/workbench\.master_cell\.value_hint/)
    expect(legacyInput).toHaveAccessibleDescription(/住戸価格!F9/)
    expect(legacyInput).not.toHaveAccessibleDescription(/住戸価格!G5/)
    expect(legacyInput).not.toHaveAccessibleDescription(/number_guide/)
    expect(walkInput.getAttribute('aria-describedby')).not.toEqual(legacyInput.getAttribute('aria-describedby'))

    // 未変更（前後の空白の違いだけを含む）のままは送信できない
    const walkSubmit = within(walkForm).getByRole('button', { name: 'workbench.master_cell.submit' })
    expect(walkSubmit).toBeDisabled()
    expect(within(walkForm).getByText('workbench.master_cell.unchanged')).toBeInTheDocument()
    expect(walkInput).toHaveAccessibleDescription(/workbench\.master_cell\.unchanged/)
    fireEvent.change(walkInput, { target: { value: ' 640 ' } })
    expect(walkSubmit).toBeDisabled()
    fireEvent.submit(walkForm)

    // 数値セルへ単位付きの値は送らない
    fireEvent.change(walkInput, { target: { value: '8分' } })
    expect(walkSubmit).toBeEnabled()
    expect(within(walkForm).queryByText('workbench.master_cell.unchanged')).not.toBeInTheDocument()
    fireEvent.click(walkSubmit)
    expect(within(walkForm).getByRole('alert')).toHaveTextContent('workbench.master_cell.number_invalid')
    expect(mockFetch.mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PATCH')).toBe(false)

    fireEvent.change(walkInput, { target: { value: '560' } })
    fireEvent.click(walkSubmit)
    await waitFor(() => expect(mockFetch.mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PATCH')).toBe(true))
    const patchCall = mockFetch.mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === 'PATCH')
    expect(JSON.parse(String((patchCall?.[1] as RequestInit).body))).toMatchObject({
      sheet_name: '住戸価格',
      cell_ref: 'G5',
      new_value: '560',
    })
  })

  it('labels the 4IQ layers by what actually ran: local Excel, demo meeting note and e-Gov without Web IQ (B8)', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(REAL_ESTATE_CASE))

    render(<ReviewWorkbench t={tJa} />)
    const packSelect = await screen.findByRole('combobox', { name: translations.ja['workbench.domains.label'] })
    await waitFor(() => expect(packSelect).toHaveValue('real_estate'))
    fireEvent.click(screen.getByRole('button', { name: translations.ja['workbench.intake.try_sample_word'] }))
    await screen.findByText('REV-001', findingIdQuery('REV-001'))

    const bar = screen.getByRole('group', { name: translations.ja['workbench.iq_layer.group_label'] })
    expect(within(bar).getAllByRole('button').map((button) => button.getAttribute('data-iq-label-key'))).toEqual([
      'workbench.iq_layer.foundry_only',
      'workbench.iq_layer.foundry_fabric_excel',
      'workbench.iq_layer.foundry_fabric_work_demo',
      'workbench.iq_layer.full_4iq',
    ])
    const layerButtons = within(bar).getAllByRole('button')
    // 段名は短く固定し、実際に使った取得元は副題で示す（添付 Excel・デモ用メモ・e-Gov API）
    expect(layerButtons[1]).toHaveTextContent('② ＋マスター 添付 Excel')
    expect(layerButtons[2]).toHaveTextContent('③ ＋会議メモ デモ用メモ')
    expect(layerButtons[3]).toHaveTextContent('④ ＋現行法令 e-Gov API')
    // 動いていない Fabric IQ・ライブ Work IQ・Web IQ を名乗らない（詳しい説明は title だけに出す）
    expect(bar).not.toHaveTextContent('全 4IQ')
    expect(bar).not.toHaveTextContent('Fabric IQ')
    expect(bar).not.toHaveTextContent('Work IQ')
    expect(bar).not.toHaveTextContent('Web IQ')
    expect(layerButtons[1]).toHaveAttribute('title', translations.ja['workbench.iq_layer.foundry_fabric_excel_hint'])
    // デスクトップで省略記号に切れないよう、どの段名・副題も短く保つ
    const variants = [
      'foundry_only',
      'foundry_fabric',
      'foundry_fabric_live',
      'foundry_fabric_excel',
      'foundry_fabric_csv',
      'foundry_fabric_work',
      'foundry_fabric_work_live',
      'foundry_fabric_work_demo',
      'full_4iq',
      'full_4iq_web',
      'full_4iq_web_idle',
    ]
    for (const variant of variants) {
      expect(translations.ja[`workbench.iq_layer.${variant}`].length).toBeLessThanOrEqual(8)
      expect(translations.ja[`workbench.iq_layer.${variant}_source`].length).toBeLessThanOrEqual(12)
    }
    expect(screen.queryByText(/全 4IQ/)).not.toBeInTheDocument()
  })

  it('keeps the Web IQ intent across foundry_only and a page reload, but labels ④ only by what ran (B8 / R2-N3 / R2-N4)', async () => {
    // ① だけの再審査では Web IQ を実行しないため、結果に Web IQ の根拠・送信クエリは残らない
    const foundryOnlyCase = {
      ...LIVE_4IQ_CASE,
      revision: 3,
      iq_layer_mode: 'foundry_only',
      evidence_sources: [],
      iq_layer_statuses: LIVE_4IQ_CASE.iq_layer_statuses.map((status) =>
        status.layer === 'foundry_iq' ? status : { ...status, enabled: false, state: 'disabled', source: 'none', sent_queries: [] },
      ),
    }
    const reviewBodies: Record<string, unknown>[] = []
    mockWorkbenchApi(
      PHASE3_DOMAINS,
      sampleReturning(LIVE_4IQ_CASE, (url, init) => {
        if (url.endsWith('/api/workbench/cases') && !init?.method) {
          return new Response(
            JSON.stringify({ cases: [{ ...CASE_LIST_ITEM, case_id: 'case-live', domain_id: 'real_estate', title: PROPERTY_TITLE }] }),
            { status: 200 },
          )
        }
        // 再読込後に開き直すと、サーバーは enable_web_iq を記録しておらず ① の結果だけを返す
        if (url.endsWith('/api/workbench/cases/case-live') && !init?.method) {
          return new Response(JSON.stringify({ case: foundryOnlyCase }), { status: 200 })
        }
        if (!url.endsWith('/api/workbench/cases/case-live/review') || init?.method !== 'POST') return undefined
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        reviewBodies.push(body)
        const next = body.iq_layer_mode === 'foundry_only' ? foundryOnlyCase : { ...LIVE_4IQ_CASE, revision: 4 }
        return new Response(JSON.stringify({ case: next }), { status: 200 })
      }),
    )
    const fourthLabelKey = (bar: HTMLElement) => within(bar).getAllByRole('button')[3].getAttribute('data-iq-label-key')

    const { unmount } = render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const bar = screen.getByRole('group', { name: 'workbench.iq_layer.group_label' })
    expect(within(bar).getAllByRole('button').map((button) => button.getAttribute('data-iq-label-key'))).toEqual([
      'workbench.iq_layer.foundry_only',
      'workbench.iq_layer.foundry_fabric_live',
      'workbench.iq_layer.foundry_fabric_work_live',
      'workbench.iq_layer.full_4iq_web',
    ])
    expect(iqLayerButton(bar, 'full_4iq_web')).toHaveAttribute('title', 'workbench.iq_layer.full_4iq_web_hint')

    // Web IQ で審査した案件は、Web IQ を使わない段へ切り替えても Web IQ を有効にする意図を黙って外さない
    fireEvent.click(iqLayerButton(bar, 'foundry_only'))
    await waitFor(() => expect(iqLayerButton(bar, 'foundry_only')).toHaveAttribute('aria-pressed', 'true'))
    expect(reviewBodies[0]).toMatchObject({ iq_layer_mode: 'foundry_only', enable_web_iq: true })
    // ただし ④ のラベルは実行実績どおり。① の結果には Web IQ の実行がないため「＋現行法令（e-Gov）」に戻す
    expect(fourthLabelKey(bar)).toBe('workbench.iq_layer.full_4iq_web_idle')
    expect(iqLayerButton(bar, 'full_4iq_web_idle')).toHaveAttribute('title', 'workbench.iq_layer.full_4iq_web_idle_hint')

    // ページを再読込して案件を開き直しても、④ の再審査で Web IQ を引き継ぐ
    unmount()
    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    fireEvent.change(await screen.findByLabelText('workbench.recent.label'), { target: { value: 'case-live' } })
    const reloadedBar = await screen.findByRole('group', { name: 'workbench.iq_layer.group_label' })
    await waitFor(() => expect(iqLayerButton(reloadedBar, 'foundry_only')).toHaveAttribute('aria-pressed', 'true'))
    expect(fourthLabelKey(reloadedBar)).toBe('workbench.iq_layer.full_4iq_web_idle')

    fireEvent.click(iqLayerButton(reloadedBar, 'full_4iq_web_idle'))
    await waitFor(() => expect(reviewBodies).toHaveLength(2))
    expect(reviewBodies[1]).toMatchObject({ iq_layer_mode: 'full_4iq', enable_web_iq: true })
    // Web IQ が実際に外部照会した結果を受け取ってから「＋法令・Web IQ」と表示する
    await waitFor(() => expect(fourthLabelKey(reloadedBar)).toBe('workbench.iq_layer.full_4iq_web'))
    await waitFor(() => expect(liveStatus()).toHaveTextContent('workbench.iq_layer.announce'))
  })

  it('sends enable_web_iq only when Web IQ is enabled by the admin host, without claiming Web IQ ran (B8 / R2-N4)', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(REAL_ESTATE_CASE))

    render(<ReviewWorkbench t={t} enableWebIq />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    expect(findJsonBody(SAMPLE_CASE_URL)).toEqual({ ...REAL_ESTATE_SAMPLE_BODY, enable_web_iq: true })
    const bar = screen.getByRole('group', { name: 'workbench.iq_layer.group_label' })
    // 有効にしても審査結果に Web IQ の外部照会の実績がなければ、④ は「＋現行法令（e-Gov）」に留める
    expect(iqLayerButton(bar, 'full_4iq_web_idle')).toHaveAttribute('aria-pressed', 'true')
    expect(within(bar).getAllByRole('button').map((button) => button.getAttribute('data-iq-label-key'))).not.toContain(
      'workbench.iq_layer.full_4iq_web',
    )
  })

  it('forwards a silently acquired Work IQ delegated token only on review requests (B8)', async () => {
    vi.mocked(getDelegatedApiAuth).mockClear()
    vi.mocked(getDelegatedApiAuth).mockImplementation(async (options) => ({
      headers: {
        Authorization: 'Bearer test-token',
        ...(options?.includeWorkIqGraph ? { 'X-Work-IQ-Graph-Authorization': 'Bearer graph-token' } : {}),
      },
      status: 'ok',
    }))
    mockWorkbenchApi(
      PHASE3_DOMAINS,
      sampleReturning(REAL_ESTATE_CASE, (url, init) =>
        url.endsWith('/api/workbench/cases/case-re/review') && init?.method === 'POST'
          ? new Response(JSON.stringify({ case: { ...REAL_ESTATE_CASE, revision: 3, iq_layer_mode: 'foundry_only' } }), {
              status: 200,
            })
          : undefined,
      ),
    )

    try {
      render(<ReviewWorkbench t={t} />)
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')
      fireEvent.click(iqLayerButton(screen.getByRole('group', { name: 'workbench.iq_layer.group_label' }), 'foundry_only'))
      await waitFor(() => expect(findJsonBody('/api/workbench/cases/case-re/review')).toBeTruthy())

      const headersOf = (suffix: string, method?: string) =>
        (mockFetch.mock.calls.find(
          (c) => String(c[0]).endsWith(suffix) && (method === undefined || (c[1] as RequestInit | undefined)?.method === method),
        )?.[1] as RequestInit | undefined)?.headers as Record<string, string> | undefined
      expect(headersOf(SAMPLE_CASE_URL, 'POST')).toMatchObject({
        Authorization: 'Bearer test-token',
        'X-Work-IQ-Graph-Authorization': 'Bearer graph-token',
      })
      expect(headersOf('/api/workbench/cases/case-re/review', 'POST')).toMatchObject({
        'X-Work-IQ-Graph-Authorization': 'Bearer graph-token',
      })
      // 審査を実行しない要求（Pack 一覧）には Work IQ のトークンを付けない
      expect(headersOf('/api/domains')).not.toHaveProperty('X-Work-IQ-Graph-Authorization')
      // トークンは常に非対話で取得し、サインイン画面へ遷移させない
      for (const call of vi.mocked(getDelegatedApiAuth).mock.calls) expect(call[0]?.interactive).toBe(false)
    } finally {
      vi.mocked(getDelegatedApiAuth).mockImplementation(async () => SIGNED_IN_AUTH)
    }
  })

  it('discloses every query sent per 4IQ layer, including a zero-hit Foundry IQ search, without duplicates (N4)', async () => {
    const foundryQuery = 'Azure AI Search regulations-index: 価格表示 おとり広告'
    const egovQuery = 'e-Gov 法令 API v2: 327AC1000000176'
    const zeroHitCase = {
      ...REAL_ESTATE_CASE,
      evidence_sources: REAL_ESTATE_CASE.evidence_sources.filter((src) => src.source !== 'foundry_iq'),
      iq_layer_statuses: [
        { layer: 'foundry_iq', label: 'Foundry IQ', enabled: true, state: 'fallback', source: 'foundry_iq', used_in_verdict: false, note: '一致 0 件', sent_queries: [foundryQuery] },
        ...REAL_ESTATE_CASE.iq_layer_statuses.slice(1, 3),
        { layer: 'web_iq', label: 'Web IQ', enabled: true, state: 'disclosed', source: 'web_iq', used_in_verdict: false, note: '', sent_queries: [egovQuery] },
      ],
    }
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(zeroHitCase))

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    const details = screen.getByText('workbench.sources.summary').closest('details') as HTMLDetailsElement
    fireEvent.click(screen.getByText('workbench.sources.summary'))
    const queries = within(details).getByRole('list', { name: 'workbench.sources.queries_title' })
    const items = within(queries).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent(egovQuery)
    expect(items[1]).toHaveTextContent('Foundry IQ')
    expect(items[1]).toHaveTextContent(foundryQuery)
    expect(within(details).queryByText('workbench.sources.queries_none')).not.toBeInTheDocument()
  })

  it('labels a Work IQ query that ran but matched nothing as queried (no matches), not as unused (R4-N2)', async () => {
    const workIqQuery = 'Work IQ（Microsoft Graph Copilot Chat）: 物件 P-001 パークテラス中原 について…'
    const workIqRecord = {
      source: 'work_iq',
      state: 'fallback',
      title: 'Work IQ（関連する会議メモ・メールなし）',
      excerpt: 'Microsoft 365（会議メモ・メール・Teams）を照会しましたが、対象案件に該当する合意メモは見つかりませんでした',
      used_in_verdict: false,
      sent_queries: [workIqQuery],
    }
    const statusFor = (state: string) => ({
      layer: 'work_iq',
      label: 'Work IQ',
      enabled: true,
      state,
      source: state === 'no_match' ? 'work_iq' : 'none',
      used_in_verdict: false,
      note: '',
      sent_queries: [workIqQuery],
    })
    const caseFor = (state: string) => ({
      ...REAL_ESTATE_CASE,
      meeting_context_text: '',
      evidence_sources: [...REAL_ESTATE_CASE.evidence_sources.filter((src) => src.source !== 'work_iq_demo_note'), workIqRecord],
      iq_layer_statuses: REAL_ESTATE_CASE.iq_layer_statuses.map((status) => (status.layer === 'work_iq' ? statusFor(state) : status)),
    })

    for (const [state, expected, unexpected] of [
      ['no_match', 'workbench.evidence.work_iq_no_match', 'workbench.evidence.work_iq_unused'],
      ['unavailable', 'workbench.evidence.work_iq_unused', 'workbench.evidence.work_iq_no_match'],
    ] as const) {
      mockFetch.mockReset()
      mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(caseFor(state)))
      const { unmount } = render(<ReviewWorkbench t={t} />)
      await waitForPacks()
      loadSample()
      await findFindingId('REV-001')

      const details = screen.getByText('workbench.sources.summary').closest('details') as HTMLDetailsElement
      fireEvent.click(screen.getByText('workbench.sources.summary'))
      const queries = within(details).getByRole('list', { name: 'workbench.sources.queries_title' })
      const workIqItem = within(queries)
        .getAllByRole('listitem')
        .find((item) => item.textContent?.includes(workIqQuery)) as HTMLElement
      expect(workIqItem).toHaveTextContent(expected)
      expect(workIqItem).not.toHaveTextContent(unexpected)
      const chip = within(screen.getByRole('list', { name: 'workbench.evidence.sources_label' }))
        .getByText('Work IQ（関連する会議メモ・メールなし）')
        .closest('li')
      expect(chip).toHaveTextContent(expected)
      unmount()
    }
  })

  it('labels each ledger finding by its real source: Fabric IQ (structured) vs local ledger Excel (N6)', async () => {
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(LIVE_4IQ_CASE))

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    expect(findingCard('REV-001')).toHaveTextContent('workbench.evidence.fabric_iq_master')
    expect(findingCard('REV-001')).not.toHaveTextContent('workbench.evidence.master_data')
    expect(findingCard('REV-002')).toHaveTextContent('workbench.evidence.master_data')
    expect(findingCard('REV-002')).not.toHaveTextContent('workbench.evidence.fabric_iq_master')
    // Fabric IQ の構造化正本はライブ編集の対象にしない
    expect(screen.queryByRole('button', { name: 'workbench.master_cell.open' })).not.toBeInTheDocument()
  })

  it('re-sorts a rejected finding into 参考 without renumbering and clears the Work IQ hold badge (N8)', async () => {
    let current = REAL_ESTATE_CASE
    const reject = (findingId: string, staleBucket?: string) => {
      current = {
        ...current,
        revision: current.revision + 1,
        findings: current.findings.map((finding) =>
          finding.finding_id === findingId
            ? { ...finding, decision: 'rejected', decision_bucket: staleBucket ?? 'reference' }
            : finding,
        ),
      }
      return new Response(JSON.stringify({ case: current }), { status: 200 })
    }
    mockWorkbenchApi(
      PHASE3_DOMAINS,
      sampleReturning(REAL_ESTATE_CASE, (url, init) => {
        if (init?.method === undefined || init.method === 'GET') return undefined
        if (url.endsWith('/findings/REV-001')) return reject('REV-001')
        // 古いサーバーが却下後も要確認のバケットを返しても「参考」として扱う
        if (url.endsWith('/findings/REV-003')) return reject('REV-003', 'needs_review')
        return undefined
      }),
    )

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')
    expect(renderedFindingOrder()).toEqual(['REV-001', 'REV-002', 'REV-003', 'REV-004'])
    expect(within(findingCard('REV-003')).getByText('workbench.decision_bucket.work_iq_hold')).toBeInTheDocument()

    fireEvent.click(within(findingCard('REV-001')).getByRole('button', { name: 'workbench.decision.reject' }))
    await waitFor(() => expect(renderedFindingOrder()).toEqual(['REV-002', 'REV-003', 'REV-001', 'REV-004']))
    expect(findingCard('REV-001')).toHaveAttribute('data-decision-bucket', 'reference')

    fireEvent.click(within(findingCard('REV-003')).getByRole('button', { name: 'workbench.decision.reject' }))
    await waitFor(() => expect(renderedFindingOrder()).toEqual(['REV-002', 'REV-001', 'REV-003', 'REV-004']))
    const workIqCard = findingCard('REV-003')
    expect(workIqCard).toHaveAttribute('data-decision-bucket', 'reference')
    expect(within(workIqCard).getByText('workbench.decision_bucket.work_iq_hold_rejected')).toBeInTheDocument()
    expect(within(workIqCard).queryByText('workbench.decision_bucket.work_iq_hold')).not.toBeInTheDocument()
    const filters = screen.getByRole('group', { name: 'workbench.filter.group_label' })
    expect(within(filters).getByRole('button', { name: 'workbench.decision_bucket.reference3' })).toBeInTheDocument()
    expect(within(filters).getByRole('button', { name: 'workbench.decision_bucket.block_publish1' })).toBeInTheDocument()
  })
})

describe('ReviewWorkbench rubber-duck Round 2 fixes', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('forwards the silently acquired Work IQ delegated token when a typed draft is created and reviewed at once (R2-B7)', async () => {
    vi.mocked(getDelegatedApiAuth).mockClear()
    vi.mocked(getDelegatedApiAuth).mockImplementation(async (options) => ({
      headers: {
        Authorization: 'Bearer test-token',
        ...(options?.includeWorkIqGraph ? { 'X-Work-IQ-Graph-Authorization': 'Bearer graph-token' } : {}),
      },
      status: 'ok',
    }))
    mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) =>
      url.endsWith('/api/workbench/cases') && init?.method === 'POST'
        ? new Response(JSON.stringify({ case: SAMPLE_CASE }), { status: 201 })
        : undefined,
    )

    try {
      render(<ReviewWorkbench t={t} />)
      await waitForPacks()
      fireEvent.change(screen.getByLabelText('workbench.document.label'), { target: { value: '自社の提案原稿' } })
      fireEvent.click(screen.getByRole('button', { name: 'workbench.action.run_review' }))
      await waitFor(() => expect(findJsonBody('/api/workbench/cases')).toBeTruthy())

      expect(findJsonBody('/api/workbench/cases')).toMatchObject({ auto_review: true, document: '自社の提案原稿' })
      const createCall = mockFetch.mock.calls.find(
        (c) => String(c[0]).endsWith('/api/workbench/cases') && (c[1] as RequestInit | undefined)?.method === 'POST',
      )
      expect((createCall?.[1] as RequestInit).headers).toMatchObject({
        'Content-Type': 'application/json',
        Authorization: 'Bearer test-token',
        'X-Work-IQ-Graph-Authorization': 'Bearer graph-token',
      })
      expect(vi.mocked(getDelegatedApiAuth)).toHaveBeenCalledWith(
        expect.objectContaining({ interactive: false, includeWorkIqGraph: true }),
      )
      // トークンは常に非対話で取得し、サインイン画面へ遷移させない
      for (const call of vi.mocked(getDelegatedApiAuth).mock.calls) expect(call[0]?.interactive).toBe(false)
    } finally {
      vi.mocked(getDelegatedApiAuth).mockImplementation(async () => SIGNED_IN_AUTH)
    }
  })

  it('locks live editing of percent-formatted ledger cells and points to Excel instead (R2-B6)', async () => {
    const percentCitation = {
      ...PRICE_CITATION,
      cell_ref: 'J2',
      field_name: '手付金割合',
      expected_value: '5%',
      observed_value: '10%',
      raw_cell_value: '0.05',
      cell_kind: 'percent',
    }
    const percentCase = {
      ...REAL_ESTATE_CASE,
      findings: [{ ...REAL_ESTATE_CASE.findings[0], master_citation: percentCitation }, ...REAL_ESTATE_CASE.findings.slice(1)],
    }
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(percentCase))

    render(<ReviewWorkbench t={t} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    // 内部値 0.05 のセルへ「5」と書き込んで 500% にする事故を防ぐため、編集ボタンを無効にして Excel 側での編集を案内する
    const percentCard = findingCard('REV-001')
    const lockedButton = within(percentCard).getByRole('button', { name: 'workbench.master_cell.open' })
    expect(lockedButton).toBeDisabled()
    expect(lockedButton).toHaveAccessibleDescription('workbench.master_cell.percent_locked')
    expect(within(percentCard).getByText('workbench.master_cell.percent_locked')).toBeInTheDocument()
    fireEvent.click(lockedButton)
    expect(within(percentCard).queryByRole('form', { name: 'workbench.master_cell.form_label' })).not.toBeInTheDocument()

    // パーセント書式でない正本セルは従来どおり書き換えられる
    const textCard = findingCard('REV-002')
    expect(within(textCard).getByRole('button', { name: 'workbench.master_cell.open' })).toBeEnabled()
    expect(within(textCard).queryByText('workbench.master_cell.percent_locked')).not.toBeInTheDocument()
    expect(mockFetch.mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PATCH')).toBe(false)
  })
})

const PRODUCTIVITY_CASE = {
  ...SAMPLE_CASE,
  title: '2027年春 販売図面',
  findings: [
    SAMPLE_CASE.findings[0],
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-002',
      rule_id: 'MASTER-PRICE-MISMATCH',
      severity: 'high',
      decision_bucket: 'block_publish',
      detection_tier: 'master_data',
      title: '販売価格がマスターと不一致',
      location: 'L2',
      line_number: 2,
      original_excerpt: '4,980万円',
      issue: '物件一覧の販売価格と異なります。',
      suggested_replacement: '5,280万円',
      evidence_source: 'master_data',
      evidence_citation: '物件一覧 住戸価格!F2',
      master_citation: {
        filename: '物件一覧.xlsx',
        sheet_name: '住戸価格',
        cell_ref: 'F2',
        record_key: '301',
        field_name: '販売価格',
        expected_value: '5,280万円',
        observed_value: '4,980万円',
      },
    },
    {
      ...SAMPLE_CASE.findings[0],
      finding_id: 'REV-003',
      severity: 'low',
      decision_bucket: 'reference',
      title: 'ＡＢＣ表記の確認',
      location: 'L2',
      line_number: 2,
      suggested_replacement: null,
    },
  ],
}

type PatchRecord = { id: string; decision: string }

/** 3 件の指摘を持つ案件で審査を終え、採否の PATCH を記録しながら応答する（bodies を渡すと送信内容もすべて記録する） */
const renderProductivityCase = async (options: { initialCase?: object; bodies?: Record<string, unknown>[] } = {}) => {
  const patches: PatchRecord[] = []
  let current = (options.initialCase ?? PRODUCTIVITY_CASE) as typeof PRODUCTIVITY_CASE
  mockWorkbenchApi(SAMPLE_DOMAINS, (url, init) => {
    if (isCasesEndpoint(url) && init?.method === 'POST') {
      return new Response(JSON.stringify({ case: current }), { status: 201 })
    }
    if (url.includes('/findings/') && init?.method === 'PATCH') {
      const id = decodeURIComponent(url.split('/findings/')[1] ?? '')
      const body = JSON.parse(String(init.body)) as { decision: string }
      patches.push({ id, decision: body.decision })
      options.bodies?.push({ id, ...body })
      current = {
        ...current,
        revision: current.revision + 1,
        findings: current.findings.map((f) => (f.finding_id === id ? { ...f, decision: body.decision } : f)),
      }
      return new Response(JSON.stringify({ case: current }), { status: 200 })
    }
    return undefined
  })
  render(<ReviewWorkbench t={t} />)
  await waitForPacks()
  loadSample()
  await findFindingId('REV-003')
  return patches
}

const setClipboard = (writeText: ((text: string) => Promise<void>) | undefined) =>
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: writeText ? { writeText } : undefined })

describe('ReviewWorkbench Phase 8.5 productivity features', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  afterEach(() => {
    Reflect.deleteProperty(navigator, 'clipboard')
  })

  it('filters findings by NFKC keyword search with / to focus, Esc to clear, and a distinct no-results state', async () => {
    await renderProductivityCase()
    const search = screen.getByRole('searchbox', { name: '指摘を検索' })
    expect(search).toHaveAttribute('aria-keyshortcuts', '/')

    // / はワークベンチ内にフォーカスがあるときだけ検索欄へ移し、/ 自体は入力しない
    const editButton = within(findingCard('REV-001')).getByRole('button', { name: '編集して採用' })
    act(() => editButton.focus())
    expect(fireEvent.keyDown(editButton, { key: '/' })).toBe(false)
    expect(search).toHaveFocus()
    expect(search).toHaveValue('')

    // 全角・半角と大文字・小文字は NFKC 正規化でそろえる
    fireEvent.change(search, { target: { value: 'abc' } })
    expect(renderedFindingOrder()).toEqual(['REV-003'])
    // マスターのセル値（期待値・記載値）や行番号・ID も検索対象。空白区切りは AND
    fireEvent.change(search, { target: { value: '５，２８０万' } })
    expect(renderedFindingOrder()).toEqual(['REV-002'])
    fireEvent.change(search, { target: { value: 'rev-00 L2' } })
    expect(renderedFindingOrder()).toEqual(['REV-002', 'REV-003'])

    // 該当なしは「指摘なし」と区別して案内し、その場で検索をクリアできる
    fireEvent.change(search, { target: { value: '存在しない語' } })
    const noResults = screen.getByText('該当する指摘がありません').parentElement as HTMLElement
    expect(noResults).toHaveTextContent('「存在しない語」に一致する指摘は見つかりませんでした。')
    expect(screen.queryByText('workbench.findings.none')).not.toBeInTheDocument()
    fireEvent.click(within(noResults).getByRole('button', { name: '検索をクリア' }))
    expect(search).toHaveValue('')
    expect(search).toHaveFocus()
    expect(renderedFindingOrder()).toEqual(['REV-002', 'REV-001', 'REV-003'])

    // Esc は入力があれば消去し、空なら検索欄から離れる
    fireEvent.change(search, { target: { value: 'abc' } })
    fireEvent.keyDown(search, { key: 'Escape' })
    expect(search).toHaveValue('')
    expect(search).toHaveFocus()
    fireEvent.keyDown(search, { key: 'Escape' })
    expect(search).not.toHaveFocus()
  })

  it('copies a readable summary and single findings, never disabling the buttons, with status bubbles and toasts', async () => {
    const writeText = vi.fn(async (text: string) => {
      void text
    })
    setClipboard(writeText)
    await renderProductivityCase()

    const copyAll = screen.getByRole('button', { name: '指摘をコピー' })
    fireEvent.click(copyAll)
    await waitFor(() => expect(copyAll).toHaveAttribute('data-copied'))
    expect(copyAll).toBeEnabled()
    const summary = writeText.mock.calls[0][0]
    expect(summary.split('\n').slice(0, 2)).toEqual([
      '審査結果：2027年春 販売図面（第 2 版）',
      '指摘 3 件（公開不可 1 件 / 要確認 1 件 / 参考 1 件）・採用 0 件・未対応 3 件',
    ])
    expect(summary).toContain('1. 【公開不可】 L2 販売価格がマスターと不一致（REV-002）')
    expect(summary).toContain('   マスター照合：マスター「5,280万円」／資料「4,980万円」（物件一覧.xlsx / 住戸価格!F2）')
    expect(summary).not.toMatch(/workbench\.|[{}]/)
    const bubble = copyAll.nextElementSibling as HTMLElement
    expect(bubble).toHaveAttribute('role', 'status')
    expect(bubble).toHaveTextContent('コピーしました')
    const notifications = screen.getByRole('region', { name: '通知' })
    expect(within(notifications).getByText('指摘 3 件の要約をコピーしました')).toBeInTheDocument()

    // 同じ結果が続いても読み上げ直されるよう、直前と同じ文言には不可視のスペースを足す
    const firstMessage = bubble.textContent
    fireEvent.click(copyAll)
    await waitFor(() => {
      expect(bubble.textContent?.trim()).toBe('コピーしました')
      expect(bubble.textContent).not.toBe(firstMessage)
    })

    // 指摘カードごとのコピーは対象の ID とタイトルを名前に含め、1 件分だけを書き込む
    const cardCopy = within(findingCard('REV-002')).getByRole('button', {
      name: 'REV-002「販売価格がマスターと不一致」をコピー',
    })
    fireEvent.click(cardCopy)
    await waitFor(() => expect(cardCopy).toHaveAttribute('data-copied'))
    const single = writeText.mock.calls.at(-1)?.[0] ?? ''
    expect(single.split('\n')[0]).toBe('【公開不可】 L2 販売価格がマスターと不一致（REV-002）')
    expect(single).toContain('修正案：「4,980万円」→「5,280万円」')
    expect(single).not.toContain('REV-001')
    expect(within(notifications).getByText('REV-002 をコピーしました')).toBeInTheDocument()

    // 書き込みに失敗したら失敗を示し、再試行できるようボタンは有効のまま残す
    writeText.mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'))
    fireEvent.click(copyAll)
    await waitFor(() => expect(copyAll).toHaveAttribute('data-failed'))
    expect(copyAll).toBeEnabled()
    expect(copyAll).not.toHaveAttribute('data-copied')
    expect(bubble).toHaveTextContent('コピーできませんでした')
    expect(
      within(notifications).getByText('クリップボードに書き込めませんでした。ブラウザの権限を確認してください。'),
    ).toBeInTheDocument()
  })

  it('accepts, rejects and edits with a / r / e only inside the findings pane and toggles the shortcut help with ?', async () => {
    const patches = await renderProductivityCase()
    const acceptButtonOf = (id: string) => within(findingCard(id)).getByRole('button', { name: 'workbench.decision.accept' })

    // ペインの外・入力欄の中では単一キーのショートカットに反応しない
    fireEvent.keyDown(document.body, { key: 'a' })
    fireEvent.keyDown(screen.getByRole('searchbox', { name: '指摘を検索' }), { key: 'a' })
    expect(patches).toEqual([])

    // a: フォーカスのある指摘カードを採用し、そのカードを選択する
    const firstEdit = within(findingCard('REV-001')).getByRole('button', { name: '編集して採用' })
    act(() => firstEdit.focus())
    expect(fireEvent.keyDown(firstEdit, { key: 'a' })).toBe(false)
    await waitFor(() => expect(patches).toEqual([{ id: 'REV-001', decision: 'accepted' }]))
    expect(findingCard('REV-001')).toHaveAttribute('aria-current', 'true')
    await waitFor(() => expect(acceptButtonOf('REV-002')).toBeEnabled())

    // r: 却下
    const secondEdit = within(findingCard('REV-002')).getByRole('button', { name: '編集して採用' })
    act(() => secondEdit.focus())
    fireEvent.keyDown(secondEdit, { key: 'r' })
    await waitFor(() => expect(patches.at(-1)).toEqual({ id: 'REV-002', decision: 'rejected' }))
    await waitFor(() => expect(acceptButtonOf('REV-003')).toBeEnabled())

    // e: 編集欄を開いて置換テキストへフォーカスを移す。入力中の e は編集欄を閉じない
    const thirdEdit = within(findingCard('REV-003')).getByRole('button', { name: '編集して採用' })
    act(() => thirdEdit.focus())
    fireEvent.keyDown(thirdEdit, { key: 'e' })
    const replacement = await screen.findByLabelText('REV-003 replacement')
    await waitFor(() => expect(replacement).toHaveFocus())
    fireEvent.keyDown(replacement, { key: 'e' })
    expect(screen.getByLabelText('REV-003 replacement')).toBeInTheDocument()
    expect(thirdEdit).toHaveAttribute('aria-expanded', 'true')

    // ?: ショートカット一覧を開閉する（Esc・外側の押下でも閉じる）
    const helpButton = screen.getByRole('button', { name: 'キーボードショートカット' })
    act(() => thirdEdit.focus())
    fireEvent.keyDown(thirdEdit, { key: '?' })
    const help = screen.getByRole('group', { name: 'キーボードショートカット' })
    expect(helpButton).toHaveAttribute('aria-expanded', 'true')
    expect(within(help).getByText('選択中の指摘を採用')).toBeInTheDocument()
    expect(within(help).getByText('指摘を検索')).toBeInTheDocument()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('group', { name: 'キーボードショートカット' })).not.toBeInTheDocument()
    expect(helpButton).toHaveFocus()
    fireEvent.click(helpButton)
    expect(screen.getByRole('group', { name: 'キーボードショートカット' })).toBeInTheDocument()
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('group', { name: 'キーボードショートカット' })).not.toBeInTheDocument()

    // モーダルの <dialog> が開いている間は反応しない
    const dialog = document.createElement('dialog')
    dialog.setAttribute('open', '')
    document.body.append(dialog)
    try {
      act(() => firstEdit.focus())
      fireEvent.keyDown(firstEdit, { key: 'r' })
      fireEvent.keyDown(firstEdit, { key: '?' })
      expect(patches).toHaveLength(2)
      expect(screen.queryByRole('group', { name: 'キーボードショートカット' })).not.toBeInTheDocument()
    } finally {
      dialog.remove()
    }
  })

  it('keeps the card badge row lean, moves the review mode into the evidence disclosure, and adds a pane switcher and view toolbar', async () => {
    await renderProductivityCase()

    // 「公開不可」の隣に同じ意味の「重大」を重ねない（「要確認」の「注意」は残す）
    expect(within(findingCard('REV-002')).queryByText('重大')).not.toBeInTheDocument()
    expect(within(findingCard('REV-001')).getByText('注意')).toBeInTheDocument()

    // 審査方式は指摘一覧の見出しではなく、根拠の折りたたみ（開閉アニメーション付き）の中で示す
    const mode = document.querySelector('[data-review-mode]')
    expect(mode?.closest('details')).toHaveClass('wb-disclosure')

    // lg 未満の 1 列表示では資料と指摘一覧を切り替える
    const switcher = screen.getByRole('group', { name: '表示するペイン' })
    const documentButton = within(switcher).getByRole('button', { name: '資料' })
    const findingsButton = within(switcher).getByRole('button', { name: '指摘一覧（3）' })
    expect(documentButton).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(findingsButton)
    expect(findingsButton).toHaveAttribute('aria-pressed', 'true')
    expect(document.getElementById(documentButton.getAttribute('aria-controls') ?? '')).toHaveClass('max-lg:hidden')
    expect(document.getElementById(findingsButton.getAttribute('aria-controls') ?? '')).not.toHaveClass('max-lg:hidden')

    // 資料の表示切替は toolbar。focusgroup 非対応環境では矢印キーで移動する roving tabindex を入れる
    const toolbar = screen.getByRole('toolbar', { name: 'workbench.doc.view_label' })
    expect(toolbar).toHaveAttribute('focusgroup', 'toolbar wrap')
    const tabs = within(toolbar).getAllByRole('button')
    expect(tabs.map((tab) => tab.tabIndex)).toEqual([0, -1, -1, -1])
    act(() => tabs[0].focus())
    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' })
    expect(tabs[1]).toHaveFocus()
    expect(tabs.map((tab) => tab.tabIndex)).toEqual([-1, 0, -1, -1])
    fireEvent.keyDown(tabs[1], { key: 'End' })
    expect(tabs[3]).toHaveFocus()
    fireEvent.keyDown(tabs[3], { key: 'ArrowRight' })
    expect(tabs[0]).toHaveFocus()
    fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' })
    expect(tabs[3]).toHaveFocus()
    fireEvent.keyDown(tabs[3], { key: 'Home' })
    expect(tabs[0]).toHaveFocus()
  })
})

const VALID_APPROVAL = {
  approval_id: 'APR-0001',
  approved_revision: 2,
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
}

describe('ReviewWorkbench rubber-duck Round 3 shortcut and copy fixes', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  afterEach(() => {
    Reflect.deleteProperty(navigator, 'clipboard')
    Reflect.deleteProperty(window, 'matchMedia')
  })

  const acceptButtonOf = (id: string) => within(findingCard(id)).getByRole('button', { name: 'workbench.decision.accept' })
  const editButtonOf = (id: string) => within(findingCard(id)).getByRole('button', { name: '編集して採用' })

  it('never runs a / r / e on a selected finding that the search hides (B1)', async () => {
    const patches = await renderProductivityCase()
    const search = screen.getByRole('searchbox', { name: '指摘を検索' })
    fireEvent.click(findingCard('REV-002'))
    expect(findingCard('REV-002')).toHaveAttribute('aria-current', 'true')

    // 検索で 0 件にして「検索をクリア」へ移っても、隠れた REV-002 は却下・採用・編集しない（キーも消費しない）
    fireEvent.change(search, { target: { value: '存在しない語' } })
    expect(renderedFindingOrder()).toEqual([])
    const noResults = screen.getByText('該当する指摘がありません').parentElement as HTMLElement
    const clearButton = within(noResults).getByRole('button', { name: '検索をクリア' })
    act(() => clearButton.focus())
    expect(fireEvent.keyDown(clearButton, { key: 'r' })).toBe(true)
    expect(fireEvent.keyDown(clearButton, { key: 'a' })).toBe(true)
    expect(fireEvent.keyDown(clearButton, { key: 'e' })).toBe(true)

    // 一部だけが表示されているときも、表示外の選択中の指摘には実行しない
    fireEvent.change(search, { target: { value: 'abc' } })
    expect(renderedFindingOrder()).toEqual(['REV-003'])
    const inlineClear = within(search.parentElement as HTMLElement).getByRole('button', { name: '検索をクリア' })
    act(() => inlineClear.focus())
    expect(fireEvent.keyDown(inlineClear, { key: 'r' })).toBe(true)

    await act(async () => {})
    expect(patches).toEqual([])
    fireEvent.change(search, { target: { value: '' } })
    expect(findingCard('REV-002')).toHaveAttribute('aria-current', 'true')
    expect(screen.queryByLabelText('REV-002 replacement')).not.toBeInTheDocument()
  })

  it('moves focus with the j / k selection so a always targets the visibly selected finding (B2)', async () => {
    const patches = await renderProductivityCase()
    const staleButton = editButtonOf('REV-002')
    act(() => staleButton.focus())
    // カード内へフォーカスが入ると、そのカードが選択される
    expect(findingCard('REV-002')).toHaveAttribute('aria-current', 'true')

    // 表示順（公開不可 → 要確認 → 参考）で次の REV-001 を選び、フォーカスもカードへ移す
    expect(fireEvent.keyDown(staleButton, { key: 'j' })).toBe(false)
    expect(findingCard('REV-001')).toHaveAttribute('aria-current', 'true')
    expect(findingCard('REV-002')).not.toHaveAttribute('aria-current')
    expect(findingCard('REV-001')).toHaveAttribute('tabindex', '-1')
    expect(findingCard('REV-001')).toHaveFocus()

    // 以前の不具合の再現（REV-002 のボタンを起点にした a）でも、選択表示どおり REV-001 を採用する
    expect(fireEvent.keyDown(staleButton, { key: 'a' })).toBe(false)
    await waitFor(() => expect(patches).toEqual([{ id: 'REV-001', decision: 'accepted' }]))
    await waitFor(() => expect(acceptButtonOf('REV-002')).toBeEnabled())

    // k で戻ると、フォーカスと選択がそろって REV-002 へ移り、a は REV-002 を採用する
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'k' })
    expect(findingCard('REV-002')).toHaveFocus()
    expect(findingCard('REV-002')).toHaveAttribute('aria-current', 'true')
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'a' })
    await waitFor(() => expect(patches.at(-1)).toEqual({ id: 'REV-002', decision: 'accepted' }))
  })

  it('re-saves an edited replacement of an accepted finding with a, like the Accept button, and ignores e while saving (B3 / N1)', async () => {
    const bodies: Record<string, unknown>[] = []
    const acceptedCase = {
      ...PRODUCTIVITY_CASE,
      findings: PRODUCTIVITY_CASE.findings.map((f) => (f.finding_id === 'REV-001' ? { ...f, decision: 'accepted' } : f)),
    }
    const patches = await renderProductivityCase({ initialCase: acceptedCase, bodies })
    const editButton = editButtonOf('REV-001')
    act(() => editButton.focus())

    // 変更のない採用済みの指摘は送り直さない
    fireEvent.keyDown(editButton, { key: 'a' })
    await act(async () => {})
    expect(patches).toEqual([])

    // 置換案を編集してからボタンへ移って a を押すと、「採用」ボタンと同じく編集内容を保存する
    fireEvent.click(editButton)
    fireEvent.change(screen.getByLabelText('REV-001 replacement'), { target: { value: 'Microsoft Foundry（正式名称）' } })
    act(() => editButton.focus())
    expect(fireEvent.keyDown(editButton, { key: 'a' })).toBe(false)
    // 保存中（操作不可）の e では編集欄を閉じない
    expect(fireEvent.keyDown(editButton, { key: 'e' })).toBe(true)
    expect(editButton).toHaveAttribute('aria-expanded', 'true')
    await waitFor(() => expect(patches).toEqual([{ id: 'REV-001', decision: 'accepted' }]))
    expect(bodies[0]).toMatchObject({
      id: 'REV-001',
      decision: 'accepted',
      custom_replacement: 'Microsoft Foundry（正式名称）',
      delete_match: false,
    })
  })

  it('ignores single-key a / r on an approved revision while keeping the buttons available (N1)', async () => {
    const approvedCase = { ...PRODUCTIVITY_CASE, status: 'approved', approval_history: [VALID_APPROVAL] }
    const patches = await renderProductivityCase({ initialCase: approvedCase })
    const editButton = editButtonOf('REV-001')
    act(() => editButton.focus())

    expect(fireEvent.keyDown(editButton, { key: 'a' })).toBe(true)
    expect(fireEvent.keyDown(editButton, { key: 'r' })).toBe(true)
    await act(async () => {})
    expect(patches).toEqual([])
    // 意図して変更する場合はボタンから操作できる
    expect(acceptButtonOf('REV-001')).toBeEnabled()
  })

  it('switches the narrow layout to the findings pane on / and focuses the visible search box (N2)', async () => {
    await renderProductivityCase()
    const switcher = screen.getByRole('group', { name: '表示するペイン' })
    const documentButton = within(switcher).getByRole('button', { name: '資料' })
    const findingsButton = within(switcher).getByRole('button', { name: '指摘一覧（3）' })
    const findingsPane = document.getElementById(findingsButton.getAttribute('aria-controls') ?? '') as HTMLElement
    const search = screen.getByRole('searchbox', { name: '指摘を検索' })
    expect(documentButton).toHaveAttribute('aria-pressed', 'true')
    expect(findingsPane).toHaveClass('max-lg:hidden')

    const viewTab = within(screen.getByRole('toolbar', { name: 'workbench.doc.view_label' })).getAllByRole('button')[0]
    act(() => viewTab.focus())
    expect(fireEvent.keyDown(viewTab, { key: '/' })).toBe(false)
    expect(findingsButton).toHaveAttribute('aria-pressed', 'true')
    expect(findingsPane).not.toHaveClass('max-lg:hidden')
    expect(search).toHaveFocus()

    // lg 以上（2 ペイン表示）では表示中のペインを切り替えず、そのまま検索欄へ移る
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: (query: string) => ({ matches: query.includes('min-width'), media: query }),
    })
    fireEvent.click(documentButton)
    act(() => viewTab.focus())
    expect(fireEvent.keyDown(viewTab, { key: '/' })).toBe(false)
    expect(documentButton).toHaveAttribute('aria-pressed', 'true')
    expect(search).toHaveFocus()
  })

  it('switches the narrow layout to the findings pane on Alt+ArrowDown, focuses the selected card, and targets it with a (B2)', async () => {
    const patches = await renderProductivityCase()
    const switcher = screen.getByRole('group', { name: '表示するペイン' })
    const documentButton = within(switcher).getByRole('button', { name: '資料' })
    const findingsButton = within(switcher).getByRole('button', { name: '指摘一覧（3）' })
    const findingsPane = document.getElementById(findingsButton.getAttribute('aria-controls') ?? '') as HTMLElement
    const viewTab = within(screen.getByRole('toolbar', { name: 'workbench.doc.view_label' })).getAllByRole('button')[0]

    expect(documentButton).toHaveAttribute('aria-pressed', 'true')
    expect(findingsPane).toHaveClass('max-lg:hidden')

    act(() => viewTab.focus())
    expect(fireEvent.keyDown(viewTab, { key: 'ArrowDown', altKey: true })).toBe(false)
    expect(documentButton).toHaveAttribute('aria-pressed', 'false')
    expect(findingsButton).toHaveAttribute('aria-pressed', 'true')
    expect(findingsPane).not.toHaveClass('max-lg:hidden')
    const firstCard = findingCard('REV-002')
    expect(firstCard).toHaveAttribute('aria-current', 'true')
    expect(firstCard).toHaveFocus()

    // そのまま a を押すと、表示・フォーカス中の REV-002 だけが採用 PATCH の対象になる
    expect(fireEvent.keyDown(firstCard, { key: 'a' })).toBe(false)
    await waitFor(() => expect(patches).toEqual([{ id: 'REV-002', decision: 'accepted' }]))

    // 先頭の REV-002 を選択済みのまま資料ペインへ戻っても、Alt+ArrowUp で指摘ペインが再表示されカードへフォーカスする
    fireEvent.click(documentButton)
    expect(findingsPane).toHaveClass('max-lg:hidden')
    act(() => viewTab.focus())
    expect(fireEvent.keyDown(viewTab, { key: 'ArrowUp', altKey: true })).toBe(false)
    expect(findingsButton).toHaveAttribute('aria-pressed', 'true')
    expect(findingsPane).not.toHaveClass('max-lg:hidden')
    expect(firstCard).toHaveFocus()
  })

  it('copies a clearly marked filtered summary when the search hides every finding (B4)', async () => {
    const writeText = vi.fn(async (text: string) => {
      void text
    })
    setClipboard(writeText)
    await renderProductivityCase()
    fireEvent.change(screen.getByRole('searchbox', { name: '指摘を検索' }), { target: { value: '存在しない語' } })

    fireEvent.click(screen.getByRole('button', { name: '指摘をコピー' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    const summary = writeText.mock.calls[0][0]
    expect(summary.split('\n')[0]).toBe('審査結果：2027年春 販売図面（第 2 版） ［絞り込み表示：0 / 3 件］')
    expect(summary).toContain('現在の絞り込み条件に該当する指摘はありません（案件全体では対応が必要な指摘が 3 件あります）。')
    expect(summary).not.toContain('対応が必要な指摘はありません')
  })

  it('labels an attached CSV master as CSV on finding cards and evidence sources, matching the 4IQ bar (N6)', async () => {
    const csvCase = {
      ...REAL_ESTATE_CASE,
      master_dataset: { ...REAL_ESTATE_CASE.master_dataset, filename: '価格表.csv', available_sheets: [] },
      evidence_sources: REAL_ESTATE_CASE.evidence_sources.map((source) =>
        source.source === 'master_data' ? { ...source, title: '正本突合: 添付 CSV（50 行）' } : source,
      ),
      findings: [
        {
          ...REAL_ESTATE_CASE.findings[0],
          evidence_source: 'master_data',
          master_citation: { ...PRICE_CITATION, filename: '価格表.csv' },
        },
        ...REAL_ESTATE_CASE.findings.slice(1),
      ],
    }
    const tEvidence = (key: string) => (key.startsWith('workbench.evidence.') ? tJa(key) : key)
    mockWorkbenchApi(PHASE3_DOMAINS, sampleReturning(csvCase))

    render(<ReviewWorkbench t={tEvidence} />)
    await waitForPacks()
    loadSample()
    await findFindingId('REV-001')

    expect(findingCard('REV-001')).toHaveTextContent('添付 CSV（Fabric 未接続）')
    expect(findingCard('REV-001')).not.toHaveTextContent('添付 Excel')
    fireEvent.click(screen.getByText('workbench.sources.summary'))
    const sources = screen.getByRole('list', { name: tJa('workbench.evidence.sources_label') })
    expect(within(sources).getByText('正本突合: 添付 CSV（50 行）').closest('li')).toHaveTextContent(
      '添付 CSV（Fabric 未接続）',
    )
  })
})
