import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReviewCase } from '../lib/workbench-client'
import { AzureArchitectureModal } from './AzureArchitectureModal'

const TITLE = 'Azure 構成と処理の流れ'

const ACTIVE_CASE: ReviewCase = {
  case_id: 'case-001',
  domain_id: 'travel',
  pack_version: '1.0.0',
  revision: 3,
  title: '春の沖縄キャンペーン',
  source_filename: 'plan.docx',
  original_document: '本文',
  revised_document: '',
  custom_regulations: '',
  status: 'reviewed',
  evidence_sources: [
    { source: 'pack_rule', state: 'deterministic', title: '旅行 Pack ルールセット v1.0.0', excerpt: '', used_in_verdict: true },
    { source: 'foundry_iq', state: 'grounded', title: 'Foundry IQ KB（事前参照）', excerpt: '', used_in_verdict: false },
  ],
  findings: [],
  last_diff: '',
  apply_audit: null,
  storage_backend: 'cosmos',
  has_preserved_source_binary: true,
  source_binary_ext: 'docx',
  created_at: '2026-12-16T00:00:00+00:00',
  updated_at: '2026-12-16T00:00:00+00:00',
}

function getDialog() {
  return document.querySelector('dialog.arch-modal') as HTMLDialogElement
}

function getNode(id: string) {
  return document.querySelector(`[data-service="${id}"]`) as HTMLButtonElement
}

