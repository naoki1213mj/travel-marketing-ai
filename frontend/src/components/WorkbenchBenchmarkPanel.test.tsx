import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as client from '../lib/workbench-client'
import type {
  BenchmarkInputCase,
  BenchmarkReport,
  DocxGapAnalysisReport,
  DocxGroundTruthExtraction,
} from '../lib/workbench-client'
import { WorkbenchBenchmarkPanel } from './WorkbenchBenchmarkPanel'

vi.mock('../lib/workbench-client', () => ({
  runWorkbenchBenchmark: vi.fn(),
  downloadBenchmarkTemplate: vi.fn(),
  importBenchmarkXlsx: vi.fn(),
  downloadPocEvaluationReport: vi.fn(),
  extractDocxGroundTruth: vi.fn(),
  runDocxGapAnalysis: vi.fn(),
}))

const runWorkbenchBenchmark = vi.mocked(client.runWorkbenchBenchmark)
const downloadBenchmarkTemplate = vi.mocked(client.downloadBenchmarkTemplate)
const importBenchmarkXlsx = vi.mocked(client.importBenchmarkXlsx)
const downloadPocEvaluationReport = vi.mocked(client.downloadPocEvaluationReport)
const extractDocxGroundTruth = vi.mocked(client.extractDocxGroundTruth)
const runDocxGapAnalysis = vi.mocked(client.runDocxGapAnalysis)

const t = (key: string) => key

const REGRESSION_REPORT: BenchmarkReport = {
  domain_id: 'retail_cpg',
  pack_version: '1.2.0',
  pack_name: '小売・EC 審査',
  evaluation_mode: 'golden_regression',
  total_cases: 5,
  clean_control_cases: 1,
  true_positives: 11,
  false_negatives: 1,
  false_positives: 1,
  recall: 0.9167,
  precision: 0.9167,
  false_positive_rate: 0.0833,
  clean_control_pass_rate: 1,
  avg_elapsed_ms: 3.2,
  total_elapsed_ms: 16,
  avg_manual_minutes: null,
  estimated_minutes_saved_per_case: null,
  poc_pass_threshold_recall: 0.9,
  poc_gate_passed: true,
  case_results: [
    {
      case_id: 'GOLD-01',
      title: '最上級表現',
      is_clean_control: false,
      expected_rule_ids: ['RET-001'],
      detected_rule_ids: ['RET-001'],
      matched_rule_ids: ['RET-001'],
      missed_rule_ids: [],
      false_positive_rule_ids: [],
      passed: true,
    },
  ],
  missed_summary: [],
  disclaimer: 'regression disclaimer',
}

const IMPORTED_CASES: BenchmarkInputCase[] = [
  { case_id: 'POC-01', title: '春 POP', document: '業界No.1 の保湿力！', expected_rule_ids: ['RET-001'], manual_review_minutes: 40 },
  { case_id: 'POC-02', title: '正常チラシ', document: '保湿クリーム新発売', expected_rule_ids: [], is_clean_control: true },
]

const IMPORT_REPORT: BenchmarkReport = {
  ...REGRESSION_REPORT,
  evaluation_mode: 'customer_poc',
  evaluation_run_id: 'run-import-01',
  poc_gate_status: 'pass',
  total_cases: 2,
  clean_control_cases: 1,
  true_positives: 1,
  false_negatives: 0,
  false_positives: 0,
  recall: 1,
  precision: 1,
  false_positive_rate: 0,
  clean_control_pass_rate: 1,
  avg_elapsed_ms: 1.4,
  total_elapsed_ms: 3,
  avg_manual_minutes: 40,
  estimated_minutes_saved_per_case: 26,
  poc_gate_passed: true,
  case_results: [],
  missed_summary: [],
  disclaimer: 'customer poc disclaimer',
}

const CUSTOM_RUN_REPORT: BenchmarkReport = {
  ...IMPORT_REPORT,
  evaluation_run_id: 'run-custom-02',
  poc_gate_status: 'fail',
  total_cases: 3,
  true_positives: 1,
  false_negatives: 1,
  recall: 0.5,
  estimated_minutes_saved_per_case: 28.5,
  avg_manual_minutes: 42.5,
  poc_gate_passed: false,
  case_results: [
    {
      case_id: 'POC-03',
      title: '夏のセール告知',
      is_clean_control: false,
      expected_rule_ids: ['RET-002'],
      detected_rule_ids: [],
      matched_rule_ids: [],
      missed_rule_ids: ['RET-002'],
      false_positive_rule_ids: [],
      passed: false,
    },
  ],
  missed_summary: [{ case_id: 'POC-03', title: '夏のセール告知', missed_rule_id: 'RET-002' }],
  disclaimer: 'custom run disclaimer',
}

