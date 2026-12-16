import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  deleteCustomPack,
  exportCustomPackJson,
  generatePackStudioDraft,
  listCustomPacks,
  previewPackStudioDraft,
  saveCustomPack,
  uploadPackStudioDraft,
  type DomainPackSummary,
  type PackPreviewResult,
  type PackStudioDraft,
  type ReviewFinding,
  type SavedCustomPackEntry,
} from '../lib/workbench-client'
import { PackStudioModal } from './PackStudioModal'

vi.mock('../lib/workbench-client', () => ({
  listCustomPacks: vi.fn(),
  generatePackStudioDraft: vi.fn(),
  uploadPackStudioDraft: vi.fn(),
  previewPackStudioDraft: vi.fn(),
  saveCustomPack: vi.fn(),
  exportCustomPackJson: vi.fn(),
  deleteCustomPack: vi.fn(),
}))

const TITLE = 'Rule Pack Studio — 規程から5分で専用ルールパックを生成'
const POLICY = '第3条 広告では「業界No.1」を使用してはならない。\n第5条 問い合わせ先を明記すること。'

const DRAFT: PackStudioDraft = {
  id: 'custom-ad-policy',
  version: '1.0.0',
  name: '広告審査 Pack',
  short_name: '広告審査',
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
    {
      rule_id: 'PS-AI-001',
      category: '誇大表現',
      severity: 'medium',
      title: '誇大表現の可能性',
      pattern: '圧倒的',
      issue_template: '誇大表現「{match}」の可能性があります。',
      citation: '第4条 誇大な表現を避けること。',
      suggested_replacement: null,
      suggested_guidance: '客観的根拠を確認してください。',
      requires_evidence: true,
      source_clause: '',
      extraction_method: 'ai_candidate',
      enabled: true,
    },
  ],
  required_items: [
    {
      rule_id: 'PS-REQ-001',
      category: '必須記載',
      severity: 'medium',
      title: '問い合わせ先の明記',
      any_keywords: ['問い合わせ', '連絡先'],
      required_groups: { 連絡先: ['電話', 'メール'] },
      issue: '問い合わせ先が記載されていません。',
      citation: '第5条 問い合わせ先を明記すること。',
      suggested_addition: '問い合わせ先を追記してください。',
      source_clause: '第5条 問い合わせ先を明記すること。',
      extraction_method: 'deterministic',
      enabled: true,
    },
  ],
  unextracted_clauses: ['第9条 表現は品位を保つこと。'],
  sample_title: 'サンプル原稿',
  sample_document: '当社は業界No.1の品質です。',
  sample_custom_regulation: '',
  sample_change_scenario: '',
  ai_used: true,
  ai_model: 'gpt-5.4-mini',
  ai_note: 'AI 候補 1 件は人が確認してください。',
}

const PREVIEW_FINDING: ReviewFinding = {
  finding_id: 'REV-001',
  rule_id: 'PS-NG-001',
  category: '禁止表現',
  severity: 'medium',
  title: '「業界No.1」は使用禁止',
  location: 'L1',
  line_number: 1,
  match_start: 3,
  match_end: 9,
  original_excerpt: '業界No.1',
  issue: '社内規程で禁止されている表現「業界No.1」が含まれています。',
  evidence_source: 'pack_rule',
  evidence_citation: '第3条 広告では「業界No.1」を使用してはならない。',
  evidence_state: 'deterministic',
  requires_evidence: true,
  suggested_replacement: null,
  suggested_guidance: '当該表現を削除してください。',
  decision: 'pending',
  custom_replacement: null,
  delete_match: false,
  reviewer_comment: '',
  decided_at: null,
}

const PREVIEW: PackPreviewResult = {
  finding_count: 1,
  high_count: 0,
  medium_count: 1,
  low_count: 0,
  findings: [PREVIEW_FINDING],
  matched_rule_ids: ['PS-NG-001'],
  unmatched_rule_ids: ['PS-REQ-001'],
  unverified_rules: [],
}

