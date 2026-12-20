import { describe, expect, it } from 'vitest'
import type { ReviewFinding } from './workbench-client'
import { findingMatchesSearch, normalizeSearchText, searchTerms } from './workbench-search'

const finding = {
  finding_id: 'REV-012',
  rule_id: 'MASTER-WALK-MISMATCH',
  title: '徒歩分数がマスターと不一致',
  issue: '駅から徒歩 8 分と記載されています。',
  location: 'L12',
  suggested_guidance: '道路距離から計算し直してください。',
  evidence_citation: '不動産公正競争規約 施行規則 第9条',
  master_citation: {
    filename: '物件一覧.xlsx',
    sheet_name: '住戸',
    cell_ref: 'G5',
    record_key: '301 号室',
    field_name: '道路距離',
    expected_value: '徒歩10分（道路距離 760m）',
    observed_value: '徒歩8分',
  },
} as ReviewFinding

describe('workbench finding search', () => {
  it('normalizes width, case and whitespace with NFKC', () => {
    expect(normalizeSearchText('  ＲＥＶ－０１２\u3000ﾏｽﾀｰ  ')).toBe('rev-012 マスター')
    expect(searchTerms('　')).toEqual([])
    expect(searchTerms('L12  徒歩')).toEqual(['l12', '徒歩'])
  })

  it('matches every term across title, location, IDs, citation, guidance and master cell values', () => {
    expect(findingMatchesSearch(finding, [])).toBe(true)
    expect(findingMatchesSearch(finding, searchTerms('ＲＥＶ－０１２'))).toBe(true)
    expect(findingMatchesSearch(finding, searchTerms('walk-mismatch'))).toBe(true)
    expect(findingMatchesSearch(finding, searchTerms('760m 301'))).toBe(true)
    expect(findingMatchesSearch(finding, searchTerms('第9条 計算し直して'))).toBe(true)
    expect(findingMatchesSearch(finding, searchTerms('l12 価格'))).toBe(false)
  })
})
