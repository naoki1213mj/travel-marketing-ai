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
  makePack('proposal_review', '社内提案書テンプレート'),
  makePack('retail_cpg', '小売・EC'),
  makePack('manufacturing', '製造業 B2B'),
  makePack('travel', '旅行・観光'),
  makePack('real_estate', '不動産'),
  makePack('legal_regulatory', '法令・規程・約款'),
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
    // 操作手順は赤入れビューと 2 本の主出力（Word 変更履歴・Excel 指摘対応表）に合わせ、ベンダー用語を使わない
    expect(steps[2]).toHaveTextContent('「採用した修正を反映」→「Word で出力（変更履歴付き）」と「Excel 指摘対応表」')
    expect(dialog).not.toHaveTextContent('局所反映')
    expect(dialog).not.toHaveTextContent('正式審査へ送る')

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

  it('leads with the primary real estate and legal / regulatory packs and keeps an e-Gov grounded, audit-ready legal talk track', () => {
    const props = renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    const industries = within(dialog).getAllByRole('radio').filter((radio) => radio.getAttribute('name')?.endsWith('-industry'))
    expect(industries).toHaveLength(7)
    expect(industries.slice(0, 2).map((radio) => radio.getAttribute('value'))).toEqual(['real_estate', 'legal_regulatory'])
    expect(industries.at(-1)).toHaveAccessibleName('社内提案書テンプレート')
    expect(dialog).toHaveTextContent('7 業種から選んで')

    fireEvent.click(within(dialog).getByRole('radio', { name: '法令・規程・約款' }))
    expect(within(dialog).getByRole('heading', { level: 2, name: '法令・規程・約款 の 3 分デモ台本' })).toBeInTheDocument()
    expect(dialog).toHaveTextContent('e-Gov 法令 API v2')
    expect(dialog).toHaveTextContent('施行日')
    expect(dialog).toHaveTextContent('消費者契約法で無効となる全部免責条項')
    expect(dialog).toHaveTextContent('個人情報保護法')
    expect(dialog).toHaveTextContent('特定商取引法')
    expect(dialog).toHaveTextContent('旧法令名称')
    expect(dialog).toHaveTextContent('原稿本文は送信しません')
    expect(dialog).toHaveTextContent('Word 変更履歴（赤入れ＋根拠コメント）')
    expect(dialog).toHaveTextContent('SHA-256')

    fireEvent.click(within(dialog).getByRole('button', { name: 'この業種のデモを今すぐ開始' }))
    expect(props.onStartDemo).toHaveBeenCalledWith('legal_regulatory')
  })

  it('answers the Microsoft 365 Copilot question first, as a complement rather than a competitor', () => {
    renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    expect(within(dialog).getByRole('heading', { level: 2, name: '顧客からよく出る 4 つの質問と誠実な返し方' })).toBeInTheDocument()
    const questions = Array.from(dialog.querySelectorAll('details > summary')).map((summary) => summary.textContent)
    expect(questions).toEqual([
      '「Microsoft 365 Copilot（Word / Copilot Studio）でも同じことができないの？」',
      '「AI が勝手に『適法』と判断しない？」',
      '「機密文書をクラウドに上げても大丈夫？」',
      '「精度は本当に出るの？」',
    ])

    const copilotFaq = within(dialog).getByText(questions[0] as string).closest('details') as HTMLDetailsElement
    expect(copilotFaq).not.toHaveAttribute('open')
    expect(copilotFaq).toHaveTextContent('競合ではなく「対外公開前の公式審査・赤入れ・監査承認」を担う補完関係')
    // Copilot Studio でも定型フローは組める点を認め、「漏れなく」のような過大表現はしない
    expect(copilotFaq).toHaveTextContent('Copilot Studio でも定型フローは組めますが')
    expect(copilotFaq).not.toHaveTextContent('漏れなく')
    expect(copilotFaq).toHaveTextContent('e-Gov 公式法令（本則条文・施行日参照）と画像ページ等の審査対象外表示を最初から統合')
    expect(copilotFaq).toHaveTextContent('OOXML レベルで原本書式を保った局所パッチ')
    expect(copilotFaq).toHaveTextContent('SHA-256 承認ハッシュ（変更時自動失効）')
    expect(copilotFaq).toHaveTextContent('過去 20〜50 件の PoC 定量評価まで一貫統制できる点が違い')
    expect(copilotFaq).toHaveTextContent('任意の AI 言い換え・文脈チェックは確率的な補助指摘として人の確認前提で扱います')
    expect(dialog).toHaveTextContent('内蔵の評価セット 35 件（7 業種 × 5 件）')
    expect(dialog).not.toHaveTextContent('30 件（6 業種 × 5 件）')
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
    // 審査ワークベンチの画面から Web IQ（外部検索）は使わないため、ON/OFF の説明はしない
    expect(dialog).toHaveTextContent('審査ワークベンチは外部 Web 検索を使わず、原稿本文を外部検索へ送信しません')
    expect(dialog).not.toHaveTextContent('Web IQ')
  })

  it('copies a clean customer URL (/?domain=) or an SE / admin URL (&admin=1) with feedback', async () => {
    renderGuide({ initialDomainId: 'retail_cpg' })
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })
    const urlField = within(dialog).getByRole('textbox', { name: '共有 URL' })
    expect(urlField).toHaveValue(shareUrl('domain=retail_cpg'))

    fireEvent.click(within(dialog).getByRole('button', { name: '顧客共有用 URL をコピー' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(shareUrl('domain=retail_cpg')))
    expect(await within(dialog).findByText(/コピーしました/)).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('radio', { name: /SE・管理者向け/ }))
    expect(urlField).toHaveValue(shareUrl('domain=retail_cpg&admin=1'))
    expect(within(dialog).queryByText(/コピーしました/)).not.toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'SE 用 URL をコピー' }))
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(shareUrl('domain=retail_cpg&admin=1')))
  })

  it('defaults to the real estate script and points to the standalone 4IQ showcase URL', () => {
    renderGuide({ initialDomainId: undefined })
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    expect(within(dialog).getByRole('radio', { name: '不動産' })).toBeChecked()
    expect(within(dialog).getByRole('textbox', { name: '共有 URL' })).toHaveValue(shareUrl('domain=real_estate'))
    const showcaseLink = within(dialog).getByRole('link', { name: '4IQ ショーケースを開く ↗' })
    expect(showcaseLink).toHaveAttribute('href', shareUrl('mode=showcase'))
    expect(showcaseLink).toHaveAttribute('target', '_blank')
    expect(showcaseLink).toHaveAttribute('rel', 'noopener noreferrer')
    expect(dialog).toHaveTextContent('?mode=showcase')
  })

  it('falls back to selecting the URL when the clipboard is unavailable', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    renderGuide()
    const dialog = screen.getByRole('dialog', { name: GUIDE_TITLE })

    fireEvent.click(within(dialog).getByRole('button', { name: '顧客共有用 URL をコピー' }))
    expect(await within(dialog).findByText(/クリップボードにコピーできませんでした/)).toBeInTheDocument()
  })
})
