import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  compilePackStudioRule,
  deletePackStudioPack,
  exportCustomPackJson,
  generatePackStudioDraft,
  listPackStudioPacks,
  previewPackStudioDraft,
  savePackStudioPack,
  uploadPackStudioDraft,
  type DomainPackSummary,
  type PackPreviewResult,
  type PackStudioDraft,
  type PackStudioSavedPack,
  type ReviewFinding,
  type StructuredRuleInput,
} from '../lib/workbench-client'
import { PackStudioModal } from './PackStudioModal'

vi.mock('../lib/workbench-client', () => ({
  compilePackStudioRule: vi.fn(),
  listPackStudioPacks: vi.fn(),
  generatePackStudioDraft: vi.fn(),
  uploadPackStudioDraft: vi.fn(),
  previewPackStudioDraft: vi.fn(),
  savePackStudioPack: vi.fn(),
  exportCustomPackJson: vi.fn(),
  deletePackStudioPack: vi.fn(),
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
  vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [] })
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
    expect(listPackStudioPacks).not.toHaveBeenCalled()

    rerender(<PackStudioModal open onClose={onClose} onPackPublished={vi.fn()} />)
    const modal = screen.getByRole('dialog', { name: TITLE })
    expect(document.activeElement).toBe(within(modal).getByRole('heading', { level: 1, name: TITLE }))
    await screen.findByText(/まだ保存済みのカスタム Pack はありません/)
    expect(listPackStudioPacks).toHaveBeenCalledTimes(1)

    fireEvent.click(within(modal).getByRole('button', { name: 'Rule Pack Studio を閉じる' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('extracts a draft from pasted policy, edits candidates, previews live and publishes the pack', async () => {
    const onPackPublished = vi.fn()
    const published = packSummary()
    vi.mocked(previewPackStudioDraft).mockResolvedValue(PREVIEW)
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: published, draft: { ...DRAFT, rules: [DRAFT.rules[0]] } })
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
    expect(savePackStudioPack).toHaveBeenCalledWith(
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
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary({ version: '1.1.0' }), draft: DRAFT })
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
    expect(savePackStudioPack).not.toHaveBeenCalled()

    fireEvent.change(within(manualCard).getByLabelText('ルール名'), { target: { value: '「絶対」の使用禁止' } })
    fireEvent.change(within(manualCard).getByLabelText('検出パターン（正規表現）'), { target: { value: '絶対' } })
    fireEvent.change(within(manualCard).getByLabelText('根拠条項（citation）'), { target: { value: '第6条' } })
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await screen.findByRole('status')
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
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
    const entry: PackStudioSavedPack = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack' },
    }
    vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [entry] })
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
    const entry: PackStudioSavedPack = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.2.0' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack', version: '1.2.0' },
    }
    vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [entry] })
    const conflict = Object.assign(new Error('version conflict'), { status: 409 })
    const republished = packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.3.0' })
    vi.mocked(savePackStudioPack)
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
    expect(vi.mocked(savePackStudioPack).mock.calls[0][1]).toEqual({ expected_version: '1.2.0' })
    // 再読み込みできるよう保存済み一覧を取り直す
    await waitFor(() => expect(listPackStudioPacks).toHaveBeenCalledTimes(2))

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(await screen.findByRole('status')).toHaveTextContent('「既存 Pack」v1.3.0 を公開しました。')
    expect(vi.mocked(savePackStudioPack).mock.calls[1][1]).toEqual({ expected_version: '1.2.0' })

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(3))
    expect(vi.mocked(savePackStudioPack).mock.calls[2][1]).toEqual({ expected_version: '1.3.0' })
  })

  it('loads, exports and deletes saved custom packs from the ribbon', async () => {
    const entry: PackStudioSavedPack = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack', version: '1.2.0' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack', version: '1.2.0' },
    }
    vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [entry] })
    vi.mocked(deletePackStudioPack).mockResolvedValue({ deleted: true, pack_id: 'saved-pack' })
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
    expect(deletePackStudioPack).not.toHaveBeenCalled()
    const confirm = within(item).getByRole('group', { name: '既存 Pack の削除確認' })
    fireEvent.click(within(confirm).getByRole('button', { name: '削除を確定' }))
    await waitFor(() => expect(onPackDeleted).toHaveBeenCalledWith('saved-pack'))
    expect(deletePackStudioPack).toHaveBeenCalledWith('saved-pack')
    expect(screen.queryByRole('listitem', { name: '既存 Pack' })).not.toBeInTheDocument()
  })
})

