import { describe, expect, it } from 'vitest'
import { translations } from './i18n'
import type { EvidenceSourceRecord, IqLayerStatus } from './workbench-client'
import { initialMasterCellValue, iqLayerLabelKey, isWorkIqNoMatchRecord, resolveIqProvenance } from './workbench-iq'

describe('initialMasterCellValue', () => {
  it('prefers the raw ledger cell value over the display expectation', () => {
    expect(
      initialMasterCellValue({ raw_cell_value: ' 640 ', cell_kind: 'number', expected_value: '道路距離 640m → 徒歩 8分' }),
    ).toBe('640')
    expect(initialMasterCellValue({ raw_cell_value: '', expected_value: '成約済' })).toBe('')
  })

  it('falls back only to display values that are safe as a pure cell value', () => {
    expect(initialMasterCellValue({ expected_value: '8980' })).toBe('8980')
    expect(initialMasterCellValue({ expected_value: '8,980', cell_kind: 'number' })).toBe('8980')
    expect(initialMasterCellValue({ expected_value: '2026-12-01' })).toBe('2026-12-01')
    expect(initialMasterCellValue({ expected_value: '販売中' })).toBe('販売中')
    for (const display of ['道路距離 640m → 徒歩 8分', '8,980万円', '64.21㎡ ≒ 19.42坪', '徒歩8分（道路距離 640m）', '30% まで', '640m']) {
      expect(initialMasterCellValue({ expected_value: display })).toBe('')
    }
    expect(initialMasterCellValue({ expected_value: '成約済', cell_kind: 'number' })).toBe('')
  })
})

describe('resolveIqProvenance', () => {
  it('predicts the attached ledger and meeting note for layers the current mode has not run yet', () => {
    expect(
      resolveIqProvenance({
        evidence_sources: [],
        iq_layer_statuses: [],
        master_dataset: { filename: '価格表.csv' } as never,
        meeting_context_text: '12/15 定例: 301 号室は値下げ',
      }),
    ).toEqual({ ledger: 'local_csv', meeting: 'demo_note', webIq: false, webIqExecuted: false })
  })

  it('never claims live Fabric IQ or Work IQ when the layer fell back, and honors the admin Web IQ opt-in', () => {
    expect(
      resolveIqProvenance(
        {
          evidence_sources: [{ source: 'fabric_iq', state: 'fallback', title: 'Fabric IQ 未使用', excerpt: '' }],
          iq_layer_statuses: [
            { layer: 'fabric_iq', label: '', enabled: true, state: 'fallback', source: 'none', used_in_verdict: false },
            { layer: 'work_iq', label: '', enabled: true, state: 'unavailable', source: 'none', used_in_verdict: false },
          ],
          master_dataset: null,
          meeting_context_text: '',
        },
        true,
      ),
    ).toEqual({ ledger: 'none', meeting: 'none', webIq: true, webIqExecuted: false })
  })
})

const webIqRecord = (state: EvidenceSourceRecord['state'], sentQueries: string[]): EvidenceSourceRecord => ({
  source: 'web_iq',
  state,
  title: 'Web IQ 最新規程照会',
  excerpt: '',
  used_in_verdict: false,
  sent_queries: sentQueries,
})
const webIqStatus = (state: string, sentQueries: string[], enabled = true): IqLayerStatus => ({
  layer: 'web_iq',
  label: 'Web IQ / e-Gov',
  enabled,
  state,
  source: state === 'disclosed' ? 'web_iq' : 'none',
  used_in_verdict: false,
  sent_queries: sentQueries,
})
const fourthLayerLabel = (
  evidence: EvidenceSourceRecord[],
  statuses: IqLayerStatus[],
  enableWebIq?: boolean,
  enabledByClient = false,
): string => {
  const provenance = resolveIqProvenance(
    { evidence_sources: evidence, iq_layer_statuses: statuses, master_dataset: null, meeting_context_text: '', enable_web_iq: enableWebIq },
    enabledByClient,
  )
  // ボタンに並ぶ段の名前と取得元の副題（④ の段名は共通で、実行実績は副題で示す）
  const key = iqLayerLabelKey('full_4iq', provenance)
  return `${translations.ja[key]} / ${translations.ja[`${key}_source`]}`
}
const EGOV_QUERY = 'e-Gov 法令 API v2: 327AC1000000176'
const WEB_IQ_QUERY = 'Web IQ: 不動産広告 規制動向'

