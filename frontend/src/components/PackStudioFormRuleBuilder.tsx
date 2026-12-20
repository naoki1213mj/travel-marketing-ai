import { AlertTriangle, BadgeCheck, ListPlus } from 'lucide-react'
import { useState } from 'react'
import type { SeverityLevel, StructuredRuleInput, StructuredRuleType } from '../lib/workbench-client'
import { fillTemplate } from '../lib/workbench-format'

type NumericUnit = NonNullable<StructuredRuleInput['unit']>

export interface PackStudioFormRuleBuilderProps {
  idPrefix: string
  tx: (key: string, fallback: string) => string
  /** フォーム入力を下書きへ追加する。追加できたら true、待機中に下書きが差し替わっていたら false */
  onSubmit: (input: StructuredRuleInput) => Promise<boolean>
}

interface FormState {
  type: StructuredRuleType
  title: string
  severity: SeverityLevel
  citation: string
  phrases: string
  exceptions: string
  replacement: string
  groups: string
  suggestedAddition: string
  maxValue: string
  unit: NumericUnit
  keyColumn: string
  targetColumn: string
  tolerancePercent: string
  guidance: string
  guideline: string
}

const RULE_TYPES: ReadonlyArray<{ value: StructuredRuleType; fallback: string }> = [
  { value: 'prohibited_phrases', fallback: '禁止表現' },
  { value: 'required_disclosure', fallback: '必須記載' },
  { value: 'numeric_limit', fallback: '数値・割引上限' },
  { value: 'master_column_check', fallback: 'マスター列の照合' },
  { value: 'ai_context_guideline', fallback: 'AI 文脈チェック観点' },
]

const SEVERITY_OPTIONS: ReadonlyArray<{ value: SeverityLevel; label: string }> = [
  { value: 'high', label: 'High（重大）' },
  { value: 'medium', label: 'Medium（要注意）' },
  { value: 'low', label: 'Low（軽微）' },
]

const NUMERIC_UNITS: readonly NumericUnit[] = ['%', '万円', '円']
// backend (src/pack_studio.py) の StructuredRuleInput の上限と揃える
const MAX_GUIDELINE_CHARS = 400
const MAX_COLUMN_CHARS = 60
const MAX_TOLERANCE_PERCENT = 50

const INITIAL_FORM: FormState = {
  type: 'prohibited_phrases',
  title: '',
  severity: 'medium',
  citation: '',
  phrases: '',
  exceptions: '',
  replacement: '',
  groups: '',
  suggestedAddition: '',
  maxValue: '',
  unit: '%',
  keyColumn: '',
  targetColumn: '',
  tolerancePercent: '0',
  guidance: '',
  guideline: '',
}

const LABEL = 'block text-[11px] font-semibold text-[var(--text-secondary)]'
const INPUT =
  'w-full min-w-0 rounded-lg border border-[var(--input-border)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:border-[var(--accent)] disabled:opacity-50'
const TEXTAREA = `${INPUT} wb-field-auto-textarea resize-y leading-relaxed`

/** カンマ・読点・改行で区切った語句を、空要素と重複を除いて返す */
function splitPhrases(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[\n,、，]+/)
        .map((phrase) => phrase.trim())
        .filter(Boolean),
    ),
  )
}

/** 「項目名: 語1, 語2」を 1 行 1 グループで解釈する。項目名のない行は連番の項目名を付ける */
function parseKeywordGroups(raw: string, unnamedLabel: (index: number) => string): Record<string, string[]> {
  const groups: Record<string, string[]> = {}
  let unnamed = 0
  for (const line of raw.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const separator = trimmed.search(/[:：]/)
    const label = separator > 0 ? trimmed.slice(0, separator).trim() : unnamedLabel(++unnamed)
    const keywords = splitPhrases(separator > 0 ? trimmed.slice(separator + 1) : trimmed)
    if (!label || keywords.length === 0) continue
    groups[label] = Array.from(new Set([...(groups[label] ?? []), ...keywords]))
  }
  return groups
}

/**
 * Pack Studio v2: 法務・業務担当者が正規表現を書かずにルールを足すためのフォーム。
 * 入力はサーバーの compile_structured_rule が ReDoS 安全な検査ルール・必須記載・マスター列の照合ルール・AI 文脈チェック観点へ決定的に変換する。
 */