function renderPanel() {
  return render(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} />)
}

describe('WorkbenchBenchmarkPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('runs the built-in regression test by default and labels it honestly without a PoC gate badge', async () => {
    runWorkbenchBenchmark.mockResolvedValue(REGRESSION_REPORT)
    renderPanel()

    expect(screen.getByRole('tab', { name: '内蔵回帰テスト' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('機能・回帰テスト（本番精度は顧客実案件タブで計測）')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /workbench\.benchmark\.run/ }))

    await waitFor(() => expect(screen.getByText('regression disclaimer')).toBeInTheDocument())
    expect(runWorkbenchBenchmark).toHaveBeenCalledWith('retail_cpg')
    expect(screen.getByText('機能・回帰テスト')).toBeInTheDocument()
    expect(screen.getByText('workbench.benchmark.recall').nextElementSibling).toHaveTextContent('92%')
    expect(screen.getByText('workbench.benchmark.fpr').nextElementSibling).toHaveTextContent('8%')
    expect(screen.getByText('実測処理速度').nextElementSibling).toHaveTextContent('3.2 ms/件')
    expect(screen.queryByText('想定短縮時間')).not.toBeInTheDocument()
    // 内蔵ゴールデンは poc_gate_passed=true でも顧客 PoC の合格バッジを出さず、参考値として示す
    expect(screen.getByText('回帰ベンチマーク（参考値）')).toBeInTheDocument()
    expect(screen.queryByText('PoC 合格基準達成 (PASS)')).not.toBeInTheDocument()
    expect(screen.getByRole('table')).toHaveTextContent('GOLD-01')
  })

  it('imports Excel cases, adds a manual case, runs the customer PoC, and exports PPTX/DOCX reports', async () => {
    downloadBenchmarkTemplate.mockResolvedValue(undefined)
    importBenchmarkXlsx.mockResolvedValue({ imported_count: 2, cases: IMPORTED_CASES, report: IMPORT_REPORT })
    runWorkbenchBenchmark.mockResolvedValue(CUSTOM_RUN_REPORT)
    downloadPocEvaluationReport.mockResolvedValue(undefined)
    renderPanel()

    fireEvent.click(screen.getByRole('tab', { name: '顧客実案件で PoC 評価' }))
    expect(screen.getByRole('button', { name: '顧客案件 0 件で評価を実行' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Excel テンプレートを DL' }))
    await waitFor(() => expect(downloadBenchmarkTemplate).toHaveBeenCalledWith('retail_cpg'))

    const xlsx = new File(['xlsx-bytes'], 'past-cases.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    fireEvent.change(screen.getByLabelText('過去案件 Excel を一括取込して評価'), { target: { files: [xlsx] } })

    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('past-cases.xlsx から 2 件を取り込み'))
    expect(importBenchmarkXlsx).toHaveBeenCalledWith('retail_cpg', xlsx)
    expect(screen.getByText('顧客 PoC 実測')).toBeInTheDocument()
    expect(screen.getByText('PoC 合格基準達成 (PASS)')).toBeInTheDocument()
    expect(screen.getByText('想定短縮時間').nextElementSibling).toHaveTextContent('26 分/件')
    expect(screen.getByText('customer poc disclaimer')).toBeInTheDocument()

    // 取込済み 2 件の次の ID が自動提案される
    expect(screen.getByLabelText('ケース ID')).toHaveValue('POC-03')
    fireEvent.change(screen.getByLabelText('タイトル'), { target: { value: '夏のセール告知' } })
    fireEvent.change(screen.getByLabelText('原稿本文'), { target: { value: '今だけ全品半額！' } })
    fireEvent.change(screen.getByLabelText('期待ルール ID（カンマ区切り）'), { target: { value: 'RET-002、 RET-002' } })
    fireEvent.change(screen.getByLabelText('現行の手作業審査時間（分/件・任意）'), { target: { value: '45' } })
    fireEvent.click(screen.getByRole('button', { name: '案件を追加' }))

    expect(screen.getByLabelText('ケース ID')).toHaveValue('POC-04')
    expect(screen.getByText(/評価キューが変更されています/)).toBeInTheDocument()
    // キューと結果が食い違う間は、どちらの形式でも報告書を出力できない
    expect(screen.getByRole('button', { name: '稟議用 PPTX 出力' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Word 評価報告書出力' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '顧客案件 3 件で評価を実行' }))

    await waitFor(() => expect(screen.getByText('custom run disclaimer')).toBeInTheDocument())
    expect(runWorkbenchBenchmark).toHaveBeenCalledWith('retail_cpg', [
      ...IMPORTED_CASES,
      {
        case_id: 'POC-03',
        title: '夏のセール告知',
        document: '今だけ全品半額！',
        expected_rule_ids: ['RET-002'],
        is_clean_control: false,
        manual_review_minutes: 45,
      },
    ])
    expect(screen.getByText('PoC 基準未達 (要チューニング)')).toBeInTheDocument()
    expect(screen.getByText('（Recall 50% < 目安 90%）')).toBeInTheDocument()
    expect(screen.getByText('想定短縮時間').nextElementSibling).toHaveTextContent('28.5 分/件')
    const missed = screen.getByRole('note', { name: /見逃し 1 件/ })
    expect(missed).toHaveTextContent('POC-03')
    expect(missed).toHaveTextContent('夏のセール告知')
    expect(missed).toHaveTextContent('RET-002')

    fireEvent.change(screen.getByLabelText('顧客名（表紙・ヘッダーに記載）'), { target: { value: ' 株式会社サンプル 御中 ' } })
    fireEvent.change(screen.getByLabelText('所見メモ'), { target: { value: 'RET-002 を調整' } })
    fireEvent.click(screen.getByRole('button', { name: '稟議用 PPTX 出力' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '稟議用 PPTX 出力' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Word 評価報告書出力' }))
    await waitFor(() => expect(downloadPocEvaluationReport).toHaveBeenCalledTimes(2))

    // 集計値はクライアントから送らず、サーバー保管済みの評価実行 ID で出力させる
    const expectedExport = {
      domain_id: 'retail_cpg',
      evaluation_run_id: 'run-custom-02',
      customer_name: '株式会社サンプル 御中',
      notes: 'RET-002 を調整',
    }
    expect(downloadPocEvaluationReport).toHaveBeenNthCalledWith(1, { ...expectedExport, format: 'pptx' })
    expect(downloadPocEvaluationReport).toHaveBeenNthCalledWith(2, { ...expectedExport, format: 'docx' })
  })

  it('treats blank expected rules as a clean control, supports removal, and validates the document', async () => {
    runWorkbenchBenchmark.mockResolvedValue({ ...IMPORT_REPORT, case_results: [] })
    renderPanel()
    fireEvent.click(screen.getByRole('tab', { name: '顧客実案件で PoC 評価' }))

    fireEvent.click(screen.getByRole('button', { name: '案件を追加' }))
    expect(screen.getByRole('alert')).toHaveTextContent('原稿本文を入力してください。')

    fireEvent.change(screen.getByLabelText('原稿本文'), { target: { value: '保湿クリーム新発売' } })
    fireEvent.click(screen.getByRole('button', { name: '案件を追加' }))
    fireEvent.change(screen.getByLabelText('原稿本文'), { target: { value: '削除予定の原稿' } })
    fireEvent.click(screen.getByRole('button', { name: '案件を追加' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    const queue = screen.getByRole('list', { name: '評価キュー（2 件）' })
    expect(within(queue).getAllByText('正常原稿')).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: 'POC-02 を削除' }))
    fireEvent.click(screen.getByRole('button', { name: '顧客案件 1 件で評価を実行' }))

    await waitFor(() => expect(runWorkbenchBenchmark).toHaveBeenCalledTimes(1))
    expect(runWorkbenchBenchmark).toHaveBeenCalledWith('retail_cpg', [
      { case_id: 'POC-01', title: 'POC-01', document: '保湿クリーム新発売', expected_rule_ids: [], is_clean_control: true },
    ])
  })

  it('shows an alert when the executive report export fails', async () => {
    runWorkbenchBenchmark.mockResolvedValue(REGRESSION_REPORT)
    downloadPocEvaluationReport.mockRejectedValue(new Error('HTTP 500'))
    renderPanel()

    fireEvent.click(screen.getByRole('button', { name: /workbench\.benchmark\.run/ }))
    fireEvent.click(await screen.findByRole('button', { name: '稟議用 PPTX 出力' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('HTTP 500'))
    expect(screen.getByRole('button', { name: '稟議用 PPTX 出力' })).toBeEnabled()
  })

  it('re-evaluates legacy results via custom_cases, flags insufficient evidence, and discards everything on Pack switch', async () => {
    const legacyReport: BenchmarkReport = {
      ...IMPORT_REPORT,
      evaluation_run_id: undefined,
      poc_gate_status: 'insufficient_evidence',
      total_cases: 1,
      clean_control_cases: 1,
    }
    runWorkbenchBenchmark.mockResolvedValue(legacyReport)
    downloadPocEvaluationReport.mockResolvedValue(undefined)
    const { rerender } = renderPanel()

    fireEvent.click(screen.getByRole('tab', { name: '顧客実案件で PoC 評価' }))
    fireEvent.change(screen.getByLabelText('原稿本文'), { target: { value: '保湿クリーム新発売' } })
    fireEvent.click(screen.getByRole('button', { name: '案件を追加' }))
    fireEvent.click(screen.getByRole('button', { name: '顧客案件 1 件で評価を実行' }))

    expect(await screen.findByText('データ不足（違反ケース・正常ケース両方が必要）')).toBeInTheDocument()
    expect(screen.queryByText('PoC 合格基準達成 (PASS)')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('顧客名（表紙・ヘッダーに記載）'), { target: { value: '株式会社サンプル' } })
    fireEvent.click(screen.getByRole('button', { name: '稟議用 PPTX 出力' }))
    await waitFor(() => expect(downloadPocEvaluationReport).toHaveBeenCalledTimes(1))
    expect(downloadPocEvaluationReport).toHaveBeenCalledWith({
      domain_id: 'retail_cpg',
      evaluation_run_id: undefined,
      custom_cases: [
        { case_id: 'POC-01', title: 'POC-01', document: '保湿クリーム新発売', expected_rule_ids: [], is_clean_control: true },
      ],
      customer_name: '株式会社サンプル',
      notes: '',
      format: 'pptx',
    })

    rerender(<WorkbenchBenchmarkPanel domainId="travel" packName="旅行・観光販促" t={t} />)
    expect(screen.queryByText('customer poc disclaimer')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '稟議用 PPTX 出力' })).not.toBeInTheDocument()
    expect(screen.getByText('評価キュー（0 件）')).toBeInTheDocument()

    // 元の Pack に戻しても、空のキューに対して旧 Pack の結果や宛名を蘇らせない
    rerender(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} />)
    expect(screen.queryByText('customer poc disclaimer')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('顧客名（表紙・ヘッダーに記載）')).not.toBeInTheDocument()
    expect(screen.getByText('評価キュー（0 件）')).toBeInTheDocument()
  })
})

const DOCX_EXTRACTION: DocxGroundTruthExtraction = {
  filename: 'legal-redline.docx',
  original_document: '絶対に損をしない投資物件\n駅徒歩3分\n表面利回り8%',
  total_lines: 3,
  spans: [
    {
      span_id: 'GT-001',
      line_number: 1,
      excerpt: '絶対に損をしない',
      reviewer_comment: '断定的判断の提供にあたります',
      change_type: 'deletion_and_comment',
      expected_rule_id: null,
      severity: 'unknown',
    },
    {
      span_id: 'GT-002',
      line_number: 2,
      excerpt: '駅徒歩3分',
      reviewer_comment: '道路距離の根拠を確認',
      change_type: 'comment',
      expected_rule_id: null,
      severity: 'medium',
    },
    {
      span_id: 'GT-003',
      line_number: 3,
      excerpt: '表面利回り8%',
      reviewer_comment: '満室想定・経費控除前の前提を明記',
      change_type: 'deletion',
      expected_rule_id: null,
      severity: 'unknown',
      inserted_text: '表面利回り8%（満室想定・経費控除前）',
      author: '法務部',
    },
  ],
  warnings: ['範囲を特定できないコメント 1 件は行番号なしで抽出しました。'],
}

const GAP_REPORT: DocxGapAnalysisReport = {
  evaluation_mode: 'docx_redline_gap',
  domain_id: 'retail_cpg',
  pack_name: '小売・EC 審査',
  pack_version: '1.2.0',
  filename: 'legal-redline.docx',
  include_llm: true,
  total_spans: 3,
  matched_layer1_count: 1,
  matched_layer2_count: 1,
  uncovered_count: 1,
  location_recall: 0.6667,
  high_severity_total: 2,
  high_severity_missed: 1,
  unknown_severity_count: 0,
  elapsed_ms: 842,
  matched_items: [
    {
      span_id: 'GT-001',
      line_number: 1,
      excerpt: '絶対に損をしない',
      reviewer_comment: '断定的判断の提供にあたります',
      severity: 'high',
      matched_tier: 'layer1',
      matched_finding_id: 'REV-001',
      matched_rule_id: 'RE-010',
      matched_title: '断定的判断の提供',
    },
    {
      span_id: 'GT-002',
      line_number: 2,
      excerpt: '駅徒歩3分',
      reviewer_comment: '道路距離の根拠を確認',
      severity: 'medium',
      matched_tier: 'layer2',
      matched_finding_id: 'LLM-001',
      matched_rule_id: 'LLM-CONTEXT',
      matched_title: '徒歩分数の根拠確認',
    },
  ],
  uncovered_backlog: [
    {
      span_id: 'GT-003',
      line_number: 3,
      excerpt: '表面利回り8%',
      reviewer_comment: '満室想定・経費控除前の前提を明記',
      severity: 'high',
      suggested_rule_type: 'required_disclosure',
      suggestion_note: '「必須記載」フォームで利回りの前提条件を追加してください。',
    },
  ],
  disclaimer: 'docx gap disclaimer',
}

describe('WorkbenchBenchmarkPanel — real Word redline gap diagnosis', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('extracts ground truth from a redlined .docx, lets the reviewer set severity, and reports location recall with a backlog', async () => {
    extractDocxGroundTruth.mockResolvedValue(DOCX_EXTRACTION)
    runDocxGapAnalysis.mockResolvedValue(GAP_REPORT)
    const { rerender } = render(
      <WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} reviewModel="gpt-5.4" />,
    )

    fireEvent.click(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' }))
    expect(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'ギャップ診断を実行' })).toBeDisabled()

    const docxInput = screen.getByLabelText('赤入れ済み .docx を選択')
    fireEvent.change(docxInput, { target: { files: [new File(['xlsx'], 'cases.xlsx')] } })
    expect(screen.getByRole('alert')).toHaveTextContent('Word ファイル（.docx）を選択してください。')
    expect(extractDocxGroundTruth).not.toHaveBeenCalled()

    const docx = new File(['docx-bytes'], 'legal-redline.docx')
    fireEvent.change(docxInput, { target: { files: [docx] } })
    expect(await screen.findByRole('status')).toHaveTextContent('legal-redline.docx から赤入れ 3 件を抽出しました。')
    expect(extractDocxGroundTruth).toHaveBeenCalledWith(docx)
    expect(screen.getByText('legal-redline.docx・本文 3 行・赤入れ 3 件')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: '抽出時の注意' })).toHaveTextContent('範囲を特定できないコメント 1 件')
    const spans = screen.getByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })
    expect(within(spans).getAllByRole('row')).toHaveLength(4)
    expect(spans).toHaveTextContent('削除＋コメント')
    expect(spans).toHaveTextContent('満室想定・経費控除前の前提を明記')
    expect(spans).toHaveTextContent('修正案: 表面利回り8%（満室想定・経費控除前）')
    expect(spans).toHaveTextContent('赤入れ: 法務部')
    expect(screen.getByLabelText('GT-001 の重大度')).toHaveValue('unknown')

    fireEvent.change(screen.getByLabelText('GT-001 の重大度'), { target: { value: 'high' } })
    fireEvent.change(screen.getByLabelText('GT-003 の重大度'), { target: { value: 'high' } })
    expect(screen.getByRole('radio', { name: 'Layer 1 確定のみ' })).toBeChecked()
    fireEvent.click(screen.getByRole('radio', { name: 'Layer 1 + Layer 2 二層' }))
    fireEvent.click(screen.getByRole('button', { name: 'ギャップ診断を実行' }))

    await waitFor(() => expect(screen.getByText('docx gap disclaimer')).toBeInTheDocument())
    expect(runDocxGapAnalysis).toHaveBeenCalledWith({
      domain_id: 'retail_cpg',
      filename: 'legal-redline.docx',
      original_document: DOCX_EXTRACTION.original_document,
      spans: [
        { ...DOCX_EXTRACTION.spans[0], severity: 'high' },
        DOCX_EXTRACTION.spans[1],
        { ...DOCX_EXTRACTION.spans[2], severity: 'high' },
      ],
      include_llm: true,
      review_model: 'gpt-5.4',
    })

    expect(screen.getByText('位置一致再現率').nextElementSibling).toHaveTextContent('67%')
    expect(screen.getByText('一致 2 / 赤入れ 3')).toBeInTheDocument()
    expect(screen.getByText('Layer 1 確定検出').nextElementSibling).toHaveTextContent('1 件')
    expect(screen.getByText('Layer 2 AI 候補検出').nextElementSibling).toHaveTextContent('1 件')
    expect(screen.getByText('未カバー件数').nextElementSibling).toHaveTextContent('1 件')
    expect(screen.getByText('High 重大見逃し件数').nextElementSibling).toHaveTextContent('1 件')

    const matched = screen.getByRole('table', { name: '検出済みの赤入れ（2 件）' })
    const [, layer1Row, layer2Row] = within(matched).getAllByRole('row')
    expect(layer1Row).toHaveTextContent('Layer 1 確定')
    expect(layer1Row).toHaveTextContent('RE-010')
    expect(layer1Row).toHaveTextContent('断定的判断の提供')
    expect(layer2Row).toHaveTextContent('Layer 2 AI 候補')
    expect(layer2Row).toHaveTextContent('LLM-CONTEXT')

    const backlog = screen.getByRole('region', { name: /未カバーの差し戻し理由（Pack ルール追加バックログ）1 件/ })
    expect(backlog).toHaveTextContent('表面利回り8%')
    expect(backlog).toHaveTextContent('満室想定・経費控除前の前提を明記')
    expect(within(backlog).getByText('推奨: 必須記載')).toBeInTheDocument()
    expect(backlog).toHaveTextContent('「必須記載」フォームで利回りの前提条件を追加してください。')
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    // 顧客 PoC の合否バッジ・報告書出力はこの診断には出さない
    expect(screen.queryByRole('button', { name: '稟議用 PPTX 出力' })).not.toBeInTheDocument()

    // 重大度を補正すると、結果が古い旨を示して再実行を促す
    fireEvent.change(screen.getByLabelText('GT-002 の重大度'), { target: { value: 'low' } })
    expect(screen.getByText(/重大度または評価レイヤーが変更されています/)).toBeInTheDocument()

    // Pack を切り替えると、旧 Pack 向けの抽出結果と診断結果を持ち越さない
    rerender(<WorkbenchBenchmarkPanel domainId="travel" packName="旅行・観光販促" t={t} reviewModel="gpt-5.4" />)
    expect(screen.queryByText('docx gap disclaimer')).not.toBeInTheDocument()
    expect(screen.queryByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })).not.toBeInTheDocument()
  })

  it('runs the Layer 1 only diagnosis without sending a review model and shows an empty backlog', async () => {
    extractDocxGroundTruth.mockResolvedValue(DOCX_EXTRACTION)
    runDocxGapAnalysis.mockResolvedValue({
      ...GAP_REPORT,
      include_llm: false,
      matched_layer1_count: 3,
      matched_layer2_count: 0,
      uncovered_count: 0,
      location_recall: 1,
      high_severity_missed: 0,
      unknown_severity_count: 2,
      uncovered_backlog: [],
    })
    render(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} reviewModel="gpt-5.4" />)

    fireEvent.click(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' }))
    fireEvent.change(screen.getByLabelText('赤入れ済み .docx を選択'), {
      target: { files: [new File(['docx-bytes'], 'legal-redline.docx')] },
    })
    await screen.findByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })
    fireEvent.click(screen.getByRole('button', { name: 'ギャップ診断を実行' }))

    await waitFor(() => expect(screen.getByText('docx gap disclaimer')).toBeInTheDocument())
    expect(runDocxGapAnalysis).toHaveBeenCalledWith(expect.objectContaining({ include_llm: false }))
    expect(runDocxGapAnalysis.mock.calls[0][0]).not.toHaveProperty('review_model')
    expect(screen.getByText('位置一致再現率').nextElementSibling).toHaveTextContent('100%')
    expect(screen.getByText('未実行（Layer 1 確定のみ）')).toBeInTheDocument()
    expect(screen.getByText('High 2 件中・重大度未設定 2 件は別枠')).toBeInTheDocument()
    expect(screen.getByText('すべての赤入れを現在の Pack で検出できています。')).toBeInTheDocument()
  })

  it('tells the reviewer when Layer 2 was requested but the AI check fell back to Layer 1', async () => {
    extractDocxGroundTruth.mockResolvedValue(DOCX_EXTRACTION)
    runDocxGapAnalysis.mockResolvedValue({
      ...GAP_REPORT,
      llm_status: 'fallback',
      llm_note: 'AI 確認を実行できなかったため Layer 1 の結果のみです。',
      matched_layer2_count: 0,
    })
    render(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} />)

    fireEvent.click(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' }))
    fireEvent.change(screen.getByLabelText('赤入れ済み .docx を選択'), {
      target: { files: [new File(['docx-bytes'], 'legal-redline.docx')] },
    })
    await screen.findByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })
    fireEvent.click(screen.getByRole('radio', { name: 'Layer 1 + Layer 2 二層' }))
    fireEvent.click(screen.getByRole('button', { name: 'ギャップ診断を実行' }))

    expect(await screen.findByRole('note')).toHaveTextContent('AI 確認を実行できなかったため Layer 1 の結果のみです。')
    expect(runDocxGapAnalysis.mock.calls[0][0]).toMatchObject({ include_llm: true })
    expect(runDocxGapAnalysis.mock.calls[0][0]).not.toHaveProperty('review_model')
  })

  it('warns about the uncovered range when the AI check only covered part of the document', async () => {
    extractDocxGroundTruth.mockResolvedValue(DOCX_EXTRACTION)
    runDocxGapAnalysis.mockResolvedValue({ ...GAP_REPORT, llm_status: 'partial' })
    const { unmount } = render(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} />)

    fireEvent.click(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' }))
    fireEvent.change(screen.getByLabelText('赤入れ済み .docx を選択'), {
      target: { files: [new File(['docx-bytes'], 'legal-redline.docx')] },
    })
    await screen.findByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })
    fireEvent.click(screen.getByRole('radio', { name: 'Layer 1 + Layer 2 二層' }))
    fireEvent.click(screen.getByRole('button', { name: 'ギャップ診断を実行' }))

    expect(await screen.findByRole('note')).toHaveTextContent(
      'Layer 2（AI 確認）は原稿の一部範囲だけ実行できました。未確認範囲の赤入れは Layer 1 確定のみで評価しています。',
    )
    unmount()

    // サーバーの注記（llm_notice）があればそれを優先して表示する
    runDocxGapAnalysis.mockResolvedValue({
      ...GAP_REPORT,
      llm_status: 'partial',
      llm_notice: 'AI 確認は 1〜120 行目のみ実行しました。',
    })
    render(<WorkbenchBenchmarkPanel domainId="retail_cpg" packName="小売・EC 審査" t={t} />)
    fireEvent.click(screen.getByRole('tab', { name: '実 Word 赤入れギャップ診断' }))
    fireEvent.change(screen.getByLabelText('赤入れ済み .docx を選択'), {
      target: { files: [new File(['docx-bytes'], 'legal-redline.docx')] },
    })
    await screen.findByRole('table', { name: '抽出した正解スパン（重大度は補正できます）' })
    fireEvent.click(screen.getByRole('radio', { name: 'Layer 1 + Layer 2 二層' }))
    fireEvent.click(screen.getByRole('button', { name: 'ギャップ診断を実行' }))
    expect(await screen.findByRole('note')).toHaveTextContent('AI 確認は 1〜120 行目のみ実行しました。')
  })
})
