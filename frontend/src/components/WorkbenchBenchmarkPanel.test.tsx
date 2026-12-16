import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as client from '../lib/workbench-client'
import type { BenchmarkInputCase, BenchmarkReport } from '../lib/workbench-client'
import { WorkbenchBenchmarkPanel } from './WorkbenchBenchmarkPanel'

vi.mock('../lib/workbench-client', () => ({
  runWorkbenchBenchmark: vi.fn(),
  downloadBenchmarkTemplate: vi.fn(),
  importBenchmarkXlsx: vi.fn(),
  downloadPocEvaluationReport: vi.fn(),
}))

const runWorkbenchBenchmark = vi.mocked(client.runWorkbenchBenchmark)
const downloadBenchmarkTemplate = vi.mocked(client.downloadBenchmarkTemplate)
const importBenchmarkXlsx = vi.mocked(client.importBenchmarkXlsx)
const downloadPocEvaluationReport = vi.mocked(client.downloadPocEvaluationReport)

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
