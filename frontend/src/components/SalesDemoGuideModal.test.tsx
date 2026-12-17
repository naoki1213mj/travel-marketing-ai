import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DomainPackSummary } from '../lib/workbench-client'
import { SalesDemoGuideModal } from './SalesDemoGuideModal'

const GUIDE_TITLE = '3 分デモ台本・顧客共有 URL'

const makePack = (id: string, shortName: string): DomainPackSummary => ({
  id,
  version: '1.0.0',
  name: shortName,
  short_name: shortName,
  audience: '審査担当',
  description: `${shortName} の事前審査`,
  accent_color: '#0f6cbd',
  rule_count: 4,
  required_item_count: 2,
  sample_title: `${shortName} サンプル`,
  sample_document: `${shortName} の審査対象原稿`,
  sample_custom_regulation: '',
  sample_change_scenario: '',
})

const DOMAINS = [
  makePack('proposal_review', '営業提案・見積り'),
  makePack('retail_cpg', '小売・EC'),
  makePack('manufacturing', '製造業 B2B'),
  makePack('travel', '旅行・観光'),
  makePack('real_estate', '不動産'),
]

const shareUrl = (query: string) => `${window.location.origin}${window.location.pathname}?${query}`

describe('SalesDemoGuideModal', () => {
  const writeText = vi.fn<(text: string) => Promise<void>>()

  beforeEach(() => {
    writeText.mockReset()
    writeText.mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  })

  afterEach(() => {
    Reflect.deleteProperty(navigator, 'clipboard')
  })

  const renderGuide = (overrides: Partial<Parameters<typeof SalesDemoGuideModal>[0]> = {}) => {
    const props = {
      open: true,
      onClose: vi.fn(),
      onStartDemo: vi.fn(),
      domains: DOMAINS,
      initialDomainId: 'travel',
      ...overrides,
    }
    render(<SalesDemoGuideModal {...props} />)
    return props
  }

  it('opens as a native light-dismiss dialog with the 4-step talk track for the current industry', () => {
    const props = renderGuide()

    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })
    expect(dialog.tagName).toBe('DIALOG')
    expect(dialog).toHaveAttribute('open')
    expect(dialog).toHaveAttribute('closedby', 'any')
    expect(within(dialog).getByRole('radio', { name: '旅行・観光' })).toBeChecked()
    expect(within(dialog).getByRole('heading', { level: 2, name: '旅行・観光 の 3 分デモ台本' })).toBeInTheDocument()

    const steps = within(dialog).getAllByRole('listitem')
    expect(steps.map((step) => step.querySelector('time')?.textContent)).toEqual(['0:00', '0:45', '1:45', '2:30'])
    expect(steps[0]).toHaveTextContent('Before の痛み')
    expect(steps[1]).toHaveTextContent('根拠付き赤入れ')
    expect(steps[2]).toHaveTextContent('Word 変更履歴＆原本維持')
    expect(steps[3]).toHaveTextContent('4 週間 PoC クロージング')
    expect(steps[1]).toHaveTextContent('子ども無料')

    // 顧客からよく出る質問は、誠実な返し方を折りたたんで用意する
    expect(within(dialog).getByText('「AI が勝手に『適法』と判断しない？」')).toBeInTheDocument()
    expect(within(dialog).getByText('「機密文書をクラウドに上げても大丈夫？」')).toBeInTheDocument()
    expect(within(dialog).getByText('「精度は本当に出るの？」')).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: '3 分デモ台本を閉じる' }))
    expect(props.onClose).toHaveBeenCalledTimes(1)
  })

  it('switches the script by industry and starts the chosen demo', () => {
    const props = renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    fireEvent.click(within(dialog).getByRole('radio', { name: '小売・EC' }))
    expect(within(dialog).getByRole('heading', { level: 2, name: '小売・EC の 3 分デモ台本' })).toBeInTheDocument()
    expect(dialog).toHaveTextContent('業界No.1')
    expect(dialog).not.toHaveTextContent('子ども無料')

    fireEvent.click(within(dialog).getByRole('button', { name: 'この業種のデモを今すぐ開始' }))
    expect(props.onStartDemo).toHaveBeenCalledWith('retail_cpg')
  })

  it('disables the start button for an industry whose Domain Pack is not published here', () => {
    const props = renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    fireEvent.click(within(dialog).getByRole('radio', { name: '保険・金融' }))
    const start = within(dialog).getByRole('button', { name: 'この業種のデモを今すぐ開始' })
    expect(start).toBeDisabled()
    expect(start).toHaveAccessibleDescription(
      '選択した業種パックが利用できません。この環境には 保険・金融 の Domain Pack が公開されていません。',
    )
    fireEvent.click(start)
    expect(props.onStartDemo).not.toHaveBeenCalled()
  })

  it('keeps the start button disabled with loading guidance while Domain Packs are loading or unavailable', () => {
    const props = renderGuide({ domains: [] })
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    const start = within(dialog).getByRole('button', { name: 'この業種のデモを今すぐ開始' })
    expect(start).toBeDisabled()
    expect(start).toHaveAccessibleDescription('業務パックを読み込み中です…')
    fireEvent.click(start)
    expect(props.onStartDemo).not.toHaveBeenCalled()
    expect(props.onClose).not.toHaveBeenCalled()
    expect(dialog).toHaveAttribute('open')
  })

  it('explains deletion honestly: immediate removal from the app / API vs backup and soft-delete retention', () => {
    renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    expect(dialog).toHaveTextContent('「案件を削除」でアプリと API から即座に削除され')
    expect(dialog).toHaveTextContent('旧バージョンはライフサイクル管理ルールを設定しない限り残存')
    expect(dialog).not.toHaveTextContent('完全に消せます')
  })

  it('copies a clean customer URL (focus view) or an SE cockpit URL (presenter view) with feedback', async () => {
    renderGuide({ initialDomainId: 'retail_cpg' })
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })
    const urlField = within(dialog).getByRole('textbox', { name: '共有 URL' })
    expect(urlField).toHaveValue(shareUrl('domain=retail_cpg&focus=1'))

    fireEvent.click(within(dialog).getByRole('button', { name: '顧客共有用 URL をコピー' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(shareUrl('domain=retail_cpg&focus=1')))
    expect(await within(dialog).findByText(/コピーしました/)).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('radio', { name: /SE・商談向け/ }))
    expect(urlField).toHaveValue(shareUrl('domain=retail_cpg&presenter=1'))
    expect(within(dialog).queryByText(/コピーしました/)).not.toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'SE 用 URL をコピー' }))
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(shareUrl('domain=retail_cpg&presenter=1')))
  })

  it('falls back to selecting the URL when the clipboard is unavailable', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    fireEvent.click(within(dialog).getByRole('button', { name: '顧客共有用 URL をコピー' }))
    expect(await within(dialog).findByText(/クリップボードにコピーできませんでした/)).toBeInTheDocument()
  })
})
