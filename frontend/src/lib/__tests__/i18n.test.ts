/**
 * i18n 翻訳データの整合性テスト
 */
import { describe, it, expect } from 'vitest'
import { translations, type Locale } from '../i18n'

const locales: Locale[] = ['ja', 'en', 'zh']

describe('i18n translations', () => {
  it('all keys in "ja" exist in "en"', () => {
    const jaKeys = Object.keys(translations.ja)
    const enKeys = Object.keys(translations.en)
    const missing = jaKeys.filter(k => !enKeys.includes(k))
    expect(missing).toEqual([])
  })

  it('all keys in "ja" exist in "zh"', () => {
    const jaKeys = Object.keys(translations.ja)
    const zhKeys = Object.keys(translations.zh)
    const missing = jaKeys.filter(k => !zhKeys.includes(k))
    expect(missing).toEqual([])
  })

  it('all keys in "en" exist in "ja"', () => {
    const enKeys = Object.keys(translations.en)
    const jaKeys = Object.keys(translations.ja)
    const missing = enKeys.filter(k => !jaKeys.includes(k))
    expect(missing).toEqual([])
  })

  it('no empty string values in any language', () => {
    for (const locale of locales) {
      const entries = Object.entries(translations[locale])
      const empties = entries.filter(([, v]) => v.trim() === '')
      expect(empties, `Empty values found in locale "${locale}"`).toEqual([])
    }
  })

  it('key count matches across all languages', () => {
    const jaCount = Object.keys(translations.ja).length
    const enCount = Object.keys(translations.en).length
    const zhCount = Object.keys(translations.zh).length
    expect(enCount).toBe(jaCount)
    expect(zhCount).toBe(jaCount)
  })

  it('translates every backend tool fallback code in all languages', () => {
    const fallbackCodes = [
      'blocked_by_guard',
      'pass2_function_tools',
      'pass2_function_tools_low_confidence',
      'local-csv',
      'fabric-data-agent-unavailable',
      'local-regulation-rules',
      'legacy_marketing_plan',
    ]
    for (const locale of locales) {
      const missing = fallbackCodes
        .map(code => `tool.fallback.${code}`)
        .filter(key => !translations[locale][key]?.trim())
      expect(missing, `Missing fallback translations in locale "${locale}"`).toEqual([])
    }
  })

  it('translates settled non-success tool statuses rendered by ToolEventBadges in all languages', () => {
    for (const locale of locales) {
      const missing = ['skipped', 'partial']
        .map(status => `tool.status.${status}`)
        .filter(key => !translations[locale][key]?.trim())
      expect(missing, `Missing tool status translations in locale "${locale}"`).toEqual([])
    }
  })

  it('keeps misleading page-count abbreviations and ledger jargon out of Japanese and Chinese UI strings', () => {
    // 「4P」「2P」は「全4ページ」のように書き、「正本」「台帳」は「マスター」（中国語は「主数据」）にそろえる
    const forbidden = /\b[24]P\b|正本|台帳|台账|突合|回付|決定論/
    for (const locale of ['ja', 'zh'] as const) {
      const offending = Object.entries(translations[locale]).filter(([, value]) => forbidden.test(value))
      expect(offending, `Jargon found in locale "${locale}"`).toEqual([])
    }
    expect(translations.ja['workbench.intake.try_sample_word']).toBe('販売図面 Word（全4ページ）で試す')
    expect(translations.ja['workbench.intake.try_sample_pdf']).toBe('画像マイソク PDF（全2ページ・OCR）')
    expect(translations.zh['workbench.master.intake_label']).toContain('主数据')
  })

  it('keeps status emoji out of artifact verification labels so screen readers read plain text', () => {
    for (const locale of locales) {
      for (const key of ['workbench.artifact.matched', 'workbench.artifact.mismatched', 'workbench.artifact.invalid_approval']) {
        expect(translations[locale][key]).not.toMatch(/\p{Extended_Pictographic}/u)
      }
    }
  })
})
