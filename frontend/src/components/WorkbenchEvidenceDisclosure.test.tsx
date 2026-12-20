import { render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { translations } from '../lib/i18n'
import type { IqLayerStatus } from '../lib/workbench-client'
import { WorkbenchEvidenceDisclosure } from './WorkbenchEvidenceDisclosure'

const workIqStatus = (state: string, note: string): IqLayerStatus => ({
  layer: 'work_iq',
  label: 'Work IQ（会議・メールの合意）',
  enabled: true,
  state,
  source: state === 'no_match' ? 'work_iq' : 'none',
  used_in_verdict: false,
  note,
  sent_queries: ['Work IQ（Microsoft Graph Copilot Chat）: 物件 P-001 について…'],
})

function renderStatus(status: IqLayerStatus) {
  render(
    <WorkbenchEvidenceDisclosure
      sources={[]}
      iqStatuses={[status]}
      masterDataset={null}
      masterSheetName={null}
      meetingNoteAttached={false}
      sheetDisabled={false}
      onSelectSheet={vi.fn()}
      sourceLabel={(source) => source.title}
      t={(key) => key}
    />,
  )
  return document.querySelector('li[data-iq-layer="work_iq"]') as HTMLLIElement
}

describe('WorkbenchEvidenceDisclosure', () => {
  it('labels a successful Work IQ query with zero matches differently from a failed or skipped one', () => {
    const noMatch = renderStatus(
      workIqStatus('no_match', 'Microsoft 365（会議メモ・メール・Teams）を照会しましたが、対象案件に該当する合意メモは見つかりませんでした'),
    )
    expect(noMatch).toHaveTextContent('workbench.sources.iq_state.no_match')
    expect(noMatch).not.toHaveTextContent('workbench.sources.iq_state.unused')
    expect(noMatch).not.toHaveTextContent('workbench.sources.iq_state.unavailable')
  })

  it('keeps the failure label for a live fetch error', () => {
    const failed = renderStatus(workIqStatus('unavailable', 'ライブ Work IQ を取得できませんでした（timeout）'))
    expect(failed).toHaveTextContent('workbench.sources.iq_state.unavailable')
    expect(failed).not.toHaveTextContent('workbench.sources.iq_state.no_match')
  })

  it.each(['ja', 'en', 'zh'] as const)('translates the zero-match state honestly in %s', (locale) => {
    const label = translations[locale]['workbench.sources.iq_state.no_match']
    expect(label).toBeTruthy()
    expect(label).not.toBe(translations[locale]['workbench.sources.iq_state.unused'])
    expect(label).not.toBe(translations[locale]['workbench.sources.iq_state.unavailable'])
  })

  it('shows the review mode inside the disclosure with plain wording and the run detail as a tooltip', () => {
    const tJa = (key: string) => translations.ja[key] ?? key
    const { rerender } = render(
      <WorkbenchEvidenceDisclosure
        sources={[]}
        iqStatuses={[]}
        masterDataset={null}
        masterSheetName={null}
        meetingNoteAttached={false}
        sheetDisabled={false}
        onSelectSheet={vi.fn()}
        sourceLabel={(source) => source.title}
        reviewMode={{ twoTier: true, detail: 'Foundry gpt-5.4-mini（全 3 チャンク）' }}
        t={tJa}
      />,
    )
    const twoTier = document.querySelector('[data-review-mode]') as HTMLElement
    expect(twoTier).toHaveAttribute('data-review-mode', 'two_tier')
    expect(twoTier).toHaveTextContent('ルール判定＋AI確認候補')
    expect(twoTier).toHaveAttribute('title', 'Foundry gpt-5.4-mini（全 3 チャンク）')
    expect(twoTier).not.toHaveTextContent('二層審査')

    rerender(
      <WorkbenchEvidenceDisclosure
        sources={[]}
        iqStatuses={[]}
        masterDataset={null}
        masterSheetName={null}
        meetingNoteAttached={false}
        sheetDisabled={false}
        onSelectSheet={vi.fn()}
        sourceLabel={(source) => source.title}
        reviewMode={{ twoTier: false }}
        t={tJa}
      />,
    )
    const rulesOnly = document.querySelector('[data-review-mode]') as HTMLElement
    expect(rulesOnly).toHaveAttribute('data-review-mode', 'deterministic_only')
    expect(rulesOnly).toHaveTextContent('ルール判定のみ（AI確認候補なし）')
  })
})