describe('④ label by what Web IQ actually ran (R2-N4)', () => {
  it('stays on the e-Gov API subtitle when Web IQ fell back without sending any query, or did not run', () => {
    // Foundry 未接続: Web IQ は有効でもフォールバックで送信 0 件 → 4IQ の実行状況は unused
    const fallback = resolveIqProvenance({
      evidence_sources: [webIqRecord('fallback', [])],
      iq_layer_statuses: [webIqStatus('unused', [])],
      master_dataset: null,
      meeting_context_text: '',
    })
    expect(fallback).toMatchObject({ webIq: true, webIqExecuted: false })
    expect(iqLayerLabelKey('full_4iq', fallback)).not.toBe('workbench.iq_layer.full_4iq_web')
    expect(translations.ja[`${iqLayerLabelKey('full_4iq', fallback)}_source`]).toBe('e-Gov API')

    // 根拠ソースのない旧形式でも、e-Gov の照会だけ・unused・disabled は Web IQ の実行とみなさない
    expect(fourthLayerLabel([], [webIqStatus('disclosed', [EGOV_QUERY])], true)).toBe('④ ＋現行法令 / e-Gov API')
    expect(fourthLayerLabel([], [webIqStatus('unused', [])], true)).toBe('④ ＋現行法令 / e-Gov API')
    expect(fourthLayerLabel([], [webIqStatus('disabled', [WEB_IQ_QUERY], false)], true)).toBe('④ ＋現行法令 / e-Gov API')
    // 管理画面・端末の記憶で有効化の意図があるだけでは「e-Gov＋Web IQ」と表示しない
    expect(fourthLayerLabel([], [], undefined, true)).toBe('④ ＋現行法令 / e-Gov API')
  })

  it('shows the e-Gov＋Web IQ subtitle only when Web IQ actually ran an external query', () => {
    expect(fourthLayerLabel([webIqRecord('grounded', [WEB_IQ_QUERY])], [webIqStatus('disclosed', [EGOV_QUERY, WEB_IQ_QUERY])])).toBe(
      '④ ＋現行法令 / e-Gov＋Web IQ',
    )
    // 照会を送ったが応答がフォールバックになった場合も、外部へ照会した実績として示す
    expect(fourthLayerLabel([webIqRecord('fallback', [WEB_IQ_QUERY])], [webIqStatus('disclosed', [WEB_IQ_QUERY])])).toBe(
      '④ ＋現行法令 / e-Gov＋Web IQ',
    )
    // 根拠ソースのない旧形式は、4IQ の実行状況に Web IQ の送信クエリがあるときだけ
    expect(fourthLayerLabel([], [webIqStatus('disclosed', [WEB_IQ_QUERY])])).toBe('④ ＋現行法令 / e-Gov＋Web IQ')
  })
})

const workIqRecord = (state: EvidenceSourceRecord['state']): EvidenceSourceRecord => ({
  source: 'work_iq',
  state,
  title: 'Work IQ（関連する会議メモ・メールなし）',
  excerpt: '',
  used_in_verdict: false,
  sent_queries: ['Work IQ（Microsoft Graph Copilot Chat）: 物件 P-001 について…'],
})
const workIqStatus = (state: string, enabled = true): IqLayerStatus => ({
  layer: 'work_iq',
  label: 'Work IQ（会議・メールの合意）',
  enabled,
  state,
  source: state === 'unavailable' ? 'none' : 'work_iq',
  used_in_verdict: false,
})

describe('Work IQ zero-match label in the sent-query disclosure (R4-N2)', () => {
  it('marks a live Work IQ query that ran but matched nothing as no_match, distinct from unused or failed', () => {
    expect(isWorkIqNoMatchRecord(workIqRecord('fallback'), [workIqStatus('no_match')])).toBe(true)
    expect(isWorkIqNoMatchRecord(workIqRecord('fallback'), [workIqStatus('unavailable')])).toBe(false)
    expect(isWorkIqNoMatchRecord(workIqRecord('fallback'), [workIqStatus('unused')])).toBe(false)
    expect(isWorkIqNoMatchRecord(workIqRecord('fallback'), [workIqStatus('no_match', false)])).toBe(false)
    expect(isWorkIqNoMatchRecord(workIqRecord('grounded'), [workIqStatus('no_match')])).toBe(false)
    expect(isWorkIqNoMatchRecord({ ...workIqRecord('fallback'), source: 'work_iq_demo_note' }, [workIqStatus('no_match')])).toBe(false)
    expect(isWorkIqNoMatchRecord(workIqRecord('fallback'), undefined)).toBe(false)
  })

  it.each([
    ['ja', 'Work IQ 照会済み（該当なし）'],
    ['en', 'Work IQ queried (no matches)'],
    ['zh', 'Work IQ 已查询（无匹配）'],
  ] as const)('translates the queried-but-no-match label in %s apart from the unused label', (locale, label) => {
    expect(translations[locale]['workbench.evidence.work_iq_no_match']).toBe(label)
    expect(label).not.toBe(translations[locale]['workbench.evidence.work_iq_unused'])
  })
})