function packSummary(overrides: Partial<DomainPackSummary> = {}): DomainPackSummary {
  return {
    id: 'custom-ad-policy',
    version: '1.0.0',
    name: '広告審査 Pack',
    short_name: '広告審査',
    audience: 'マーケ部',
    description: '社内広告規程から生成',
    accent_color: '#6d28d9',
    rule_count: 1,
    required_item_count: 1,
    sample_title: 'サンプル原稿',
    sample_document: '当社は業界No.1の品質です。',
    sample_custom_regulation: '',
    sample_change_scenario: '',
    is_custom: true,
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(listCustomPacks).mockResolvedValue([])
  vi.mocked(exportCustomPackJson).mockResolvedValue(undefined)
})

async function generateDraftFromText() {
  vi.mocked(generatePackStudioDraft).mockResolvedValue(DRAFT)
  fireEvent.change(screen.getByLabelText('規程テキストを貼り付け'), { target: { value: POLICY } })
  fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))
  await screen.findByText('ルール候補 2 件')
}

describe('PackStudioModal', () => {
  it('opens as a native closedby=any dialog with a level-1 title and closes through onClose', async () => {
    const onClose = vi.fn()
    const { rerender } = render(<PackStudioModal open={false} onClose={onClose} onPackPublished={vi.fn()} />)
    const dialog = document.querySelector('dialog.wb-modal') as HTMLDialogElement
    expect(dialog).not.toHaveAttribute('open')
    expect(dialog).not.toHaveAttribute('role')
    expect(dialog).not.toHaveAttribute('aria-modal')
    expect(dialog).toHaveAttribute('closedby', 'any')
    expect(listCustomPacks).not.toHaveBeenCalled()

    rerender(<PackStudioModal open onClose={onClose} onPackPublished={vi.fn()} />)
    const modal = screen.getByRole('dialog', { name: TITLE })
    expect(document.activeElement).toBe(within(modal).getByRole('heading', { level: 1, name: TITLE }))
    await screen.findByText(/まだ保存済みのカスタム Pack はありません/)
    expect(listCustomPacks).toHaveBeenCalledTimes(1)

    fireEvent.click(within(modal).getByRole('button', { name: 'Rule Pack Studio を閉じる' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('extracts a draft from pasted policy, edits candidates, previews live and publishes the pack', async () => {
    const onPackPublished = vi.fn()
    const published = packSummary()
    vi.mocked(previewPackStudioDraft).mockResolvedValue(PREVIEW)
    vi.mocked(saveCustomPack).mockResolvedValue({ pack: published, draft: { ...DRAFT, rules: [DRAFT.rules[0]] } })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={onPackPublished} />)

    fireEvent.change(screen.getByLabelText('Pack 名'), { target: { value: '広告審査 Pack' } })
    fireEvent.change(screen.getByLabelText('対象部門 / 読者'), { target: { value: 'マーケ部' } })
    await generateDraftFromText()

    expect(generatePackStudioDraft).toHaveBeenCalledWith({
      policy_text: POLICY,
      pack_name: '広告審査 Pack',
      audience: 'マーケ部',
      pack_id: undefined,
      enable_ai: false,
      review_model: undefined,
      sample_document: undefined,
    })
    expect(screen.getByText('必須確認 1 件')).toBeInTheDocument()
    expect(screen.getByText('未抽出（手動確認対象）1 条')).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('AI 候補 1 件は人が確認してください。')
    expect(screen.getByLabelText('試し当て用サンプル原稿')).toHaveValue('当社は業界No.1の品質です。')

    const ngCard = screen.getByRole('article', { name: 'PS-NG-001' })
    expect(within(ngCard).getByText('決定的抽出')).toBeInTheDocument()
    fireEvent.change(within(ngCard).getByLabelText('ルール名'), { target: { value: '「業界No.1」は使用禁止' } })
    fireEvent.change(within(ngCard).getByLabelText('重大度'), { target: { value: 'medium' } })
    const aiCard = screen.getByRole('article', { name: 'PS-AI-001' })
    expect(within(aiCard).getByText('AI候補（要人確認）')).toBeInTheDocument()
    fireEvent.click(within(aiCard).getByRole('switch', { name: /有効/ }))

    fireEvent.click(screen.getByRole('button', { name: '今すぐ試し当て' }))
    await screen.findByText('検出 1 件')
    const previewInput = vi.mocked(previewPackStudioDraft).mock.calls[0][0]
    expect(previewInput.sample_document).toBe('当社は業界No.1の品質です。')
    expect(previewInput.draft.rules[0]).toMatchObject({ title: '「業界No.1」は使用禁止', severity: 'medium', enabled: true })
    expect(previewInput.draft.rules[1].enabled).toBe(false)
    expect(screen.getByText('Medium 1')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: '検出したルール ID' })).getByText('PS-NG-001')).toBeInTheDocument()
    const results = screen.getByRole('list', { name: '試し当ての検出結果' })
    expect(within(results).getByText('業界No.1')).toBeInTheDocument()
    expect(within(results).getByText('根拠: 第3条 広告では「業界No.1」を使用してはならない。')).toBeInTheDocument()
    expect(within(ngCard).getByText('試し当てで検出')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(await screen.findByRole('status')).toHaveTextContent('「広告審査 Pack」v1.0.0 を公開しました。')
    // 新規作成の公開では expected_version を送らない
    expect(saveCustomPack).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'custom-ad-policy', sample_document: '当社は業界No.1の品質です。' }),
      { expected_version: undefined },
    )
    expect(onPackPublished).toHaveBeenCalledWith(published)
    expect(screen.getByRole('listitem', { name: '広告審査 Pack' })).toHaveTextContent('編集中')

    const exportButton = screen.getByRole('button', { name: 'JSON を書き出す' })
    fireEvent.click(exportButton)
    await waitFor(() => expect(exportButton).toBeEnabled())
    expect(exportCustomPackJson).toHaveBeenCalledWith('custom-ad-policy')
  })

  it('blocks publishing an incomplete manual rule and sends it once completed', async () => {
    vi.mocked(saveCustomPack).mockResolvedValue({ pack: packSummary({ version: '1.1.0' }), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()

    fireEvent.click(screen.getByRole('button', { name: 'ルールを手動追加' }))
    const manualCard = screen.getByRole('article', { name: 'PS-MAN-001' })
    expect(within(manualCard).getByText('手動追加')).toBeInTheDocument()
    expect(document.activeElement).toBe(within(manualCard).getByLabelText('ルール名'))

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('PS-MAN-001: ルール名を入力してください。')
    expect(alert).toHaveTextContent('PS-MAN-001: 検出パターンを入力してください。')
    expect(saveCustomPack).not.toHaveBeenCalled()

    fireEvent.change(within(manualCard).getByLabelText('ルール名'), { target: { value: '「絶対」の使用禁止' } })
    fireEvent.change(within(manualCard).getByLabelText('検出パターン（正規表現）'), { target: { value: '絶対' } })
    fireEvent.change(within(manualCard).getByLabelText('根拠条項（citation）'), { target: { value: '第6条' } })
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await screen.findByRole('status')
    const saved = vi.mocked(saveCustomPack).mock.calls[0][0]
    expect(saved.rules.at(-1)).toMatchObject({ rule_id: 'PS-MAN-001', pattern: '絶対', citation: '第6条', enabled: true })
  })

  it('uploads a policy file with the optional AI enrichment model', async () => {
    vi.mocked(uploadPackStudioDraft).mockResolvedValue({ draft: DRAFT, extracted_chars: 1234 })
    render(
      <PackStudioModal
        open
        onClose={vi.fn()}
        onPackPublished={vi.fn()}
        reviewModels={[
          { id: 'gpt-5.4-mini', role: 'standard', is_default: 'true' },
          { id: 'gpt-5.5', role: 'deep_reasoning', is_default: 'false' },
        ]}
      />,
    )

    const aiSwitch = screen.getByRole('switch', { name: 'AI で曖昧条項も候補抽出' })
    expect(aiSwitch).not.toBeChecked()
    expect(screen.queryByLabelText('抽出モデル')).not.toBeInTheDocument()
    fireEvent.click(aiSwitch)
    expect(screen.getByLabelText('抽出モデル')).toHaveValue('gpt-5.4-mini')
    fireEvent.change(screen.getByLabelText('抽出モデル'), { target: { value: 'gpt-5.5' } })

    const file = new File(['第3条 広告では「業界No.1」を使用してはならない。'], 'policy.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText('規程ファイル'), { target: { files: [file] } })
    expect(screen.getByText('policy.pdf')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))

    await screen.findByText('ファイルから 1,234 文字を抽出しました。')
    expect(uploadPackStudioDraft).toHaveBeenCalledWith(
      expect.objectContaining({ file, enable_ai: true, review_model: 'gpt-5.5' }),
    )
    expect(generatePackStudioDraft).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Pack 名')).toHaveValue('広告審査 Pack')
  })

  it('ignores late extraction responses that would overwrite a typed sample or a newly loaded pack', async () => {
    const entry: SavedCustomPackEntry = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack' },
    }
    vi.mocked(listCustomPacks).mockResolvedValue([entry])
    let resolveFirst: (draft: PackStudioDraft) => void = () => undefined
    let resolveSecond: (draft: PackStudioDraft) => void = () => undefined
    vi.mocked(generatePackStudioDraft)
      .mockImplementationOnce(() => new Promise((resolve) => (resolveFirst = resolve)))
      .mockImplementationOnce(() => new Promise((resolve) => (resolveSecond = resolve)))
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    const item = await screen.findByRole('listitem', { name: '既存 Pack' })

    fireEvent.change(screen.getByLabelText('規程テキストを貼り付け'), { target: { value: POLICY } })
    fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))
    expect(screen.getByRole('button', { name: '抽出中…' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('試し当て用サンプル原稿'), { target: { value: '手元の原稿です。' } })
    await act(async () => resolveFirst(DRAFT))
    expect(screen.getByText('ルール候補 2 件')).toBeInTheDocument()
    expect(screen.getByLabelText('試し当て用サンプル原稿')).toHaveValue('手元の原稿です。')

    fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))
    fireEvent.click(within(item).getByRole('button', { name: '編集' }))
    await act(async () => resolveSecond({ ...DRAFT, id: 'other-pack', name: '別の Pack' }))
    expect(screen.getByLabelText('Pack 名')).toHaveValue('既存 Pack')
    expect(screen.getByText('saved-pack · v1.0.0 · 保存済み Pack を編集中')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'ルール候補を抽出' })).toBeEnabled()
    // 保存済み Pack の読込では、無関係な貼り付け済み規程を残さない
    expect(screen.getByLabelText('規程テキストを貼り付け')).toHaveValue('')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('locks Step 1 while extracting and never lets a late extraction clobber draft edits', async () => {
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()

    let resolveLate: (draft: PackStudioDraft) => void = () => undefined
    vi.mocked(generatePackStudioDraft).mockImplementationOnce(() => new Promise((resolve) => (resolveLate = resolve)))
    fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))
    expect(screen.getByLabelText('Pack 名')).toBeDisabled()
    expect(screen.getByLabelText('対象部門 / 読者')).toBeDisabled()
    expect(screen.getByLabelText('規程テキストを貼り付け')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'ファイルを選択' })).toBeDisabled()

    const ngCard = screen.getByRole('article', { name: 'PS-NG-001' })
    fireEvent.change(within(ngCard).getByLabelText('ルール名'), { target: { value: '抽出中に編集したルール名' } })
    await act(async () => resolveLate({ ...DRAFT, name: '別の Pack', rules: [] }))

    expect(within(screen.getByRole('article', { name: 'PS-NG-001' })).getByLabelText('ルール名')).toHaveValue(
      '抽出中に編集したルール名',
    )
    expect(screen.getByLabelText('Pack 名')).toHaveValue('広告審査 Pack')
    expect(screen.getByRole('alert')).toHaveTextContent('抽出中に下書きが編集されたため、抽出結果は適用していません。')
    expect(screen.getByLabelText('Pack 名')).toBeEnabled()
    expect(screen.getByLabelText('規程テキストを貼り付け')).toBeEnabled()
  })

  it('sends the loaded version as expected_version, explains 409 conflicts, and chains the CAS version after publishing', async () => {
    const entry: SavedCustomPackEntry = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.2.0' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack', version: '1.2.0' },
    }
    vi.mocked(listCustomPacks).mockResolvedValue([entry])
    const conflict = Object.assign(new Error('version conflict'), { status: 409 })
    const republished = packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.3.0' })
    vi.mocked(saveCustomPack)
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce({ pack: republished, draft: { ...entry.draft, version: '1.3.0' } })
      .mockResolvedValueOnce({ pack: packSummary({ id: 'saved-pack', version: '1.4.0' }), draft: entry.draft })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)

    const item = await screen.findByRole('listitem', { name: '既存 Pack' })
    fireEvent.change(screen.getByLabelText('規程テキストを貼り付け'), { target: { value: '別部署の古い規程' } })
    fireEvent.click(within(item).getByRole('button', { name: '編集' }))
    expect(screen.getByLabelText('規程テキストを貼り付け')).toHaveValue('')

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      '別のタブまたは操作で新しいバージョンが公開されています。再読み込みしてから保存してください。',
    )
    expect(vi.mocked(saveCustomPack).mock.calls[0][1]).toEqual({ expected_version: '1.2.0' })
    // 再読み込みできるよう保存済み一覧を取り直す
    await waitFor(() => expect(listCustomPacks).toHaveBeenCalledTimes(2))

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(await screen.findByRole('status')).toHaveTextContent('「既存 Pack」v1.3.0 を公開しました。')
    expect(vi.mocked(saveCustomPack).mock.calls[1][1]).toEqual({ expected_version: '1.2.0' })

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(saveCustomPack).toHaveBeenCalledTimes(3))
    expect(vi.mocked(saveCustomPack).mock.calls[2][1]).toEqual({ expected_version: '1.3.0' })
  })

  it('loads, exports and deletes saved custom packs from the ribbon', async () => {
    const entry: SavedCustomPackEntry = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.2.0' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack', version: '1.2.0' },
    }
    vi.mocked(listCustomPacks).mockResolvedValue([entry])
    vi.mocked(deleteCustomPack).mockResolvedValue({ deleted: true, pack_id: 'saved-pack' })
    const onPackDeleted = vi.fn()
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} onPackDeleted={onPackDeleted} />)

    const item = await screen.findByRole('listitem', { name: '既存 Pack' })
    expect(item).toHaveTextContent('v1.2.0')
    fireEvent.click(within(item).getByRole('button', { name: '編集' }))
    expect(screen.getByLabelText('Pack 名')).toHaveValue('既存 Pack')
    expect(screen.getByRole('article', { name: 'PS-NG-001' })).toBeInTheDocument()
    expect(item).toHaveTextContent('編集中')

    const exportButton = within(item).getByRole('button', { name: 'JSON出力' })
    fireEvent.click(exportButton)
    await waitFor(() => expect(exportButton).toBeEnabled())
    expect(exportCustomPackJson).toHaveBeenCalledWith('saved-pack')

    fireEvent.click(within(item).getByRole('button', { name: '削除' }))
    expect(deleteCustomPack).not.toHaveBeenCalled()
    const confirm = within(item).getByRole('group', { name: '既存 Pack の削除確認' })
    fireEvent.click(within(confirm).getByRole('button', { name: '削除を確定' }))
    await waitFor(() => expect(onPackDeleted).toHaveBeenCalledWith('saved-pack'))
    expect(deleteCustomPack).toHaveBeenCalledWith('saved-pack')
    expect(screen.queryByRole('listitem', { name: '既存 Pack' })).not.toBeInTheDocument()
  })
})