const ORG_ENTRY: PackStudioSavedPack = {
  summary: packSummary({
    id: 'org-real-estate-2026',
    name: '全社 不動産広告基準',
    version: '2.1.0',
    pack_tier: 'organization',
    scope: 'organization',
  }),
  draft: { ...DRAFT, id: 'org-real-estate-2026', name: '全社 不動産広告基準', version: '2.1.0' },
  scope: 'organization',
  published_by: '法務部 管理者',
  published_at: '2026-12-01T09:30:00+09:00',
  changelog: '二重価格表示のルールを追加',
}

function formRuleRegion() {
  return screen.getByRole('region', { name: 'フォームでルールを追加（正規表現不要）' })
}

describe('PackStudioModal v2 — form rule builder and organization scope', () => {
  it('adds all five business-form rule types through compile-rule without asking for regex', async () => {
    vi.mocked(compilePackStudioRule).mockImplementation(async (input: StructuredRuleInput) => {
      switch (input.rule_type) {
        case 'prohibited_phrases':
          // 既存 ID と重複しても、下書き内で一意な ID に振り直して追加する
          return {
            kind: 'domain_rule',
            domain_rule: {
              ...DRAFT.rules[0],
              rule_id: 'PS-NG-001',
              title: input.title,
              pattern: '(?:最安値|日本一)(?!保証制度)',
              citation: input.citation,
              suggested_replacement: input.replacement ?? null,
            },
          }
        case 'required_disclosure':
          return {
            kind: 'required_item',
            required_item: {
              ...DRAFT.required_items[0],
              rule_id: 'PS-FORM-REQ-001',
              title: input.title,
              required_groups: input.required_groups ?? {},
            },
          }
        case 'numeric_limit':
          return {
            kind: 'domain_rule',
            domain_rule: { ...DRAFT.rules[0], rule_id: 'PS-FORM-NUM-001', title: input.title, pattern: '(?:2[1-9]|[3-9]\\d)%' },
          }
        case 'master_column_check':
          return {
            kind: 'master_column_rule',
            master_column_rule: {
              rule_id: 'PS-FORM-MST-001',
              title: input.title,
              category: '組織基準（マスター列の照合）',
              severity: input.severity,
              citation: input.citation,
              key_column: input.master_key_column ?? '',
              target_column: input.master_target_column ?? '',
              tolerance_percent: input.tolerance_percent ?? 0,
              guidance: input.guidance ?? '',
            },
          }
        default:
          return { kind: 'guideline', guideline_text: `AI 文脈チェック観点: ${input.guideline_text}` }
      }
    })
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary(), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()

    // 抽出済みルールの正規表現は「詳細設定」に畳み、業務担当者には見せない
    const ngCard = screen.getByRole('article', { name: 'PS-NG-001' })
    expect(within(ngCard).getByText('詳細設定（正規表現を直接編集）').closest('details')).not.toHaveAttribute('open')

    const form = within(formRuleRegion())
    expect(form.getByLabelText('ルールの種類')).toHaveValue('prohibited_phrases')

    // 1. 禁止表現: 入力不足はサーバーへ送らない
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(form.getByRole('alert')).toHaveTextContent('ルール名を入力してください。')
    fireEvent.change(form.getByLabelText('ルール名・項目名'), { target: { value: '最上級表現の禁止' } })
    fireEvent.change(form.getByLabelText('根拠条項'), { target: { value: '広告規程 第3条' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(form.getByRole('alert')).toHaveTextContent('禁止する語句を 1 つ以上入力してください。')
    expect(compilePackStudioRule).not.toHaveBeenCalled()

    fireEvent.change(form.getByLabelText('重大度'), { target: { value: 'high' } })
    fireEvent.change(form.getByLabelText('禁止する語句（カンマ・改行区切り）'), { target: { value: '最安値、日本一\n最安値' } })
    fireEvent.change(form.getByLabelText('除外する正当な語句（任意・否定表現など）'), { target: { value: '最安値保証制度' } })
    fireEvent.change(form.getByLabelText('置換候補（任意）'), { target: { value: 'お手頃' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(await form.findByRole('status')).toHaveTextContent('「最上級表現の禁止」を下書きに追加しました。')
    expect(compilePackStudioRule).toHaveBeenLastCalledWith({
      rule_type: 'prohibited_phrases',
      category: '',
      severity: 'high',
      title: '最上級表現の禁止',
      citation: '広告規程 第3条',
      phrases: ['最安値', '日本一'],
      exceptions: ['最安値保証制度'],
      replacement: 'お手頃',
    })
    const addedCard = screen.getByRole('article', { name: 'PS-NG-001-2' })
    expect(within(addedCard).getByLabelText('ルール名')).toHaveValue('最上級表現の禁止')
    expect(within(addedCard).getByRole('switch', { name: /有効/ })).toBeChecked()
    // 続けて同じ規程から追加しやすいよう、根拠条項は残してルール固有の入力だけ消す
    expect(form.getByLabelText('禁止する語句（カンマ・改行区切り）')).toHaveValue('')
    expect(form.getByLabelText('根拠条項')).toHaveValue('広告規程 第3条')

    // 2. 必須記載
    fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'required_disclosure' } })
    fireEvent.change(form.getByLabelText('ルール名・項目名'), { target: { value: '取引態様の明示' } })
    fireEvent.change(form.getByLabelText('必須キーワード（1 行に「項目名: 語1, 語2」）'), {
      target: { value: '取引態様: 売主, 媒介\n免許番号：国土交通大臣' },
    })
    fireEvent.change(form.getByLabelText('追記の案内文（任意）'), { target: { value: '取引態様を追記してください。' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    await waitFor(() => expect(compilePackStudioRule).toHaveBeenCalledTimes(2))
    expect(compilePackStudioRule).toHaveBeenLastCalledWith({
      rule_type: 'required_disclosure',
      category: '',
      severity: 'high',
      title: '取引態様の明示',
      citation: '広告規程 第3条',
      required_groups: { 取引態様: ['売主', '媒介'], 免許番号: ['国土交通大臣'] },
      suggested_addition: '取引態様を追記してください。',
    })
    expect(await screen.findByText('必須確認 2 件')).toBeInTheDocument()
    expect(screen.getByLabelText('取引態様の明示')).toBeChecked()

    // 3. 数値・割引上限
    fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'numeric_limit' } })
    fireEvent.change(form.getByLabelText('ルール名・項目名'), { target: { value: '割引率の上限' } })
    fireEvent.change(form.getByLabelText('上限値'), { target: { value: '20' } })
    fireEvent.change(form.getByLabelText('単位'), { target: { value: '%' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(await screen.findByRole('article', { name: 'PS-FORM-NUM-001' })).toBeInTheDocument()
    expect(compilePackStudioRule).toHaveBeenLastCalledWith(
      expect.objectContaining({ rule_type: 'numeric_limit', category: '', max_value: 20, unit: '%' }),
    )

    // 4. マスター列の照合: ルール名・根拠条項を省略すると列名から補う
    fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'master_column_check' } })
    fireEvent.change(form.getByLabelText('ルール名（任意）'), { target: { value: '' } })
    fireEvent.change(form.getByLabelText('根拠条項（任意）'), { target: { value: '' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(form.getByRole('alert')).toHaveTextContent('マスターのキー列名と比較対象の列名を入力してください。')
    fireEvent.change(form.getByLabelText('マスターのキー列名'), { target: { value: '物件ID' } })
    fireEvent.change(form.getByLabelText('比較対象の列名'), { target: { value: '販売価格' } })
    fireEvent.change(form.getByLabelText('確認の案内（任意）'), { target: { value: '台帳の価格と一致させる' } })
    // 許容誤差は既定 0%（完全一致）。範囲外はサーバーへ送らない
    expect(form.getByLabelText('許容誤差（%・0 は完全一致）')).toHaveValue(0)
    fireEvent.change(form.getByLabelText('許容誤差（%・0 は完全一致）'), { target: { value: '60' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(form.getByRole('alert')).toHaveTextContent('許容誤差は 0〜50% の数値で入力してください。')
    expect(compilePackStudioRule).toHaveBeenCalledTimes(3)
    fireEvent.change(form.getByLabelText('許容誤差（%・0 は完全一致）'), { target: { value: '5' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    await waitFor(() => expect(compilePackStudioRule).toHaveBeenCalledTimes(4))
    expect(compilePackStudioRule).toHaveBeenLastCalledWith({
      rule_type: 'master_column_check',
      category: '',
      severity: 'high',
      title: 'マスター「販売価格」列の照合',
      citation: 'マスター（物件ID → 販売価格）',
      master_key_column: '物件ID',
      master_target_column: '販売価格',
      tolerance_percent: 5,
      guidance: '台帳の価格と一致させる',
    })
    // 返ったマスター列の照合ルールは AI 観点ではなく master_column_rules として一覧に出る
    const masterRules = await screen.findByRole('region', { name: 'マスター列の照合ルール（1 件）' })
    const masterItem = within(masterRules).getByRole('listitem', { name: 'マスター「販売価格」列の照合' })
    expect(masterItem).toHaveTextContent('物件ID')
    expect(masterItem).toHaveTextContent('許容誤差 ±5%')
    expect(within(masterItem).getByRole('button', { name: 'PS-FORM-MST-001 を削除' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /AI 文脈チェック観点（/ })).not.toBeInTheDocument()

    // 5. AI 文脈チェック観点は context_guidelines だけに持つ（規程要約へは書かない）
    fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'ai_context_guideline' } })
    expect(form.queryByLabelText('根拠条項')).not.toBeInTheDocument()
    fireEvent.change(form.getByLabelText('AI に確認させたい観点（自由記述）'), {
      target: { value: '将来の値上がりを示唆する言い回しを確認する' },
    })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(await form.findByRole('status')).toHaveTextContent('AI 文脈チェック観点を下書きに追加しました。')
    expect(compilePackStudioRule).toHaveBeenLastCalledWith(
      expect.objectContaining({
        rule_type: 'ai_context_guideline',
        title: 'AI 文脈チェック観点',
        guideline_text: '将来の値上がりを示唆する言い回しを確認する',
      }),
    )
    // 追加した観点は Step 2 で確認・編集できる
    const guidelines = screen.getByRole('region', { name: 'AI 文脈チェック観点（1 件）' })
    expect(within(guidelines).getByLabelText('AI 文脈チェック観点 1')).toHaveValue(
      'AI 文脈チェック観点: 将来の値上がりを示唆する言い回しを確認する',
    )

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    expect(saved.rules.map((rule) => rule.rule_id)).toEqual(['PS-NG-001', 'PS-AI-001', 'PS-NG-001-2', 'PS-FORM-NUM-001'])
    expect(saved.required_items.map((item) => item.rule_id)).toEqual(['PS-REQ-001', 'PS-FORM-REQ-001'])
    expect(saved.regulations_summary).toBe('広告表現の社内規程')
    expect(saved.context_guidelines).toEqual(['AI 文脈チェック観点: 将来の値上がりを示唆する言い回しを確認する'])
    expect(saved.master_column_rules).toEqual([
      {
        rule_id: 'PS-FORM-MST-001',
        title: 'マスター「販売価格」列の照合',
        category: '組織基準（マスター列の照合）',
        severity: 'high',
        citation: 'マスター（物件ID → 販売価格）',
        key_column: '物件ID',
        target_column: '販売価格',
        tolerance_percent: 5,
        guidance: '台帳の価格と一致させる',
      },
    ])
  })

  it('lets Pack admins publish organization-shared packs with the org- prefix, changelog and scoped delete', async () => {
    const privateEntry: PackStudioSavedPack = {
      summary: packSummary({ id: 'saved-pack', name: '既存 Pack' }),
      draft: { ...DRAFT, id: 'saved-pack', name: '既存 Pack' },
    }
    vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [ORG_ENTRY, privateEntry], can_manage_org_packs: true })
    const orgPublished = packSummary({ id: 'org-custom-ad-policy', scope: 'organization', pack_tier: 'organization' })
    vi.mocked(savePackStudioPack).mockResolvedValue({
      pack: orgPublished,
      draft: { ...DRAFT, id: 'org-custom-ad-policy' },
      scope: 'organization',
      published_by: '法務部 管理者',
      published_at: '2026-12-18T10:00:00+09:00',
      changelog: '初版を公開',
    })
    vi.mocked(deletePackStudioPack).mockResolvedValue({ deleted: true, pack_id: 'org-real-estate-2026' })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)

    const orgItem = await screen.findByRole('listitem', { name: '全社 不動産広告基準' })
    expect(within(orgItem).getByText('組織共有')).toBeInTheDocument()
    expect(orgItem).toHaveTextContent('公開: 法務部 管理者 · 2026-12-01 09:30')
    expect(orgItem).toHaveTextContent('二重価格表示のルールを追加')
    expect(within(screen.getByRole('listitem', { name: '既存 Pack' })).queryByText('組織共有')).not.toBeInTheDocument()

    await generateDraftFromText()
    const scope = screen.getByRole('group', { name: '公開範囲' })
    expect(within(scope).getByRole('radio', { name: '個人用 (private)' })).toBeChecked()
    expect(screen.queryByLabelText('変更内容メモ（changelog・任意）')).not.toBeInTheDocument()

    fireEvent.click(within(scope).getByRole('radio', { name: '組織共有 (organization · org-)' }))
    expect(screen.getByText('org-custom-ad-policy · v1.0.0')).toBeInTheDocument()
    // 個人用へ戻すと org- を外し、再度組織共有にすると付け直す
    fireEvent.click(within(scope).getByRole('radio', { name: '個人用 (private)' }))
    expect(screen.getByText('custom-ad-policy · v1.0.0')).toBeInTheDocument()
    fireEvent.click(within(scope).getByRole('radio', { name: '組織共有 (organization · org-)' }))
    fireEvent.change(screen.getByLabelText('変更内容メモ（changelog・任意）'), { target: { value: ' 初版を公開 ' } })

    fireEvent.click(screen.getByRole('button', { name: '組織共有 Pack として公開' }))
    expect(await screen.findByRole('status')).toHaveTextContent('v1.0.0 を公開しました。')
    expect(savePackStudioPack).toHaveBeenCalledWith(expect.objectContaining({ id: 'org-custom-ad-policy' }), {
      expected_version: undefined,
      scope: 'organization',
      changelog: '初版を公開',
    })
    const publishedItem = screen.getByRole('listitem', { name: '広告審査 Pack' })
    expect(within(publishedItem).getByText('組織共有')).toBeInTheDocument()
    expect(publishedItem).toHaveTextContent('公開: 法務部 管理者 · 2026-12-18 10:00')

    // 組織共有 Pack の削除は scope=organization を付けて送る
    fireEvent.click(within(orgItem).getByRole('button', { name: '削除' }))
    fireEvent.click(within(orgItem).getByRole('button', { name: '削除を確定' }))
    await waitFor(() => expect(deletePackStudioPack).toHaveBeenCalledWith('org-real-estate-2026', 'organization'))
  })

  it('keeps organization packs read-only and hides the scope selector for non-admin users', async () => {
    vi.mocked(listPackStudioPacks).mockResolvedValue({ packs: [ORG_ENTRY], can_manage_org_packs: false })
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary(), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)

    const orgItem = await screen.findByRole('listitem', { name: '全社 不動産広告基準' })
    expect(within(orgItem).getByText('組織共有')).toBeInTheDocument()
    expect(within(orgItem).getByRole('button', { name: 'JSON出力' })).toBeInTheDocument()
    expect(within(orgItem).queryByRole('button', { name: '編集' })).not.toBeInTheDocument()
    expect(within(orgItem).queryByRole('button', { name: '削除' })).not.toBeInTheDocument()

    await generateDraftFromText()
    expect(screen.queryByRole('group', { name: '公開範囲' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    expect(vi.mocked(savePackStudioPack).mock.calls[0][1]).toEqual({ expected_version: undefined })
  })

  it('keeps an added AI context check point in context_guidelines when the policy summary is already full', async () => {
    const fullSummary = 'あ'.repeat(1990)
    vi.mocked(generatePackStudioDraft).mockResolvedValue({ ...DRAFT, regulations_summary: fullSummary })
    vi.mocked(compilePackStudioRule).mockResolvedValue({
      kind: 'guideline',
      guideline_text: 'AI 文脈チェック観点: 利回りの前提条件を確認する',
    })
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary(), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('規程テキストを貼り付け'), { target: { value: POLICY } })
    fireEvent.click(screen.getByRole('button', { name: 'ルール候補を抽出' }))
    await screen.findByText('ルール候補 2 件')

    const form = within(formRuleRegion())
    fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'ai_context_guideline' } })
    fireEvent.change(form.getByLabelText('AI に確認させたい観点（自由記述）'), { target: { value: '利回りの前提条件を確認する' } })
    fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
    expect(await form.findByRole('status')).toHaveTextContent('AI 文脈チェック観点を下書きに追加しました。')
    expect(screen.getByText('AI 文脈チェック観点（1 件）')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    expect(saved.regulations_summary).toBe(fullSummary)
    expect(saved.context_guidelines).toEqual(['AI 文脈チェック観点: 利回りの前提条件を確認する'])
  })
})

const NO_ACTIVE_RULE_ERROR =
  '有効なルール・必須確認項目・マスター列の照合ルール・AI 文脈チェック観点のいずれかを 1 件以上残してください。'

function compileByType(input: StructuredRuleInput) {
  if (input.rule_type === 'master_column_check') {
    return {
      kind: 'master_column_rule' as const,
      master_column_rule: {
        rule_id: 'PS-FORM-MST-001',
        title: input.title,
        category: '組織基準（マスター列の照合）',
        severity: input.severity,
        citation: input.citation,
        key_column: input.master_key_column ?? '',
        target_column: input.master_target_column ?? '',
        tolerance_percent: input.tolerance_percent ?? 0,
        guidance: input.guidance ?? '',
      },
    }
  }
  return { kind: 'guideline' as const, guideline_text: `AI 文脈チェック観点: ${input.guideline_text}` }
}

function disableAllDeterministicRules() {
  for (const ruleId of ['PS-NG-001', 'PS-AI-001']) {
    fireEvent.click(within(screen.getByRole('article', { name: ruleId })).getByRole('switch', { name: /有効/ }))
  }
  fireEvent.click(screen.getByLabelText('問い合わせ先の明記'))
}

async function addGuideline(text: string) {
  const form = within(formRuleRegion())
  fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'ai_context_guideline' } })
  fireEvent.change(form.getByLabelText('AI に確認させたい観点（自由記述）'), { target: { value: text } })
  fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
  await form.findByRole('status')
}

/** マスター列の照合フォームを送信し、追加結果（成功の status またはエラーの alert）が出るまで待つ */
async function addMasterColumnRule(keyColumn: string, targetColumn: string, tolerance?: string) {
  const form = within(formRuleRegion())
  fireEvent.change(form.getByLabelText('ルールの種類'), { target: { value: 'master_column_check' } })
  fireEvent.change(form.getByLabelText('マスターのキー列名'), { target: { value: keyColumn } })
  fireEvent.change(form.getByLabelText('比較対象の列名'), { target: { value: targetColumn } })
  if (tolerance !== undefined) {
    fireEvent.change(form.getByLabelText('許容誤差（%・0 は完全一致）'), { target: { value: tolerance } })
  }
  fireEvent.click(form.getByRole('button', { name: 'ルールを追加' }))
  await waitFor(() => expect(form.queryByRole('status') ?? form.queryByRole('alert')).not.toBeNull())
}

describe('PackStudioModal Phase 7C — guideline-only / master-rule-only packs', () => {
  it('publishes a pack whose only content is an AI context check point once every deterministic rule is disabled', async () => {
    vi.mocked(compilePackStudioRule).mockImplementation(async (input: StructuredRuleInput) => compileByType(input))
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary(), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()
    disableAllDeterministicRules()

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(screen.getByText(NO_ACTIVE_RULE_ERROR)).toBeInTheDocument()
    expect(savePackStudioPack).not.toHaveBeenCalled()

    await addGuideline('利回りの前提条件を確認する')
    expect(screen.queryByText(NO_ACTIVE_RULE_ERROR)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/v1\.0\.0 を公開しました。/)).toBeInTheDocument()
    expect(screen.queryByText(NO_ACTIVE_RULE_ERROR)).not.toBeInTheDocument()

    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    expect(saved.rules.every((rule) => !rule.enabled)).toBe(true)
    expect(saved.required_items.every((item) => !item.enabled)).toBe(true)
    expect(saved.context_guidelines).toEqual(['AI 文脈チェック観点: 利回りの前提条件を確認する'])
    // 観点は規程要約へ書き込まず、context_guidelines と二重に持たない
    expect(saved.regulations_summary).toBe('広告表現の社内規程')
  })

  it('publishes a master-column-only pack with the tolerance entered in the form and rejects duplicate columns', async () => {
    vi.mocked(compilePackStudioRule).mockImplementation(async (input: StructuredRuleInput) => compileByType(input))
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary(), draft: DRAFT })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()
    disableAllDeterministicRules()

    await addMasterColumnRule('物件ID', '専有面積', '2.5')
    expect(compilePackStudioRule).toHaveBeenLastCalledWith(
      expect.objectContaining({
        rule_type: 'master_column_check',
        master_key_column: '物件ID',
        master_target_column: '専有面積',
        tolerance_percent: 2.5,
      }),
    )
    const masterRules = await screen.findByRole('region', { name: 'マスター列の照合ルール（1 件）' })
    expect(within(masterRules).getByRole('listitem', { name: 'マスター「専有面積」列の照合' })).toHaveTextContent('許容誤差 ±2.5%')

    // 同じ列の組み合わせは二重に追加しない
    await addMasterColumnRule('物件ID', '専有面積')
    expect(await within(formRuleRegion()).findByRole('alert')).toHaveTextContent(
      '「物件ID → 専有面積」のマスター列照合ルールは追加済みです。',
    )
    expect(screen.getByRole('region', { name: 'マスター列の照合ルール（1 件）' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    expect(saved.rules.some((rule) => rule.enabled)).toBe(false)
    expect(saved.master_column_rules).toEqual([
      expect.objectContaining({
        rule_id: 'PS-FORM-MST-001',
        key_column: '物件ID',
        target_column: '専有面積',
        tolerance_percent: 2.5,
      }),
    ])
    expect(saved.context_guidelines ?? []).toEqual([])
  })

  it('edits and removes individual AI context check points and master column rules', async () => {
    vi.mocked(compilePackStudioRule).mockImplementation(async (input: StructuredRuleInput) => compileByType(input))
    // サーバーは保存した下書きをそのまま返す（公開後も同じ観点・マスター列の照合ルールを編集し続けられる）
    vi.mocked(savePackStudioPack).mockImplementation(async (draft: PackStudioDraft) => ({ pack: packSummary(), draft }))
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)
    await generateDraftFromText()

    await addGuideline('利回りの前提条件を確認する')
    await addGuideline('将来の値上がりを示唆していないか確認する')
    await addMasterColumnRule('物件ID', '販売価格')
    await addMasterColumnRule('物件ID', '専有面積')

    const guidelines = screen.getByRole('region', { name: 'AI 文脈チェック観点（2 件）' })
    fireEvent.click(within(guidelines).getByRole('button', { name: 'AI 文脈チェック観点 1 を削除' }))
    const remaining = screen.getByRole('region', { name: 'AI 文脈チェック観点（1 件）' })
    const field = within(remaining).getByLabelText('AI 文脈チェック観点 1')
    expect(field).toHaveValue('AI 文脈チェック観点: 将来の値上がりを示唆していないか確認する')

    // 観点を空にしたまま公開しようとすると、削除か入力を促す
    fireEvent.change(field, { target: { value: '  ' } })
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    expect(screen.getByText('AI 文脈チェック観点 1: 内容を入力するか削除してください。')).toBeInTheDocument()
    expect(savePackStudioPack).not.toHaveBeenCalled()
    fireEvent.change(field, { target: { value: 'AI 文脈チェック観点: 将来の値上がりを断定していないか確認する' } })

    // 下書き内で一意になるよう振り直した ID で個別に削除できる
    const masterRules = screen.getByRole('region', { name: 'マスター列の照合ルール（2 件）' })
    fireEvent.click(within(masterRules).getByRole('button', { name: 'PS-FORM-MST-001 を削除' }))
    const masterRemaining = screen.getByRole('region', { name: 'マスター列の照合ルール（1 件）' })
    expect(within(masterRemaining).getByRole('listitem', { name: 'マスター「専有面積」列の照合' })).toBeInTheDocument()
    expect(within(masterRemaining).getByRole('button', { name: 'PS-FORM-MST-001-2 を削除' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    expect(saved.context_guidelines).toEqual(['AI 文脈チェック観点: 将来の値上がりを断定していないか確認する'])
    expect(saved.master_column_rules?.map((rule) => [rule.rule_id, rule.target_column])).toEqual([
      ['PS-FORM-MST-001-2', '専有面積'],
    ])

    // 最後の観点・マスター列の照合ルールも削除でき、一覧ごと消える
    fireEvent.click(screen.getByRole('button', { name: 'AI 文脈チェック観点 1 を削除' }))
    fireEvent.click(screen.getByRole('button', { name: 'PS-FORM-MST-001-2 を削除' }))
    expect(screen.queryByRole('region', { name: /AI 文脈チェック観点（/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /マスター列の照合ルール（/ })).not.toBeInTheDocument()
  })

  it('moves legacy check-point lines out of the policy summary when a saved pack is loaded so they are not duplicated', async () => {
    const legacyDraft: PackStudioDraft = {
      ...DRAFT,
      id: 'saved-pack',
      name: '既存 Pack',
      regulations_summary: [
        '広告表現の社内規程',
        'AI 文脈チェック観点: 利回りの前提を確認する',
        '正本突合観点: 正本の「物件ID」列で「販売価格」を確認する',
        'マスター照合観点: マスターの「物件ID」列で「専有面積」を確認する',
      ].join('\n'),
      context_guidelines: ['AI 文脈チェック観点: 利回りの前提を確認する'],
    }
    vi.mocked(listPackStudioPacks).mockResolvedValue({
      packs: [{ summary: packSummary({ id: 'saved-pack', name: '既存 Pack' }), draft: legacyDraft }],
    })
    vi.mocked(savePackStudioPack).mockResolvedValue({ pack: packSummary({ id: 'saved-pack', version: '1.1.0' }), draft: legacyDraft })
    render(<PackStudioModal open onClose={vi.fn()} onPackPublished={vi.fn()} />)

    const savedItem = await screen.findByRole('listitem', { name: '既存 Pack' })
    fireEvent.click(within(savedItem).getByRole('button', { name: '編集' }))
    // 旧形式（正本突合観点）と新形式（マスター照合観点）のどちらの観点行も規程要約から移す
    const guidelines = await screen.findByRole('region', { name: 'AI 文脈チェック観点（3 件）' })
    expect(within(guidelines).getAllByRole('textbox').map((field) => (field as HTMLTextAreaElement).value)).toEqual([
      'AI 文脈チェック観点: 利回りの前提を確認する',
      '正本突合観点: 正本の「物件ID」列で「販売価格」を確認する',
      'マスター照合観点: マスターの「物件ID」列で「専有面積」を確認する',
    ])

    fireEvent.click(within(guidelines).getByRole('button', { name: 'AI 文脈チェック観点 3 を削除' }))
    fireEvent.click(within(guidelines).getByRole('button', { name: 'AI 文脈チェック観点 2 を削除' }))
    fireEvent.click(screen.getByRole('button', { name: '専用 Pack として公開' }))
    await waitFor(() => expect(savePackStudioPack).toHaveBeenCalledTimes(1))
    const saved = vi.mocked(savePackStudioPack).mock.calls[0][0]
    // 削除した観点が規程要約に残って backend で復活しないよう、要約からも除いて送る
    expect(saved.regulations_summary).toBe('広告表現の社内規程')
    expect(saved.context_guidelines).toEqual(['AI 文脈チェック観点: 利回りの前提を確認する'])
  })
})