export function PackStudioFormRuleBuilder({ idPrefix, tx, onSubmit }: PackStudioFormRuleBuilderProps) {
  const [form, setForm] = useState<FormState>(INITIAL_FORM)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [status, setStatus] = useState<string | null>(null)

  const fieldId = (name: string) => `${idPrefix}-${name}`
  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }))
    setError(null)
    setStatus(null)
  }

  const typeLabel = (type: StructuredRuleType) => {
    const meta = RULE_TYPES.find((item) => item.value === type) ?? RULE_TYPES[0]
    return tx(`workbench.pack_studio.form.type.${type}`, meta.fallback)
  }

  /** 入力を API 用の構造化ルールへ変換する。不足があれば利用者向けのエラー文を返す */
  const buildInput = (): { input: StructuredRuleInput } | { error: string } => {
    const title = form.title.trim()
    const citation = form.citation.trim()
    // 区分（category）は空で送り、サーバー側の「組織基準（…）」既定区分に揃える
    const base = { rule_type: form.type, category: '', severity: form.severity }

    if (form.type === 'ai_context_guideline') {
      const guideline = form.guideline.trim()
      if (!guideline) {
        return { error: tx('workbench.pack_studio.form.error.guideline', 'AI に確認させたい観点を入力してください。') }
      }
      const fallbackTitle = tx('workbench.pack_studio.form.type.ai_context_guideline', 'AI 文脈チェック観点')
      return {
        input: { ...base, title: title || fallbackTitle, citation: citation || fallbackTitle, guideline_text: guideline },
      }
    }

    if (form.type === 'master_column_check') {
      const keyColumn = form.keyColumn.trim()
      const targetColumn = form.targetColumn.trim()
      if (!keyColumn || !targetColumn) {
        return {
          error: tx('workbench.pack_studio.form.error.columns', 'マスターのキー列名と比較対象の列名を入力してください。'),
        }
      }
      const tolerancePercent = Number(form.tolerancePercent)
      if (
        !form.tolerancePercent.trim() ||
        !Number.isFinite(tolerancePercent) ||
        tolerancePercent < 0 ||
        tolerancePercent > MAX_TOLERANCE_PERCENT
      ) {
        return {
          error: fillTemplate(
            tx('workbench.pack_studio.form.error.tolerance', '許容誤差は 0〜{max}% の数値で入力してください。'),
            { max: MAX_TOLERANCE_PERCENT },
          ),
        }
      }
      const guidance = form.guidance.trim()
      const columns = { key: keyColumn, target: targetColumn }
      return {
        input: {
          ...base,
          title: title || fillTemplate(tx('workbench.pack_studio.form.master_title_default', 'マスター「{target}」列の照合'), columns),
          citation:
            citation ||
            fillTemplate(tx('workbench.pack_studio.form.master_citation_default', 'マスター（{key} → {target}）'), columns),
          master_key_column: keyColumn,
          master_target_column: targetColumn,
          tolerance_percent: tolerancePercent,
          ...(guidance ? { guidance } : {}),
        },
      }
    }

    if (!title) return { error: tx('workbench.pack_studio.form.error.title', 'ルール名を入力してください。') }
    if (!citation) return { error: tx('workbench.pack_studio.form.error.citation', '根拠条項を入力してください。') }

    if (form.type === 'prohibited_phrases') {
      const phrases = splitPhrases(form.phrases)
      if (phrases.length === 0) {
        return { error: tx('workbench.pack_studio.form.error.phrases', '禁止する語句を 1 つ以上入力してください。') }
      }
      const exceptions = splitPhrases(form.exceptions)
      return {
        input: {
          ...base,
          title,
          citation,
          phrases,
          ...(exceptions.length > 0 ? { exceptions } : {}),
          replacement: form.replacement.trim() || null,
        },
      }
    }

    if (form.type === 'required_disclosure') {
      const groups = parseKeywordGroups(form.groups, (index) =>
        fillTemplate(tx('workbench.pack_studio.form.group_default', '項目{n}'), { n: index }),
      )
      if (Object.keys(groups).length === 0) {
        return {
          error: tx(
            'workbench.pack_studio.form.error.groups',
            '必須キーワードを「項目名: 語1, 語2」の形式で 1 行以上入力してください。',
          ),
        }
      }
      const suggestedAddition = form.suggestedAddition.trim()
      return {
        input: {
          ...base,
          title,
          citation,
          required_groups: groups,
          ...(suggestedAddition ? { suggested_addition: suggestedAddition } : {}),
        },
      }
    }

    const maxValue = Number(form.maxValue)
    if (!form.maxValue.trim() || !Number.isFinite(maxValue) || maxValue < 0) {
      return { error: tx('workbench.pack_studio.form.error.max_value', '上限値は 0 以上の数値で入力してください。') }
    }
    return { input: { ...base, title, citation, max_value: maxValue, unit: form.unit } }
  }

  const handleSubmit = async () => {
    if (busy) return
    const built = buildInput()
    if ('error' in built) {
      setError(built.error)
      setStatus(null)
      return
    }
    setBusy(true)
    setError(null)
    setStatus(null)
    try {
      const added = await onSubmit(built.input)
      if (!added) {
        setError(
          tx(
            'workbench.pack_studio.form.superseded',
            '追加中に下書きが切り替わったため、ルールは追加していません。もう一度追加してください。',
          ),
        )
        return
      }
      setStatus(
        built.input.rule_type === 'ai_context_guideline'
          ? tx('workbench.pack_studio.form.added_guideline', 'AI 文脈チェック観点を下書きに追加しました。')
          : fillTemplate(tx('workbench.pack_studio.form.added', '「{title}」を下書きに追加しました。'), {
              title: built.input.title,
            }),
      )
      // 種類・重大度・根拠条項は続けて同じ規程から追加しやすいよう残し、ルール固有の入力だけ消す
      setForm((current) => ({ ...INITIAL_FORM, type: current.type, severity: current.severity, citation: current.citation }))
    } catch (err: unknown) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : tx('workbench.pack_studio.form.error.failed', 'ルールの追加に失敗しました。'),
      )
    } finally {
      setBusy(false)
    }
  }

  const headingId = fieldId('heading')
  const showCommon = form.type !== 'ai_context_guideline'
  const commonOptional = form.type === 'master_column_check'

  return (
    <section
      aria-labelledby={headingId}
      aria-busy={busy}
      className="space-y-2.5 rounded-2xl border border-[var(--accent)]/35 bg-[var(--accent-soft)] p-3"
    >
      <div className="min-w-0">
        <h3 id={headingId} className="flex items-center gap-1.5 text-xs font-semibold text-[var(--text-primary)]">
          <ListPlus className="h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
          {tx('workbench.pack_studio.form.heading', 'フォームでルールを追加（正規表現不要）')}
        </h3>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
          {tx(
            'workbench.pack_studio.form.desc',
            '業務の言葉で入力すると、サーバーが安全な検査ルールへ変換して下書きに追加します。',
          )}
        </p>
      </div>

      <div className="space-y-1">
        <label htmlFor={fieldId('type')} className={LABEL}>
          {tx('workbench.pack_studio.form.type', 'ルールの種類')}
        </label>
        <select
          id={fieldId('type')}
          value={form.type}
          disabled={busy}
          onChange={(event) => update('type', event.target.value as StructuredRuleType)}
          className={INPUT}
        >
          {RULE_TYPES.map((item) => (
            <option key={item.value} value={item.value}>
              {typeLabel(item.value)}
            </option>
          ))}
        </select>
      </div>

      {showCommon && (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div className="min-w-0 space-y-1 sm:col-span-2">
            <label htmlFor={fieldId('title')} className={LABEL}>
              {commonOptional
                ? tx('workbench.pack_studio.form.title_optional', 'ルール名（任意）')
                : tx('workbench.pack_studio.form.title', 'ルール名・項目名')}
            </label>
            <input
              id={fieldId('title')}
              type="text"
              value={form.title}
              maxLength={120}
              disabled={busy}
              onChange={(event) => update('title', event.target.value)}
              className={INPUT}
            />
          </div>
          <div className="min-w-0 space-y-1">
            <label htmlFor={fieldId('severity')} className={LABEL}>
              {tx('workbench.pack_studio.form.severity', '重大度')}
            </label>
            <select
              id={fieldId('severity')}
              value={form.severity}
              disabled={busy}
              onChange={(event) => update('severity', event.target.value as SeverityLevel)}
              className={INPUT}
            >
              {SEVERITY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <div className="min-w-0 space-y-1">
            <label htmlFor={fieldId('citation')} className={LABEL}>
              {commonOptional
                ? tx('workbench.pack_studio.form.citation_optional', '根拠条項（任意）')
                : tx('workbench.pack_studio.form.citation', '根拠条項')}
            </label>
            <input
              id={fieldId('citation')}
              type="text"
              value={form.citation}
              maxLength={200}
              disabled={busy}
              onChange={(event) => update('citation', event.target.value)}
              placeholder={tx('workbench.pack_studio.form.citation_placeholder', '例: 広告表示規程 第5条')}
              className={INPUT}
            />
          </div>
        </div>
      )}

      {form.type === 'prohibited_phrases' && (
        <div className="space-y-2">
          <div className="space-y-1">
            <label htmlFor={fieldId('phrases')} className={LABEL}>
              {tx('workbench.pack_studio.form.phrases', '禁止する語句（カンマ・改行区切り）')}
            </label>
            <textarea
              id={fieldId('phrases')}
              rows={2}
              value={form.phrases}
              disabled={busy}
              onChange={(event) => update('phrases', event.target.value)}
              placeholder={tx('workbench.pack_studio.form.phrases_placeholder', '例: 業界No.1, 絶対, 完全')}
              className={TEXTAREA}
            />
          </div>
          <div className="space-y-1">
            <label htmlFor={fieldId('exceptions')} className={LABEL}>
              {tx('workbench.pack_studio.form.exceptions', '除外する正当な語句（任意・否定表現など）')}
            </label>
            <textarea
              id={fieldId('exceptions')}
              rows={2}
              value={form.exceptions}
              disabled={busy}
              onChange={(event) => update('exceptions', event.target.value)}
              placeholder={tx('workbench.pack_studio.form.exceptions_placeholder', '例: 完全予約制, 完全分煙')}
              className={TEXTAREA}
            />
          </div>
          <div className="space-y-1">
            <label htmlFor={fieldId('replacement')} className={LABEL}>
              {tx('workbench.pack_studio.form.replacement', '置換候補（任意）')}
            </label>
            <input
              id={fieldId('replacement')}
              type="text"
              value={form.replacement}
              maxLength={200}
              disabled={busy}
              onChange={(event) => update('replacement', event.target.value)}
              className={INPUT}
            />
          </div>
        </div>
      )}

      {form.type === 'required_disclosure' && (
        <div className="space-y-2">
          <div className="space-y-1">
            <label htmlFor={fieldId('groups')} className={LABEL}>
              {tx('workbench.pack_studio.form.groups', '必須キーワード（1 行に「項目名: 語1, 語2」）')}
            </label>
            <textarea
              id={fieldId('groups')}
              rows={3}
              value={form.groups}
              disabled={busy}
              onChange={(event) => update('groups', event.target.value)}
              placeholder={tx(
                'workbench.pack_studio.form.groups_placeholder',
                '取引態様: 売主, 媒介, 代理\n免許番号: 宅地建物取引業',
              )}
              className={TEXTAREA}
            />
          </div>
          <div className="space-y-1">
            <label htmlFor={fieldId('suggested-addition')} className={LABEL}>
              {tx('workbench.pack_studio.form.suggested_addition', '追記の案内文（任意）')}
            </label>
            <input
              id={fieldId('suggested-addition')}
              type="text"
              value={form.suggestedAddition}
              maxLength={300}
              disabled={busy}
              onChange={(event) => update('suggestedAddition', event.target.value)}
              className={INPUT}
            />
          </div>
        </div>
      )}

      {form.type === 'numeric_limit' && (
        <div className="grid grid-cols-2 gap-2">
          <div className="min-w-0 space-y-1">
            <label htmlFor={fieldId('max-value')} className={LABEL}>
              {tx('workbench.pack_studio.form.max_value', '上限値')}
            </label>
            <input
              id={fieldId('max-value')}
              type="number"
              inputMode="decimal"
              min={0}
              step="any"
              value={form.maxValue}
              disabled={busy}
              onChange={(event) => update('maxValue', event.target.value)}
              placeholder="20"
              className={INPUT}
            />
          </div>
          <div className="min-w-0 space-y-1">
            <label htmlFor={fieldId('unit')} className={LABEL}>
              {tx('workbench.pack_studio.form.unit', '単位')}
            </label>
            <select
              id={fieldId('unit')}
              value={form.unit}
              disabled={busy}
              onChange={(event) => update('unit', event.target.value as NumericUnit)}
              className={INPUT}
            >
              {NUMERIC_UNITS.map((unit) => (
                <option key={unit} value={unit}>
                  {unit}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {form.type === 'master_column_check' && (
        <div className="space-y-2">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="min-w-0 space-y-1">
              <label htmlFor={fieldId('key-column')} className={LABEL}>
                {tx('workbench.pack_studio.form.key_column', 'マスターのキー列名')}
              </label>
              <input
                id={fieldId('key-column')}
                type="text"
                value={form.keyColumn}
                maxLength={MAX_COLUMN_CHARS}
                disabled={busy}
                onChange={(event) => update('keyColumn', event.target.value)}
                placeholder={tx('workbench.pack_studio.form.key_column_placeholder', '例: 物件ID')}
                className={INPUT}
              />
            </div>
            <div className="min-w-0 space-y-1">
              <label htmlFor={fieldId('target-column')} className={LABEL}>
                {tx('workbench.pack_studio.form.target_column', '比較対象の列名')}
              </label>
              <input
                id={fieldId('target-column')}
                type="text"
                value={form.targetColumn}
                maxLength={MAX_COLUMN_CHARS}
                disabled={busy}
                onChange={(event) => update('targetColumn', event.target.value)}
                placeholder={tx('workbench.pack_studio.form.target_column_placeholder', '例: 販売価格')}
                className={INPUT}
              />
            </div>
          </div>
          <div className="space-y-1">
            <label htmlFor={fieldId('tolerance')} className={LABEL}>
              {tx('workbench.pack_studio.form.tolerance', '許容誤差（%・0 は完全一致）')}
            </label>
            <input
              id={fieldId('tolerance')}
              type="number"
              inputMode="decimal"
              min={0}
              max={MAX_TOLERANCE_PERCENT}
              step="any"
              value={form.tolerancePercent}
              disabled={busy}
              onChange={(event) => update('tolerancePercent', event.target.value)}
              aria-describedby={fieldId('tolerance-hint')}
              className={INPUT}
            />
            <p id={fieldId('tolerance-hint')} className="text-[10px] leading-relaxed text-[var(--text-muted)]">
              {tx(
                'workbench.pack_studio.form.tolerance_hint',
                '価格・面積などの数値列で、マスターの値からこの割合までの差を一致とみなします（0〜50%）。',
              )}
            </p>
          </div>
          <div className="space-y-1">
            <label htmlFor={fieldId('guidance')} className={LABEL}>
              {tx('workbench.pack_studio.form.guidance', '確認の案内（任意）')}
            </label>
            <input
              id={fieldId('guidance')}
              type="text"
              value={form.guidance}
              maxLength={300}
              disabled={busy}
              onChange={(event) => update('guidance', event.target.value)}
              className={INPUT}
            />
          </div>
        </div>
      )}

      {form.type === 'ai_context_guideline' && (
        <div className="space-y-1">
          <label htmlFor={fieldId('guideline')} className={LABEL}>
            {tx('workbench.pack_studio.form.guideline', 'AI に確認させたい観点（自由記述）')}
          </label>
          <textarea
            id={fieldId('guideline')}
            rows={3}
            value={form.guideline}
            maxLength={MAX_GUIDELINE_CHARS}
            disabled={busy}
            onChange={(event) => update('guideline', event.target.value)}
            placeholder={tx(
              'workbench.pack_studio.form.guideline_placeholder',
              '例: 将来の値上がりや利益を断定・示唆する言い回しがないか確認する',
            )}
            className={TEXTAREA}
          />
        </div>
      )}

      {error && (
        <p
          role="alert"
          className="flex items-start gap-1.5 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-surface)] px-3 py-2 text-xs text-[var(--danger-text)]"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 break-words">{error}</span>
        </p>
      )}
      {status && (
        <p
          role="status"
          className="flex items-start gap-1.5 rounded-xl border border-[var(--success-border)] bg-[var(--success-surface)] px-3 py-2 text-xs text-[var(--success-text)]"
        >
          <BadgeCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 break-words">{status}</span>
        </p>
      )}

      <button
        type="button"
        onClick={() => void handleSubmit()}
        disabled={busy}
        aria-busy={busy}
        className="inline-flex w-full items-center justify-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] transition hover:bg-[var(--accent-strong)] disabled:cursor-not-allowed disabled:opacity-45"
      >
        <ListPlus className="h-3.5 w-3.5" aria-hidden="true" />
        {busy
          ? tx('workbench.pack_studio.form.submitting', '追加中…')
          : tx('workbench.pack_studio.form.submit', 'ルールを追加')}
      </button>
    </section>
  )
}