/** カードをグリッド座標どおりに並べたことにして、線の計測を通す */
function mockGridLayout() {
  const original = Element.prototype.getBoundingClientRect
  return vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this instanceof HTMLElement && this.classList.contains('arch-node')) {
      const column = Number(this.style.getPropertyValue('--column'))
      const row = Number(this.style.getPropertyValue('--row'))
      const left = column * 220
      const top = row * 130
      return { left, top, right: left + 180, bottom: top + 64, width: 180, height: 64, x: left, y: top, toJSON: () => ({}) } as DOMRect
    }
    if (this instanceof HTMLElement && this.classList.contains('arch-diagram')) {
      return { left: 0, top: 0, right: 1200, bottom: 520, width: 1200, height: 520, x: 0, y: 0, toJSON: () => ({}) } as DOMRect
    }
    return original.call(this)
  })
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AzureArchitectureModal', () => {
  it('opens as a native modal dialog with a level-1 title and closes through onClose', () => {
    const onClose = vi.fn()
    const { rerender } = render(<AzureArchitectureModal open={false} onClose={onClose} appMode="workbench" />)
    const dialog = getDialog()
    expect(dialog).not.toHaveAttribute('open')
    expect(dialog).not.toHaveAttribute('role')
    expect(dialog).not.toHaveAttribute('aria-modal')
    expect(dialog).toHaveAttribute('closedby', 'any')

    rerender(<AzureArchitectureModal open onClose={onClose} appMode="workbench" />)
    expect(dialog).toHaveAttribute('open')
    const modal = screen.getByRole('dialog', { name: TITLE })
    const heading = within(modal).getByRole('heading', { level: 1, name: TITLE })
    expect(document.activeElement).toBe(heading)

    fireEvent.click(within(modal).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))
    expect(onClose).toHaveBeenCalledTimes(1)

    rerender(<AzureArchitectureModal open={false} onClose={onClose} appMode="workbench" />)
    expect(dialog).not.toHaveAttribute('open')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('routes Escape (cancel) to onClose when no service detail is open', () => {
    const onClose = vi.fn()
    render(<AzureArchitectureModal open onClose={onClose} appMode="workbench" />)
    fireEvent(getDialog(), new Event('cancel', { cancelable: true }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('switches between the live demo and the recommended production architecture', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    const demoTab = screen.getByRole('button', { name: '現在の稼働構成（デモ）' })
    const productionTab = screen.getByRole('button', { name: '本番推奨構成（Japan East・閉域）' })
    expect(demoTab).toHaveAttribute('aria-pressed', 'true')
    expect(productionTab).toHaveAttribute('aria-pressed', 'false')
    expect(getNode('apim')).toHaveTextContent('Basic v2・SPA / MCP 中継')
    expect(getNode('blob')).toBeNull()

    fireEvent.click(productionTab)
    expect(productionTab).toHaveAttribute('aria-pressed', 'true')
    expect(demoTab).toHaveAttribute('aria-pressed', 'false')
    expect(getNode('blob')).toHaveTextContent('Azure Blob Storage')
    expect(getNode('blob')).toHaveTextContent('WORM 保管')
    expect(getNode('aca')).toHaveTextContent('内部 Ingress・最小 2 レプリカ・Entra 認証必須')
    expect(getNode('logicApps')).toHaveTextContent('Logic Apps + Microsoft Teams')
    expect(getNode('network')).toHaveTextContent('ExpressRoute / Private DNS / Azure Firewall')
    expect(getNode('webiq')).toHaveAttribute('data-disabled')
  })

  it('defaults the overlaid flow to the app mode and lets any flow be chosen', () => {
    const { unmount } = render(<AzureArchitectureModal open onClose={vi.fn()} appMode="pipeline" />)
    expect(screen.getByRole('button', { name: '生成パイプライン (4IQ)' })).toHaveAttribute('aria-pressed', 'true')
    unmount()

    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    expect(screen.getByRole('button', { name: '根拠付き審査・原本修正' })).toHaveAttribute('aria-pressed', 'true')
    // 判定に使わない Foundry IQ 事前照会は審査フローから外したため 4 ステップ
    expect(document.querySelectorAll('.arch-steps li')).toHaveLength(4)
    expect(screen.queryByRole('button', { name: /Foundry IQ に事前照会/ })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '全体' }))
    expect(screen.getByRole('button', { name: '全体' })).toHaveAttribute('aria-pressed', 'true')
    expect(document.querySelector('.arch-steps')).toBeNull()
    expect(document.querySelector('[data-dim]')).toBeNull()
  })

  it('highlights only the hovered step and dims unrelated services', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    fireEvent.click(screen.getByRole('button', { name: '承認・ハッシュ監査' }))
    const steps = document.querySelectorAll('.arch-steps li')
    expect(steps).toHaveLength(4)

    const diagram = document.querySelector('.arch-diagram') as HTMLElement
    expect(diagram).toHaveAttribute('data-flow', 'governance')
    const stepFour = screen.getByRole('button', { name: /Cosmos DB（PE 閉域）に保存し、案件が変われば承認を自動失効/ })
    fireEvent.mouseEnter(stepFour)
    expect(stepFour).toHaveAttribute('data-active')
    expect(diagram).toHaveAttribute('data-step', '4')
    expect(getNode('cosmos')).not.toHaveAttribute('data-dim')
    expect(getNode('aca')).not.toHaveAttribute('data-dim')
    expect(getNode('models')).toHaveAttribute('data-dim')
    expect(getNode('entra')).toHaveAttribute('data-dim')

    fireEvent.mouseLeave(stepFour)
    expect(diagram).not.toHaveAttribute('data-step')
    expect(getNode('entra')).not.toHaveAttribute('data-dim')
    expect(getNode('models')).toHaveAttribute('data-dim')

    const stepTwo = screen.getByRole('button', { name: /Office 反映の監査を確認/ })
    fireEvent.focus(stepTwo)
    expect(diagram).toHaveAttribute('data-step', '2')
    expect(getNode('aca').querySelector('[data-step-mark="2"]')).toHaveAttribute('data-active')
    expect(getNode('aca').querySelector('[data-step-mark="3"]')).not.toHaveAttribute('data-active')
    expect(getNode('cosmos')).toHaveAttribute('data-dim')
  })

  it('draws measured connections with numbered step badges for the selected flow', () => {
    mockGridLayout()
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    act(() => {
      window.dispatchEvent(new Event('resize'))
    })

    expect(screen.getByText('Azure East US 2（デモ環境）')).toBeInTheDocument()
    expect(screen.getByText('データ層 — Private Endpoint 閉域接続')).toBeInTheDocument()
    expect(document.querySelectorAll('line.arch-line')).toHaveLength(10)
    const userToApim = document.querySelector('line[data-link="user-apim"]')
    expect(userToApim).toHaveClass('arch-line--on')
    expect(userToApim?.getAttribute('marker-end')).toMatch(/^url\(#arch-.+-flow\)$/)
    expect(document.querySelector('line[data-link="aca-kv"]')).toHaveClass('arch-line--off')
    expect(document.querySelector('line[data-link="models-webiq"]')).toHaveClass('arch-line--optional')

    const linkMarks = Array.from(document.querySelectorAll('.arch-step-marks:not(.arch-step-marks--node)'))
    // 投入（1）とダウンロード（4）が同じ利用者 → APIM 経路を通る
    expect(linkMarks.map((mark) => mark.textContent)).toContain('14')
    // 審査フローは原稿を Foundry IQ へ送らないため、その経路は強調しない
    expect(document.querySelector('line[data-link="aca-foundryIq"]')).not.toHaveClass('arch-line--on')

    fireEvent.mouseEnter(screen.getByRole('button', { name: /1 件ずつ採否を決め、原本へ修正を反映/ }))
    expect(document.querySelector('line[data-link="aca-cosmos"]')).toHaveClass('arch-line--on')
    expect(userToApim).toHaveClass('arch-line--muted')
  })

  it('opens a service detail and closes only that detail with Escape', () => {
    const onClose = vi.fn()
    render(<AzureArchitectureModal open onClose={onClose} appMode="workbench" />)
    const cosmos = screen.getByRole('button', { name: /^Azure Cosmos DB/ })
    fireEvent.click(cosmos)
    expect(cosmos).toHaveAttribute('aria-expanded', 'true')

    const popover = screen.getByRole('dialog', { name: 'Azure Cosmos DB' })
    expect(cosmos).toHaveAttribute('aria-controls', popover.id)
    expect(within(popover).getByText('Azure Cosmos DB for NoSQL（サーバーレス）')).toBeInTheDocument()
    expect(within(popover).getByText('本番推奨での変更点')).toBeInTheDocument()
    expect(within(popover).getByText(/原本は Blob Storage（WORM）に分け/)).toBeInTheDocument()
    const heading = within(popover).getByRole('heading', { level: 3, name: 'Azure Cosmos DB' })
    expect(document.activeElement).toBe(heading)

    fireEvent.keyDown(heading, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: 'Azure Cosmos DB' })).toBeNull()
    expect(cosmos).toHaveAttribute('aria-expanded', 'false')
    expect(document.activeElement).toBe(cosmos)
    expect(getDialog()).toHaveAttribute('open')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('lets a native cancel request close an open detail before the modal', () => {
    const onClose = vi.fn()
    render(<AzureArchitectureModal open onClose={onClose} appMode="workbench" />)
    fireEvent.click(screen.getByRole('button', { name: /^Azure Key Vault/ }))
    expect(screen.getByRole('dialog', { name: 'Azure Key Vault' })).toBeInTheDocument()

    const cancel = new Event('cancel', { cancelable: true })
    fireEvent(getDialog(), cancel)
    expect(cancel.defaultPrevented).toBe(true)
    expect(screen.queryByRole('dialog', { name: 'Azure Key Vault' })).toBeNull()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('opens the step target detail and shows the demo difference in the production view', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    // Foundry IQ を使うのは 4IQ 生成パイプラインの規制チェックだけ
    fireEvent.click(screen.getByRole('button', { name: '生成パイプライン (4IQ)' }))
    fireEvent.click(screen.getByRole('button', { name: /Foundry IQ で規制チェックし、企画書を修正/ }))
    expect(screen.getByRole('dialog', { name: 'Foundry IQ' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '本番推奨構成（Japan East・閉域）' }))
    expect(screen.queryByRole('dialog', { name: 'Foundry IQ' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /^Azure Blob Storage/ }))
    const popover = screen.getByRole('dialog', { name: 'Azure Blob Storage' })
    expect(within(popover).getByText('デモ環境との違い')).toBeInTheDocument()
    expect(within(popover).getByText(/デモには Blob Storage がなく/)).toBeInTheDocument()

    fireEvent.click(within(popover).getByRole('button', { name: '閉じる' }))
    expect(screen.queryByRole('dialog', { name: 'Azure Blob Storage' })).toBeNull()
  })

  it('shows the live provenance of the active case in the demo view only', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" activeCase={ACTIVE_CASE} />)
    const live = screen.getByRole('region', { name: '今回の審査で実際に使った経路' })
    expect(within(live).getByText('案件「春の沖縄キャンペーン」 rev.3')).toBeInTheDocument()
    for (const label of [
      'Domain Pack v1.0.0（判定使用）',
      'Foundry IQ（参照のみ）',
      'AI 文脈補助（OFF）',
      'Web IQ（OFF・外部送信なし）',
      'Cosmos DB（ランタイム保存先）',
      '原本 .DOCX 保管済',
    ]) {
      expect(within(live).getByText(label)).toBeInTheDocument()
    }
    expect(live.querySelector('[data-live-item="foundryIq"]')).toHaveAttribute('data-status', 'reference')
    expect(live.querySelector('[data-live-item="webiq"]')).toHaveAttribute('data-status', 'idle')

    expect(getNode('foundryIq')).toHaveAttribute('data-live-status', 'reference')
    expect(getNode('webiq')).toHaveAttribute('data-live-status', 'idle')
    expect(getNode('cosmos')).toHaveAttribute('data-live-status', 'used')
    expect(getNode('aca')).toHaveAttribute('data-live-status', 'used')

    fireEvent.click(getNode('foundryIq'))
    expect(within(screen.getByRole('dialog', { name: 'Foundry IQ' })).getByText('今回の案件: 参照のみ')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '本番推奨構成（Japan East・閉域）' }))
    expect(screen.queryByRole('region', { name: '今回の審査で実際に使った経路' })).toBeNull()
    expect(document.querySelector('[data-live-status]')).toBeNull()
  })

  it('reports Web IQ and AI assist usage and an invalidated approval chain honestly', () => {
    const usedCase: ReviewCase = {
      ...ACTIVE_CASE,
      storage_backend: 'sqlite',
      has_preserved_source_binary: false,
      evidence_sources: [
        ...ACTIVE_CASE.evidence_sources,
        { source: 'web_iq', state: 'grounded', title: 'Web IQ 最新規程照会', excerpt: '', used_in_verdict: true },
        { source: 'foundry_llm', state: 'llm_contextual', title: 'Foundry AI 文脈補助', excerpt: '', used_in_verdict: true },
      ],
      approval_history: [
        {
          approval_id: 'a1',
          approved_revision: 2,
          approver_id: 'u1',
          approver_name: '審査部長',
          approver_auth_mode: 'delegated',
          approval_comment: '',
          approved_at: '2026-12-16T00:00:00+00:00',
          original_doc_sha256: 'a',
          revised_doc_sha256: 'b',
          findings_sha256: 'c',
          previous_chain_hash: '',
          chain_hash: 'd',
          valid: false,
          invalidated_reason: 'changed',
        },
      ],
      approval_chain_valid: true,
    }
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" activeCase={usedCase} />)
    const live = screen.getByRole('region', { name: '今回の審査で実際に使った経路' })
    expect(within(live).getByText('Web IQ（判定使用・原稿非送信）')).toBeInTheDocument()
    expect(within(live).getByText('AI 文脈補助（使用）')).toBeInTheDocument()
    expect(within(live).getByText('ローカル SQLite（Cosmos DB 未構成）')).toBeInTheDocument()
    expect(within(live).getByText('原本バイナリなし（テキスト審査）')).toBeInTheDocument()
    expect(live.querySelector('[data-live-item="approval"]')).toHaveAttribute('data-warning')
    expect(getNode('models')).toHaveAttribute('data-live-status', 'used')
    expect(getNode('cosmos')).toHaveAttribute('data-live-status', 'idle')
    expect(getNode('entra')).toHaveAttribute('data-live-status', 'used')
  })

  it('states the data boundaries explicitly', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    const section = screen.getByRole('region', { name: 'データ境界と守り方' })
    expect(
      within(section).getByText(/審査ワークベンチの決定的審査.*原稿本文や持ち込み規程を Foundry IQ や外部 AI へ一切送信しません/),
    ).toBeInTheDocument()
    expect(within(section).getByText(/Web IQ（外部検索）は審査ワークベンチの UI からは無効化されています/)).toBeInTheDocument()
    const table = within(section).getByRole('table')
    for (const data of ['Office 原本', '原稿・独自規程・採否', '規制検索クエリ（4IQ ショーケースのみ）', '原稿・規程の一部', 'Pack名・規制カテゴリのみ', 'M365情報']) {
      expect(within(table).getByRole('rowheader', { name: data })).toBeInTheDocument()
    }
  })

  it('keeps the cost breakdown closed until asked and opens a service-by-service estimate', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    const toggle = screen.getByRole('button', { name: '進め方と月額費用の目安' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('① デモ・初回体験')).toBeNull()

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('① デモ・初回体験').closest('li')).toHaveAttribute('aria-current', 'step')
    expect(screen.getByText('② 4週間 PoC（実案件 20〜50件）')).toBeInTheDocument()
    expect(screen.getByText('③ 部門本番（Japan East 閉域）')).toBeInTheDocument()

    const amount = screen.getByRole('button', { name: /約 \$330 \/ 月.*デモ構成（Fabric なし）/ })
    fireEvent.click(amount)
    expect(amount).toHaveAttribute('aria-expanded', 'true')
    const breakdown = screen.getByRole('region', { name: /デモ構成（Fabric なし）/ })
    const table = within(breakdown).getByRole('table')
    expect(within(table).getByRole('rowheader', { name: /Azure API Management/ })).toBeInTheDocument()
    expect(within(table).getByText('約 $150 / 月')).toBeInTheDocument()
    expect(within(table).getByText('約 $74 / 月')).toBeInTheDocument()
    expect(within(table).getByRole('rowheader', { name: '合計' }).closest('tr')).toHaveTextContent('約 $330 / 月')

    fireEvent.click(screen.getByRole('button', { name: /Fabric F64 を常時稼働/ }))
    const always = screen.getByRole('region', { name: /Fabric F64 を常時稼働/ })
    expect(within(always).getByText('約 $8,410 / 月')).toBeInTheDocument()

    fireEvent.click(within(always).getByRole('button', { name: '閉じる' }))
    expect(screen.queryByRole('region', { name: /Fabric F64 を常時稼働/ })).toBeNull()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /Fabric F64 を常時稼働/ }))
  })

  it('reflects the backend architecture summary in the demo view', () => {
    render(
      <AzureArchitectureModal
        open
        onClose={vi.fn()}
        appMode="workbench"
        architectureSummary={{
          environment: 'production',
          storage_backend: 'cosmos',
          max_cosmos_binary_bytes: 1_500_000,
          search_configured: true,
          fabric_configured: false,
          require_authenticated_owner: false,
          review_models: [
            { id: 'gpt-5.4-mini', role: 'fast', is_default: 'true' },
            { id: 'gpt-6.1-sol', role: 'deep', is_default: 'false' },
          ],
          domain_count: 4,
        }}
      />,
    )
    expect(getNode('cosmos')).toHaveTextContent('原本≦1.5MB')
    const settings = screen.getByRole('region', { name: 'このデモの構成状態' })
    expect(within(settings).getByText('Foundry IQ（4IQ ショーケース用）').nextElementSibling).toHaveTextContent('構成済み')
    expect(within(settings).getByText('Microsoft Fabric').nextElementSibling).toHaveTextContent('未構成')
    expect(within(settings).getByText('任意（匿名デモ利用可）')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^Foundry Models/ }))
    expect(
      within(screen.getByRole('dialog', { name: 'Foundry Models' })).getByText(/gpt-5\.4-mini（既定）・gpt-6\.1-sol/),
    ).toBeInTheDocument()
  })

  it('localizes the key headers and tabs', () => {
    render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" locale="en" />)
    expect(screen.getByRole('dialog', { name: 'Azure architecture & data flow' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Live demo deployment' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Evidence-based review & source patch' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('region', { name: 'Data boundaries & safeguards' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rollout path & monthly cost' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('resets the view and flow each time it is reopened', () => {
    const { rerender } = render(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    fireEvent.click(screen.getByRole('button', { name: '本番推奨構成（Japan East・閉域）' }))
    fireEvent.click(screen.getByRole('button', { name: '全体' }))

    rerender(<AzureArchitectureModal open={false} onClose={vi.fn()} appMode="workbench" />)
    rerender(<AzureArchitectureModal open onClose={vi.fn()} appMode="workbench" />)
    expect(screen.getByRole('button', { name: '現在の稼働構成（デモ）' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '根拠付き審査・原本修正' })).toHaveAttribute('aria-pressed', 'true')
  })
})
