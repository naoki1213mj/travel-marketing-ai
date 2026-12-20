import {
  AlertTriangle,
  BadgeCheck,
  Building,
  ChevronDown,
  Download,
  FileText,
  FlaskConical,
  Pencil,
  Plus,
  Rocket,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type PointerEvent,
  type SyntheticEvent,
} from 'react'
import {
  closeTopLayerDialog,
  isPointerOutsideDialog,
  openModalDialog,
  supportsDialogClosedBy,
  supportsTopLayerExit,
} from '../lib/top-layer-dialog'
import {
  compilePackStudioRule,
  deletePackStudioPack,
  exportCustomPackJson,
  generatePackStudioDraft,
  listPackStudioPacks,
  previewPackStudioDraft,
  savePackStudioPack,
  uploadPackStudioDraft,
  type CompiledStructuredRule,
  type DomainPackSummary,
  type MasterColumnRuleDraft,
  type PackPreviewResult,
  type PackRequiredItemDraft,
  type PackRuleDraft,
  type PackScope,
  type PackStudioDraft,
  type PackStudioSavedPack,
  type ReviewModelOption,
  type SeverityLevel,
  type StructuredRuleInput,
} from '../lib/workbench-client'
import { fillTemplate, shortDateTime } from '../lib/workbench-format'
import { PackStudioFormRuleBuilder } from './PackStudioFormRuleBuilder'

export interface PackStudioModalProps {
  open: boolean
  onClose: () => void
  reviewModels?: ReviewModelOption[]
  onPackPublished: (pack: DomainPackSummary) => void
  onPackDeleted?: (packId: string) => void
  /** i18n。未指定または未登録のキーは日本語の既定文言で表示する */
  t?: (key: string) => string
}

interface PreviewSnapshot {
  result: PackPreviewResult
  revision: number
  sample: string
}

const POLICY_ACCEPT = '.pdf,.docx,.pptx,.xlsx,.txt,.md'
const POLICY_EXTENSIONS = POLICY_ACCEPT.split(',')
// backend (src/pack_studio.py / src/api/workbench.py) の上限と揃える
const MAX_POLICY_CHARS = 30_000
const MAX_SAMPLE_CHARS = 20_000
const MAX_PATTERN_CHARS = 300
const MAX_CONTEXT_GUIDELINES = 20
const MAX_CONTEXT_GUIDELINE_CHARS = 450
const MAX_MASTER_COLUMN_RULES = 30
// 旧形式の下書きで規程要約に書かれた観点行（backend の _CONTEXT_GUIDELINE_LINE_RE と揃える）
const CONTEXT_GUIDELINE_LINE = /^(?:AI 文脈チェック観点|マスター照合観点|正本突合観点)[:：]/
const MANUAL_RULE_PREFIX = 'PS-MAN-'
const DEFERRED_RULE_INDEX = 6
const NO_REVIEW_MODELS: ReviewModelOption[] = []
// 組織共有 Pack は org- 付き ID を必須とし、個人 Pack とは ID 名前空間を分ける（backend の PackStudioDraft.id 上限と揃える）
const ORG_PACK_PREFIX = 'org-'
const MAX_PACK_ID_CHARS = 40

const SEVERITY_OPTIONS: ReadonlyArray<{ value: SeverityLevel; label: string }> = [
  { value: 'high', label: 'High（重大）' },
  { value: 'medium', label: 'Medium（要注意）' },
  { value: 'low', label: 'Low（軽微）' },
]

const SEVERITY_BADGE: Record<SeverityLevel, string> = {
  high: 'border-rose-500/40 bg-rose-500/10 text-rose-800 dark:text-rose-200',
  medium: 'border-amber-500/45 bg-amber-500/10 text-amber-900 dark:text-amber-200',
  low: 'border-sky-500/40 bg-sky-500/10 text-sky-900 dark:text-sky-200',
}

const SECTION_CARD = 'min-w-0 rounded-[22px] border border-[var(--panel-border)] bg-[var(--panel-bg)] p-4'
const STEP_KICKER = 'text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--accent-strong)]'
const FIELD_LABEL = 'block text-xs font-semibold text-[var(--text-primary)]'
const FIELD_INPUT =
  'w-full min-w-0 rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:border-[var(--accent)] disabled:opacity-50'
const COMPACT_INPUT =
  'w-full min-w-0 rounded-lg border border-[var(--input-border)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:border-[var(--accent)]'
const PRIMARY_BUTTON =
  'inline-flex items-center justify-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] shadow-[0_10px_24px_rgba(14,116,144,0.22)] transition hover:bg-[var(--accent-strong)] disabled:cursor-not-allowed disabled:opacity-45 disabled:shadow-none'
const SECONDARY_BUTTON =
  'inline-flex items-center justify-center gap-1.5 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent)]/50 hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-45'
const DANGER_BUTTON =
  'inline-flex items-center justify-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-800 transition hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-45 dark:text-rose-200'
const SWITCH_PROPS = { switch: '' } as Record<string, string>
const CLOSED_BY_ANY = { closedby: 'any' } as Record<string, string>

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

function isVersionConflict(error: unknown): boolean {
  return typeof error === 'object' && error !== null && (error as { status?: unknown }).status === 409
}

const VERSION_CONFLICT_MESSAGE =
  '別のタブまたは操作で新しいバージョンが公開されています。再読み込みしてから保存してください。'
const EXTRACT_SUPERSEDED_MESSAGE =
  '抽出中に下書きが編集されたため、抽出結果は適用していません。編集内容を確認してから再度抽出してください。'

function pickDefaultReviewModel(models: readonly ReviewModelOption[]): string {
  return models.find((model) => model.is_default === 'true')?.id ?? models[0]?.id ?? ''
}

function isAcceptedPolicyFile(name: string): boolean {
  const lower = name.toLowerCase()
  return POLICY_EXTENSIONS.some((ext) => lower.endsWith(ext))
}

function createManualRule(existing: readonly PackRuleDraft[]): PackRuleDraft {
  const used = new Set(existing.map((rule) => rule.rule_id))
  let sequence = 1
  while (used.has(`${MANUAL_RULE_PREFIX}${String(sequence).padStart(3, '0')}`)) sequence += 1
  return {
    rule_id: `${MANUAL_RULE_PREFIX}${String(sequence).padStart(3, '0')}`,
    category: '手動追加',
    severity: 'medium',
    title: '',
    pattern: '',
    issue_template: '社内規程で確認が必要な表現「{match}」が含まれています。',
    citation: '',
    suggested_replacement: null,
    suggested_guidance: '社内規程に照らして表現を確認し、必要に応じて修正してください。',
    requires_evidence: false,
    source_clause: '',
    extraction_method: 'deterministic',
    enabled: true,
  }
}

/** 送信前に backend の Pydantic 検証で 400/422 になる入力を、どのルールの何が不足しているか分かる形で先に示す */
function validateDraft(draft: PackStudioDraft): string[] {
  const errors: string[] = []
  if (!draft.name.trim()) errors.push('Pack 名を入力してください。')
  if (!draft.audience.trim()) errors.push('対象部門 / 読者を入力してください。')
  const seen = new Set<string>()
  for (const rule of draft.rules) {
    if (seen.has(rule.rule_id)) errors.push(`${rule.rule_id}: ルール ID が重複しています。`)
    seen.add(rule.rule_id)
    if (!rule.title.trim()) errors.push(`${rule.rule_id}: ルール名を入力してください。`)
    if (!rule.pattern.trim()) errors.push(`${rule.rule_id}: 検出パターンを入力してください。`)
    else if (rule.pattern.length > MAX_PATTERN_CHARS) {
      errors.push(`${rule.rule_id}: 検出パターンは ${MAX_PATTERN_CHARS} 文字以内にしてください。`)
    }
    if (!rule.citation.trim()) errors.push(`${rule.rule_id}: 根拠条項を入力してください。`)
  }
  for (const item of draft.required_items) {
    if (seen.has(item.rule_id)) errors.push(`${item.rule_id}: ルール ID が重複しています。`)
    seen.add(item.rule_id)
  }
  const masterRules = draft.master_column_rules ?? []
  if (masterRules.length > MAX_MASTER_COLUMN_RULES) {
    errors.push(`マスター列の照合ルールは ${MAX_MASTER_COLUMN_RULES} 件までです。`)
  }
  for (const rule of masterRules) {
    if (seen.has(rule.rule_id)) errors.push(`${rule.rule_id}: ルール ID が重複しています。`)
    seen.add(rule.rule_id)
    if (!rule.key_column.trim() || !rule.target_column.trim()) {
      errors.push(`${rule.rule_id}: マスターのキー列名と比較対象の列名を入力してください。`)
    }
  }
  const guidelineEntries = draft.context_guidelines ?? []
  guidelineEntries.forEach((guideline, index) => {
    if (!guideline.trim()) {
      errors.push(`AI 文脈チェック観点 ${index + 1}: 内容を入力するか削除してください。`)
    }
  })
  const guidelines = draftGuidelines(draft)
  if (guidelines.length > MAX_CONTEXT_GUIDELINES) {
    errors.push(`AI 文脈チェック観点は ${MAX_CONTEXT_GUIDELINES} 件までです。`)
  }
  const enabledRules = draft.rules.filter((rule) => rule.enabled)
  const enabledRequired = draft.required_items.filter((item) => item.enabled)
  // AI 文脈チェック観点だけ・正本列突合ルールだけの Pack も公開できる（backend の公開条件と揃える）
  if (
    enabledRules.length === 0 &&
    enabledRequired.length === 0 &&
    guidelines.length === 0 &&
    masterRules.length === 0
  ) {
    errors.push('有効なルール・必須確認項目・マスター列の照合ルール・AI 文脈チェック観点のいずれかを 1 件以上残してください。')
  }
  return errors
}

function upsertSavedPack(list: readonly PackStudioSavedPack[], entry: PackStudioSavedPack): PackStudioSavedPack[] {
  const index = list.findIndex((item) => item.summary.id === entry.summary.id)
  if (index === -1) return [entry, ...list]
  return list.map((item, i) => (i === index ? entry : item))
}

function isOrganizationPackId(id: string): boolean {
  return id.startsWith(ORG_PACK_PREFIX)
}

/** 組織共有へ切り替えるときは org- を付ける。上限を超える場合は自動採番の custom_ を外して収める */
function toOrganizationPackId(id: string): string {
  if (isOrganizationPackId(id)) return id
  const prefixed = `${ORG_PACK_PREFIX}${id}`
  if (prefixed.length <= MAX_PACK_ID_CHARS) return prefixed
  return `${ORG_PACK_PREFIX}${id.replace(/^custom_/, '')}`.slice(0, MAX_PACK_ID_CHARS)
}

/** 個人用へ戻すときは org- を外す（個人 Pack では org- 付き ID をサーバーが拒否する） */
function toPrivatePackId(id: string): string {
  if (!isOrganizationPackId(id)) return id
  const base = id.slice(ORG_PACK_PREFIX.length).replace(/^[-_]+/, '')
  return base.length >= 2 ? base : `custom_${base || 'pack'}`
}

/** 保存済み Pack の公開範囲。旧 API 応答では pack_tier / org- 付き ID から補う */
function savedPackScope(entry: PackStudioSavedPack): PackScope {
  if (entry.scope) return entry.scope
  if (entry.summary.scope) return entry.summary.scope
  return entry.summary.pack_tier === 'organization' || isOrganizationPackId(entry.summary.id) ? 'organization' : 'private'
}

/** フォームで生成したルールの ID が下書き内の既存 ID と重複しないよう連番を付ける */
function uniqueRuleId(base: string, used: ReadonlySet<string>): string {
  const seed = base.trim() || 'PS-FORM'
  if (!used.has(seed)) return seed
  let sequence = 2
  while (used.has(`${seed}-${sequence}`)) sequence += 1
  return `${seed}-${sequence}`
}

function draftRuleIds(draft: PackStudioDraft): Set<string> {
  return new Set([
    ...draft.rules.map((rule) => rule.rule_id),
    ...draft.required_items.map((item) => item.rule_id),
    ...(draft.master_column_rules ?? []).map((rule) => rule.rule_id),
  ])
}

/** サーバーが返す DomainRule / RequiredItemRule に、下書き候補として必要な既定値（有効・決定的抽出）を補う */
function normalizeCompiledRule(rule: PackRuleDraft, used: ReadonlySet<string>): PackRuleDraft {
  return {
    ...rule,
    rule_id: uniqueRuleId(rule.rule_id, used),
    suggested_replacement: rule.suggested_replacement ?? null,
    source_clause: rule.source_clause ?? '',
    extraction_method: rule.extraction_method ?? 'deterministic',
    enabled: rule.enabled ?? true,
  }
}

function normalizeCompiledRequiredItem(item: PackRequiredItemDraft, used: ReadonlySet<string>): PackRequiredItemDraft {
  return {
    ...item,
    rule_id: uniqueRuleId(item.rule_id, used),
    any_keywords: item.any_keywords ?? [],
    required_groups: item.required_groups ?? {},
    source_clause: item.source_clause ?? '',
    extraction_method: item.extraction_method ?? 'deterministic',
    enabled: item.enabled ?? true,
  }
}

function normalizeCompiledMasterRule(rule: MasterColumnRuleDraft, used: ReadonlySet<string>): MasterColumnRuleDraft {
  return {
    ...rule,
    rule_id: uniqueRuleId(rule.rule_id, used),
    tolerance_percent: rule.tolerance_percent ?? 0,
    guidance: rule.guidance ?? '',
  }
}

/** backend の collect_context_guidelines と同じく、context_guidelines と規程要約内の観点行を重複なく返す */
function draftGuidelines(draft: PackStudioDraft): string[] {
  const summaryLines = draft.regulations_summary
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => CONTEXT_GUIDELINE_LINE.test(line))
  return Array.from(new Set([...(draft.context_guidelines ?? []).map((line) => line.trim()), ...summaryLines])).filter(
    Boolean,
  )
}

/**
 * 観点の正本を context_guidelines に一本化する。旧形式の下書きで規程要約に書かれた観点行は context_guidelines へ移し、
 * 要約からは除いて二重に持たない（要約が空になる場合は backend の最小長を満たす既定文にする）
 */
function normalizeDraftGuidelines(draft: PackStudioDraft): PackStudioDraft {
  const lines = draft.regulations_summary.split('\n')
  const summaryGuidelines = lines.map((line) => line.trim()).filter((line) => CONTEXT_GUIDELINE_LINE.test(line))
  if (summaryGuidelines.length === 0) return draft
  const remaining = lines
    .filter((line) => !CONTEXT_GUIDELINE_LINE.test(line.trim()))
    .join('\n')
    .trim()
  return {
    ...draft,
    regulations_summary: remaining || `${draft.name.trim() || 'カスタム Pack'}（社内規程から生成）`,
    context_guidelines: Array.from(new Set([...(draft.context_guidelines ?? []), ...summaryGuidelines])),
  }
}

interface RuleCandidateCardProps {
  rule: PackRuleDraft
  idPrefix: string
  deferred: boolean
  matched: boolean | null
  advancedLabel: string
  onChange: (patch: Partial<PackRuleDraft>) => void
  onRemove: () => void
}

function RuleCandidateCard({ rule, idPrefix, deferred, matched, advancedLabel, onChange, onRemove }: RuleCandidateCardProps) {
  const isManual = rule.rule_id.startsWith(MANUAL_RULE_PREFIX)
  const isAi = rule.extraction_method === 'ai_candidate'
  // 正規表現は詳細設定に畳む。手動追加でパターン未入力のルールだけは最初から開いて入力できるようにする
  const [advancedInitiallyOpen] = useState(() => isManual && !rule.pattern)
  const headingId = `${idPrefix}-heading`
  const methodLabel = isManual ? '手動追加' : isAi ? 'AI候補（要人確認）' : '決定的抽出'
  const methodTone = isManual
    ? 'border-violet-500/40 bg-violet-500/10 text-violet-900 dark:text-violet-200'
    : isAi
      ? 'border-amber-500/45 bg-amber-500/12 text-amber-900 dark:text-amber-200'
      : 'border-teal-600/40 bg-teal-500/10 text-teal-900 dark:text-teal-200'
  return (
    <article
      aria-labelledby={headingId}
      className={`wb-finding-card rounded-2xl border p-3 transition ${
        rule.enabled
          ? 'border-[var(--panel-border)] bg-[var(--surface)]'
          : 'border-dashed border-[var(--panel-border)] bg-[var(--panel-strong)] opacity-80'
      } ${deferred ? 'wb-deferred-finding' : ''}`}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <span className="flex items-center gap-1.5">
          <input
            id={`${idPrefix}-enabled`}
            type="checkbox"
            role="switch"
            {...SWITCH_PROPS}
            checked={rule.enabled}
            onChange={(event) => onChange({ enabled: event.target.checked })}
          />
          <label htmlFor={`${idPrefix}-enabled`} className="text-[11px] font-semibold text-[var(--text-primary)]">
            有効<span className="sr-only"> {rule.rule_id}</span>
          </label>
        </span>
        <h3 id={headingId} className="font-mono text-[11px] font-semibold text-[var(--text-secondary)]">
          {rule.rule_id}
        </h3>
        <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${methodTone}`}>{methodLabel}</span>
        {matched !== null && (
          <span
            className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
              matched
                ? 'border-emerald-600/40 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200'
                : 'border-[var(--panel-border)] text-[var(--text-muted)]'
            }`}
          >
            {matched ? '試し当てで検出' : '試し当てで未検出'}
          </span>
        )}
        <span className="ms-auto flex items-center gap-1.5">
          <label htmlFor={`${idPrefix}-severity`} className="text-[11px] text-[var(--text-muted)]">
            重大度
          </label>
          <select
            id={`${idPrefix}-severity`}
            value={rule.severity}
            onChange={(event) => onChange({ severity: event.target.value as SeverityLevel })}
            className={`wb-field-auto-select rounded-lg border px-2 py-1 text-[11px] font-semibold ${SEVERITY_BADGE[rule.severity]}`}
          >
            {SEVERITY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </span>
      </div>

      <div className="wb-finding-fields mt-2.5">
        <div className="col-span-full min-w-0 space-y-1">
          <label htmlFor={`${idPrefix}-title`} className="block text-[11px] font-semibold text-[var(--text-secondary)]">
            ルール名
          </label>
          <input
            id={`${idPrefix}-title`}
            type="text"
            value={rule.title}
            maxLength={120}
            onChange={(event) => onChange({ title: event.target.value })}
            placeholder="例: 「業界No.1」の使用禁止"
            className={COMPACT_INPUT}
          />
        </div>
        <div className="min-w-0 space-y-1">
          <label htmlFor={`${idPrefix}-replacement`} className="block text-[11px] font-semibold text-[var(--text-secondary)]">
            置換候補
          </label>
          <input
            id={`${idPrefix}-replacement`}
            type="text"
            value={rule.suggested_replacement ?? ''}
            maxLength={200}
            onChange={(event) => onChange({ suggested_replacement: event.target.value === '' ? null : event.target.value })}
            placeholder="空欄 = 削除または根拠確認を促す"
            className={COMPACT_INPUT}
          />
        </div>
        <div className="min-w-0 space-y-1">
          <label htmlFor={`${idPrefix}-citation`} className="block text-[11px] font-semibold text-[var(--text-secondary)]">
            根拠条項（citation）
          </label>
          <input
            id={`${idPrefix}-citation`}
            type="text"
            value={rule.citation}
            maxLength={200}
            onChange={(event) => onChange({ citation: event.target.value })}
            placeholder="例: 広告表示規程 第5条"
            className={COMPACT_INPUT}
          />
        </div>
      </div>

      <details
        open={advancedInitiallyOpen}
        className="group mt-2 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1.5"
      >
        <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)]">
          <SlidersHorizontal className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span className="shrink-0">{advancedLabel}</span>
          {rule.pattern && (
            <code className="min-w-0 flex-1 truncate font-mono text-[10px] font-normal text-[var(--text-muted)]">
              {rule.pattern}
            </code>
          )}
          <ChevronDown className="ms-auto h-3 w-3 shrink-0 transition group-open:rotate-180" aria-hidden="true" />
        </summary>
        <div className="mt-1.5 space-y-1">
          <label htmlFor={`${idPrefix}-pattern`} className="block text-[11px] font-semibold text-[var(--text-secondary)]">
            検出パターン（正規表現）
          </label>
          <input
            id={`${idPrefix}-pattern`}
            type="text"
            value={rule.pattern}
            maxLength={MAX_PATTERN_CHARS}
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            onChange={(event) => onChange({ pattern: event.target.value })}
            placeholder="例: 業界(?:No\.?1|一番)"
            className={`${COMPACT_INPUT} font-mono`}
          />
        </div>
      </details>

      {rule.source_clause && rule.source_clause !== rule.citation && (
        <p className="mt-2 break-words border-s-2 border-[var(--panel-border)] ps-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
          <span className="font-semibold">原文条項:</span> {rule.source_clause}
        </p>
      )}

      <div className="mt-2.5 flex justify-end">
        <button type="button" onClick={onRemove} aria-label={`${rule.rule_id} を削除`} className={DANGER_BUTTON}>
          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
          削除
        </button>
      </div>
    </article>
  )
}

function RequiredItemRow({
  item,
  idPrefix,
  onToggle,
}: {
  item: PackRequiredItemDraft
  idPrefix: string
  onToggle: (enabled: boolean) => void
}) {
  const groupLabels = Array.from(
    new Set([...Object.keys(item.required_groups ?? {}), ...Object.keys(item.required_group_patterns ?? {})]),
  )
  return (
    <li
      className={`flex min-w-0 items-start gap-2 rounded-xl border px-2.5 py-2 ${
        item.enabled ? 'border-[var(--panel-border)] bg-[var(--surface)]' : 'border-dashed border-[var(--panel-border)] opacity-80'
      }`}
    >
      <input
        id={`${idPrefix}-enabled`}
        type="checkbox"
        role="switch"
        {...SWITCH_PROPS}
        checked={item.enabled}
        onChange={(event) => onToggle(event.target.checked)}
        className="mt-0.5"
      />
      <div className="min-w-0 flex-1">
        <label htmlFor={`${idPrefix}-enabled`} className="block break-words text-xs font-semibold text-[var(--text-primary)]">
          {item.title}
        </label>
        <p className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
          {item.rule_id} · {item.severity.toUpperCase()}
          {item.extraction_method === 'ai_candidate' && ' · AI候補（要人確認）'}
        </p>
        {item.any_keywords.length > 0 && (
          <ul aria-label={`${item.title} のキーワード`} className="mt-1 flex flex-wrap gap-1">
            {item.any_keywords.slice(0, 8).map((keyword) => (
              <li
                key={keyword}
                className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
              >
                {keyword}
              </li>
            ))}
            {item.any_keywords.length > 8 && (
              <li className="px-1 text-[10px] text-[var(--text-muted)]">+{item.any_keywords.length - 8}</li>
            )}
          </ul>
        )}
        {groupLabels.length > 0 && (
          <p className="mt-1 break-words text-[10px] text-[var(--text-muted)]">確認項目: {groupLabels.join(' / ')}</p>
        )}
      </div>
    </li>
  )
}

function MasterColumnRuleRow({
  rule,
  toleranceLabel,
  removeLabel,
  removeText,
  onRemove,
}: {
  rule: MasterColumnRuleDraft
  toleranceLabel: string
  removeLabel: string
  removeText: string
  onRemove: () => void
}) {
  return (
    <li
      aria-label={rule.title}
      className="flex min-w-0 items-start gap-2 rounded-xl border border-[var(--panel-border)] bg-[var(--surface)] px-2.5 py-2"
    >
      <div className="min-w-0 flex-1">
        <p className="break-words text-xs font-semibold text-[var(--text-primary)]">{rule.title}</p>
        <p className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
          {rule.rule_id} · {rule.severity.toUpperCase()}
        </p>
        <p className="mt-1 flex flex-wrap items-center gap-1 text-[11px] text-[var(--text-secondary)]">
          <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-1.5 py-0.5">
            {rule.key_column}
          </span>
          <span aria-hidden="true">→</span>
          <span className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-1.5 py-0.5">
            {rule.target_column}
          </span>
          <span className="text-[10px] text-[var(--text-muted)]">{toleranceLabel}</span>
        </p>
        {rule.citation && (
          <p className="mt-1 break-words text-[10px] text-[var(--text-muted)]">根拠: {rule.citation}</p>
        )}
        {rule.guidance && <p className="mt-0.5 break-words text-[10px] text-[var(--text-muted)]">{rule.guidance}</p>}
      </div>
      <button type="button" onClick={onRemove} aria-label={removeLabel} className={`${DANGER_BUTTON} shrink-0`}>
        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
        {removeText}
      </button>
    </li>
  )
}

function PreviewResults({ snapshot, stale }: { snapshot: PreviewSnapshot; stale: boolean }) {
  const { result } = snapshot
  return (
    <div className="space-y-3">
      {stale && (
        <p className="flex items-start gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-900 dark:text-amber-200">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          ルールまたはサンプル原稿が変更されました。最新の内容で再度試し当てしてください。
        </p>
      )}
      <ul aria-label="試し当て結果の件数" className="grid grid-cols-2 gap-2 text-xs font-semibold tabular-nums sm:grid-cols-4">
        <li className="rounded-xl border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-2 text-[var(--accent-strong)]">
          {`検出 ${result.finding_count} 件`}
        </li>
        <li className={`rounded-xl border px-2.5 py-2 ${SEVERITY_BADGE.high}`}>{`High ${result.high_count}`}</li>
        <li className={`rounded-xl border px-2.5 py-2 ${SEVERITY_BADGE.medium}`}>{`Medium ${result.medium_count}`}</li>
        <li className={`rounded-xl border px-2.5 py-2 ${SEVERITY_BADGE.low}`}>{`Low ${result.low_count}`}</li>
      </ul>

      <div className="space-y-1.5 text-[11px]">
        <p className="font-semibold text-[var(--text-secondary)]">検出したルール</p>
        {result.matched_rule_ids.length > 0 ? (
          <ul aria-label="検出したルール ID" className="flex flex-wrap gap-1">
            {result.matched_rule_ids.map((ruleId) => (
              <li
                key={ruleId}
                className="rounded-full border border-emerald-600/40 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-900 dark:text-emerald-200"
              >
                {ruleId}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[var(--text-muted)]">サンプル原稿で検出したルールはありません。</p>
        )}
        {result.unmatched_rule_ids.length > 0 && (
          <p className="break-words text-[var(--text-muted)]">
            未検出: <span className="font-mono text-[10px]">{result.unmatched_rule_ids.join(', ')}</span>
          </p>
        )}
        {(result.unverified_rules?.length ?? 0) > 0 && (
          <p className="text-amber-900 dark:text-amber-200">
            {`自動判定できない条項 ${result.unverified_rules?.length ?? 0} 件は人が確認してください。`}
          </p>
        )}
      </div>

      {result.findings.length > 0 && (
        <ol aria-label="試し当ての検出結果" className="space-y-2">
          {result.findings.map((finding) => (
            <li
              key={finding.finding_id}
              className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--surface)] px-3 py-2 text-xs"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className={`rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${SEVERITY_BADGE[finding.severity]}`}>
                  {finding.severity.toUpperCase()}
                </span>
                <span className="font-mono text-[10px] text-[var(--text-muted)]">{finding.rule_id}</span>
                {finding.line_number != null && (
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">L{finding.line_number}</span>
                )}
              </div>
              <p className="mt-1 break-words font-semibold text-[var(--text-primary)]">{finding.title}</p>
              {finding.original_excerpt && (
                <p className="mt-1 break-words text-[var(--text-secondary)]">
                  該当箇所:{' '}
                  <mark className="rounded bg-rose-500/15 px-1 text-rose-900 dark:text-rose-200">{finding.original_excerpt}</mark>
                </p>
              )}
              {finding.evidence_citation && (
                <p className="mt-1 break-words text-[11px] text-[var(--text-muted)]">根拠: {finding.evidence_citation}</p>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

/**
 * Rule Pack Studio: 社内規程から審査ルール候補を抽出 → 人が確認・編集 → サンプル原稿で試し当て → 専用 Pack として公開する。
 * ネイティブ <dialog closedby="any"> で表示する。
 */
export function PackStudioModal({
  open,
  onClose,
  reviewModels = NO_REVIEW_MODELS,
  onPackPublished,
  onPackDeleted,
  t,
}: PackStudioModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const openRef = useRef(open)
  const pressedOutsideRef = useRef(false)
  const pendingFocusIdRef = useRef<string | null>(null)
  const sampleTouchedRef = useRef(false)
  // 下書きの差し替え（抽出完了・保存済み読込・リセット）ごとに進める世代番号。遅延応答で新しい下書きを上書きしない
  const draftEpochRef = useRef(0)
  // 下書き内容の編集ごとに進める番号。公開待ちの間に行った編集を保存応答で巻き戻さない
  const draftEditSeqRef = useRef(0)
  // 抽出リクエストの世代番号。抽出開始・保存済み Pack 読込・リセット・下書き編集で進め、遅延した抽出結果で上書きしない
  const extractGenerationRef = useRef(0)

  const baseId = useId()
  const titleId = `${baseId}-title`
  const descId = `${baseId}-desc`
  const packNameId = `${baseId}-pack-name`
  const audienceId = `${baseId}-audience`
  const policyTextId = `${baseId}-policy-text`
  const policyHintId = `${baseId}-policy-hint`
  const aiSwitchId = `${baseId}-ai`
  const aiDescId = `${baseId}-ai-desc`
  const aiModelId = `${baseId}-ai-model`
  const sampleId = `${baseId}-sample`
  const scopeGroupId = `${baseId}-scope`
  const changelogId = `${baseId}-changelog`

  const tx = (key: string, fallback: string): string => {
    const value = t?.(key)
    return value && value !== key ? value : fallback
  }

  const [savedPacks, setSavedPacks] = useState<PackStudioSavedPack[]>([])
  const [canManageOrgPacks, setCanManageOrgPacks] = useState(false)
  const [packsLoaded, setPacksLoaded] = useState(false)
  const [ribbonError, setRibbonError] = useState<string | null>(null)
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [exportingId, setExportingId] = useState<string | null>(null)

  const [packName, setPackName] = useState('')
  const [audience, setAudience] = useState('')
  const [policyText, setPolicyText] = useState('')
  const [policyFile, setPolicyFile] = useState<File | null>(null)
  const [enableAi, setEnableAi] = useState(false)
  const [aiModel, setAiModel] = useState('')
  const [extracting, setExtracting] = useState(false)
  const [extractError, setExtractError] = useState<string | null>(null)
  const [extractedChars, setExtractedChars] = useState<number | null>(null)

  const [draft, setDraft] = useState<PackStudioDraft | null>(null)
  const [draftRevision, setDraftRevision] = useState(0)
  const [editingPackId, setEditingPackId] = useState<string | null>(null)
  // 編集中の保存済み Pack の版（公開時の expected_version）。新規作成・新しい規程からの抽出では null
  const [loadedSavedPackVersion, setLoadedSavedPackVersion] = useState<string | null>(null)

  const [sampleDocument, setSampleDocument] = useState('')
  const [preview, setPreview] = useState<PreviewSnapshot | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)

  const [validationErrors, setValidationErrors] = useState<string[]>([])
  const [publishing, setPublishing] = useState(false)
  const [publishError, setPublishError] = useState<string | null>(null)
  const [published, setPublished] = useState<DomainPackSummary | null>(null)
  const [changelog, setChangelog] = useState('')

  const effectiveModel =
    aiModel && reviewModels.some((model) => model.id === aiModel) ? aiModel : pickDefaultReviewModel(reviewModels)
  const previewStale = Boolean(preview && (preview.revision !== draftRevision || preview.sample !== sampleDocument))
  const matchedRuleIds = preview && !previewStale ? new Set(preview.result.matched_rule_ids) : null
  const enabledRuleCount = draft?.rules.filter((rule) => rule.enabled).length ?? 0
  // 公開範囲は下書き ID の org- 有無で決まる（組織共有は org- 必須・個人用は org- 禁止）
  const draftScope: PackScope = draft && isOrganizationPackId(draft.id) ? 'organization' : 'private'
  // 観点の正本は context_guidelines（下書きの読込時に規程要約内の旧形式の観点行もここへ移す）
  const guidelineList = draft?.context_guidelines ?? []
  const masterRuleList = draft?.master_column_rules ?? []

  const applyPackList = (list: { packs: PackStudioSavedPack[]; can_manage_org_packs?: boolean }) => {
    setSavedPacks(list.packs)
    setCanManageOrgPacks(list.can_manage_org_packs === true)
  }

  useEffect(() => {
    openRef.current = open
  }, [open])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open) {
      if (!dialog.hasAttribute('open') || dialog.hasAttribute('data-closing')) {
        openModalDialog(dialog)
        headingRef.current?.focus({ preventScroll: true })
      }
    } else {
      closeTopLayerDialog(dialog)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    let cancelled = false
    listPackStudioPacks()
      .then((list) => {
        if (cancelled) return
        setSavedPacks(list.packs)
        setCanManageOrgPacks(list.can_manage_org_packs === true)
        setRibbonError(null)
        setPacksLoaded(true)
      })
      .catch((error: unknown) => {
        if (cancelled) return
        setRibbonError(errorMessage(error, '保存済み Pack の取得に失敗しました。'))
        setPacksLoaded(true)
      })
    return () => {
      cancelled = true
    }
  }, [open])

  // 手動追加したルールの入力欄へフォーカスを移す（描画後に DOM が存在してから）
  useEffect(() => {
    const targetId = pendingFocusIdRef.current
    if (!targetId) return
    pendingFocusIdRef.current = null
    document.getElementById(targetId)?.focus()
  }, [draft])

  const handleCancel = (event: SyntheticEvent<HTMLDialogElement>) => {
    // 退場アニメーションをネイティブに扱えないブラウザでは Esc も同じアニメーション付きクローズへ流す
    if (!supportsTopLayerExit()) {
      event.preventDefault()
      onClose()
    }
  }

  const handleClose = (event: SyntheticEvent<HTMLDialogElement>) => {
    event.currentTarget.returnValue = ''
    if (openRef.current) onClose()
  }

  const handlePointerDown = (event: PointerEvent<HTMLDialogElement>) => {
    if (supportsDialogClosedBy()) return
    pressedOutsideRef.current = isPointerOutsideDialog(event, event.currentTarget)
  }

  const handlePointerUp = (event: PointerEvent<HTMLDialogElement>) => {
    if (supportsDialogClosedBy()) return
    // 押下と離上の両方が外側のときだけ閉じる（テキスト選択ドラッグの終点で閉じない）
    if (pressedOutsideRef.current && isPointerOutsideDialog(event, event.currentTarget)) onClose()
    pressedOutsideRef.current = false
  }

  const ruleFieldId = (ruleId: string, field: string) => `${baseId}-rule-${ruleId}-${field}`

  /** affectsPreview=false は試し当て結果に影響しない変更（Pack 名など）で、結果を古い扱いにしない */
  const updateDraft = (updater: (current: PackStudioDraft) => PackStudioDraft, affectsPreview = true) => {
    draftEditSeqRef.current += 1
    extractGenerationRef.current += 1
    setDraft((current) => (current ? updater(current) : current))
    if (affectsPreview) setDraftRevision((revision) => revision + 1)
    setValidationErrors([])
  }

  const applyDraft = (next: PackStudioDraft, options: { replaceSample: boolean }) => {
    draftEpochRef.current += 1
    setDraft(normalizeDraftGuidelines(next))
    setDraftRevision((revision) => revision + 1)
    setPackName(next.name)
    setAudience(next.audience)
    if (options.replaceSample) {
      setSampleDocument(next.sample_document)
      sampleTouchedRef.current = false
    }
    setPreview(null)
    setPreviewError(null)
    setValidationErrors([])
    setPublishError(null)
    setPublished(null)
    setChangelog('')
  }

  const handlePackNameChange = (value: string) => {
    setPackName(value)
    if (draft) updateDraft((current) => ({ ...current, name: value }), false)
  }

  const handleAudienceChange = (value: string) => {
    setAudience(value)
    if (draft) updateDraft((current) => ({ ...current, audience: value }), false)
  }

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null
    // 同じファイルを選び直しても change が発火するように値を空に戻す
    event.target.value = ''
    if (!file) return
    if (!isAcceptedPolicyFile(file.name)) {
      setExtractError(`対応形式は ${POLICY_EXTENSIONS.join(' / ')} です。`)
      return
    }
    setPolicyFile(file)
    setExtractError(null)
  }

  const handleExtract = async () => {
    if (extracting) return
    if (!policyFile && !policyText.trim()) {
      setExtractError('規程ファイルを選択するか、規程テキストを貼り付けてください。')
      return
    }
    if (!policyFile && policyText.length > MAX_POLICY_CHARS) {
      setExtractError(`規程テキストは ${MAX_POLICY_CHARS.toLocaleString()} 文字以内にしてください。`)
      return
    }
    const sampleTouched = sampleTouchedRef.current
    const common = {
      pack_name: packName.trim() || undefined,
      audience: audience.trim() || undefined,
      pack_id: editingPackId ?? undefined,
      enable_ai: enableAi,
      review_model: enableAi ? effectiveModel || undefined : undefined,
      sample_document: sampleTouched && sampleDocument.trim() ? sampleDocument.slice(0, MAX_SAMPLE_CHARS) : undefined,
    }
    const epoch = draftEpochRef.current
    const generation = ++extractGenerationRef.current
    // 抽出中に保存済み Pack の読込・リセット・下書き編集が行われた場合は、その操作を優先して古い応答を捨てる
    const superseded = () => {
      if (generation === extractGenerationRef.current) return false
      if (epoch === draftEpochRef.current) setExtractError(EXTRACT_SUPERSEDED_MESSAGE)
      return true
    }
    setExtracting(true)
    setExtractError(null)
    try {
      if (policyFile) {
        const response = await uploadPackStudioDraft({ file: policyFile, ...common })
        if (superseded()) return
        applyDraft(response.draft, { replaceSample: !sampleTouchedRef.current })
        // 既存 Pack の ID を引き継いで再抽出した場合は CAS 更新用の版を保持する（新規 ID のときだけ null）
        if (!editingPackId || response.draft.id !== editingPackId) {
          setLoadedSavedPackVersion(null)
        }
        setExtractedChars(response.extracted_chars)
      } else {
        const next = await generatePackStudioDraft({ policy_text: policyText, ...common })
        if (superseded()) return
        applyDraft(next, { replaceSample: !sampleTouchedRef.current })
        if (!editingPackId || next.id !== editingPackId) {
          setLoadedSavedPackVersion(null)
        }
        setExtractedChars(null)
      }
    } catch (error) {
      if (generation === extractGenerationRef.current) {
        setExtractError(errorMessage(error, 'ルール候補の抽出に失敗しました。'))
      }
    } finally {
      setExtracting(false)
    }
  }

  const handleReset = () => {
    draftEpochRef.current += 1
    extractGenerationRef.current += 1
    sampleTouchedRef.current = false
    setDraft(null)
    setDraftRevision((revision) => revision + 1)
    setEditingPackId(null)
    setLoadedSavedPackVersion(null)
    setPackName('')
    setAudience('')
    setPolicyText('')
    setPolicyFile(null)
    setExtractedChars(null)
    setExtractError(null)
    setSampleDocument('')
    setPreview(null)
    setPreviewError(null)
    setValidationErrors([])
    setPublishError(null)
    setPublished(null)
    setChangelog('')
  }

  const handleRuleChange = (ruleId: string, patch: Partial<PackRuleDraft>) => {
    updateDraft((current) => ({
      ...current,
      rules: current.rules.map((rule) => (rule.rule_id === ruleId ? { ...rule, ...patch } : rule)),
    }))
  }

  const handleRuleRemove = (ruleId: string) => {
    updateDraft((current) => ({ ...current, rules: current.rules.filter((rule) => rule.rule_id !== ruleId) }))
  }

  const handleAddManualRule = () => {
    if (!draft) return
    const rule = createManualRule(draft.rules)
    pendingFocusIdRef.current = ruleFieldId(rule.rule_id, 'title')
    updateDraft((current) => ({ ...current, rules: [...current.rules, rule] }))
  }

  const handleRequiredItemToggle = (ruleId: string, enabled: boolean) => {
    updateDraft((current) => ({
      ...current,
      required_items: current.required_items.map((item) => (item.rule_id === ruleId ? { ...item, enabled } : item)),
    }))
  }

  /** サーバーがフォーム入力から変換した結果を、表示中の下書きへ追加する。種類に応じた中身が無ければ例外にする */
  const appendCompiledRule = (compiled: CompiledStructuredRule) => {
    if (compiled.kind === 'domain_rule' && compiled.domain_rule) {
      const rule = compiled.domain_rule
      updateDraft((current) => ({
        ...current,
        rules: [...current.rules, normalizeCompiledRule(rule, draftRuleIds(current))],
      }))
      return
    }
    if (compiled.kind === 'required_item' && compiled.required_item) {
      const item = compiled.required_item
      updateDraft((current) => ({
        ...current,
        required_items: [...current.required_items, normalizeCompiledRequiredItem(item, draftRuleIds(current))],
      }))
      return
    }
    // 正本列突合は審査時に添付する正本台帳と突合するため、サンプル原稿の試し当て結果には影響しない
    if (compiled.kind === 'master_column_rule' && compiled.master_column_rule) {
      const rule = compiled.master_column_rule
      const existingMasterRules = draft?.master_column_rules ?? []
      const duplicate = existingMasterRules.some(
        (existing) =>
          existing.key_column.trim() === rule.key_column.trim() &&
          existing.target_column.trim() === rule.target_column.trim(),
      )
      if (duplicate) {
        throw new Error(
          fillTemplate(
            tx('workbench.pack_studio.form.error.master_duplicate', '「{key} → {target}」のマスター列照合ルールは追加済みです。'),
            { key: rule.key_column, target: rule.target_column },
          ),
        )
      }
      if (existingMasterRules.length >= MAX_MASTER_COLUMN_RULES) {
        throw new Error(
          fillTemplate(tx('workbench.pack_studio.form.error.master_limit', 'マスター列の照合ルールは {max} 件までです。'), {
            max: MAX_MASTER_COLUMN_RULES,
          }),
        )
      }
      updateDraft(
        (current) => ({
          ...current,
          master_column_rules: [
            ...(current.master_column_rules ?? []),
            normalizeCompiledMasterRule(rule, draftRuleIds(current)),
          ],
        }),
        false,
      )
      return
    }
    const guideline = compiled.kind === 'guideline' ? compiled.guideline_text?.trim() : ''
    if (!guideline) {
      throw new Error(tx('workbench.pack_studio.form.error.failed', 'ルールの追加に失敗しました。'))
    }
    const existing = draft ? draftGuidelines(draft) : []
    if (existing.includes(guideline)) return
    if (existing.length >= MAX_CONTEXT_GUIDELINES) {
      throw new Error(
        fillTemplate(tx('workbench.pack_studio.form.error.guideline_limit', 'AI 文脈チェック観点は {max} 件までです。'), {
          max: MAX_CONTEXT_GUIDELINES,
        }),
      )
    }
    // 観点は context_guidelines だけに持つ（規程要約へは書かない。公開時に backend が要約の末尾へ併記する）
    updateDraft(
      (current) => ({ ...current, context_guidelines: [...(current.context_guidelines ?? []), guideline] }),
      false,
    )
  }

  const handleGuidelineChange = (index: number, value: string) => {
    updateDraft(
      (current) => ({
        ...current,
        context_guidelines: (current.context_guidelines ?? []).map((guideline, i) => (i === index ? value : guideline)),
      }),
      false,
    )
  }

  const handleGuidelineRemove = (index: number) => {
    updateDraft(
      (current) => ({
        ...current,
        context_guidelines: (current.context_guidelines ?? []).filter((_, i) => i !== index),
      }),
      false,
    )
  }

  const handleMasterRuleRemove = (ruleId: string) => {
    updateDraft(
      (current) => ({
        ...current,
        master_column_rules: (current.master_column_rules ?? []).filter((rule) => rule.rule_id !== ruleId),
      }),
      false,
    )
  }

  /** フォーム型ルールをサーバーで安全にコンパイルし、待機中に下書きが差し替わっていなければ追加する */
  const handleFormRuleSubmit = async (input: StructuredRuleInput): Promise<boolean> => {
    const epoch = draftEpochRef.current
    const compiled = await compilePackStudioRule(input)
    if (epoch !== draftEpochRef.current) return false
    appendCompiledRule(compiled)
    return true
  }

  /** 公開範囲の切替。組織共有では ID に org- を付け、個人用へ戻すと外す（ID が変わると別 Pack として新規公開） */
  const handleScopeChange = (next: PackScope) => {
    if (!draft || next === draftScope) return
    updateDraft(
      (current) => ({
        ...current,
        id: next === 'organization' ? toOrganizationPackId(current.id) : toPrivatePackId(current.id),
      }),
      false,
    )
    setPublished(null)
    setPublishError(null)
  }

  const draftForSubmit = (current: PackStudioDraft): PackStudioDraft => ({
    ...current,
    context_guidelines: draftGuidelines(current),
    sample_document: sampleDocument.slice(0, MAX_SAMPLE_CHARS),
  })

  const handlePreview = async () => {
    if (!draft || previewing) return
    const errors = validateDraft(draft)
    setValidationErrors(errors)
    if (errors.length > 0) return
    if (!sampleDocument.trim()) {
      setPreviewError('試し当て用のサンプル原稿を入力してください。')
      return
    }
    if (sampleDocument.length > MAX_SAMPLE_CHARS) {
      setPreviewError(`サンプル原稿は ${MAX_SAMPLE_CHARS.toLocaleString()} 文字以内にしてください。`)
      return
    }
    const revision = draftRevision
    const sample = sampleDocument
    const epoch = draftEpochRef.current
    setPreviewing(true)
    setPreviewError(null)
    try {
      const result = await previewPackStudioDraft({ draft: draftForSubmit(draft), sample_document: sample })
      if (epoch === draftEpochRef.current) setPreview({ result, revision, sample })
    } catch (error) {
      if (epoch === draftEpochRef.current) setPreviewError(errorMessage(error, '試し当てに失敗しました。'))
    } finally {
      setPreviewing(false)
    }
  }

  const handlePublish = async () => {
    if (!draft || publishing) return
    const errors = validateDraft(draft)
    setValidationErrors(errors)
    if (errors.length > 0) return
    const epoch = draftEpochRef.current
    const editSeq = draftEditSeqRef.current
    const submittedScope = draftScope
    const submittedChangelog = submittedScope === 'organization' ? changelog.trim() : ''
    setPublishing(true)
    setPublishError(null)
    try {
      // 公開範囲の切替で ID が変わった場合は別 Pack の新規公開となるため、読み込んだ版での CAS 更新はしない
      const response = await savePackStudioPack(draftForSubmit(draft), {
        expected_version: editingPackId === draft.id ? (loadedSavedPackVersion ?? undefined) : undefined,
        ...(canManageOrgPacks ? { scope: submittedScope } : {}),
        ...(submittedChangelog ? { changelog: submittedChangelog } : {}),
      })
      setSavedPacks((list) =>
        upsertSavedPack(list, {
          summary: response.pack,
          draft: response.draft,
          scope: response.scope ?? response.pack.scope ?? submittedScope,
          published_by: response.published_by,
          published_at: response.published_at,
          changelog: response.changelog ?? (submittedChangelog || undefined),
        }),
      )
      onPackPublished(response.pack)
      if (epoch !== draftEpochRef.current) return
      setEditingPackId(response.pack.id)
      // 以降の再公開は今回公開した版を基準に CAS 更新する
      setLoadedSavedPackVersion(response.pack.version)
      setPublished(response.pack)
      setChangelog('')
      // 保存後の下書き（有効候補のみ）を編集対象にし、以降の再公開が同じ Pack の版上げになるようにする。
      // 公開待ちの間に編集があった場合は、その編集内容を残す
      if (editSeq === draftEditSeqRef.current) {
        setDraft(normalizeDraftGuidelines(response.draft))
        setPackName(response.draft.name)
        setAudience(response.draft.audience)
      }
    } catch (error) {
      if (isVersionConflict(error)) {
        setPublishError(VERSION_CONFLICT_MESSAGE)
        // 再読み込みできるよう、保存済み Pack 一覧を最新の版に更新する
        listPackStudioPacks()
          .then(applyPackList)
          .catch(() => undefined)
      } else {
        setPublishError(errorMessage(error, '専用 Pack の公開に失敗しました。'))
      }
    } finally {
      setPublishing(false)
    }
  }

  const handleExport = async (packId: string, origin: 'ribbon' | 'publish') => {
    setExportingId(packId)
    if (origin === 'ribbon') setRibbonError(null)
    else setPublishError(null)
    try {
      await exportCustomPackJson(packId)
    } catch (error) {
      const message = errorMessage(error, 'JSON の書き出しに失敗しました。')
      if (origin === 'ribbon') setRibbonError(message)
      else setPublishError(message)
    } finally {
      setExportingId(null)
    }
  }

  const handleLoadPack = (entry: PackStudioSavedPack) => {
    extractGenerationRef.current += 1
    applyDraft(entry.draft, { replaceSample: true })
    setEditingPackId(entry.summary.id)
    setLoadedSavedPackVersion(entry.summary.version)
    // 別の規程を貼り付けたままにすると、再抽出で読み込んだ Pack と無関係な規程が使われるため消去する
    setPolicyText('')
    setPolicyFile(null)
    setExtractedChars(null)
    setExtractError(null)
    setPendingDeleteId(null)
  }

  const handleDelete = async (packId: string, scope: PackScope) => {
    setDeletingId(packId)
    setRibbonError(null)
    try {
      if (scope === 'organization') await deletePackStudioPack(packId, scope)
      else await deletePackStudioPack(packId)
      setSavedPacks((list) => list.filter((entry) => entry.summary.id !== packId))
      if (editingPackId === packId) {
        setEditingPackId(null)
        setLoadedSavedPackVersion(null)
      }
      if (published?.id === packId) setPublished(null)
      onPackDeleted?.(packId)
    } catch (error) {
      setRibbonError(errorMessage(error, 'Pack の削除に失敗しました。'))
    } finally {
      setDeletingId(null)
      setPendingDeleteId(null)
    }
  }

  const step3Errors = [...validationErrors, ...[previewError, publishError].filter((value): value is string => Boolean(value))]

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={descId}
      {...CLOSED_BY_ANY}
      onCancel={handleCancel}
      onClose={handleClose}
      onPointerDown={handlePointerDown}
      onPointerUp={handlePointerUp}
      className="wb-modal m-auto w-[min(96vw,1440px)] overflow-hidden rounded-[28px] border border-[var(--panel-border)] p-0 text-[var(--text-primary)] shadow-[0_30px_80px_rgba(15,23,42,0.35)]"
    >
      <div className="flex max-h-[min(92dvh,1000px)] min-w-0 flex-col">
        <header className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--panel-border)] px-4 pb-4 pt-5 sm:px-6">
          <div className="min-w-0">
            <p className={STEP_KICKER}>Custom Domain Pack</p>
            <h1
              id={titleId}
              ref={headingRef}
              tabIndex={-1}
              className="mt-1 text-base font-semibold leading-snug text-balance sm:text-lg"
            >
              Rule Pack Studio — 規程から5分で専用ルールパックを生成
            </h1>
            <p id={descId} className="mt-1.5 text-xs leading-relaxed text-pretty text-[var(--text-secondary)]">
              社内規程 PDF / テキストから審査ルール候補を自動抽出し、手元の原稿で試してから専用パックとして公開できます。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Rule Pack Studio を閉じる"
            className="inline-flex shrink-0 items-center justify-center rounded-full p-1.5 text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </header>

        <div className="min-h-0 min-w-0 flex-1 space-y-4 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
          <section aria-labelledby={`${baseId}-saved-heading`} className={SECTION_CARD}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 id={`${baseId}-saved-heading`} className="text-sm font-semibold">
                保存済みカスタム Pack
              </h2>
              <span className="text-[11px] tabular-nums text-[var(--text-muted)]">
                {packsLoaded ? `${savedPacks.length} 件` : '読み込み中…'}
              </span>
            </div>
            {ribbonError && (
              <p
                role="alert"
                className="mt-2 flex items-start gap-1.5 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-surface)] px-3 py-2 text-xs text-[var(--danger-text)]"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="min-w-0 break-words">{ribbonError}</span>
              </p>
            )}
            {packsLoaded && savedPacks.length === 0 && !ribbonError && (
              <p className="mt-2 text-xs text-[var(--text-muted)]">
                まだ保存済みのカスタム Pack はありません。下の Step 1 から作成できます。
              </p>
            )}
            {savedPacks.length > 0 && (
              <ul className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {savedPacks.map((entry) => {
                  const pack = entry.summary
                  const nameId = `${baseId}-saved-${pack.id}`
                  const isEditing = editingPackId === pack.id
                  const confirming = pendingDeleteId === pack.id
                  const scope = savedPackScope(entry)
                  const isOrgPack = scope === 'organization'
                  // 組織共有 Pack の編集・削除は Pack 管理者だけ（サーバーも 403 で拒否する）
                  const canModify = !isOrgPack || canManageOrgPacks
                  const publishedMeta =
                    isOrgPack && (entry.published_by || entry.published_at)
                      ? fillTemplate(tx('workbench.pack_studio.saved.published', '公開: {by} · {at}'), {
                          by: entry.published_by || '—',
                          at: shortDateTime(entry.published_at) || '—',
                        })
                      : ''
                  return (
                    <li
                      key={pack.id}
                      aria-labelledby={nameId}
                      className={`min-w-0 rounded-2xl border px-3 py-2.5 ${
                        isEditing
                          ? 'border-[var(--accent)]/55 bg-[var(--accent-soft)]'
                          : 'border-[var(--panel-border)] bg-[var(--surface)]'
                      }`}
                    >
                      <div className="flex min-w-0 items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p id={nameId} className="break-words text-xs font-semibold text-[var(--text-primary)]">
                            {pack.name}
                          </p>
                          <p className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                            {pack.id} · v{pack.version} · ルール {pack.rule_count} / 必須 {pack.required_item_count}
                          </p>
                          {publishedMeta && (
                            <p className="mt-0.5 break-words text-[10px] text-[var(--text-muted)]">{publishedMeta}</p>
                          )}
                          {isOrgPack && entry.changelog && (
                            <p className="mt-0.5 break-words text-[10px] text-[var(--text-secondary)]">{entry.changelog}</p>
                          )}
                        </div>
                        <div className="flex shrink-0 flex-col items-end gap-1">
                          {isOrgPack && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-indigo-500/40 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-semibold text-indigo-800 dark:text-indigo-200">
                              <Building className="h-3 w-3" aria-hidden="true" />
                              {tx('workbench.pack_studio.saved.org_badge', '組織共有')}
                            </span>
                          )}
                          {isEditing && (
                            <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)]">
                              編集中
                            </span>
                          )}
                        </div>
                      </div>
                      {confirming ? (
                        <div
                          role="group"
                          aria-label={`${pack.name} の削除確認`}
                          className="mt-2 flex flex-wrap items-center gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-900 dark:text-rose-200"
                        >
                          <span className="min-w-0 flex-1 basis-32">この Pack を完全に削除しますか？</span>
                          <button
                            type="button"
                            disabled={deletingId === pack.id}
                            onClick={() => void handleDelete(pack.id, scope)}
                            className="inline-flex items-center gap-1 rounded-full bg-rose-700 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-rose-800 disabled:opacity-50 dark:bg-rose-400 dark:text-rose-950"
                          >
                            <Trash2 className="h-3 w-3" aria-hidden="true" />
                            {deletingId === pack.id ? '削除中…' : '削除を確定'}
                          </button>
                          <button
                            type="button"
                            disabled={deletingId === pack.id}
                            onClick={() => setPendingDeleteId(null)}
                            className="rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)]"
                          >
                            キャンセル
                          </button>
                        </div>
                      ) : (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {canModify && (
                            <button
                              type="button"
                              aria-describedby={nameId}
                              onClick={() => handleLoadPack(entry)}
                              className={SECONDARY_BUTTON}
                            >
                              <Pencil className="h-3 w-3" aria-hidden="true" />
                              編集
                            </button>
                          )}
                          <button
                            type="button"
                            aria-describedby={nameId}
                            disabled={exportingId === pack.id}
                            onClick={() => void handleExport(pack.id, 'ribbon')}
                            className={SECONDARY_BUTTON}
                          >
                            <Download className="h-3 w-3" aria-hidden="true" />
                            JSON出力
                          </button>
                          {canModify && (
                            <button
                              type="button"
                              aria-describedby={nameId}
                              onClick={() => setPendingDeleteId(pack.id)}
                              className={DANGER_BUTTON}
                            >
                              <Trash2 className="h-3 w-3" aria-hidden="true" />
                              削除
                            </button>
                          )}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </section>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Step 1: 規程インプット */}
            <section aria-labelledby={`${baseId}-step1`} className={`${SECTION_CARD} space-y-3 lg:col-span-4`}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className={STEP_KICKER}>Step 1</p>
                  <h2 id={`${baseId}-step1`} className="text-sm font-semibold">
                    規程インプット
                  </h2>
                </div>
                {draft && (
                  <button type="button" onClick={handleReset} className={SECONDARY_BUTTON}>
                    <RotateCcw className="h-3 w-3" aria-hidden="true" />
                    新規作成に戻す
                  </button>
                )}
              </div>

              <div className="space-y-1">
                <label htmlFor={packNameId} className={FIELD_LABEL}>
                  Pack 名
                </label>
                <input
                  id={packNameId}
                  type="text"
                  value={packName}
                  maxLength={80}
                  disabled={extracting}
                  onChange={(event) => handlePackNameChange(event.target.value)}
                  placeholder="例: 金融商品広告審査 Pack"
                  className={FIELD_INPUT}
                />
              </div>
              <div className="space-y-1">
                <label htmlFor={audienceId} className={FIELD_LABEL}>
                  対象部門 / 読者
                </label>
                <input
                  id={audienceId}
                  type="text"
                  value={audience}
                  maxLength={80}
                  disabled={extracting}
                  onChange={(event) => handleAudienceChange(event.target.value)}
                  placeholder="例: マーケティング部・広告審査担当"
                  className={FIELD_INPUT}
                />
              </div>

              <div className="space-y-1.5">
                <p className={FIELD_LABEL}>規程ファイル</p>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept={POLICY_ACCEPT}
                    hidden
                    disabled={extracting}
                    aria-label="規程ファイル"
                    onChange={handleFileChange}
                  />
                  <button
                    type="button"
                    disabled={extracting}
                    onClick={() => fileInputRef.current?.click()}
                    className={SECONDARY_BUTTON}
                  >
                    <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                    ファイルを選択
                  </button>
                  <span className="text-[10px] text-[var(--text-muted)]">PDF / Word / PowerPoint / Excel / テキスト / Markdown</span>
                </div>
                {policyFile && (
                  <p className="flex min-w-0 items-center gap-1.5 rounded-xl border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--accent-strong)]" aria-hidden="true" />
                    <span className="min-w-0 flex-1 truncate font-medium">{policyFile.name}</span>
                    <button
                      type="button"
                      disabled={extracting}
                      onClick={() => setPolicyFile(null)}
                      aria-label={`${policyFile.name} の選択を解除`}
                      className="shrink-0 rounded-full p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-45"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </p>
                )}
                {extractedChars !== null && (
                  <p className="text-[11px] tabular-nums text-[var(--text-muted)]">
                    {`ファイルから ${extractedChars.toLocaleString()} 文字を抽出しました。`}
                  </p>
                )}
              </div>

              <div className="space-y-1">
                <label htmlFor={policyTextId} className={FIELD_LABEL}>
                  規程テキストを貼り付け
                </label>
                <textarea
                  id={policyTextId}
                  rows={6}
                  value={policyText}
                  disabled={extracting}
                  onChange={(event) => setPolicyText(event.target.value)}
                  aria-describedby={policyHintId}
                  placeholder={'例:\n第3条 広告では「業界No.1」「絶対」等の断定表現を使用してはならない。\n第4条 「お客様」は「お客さま」に統一する。'}
                  className={`wb-field-auto-textarea resize-y rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:border-[var(--accent)] disabled:opacity-50`}
                />
                <p id={policyHintId} className="flex flex-wrap justify-between gap-2 text-[10px] text-[var(--text-muted)]">
                  <span>{policyFile ? 'ファイル選択中はファイルの内容から抽出します。' : '条文の箇条書きをそのまま貼り付けられます。'}</span>
                  <span
                    className={`tabular-nums ${policyText.length > MAX_POLICY_CHARS ? 'font-semibold text-[var(--danger-text)]' : ''}`}
                  >
                    {policyText.length.toLocaleString()} / {MAX_POLICY_CHARS.toLocaleString()}
                  </span>
                </p>
              </div>

              <div className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3">
                <div className="flex items-start gap-3">
                  <input
                    id={aiSwitchId}
                    type="checkbox"
                    role="switch"
                    {...SWITCH_PROPS}
                    checked={enableAi}
                    disabled={extracting}
                    onChange={(event) => setEnableAi(event.target.checked)}
                    aria-describedby={aiDescId}
                    className="mt-0.5"
                  />
                  <div className="min-w-0">
                    <label htmlFor={aiSwitchId} className="flex items-center gap-1 text-xs font-semibold text-[var(--text-primary)]">
                      <Sparkles className="h-3.5 w-3.5 text-[var(--accent-strong)]" aria-hidden="true" />
                      AI で曖昧条項も候補抽出
                    </label>
                    <p id={aiDescId} className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                      決定的抽出で拾えない曖昧な条項を AI が候補化します。AI 候補は必ず人が確認してから公開してください。
                    </p>
                  </div>
                </div>
                {enableAi && reviewModels.length > 0 && (
                  <div className="mt-2.5 space-y-1">
                    <label htmlFor={aiModelId} className="block text-[11px] font-semibold text-[var(--text-primary)]">
                      抽出モデル
                    </label>
                    <select
                      id={aiModelId}
                      value={effectiveModel}
                      disabled={extracting}
                      onChange={(event) => setAiModel(event.target.value)}
                      className="w-full rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50"
                    >
                      {reviewModels.map((model) => (
                        <option key={model.id} value={model.id}>
                          {model.is_default === 'true' ? `${model.id}（既定）` : model.id}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>

              {extractError && (
                <p
                  role="alert"
                  className="flex items-start gap-1.5 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-surface)] px-3 py-2 text-xs text-[var(--danger-text)]"
                >
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="min-w-0 break-words">{extractError}</span>
                </p>
              )}

              <button
                type="button"
                onClick={() => void handleExtract()}
                disabled={extracting}
                aria-busy={extracting}
                className={`${PRIMARY_BUTTON} w-full`}
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                {extracting ? '抽出中…' : 'ルール候補を抽出'}
              </button>
            </section>

            {/* Step 2: 抽出ルール候補の確認・編集 */}
            <section aria-labelledby={`${baseId}-step2`} className={`${SECTION_CARD} space-y-3 lg:col-span-4`}>
              <div className="min-w-0">
                <p className={STEP_KICKER}>Step 2</p>
                <h2 id={`${baseId}-step2`} className="text-sm font-semibold">
                  抽出ルール候補の確認・編集
                </h2>
                {draft && (
                  <p className="mt-0.5 break-words font-mono text-[10px] text-[var(--text-muted)]">
                    {draft.id} · v{draft.version}
                    {editingPackId ? ' · 保存済み Pack を編集中' : ''}
                  </p>
                )}
              </div>

              {!draft ? (
                <p className="rounded-2xl border border-dashed border-[var(--panel-border)] px-3 py-6 text-center text-xs leading-relaxed text-[var(--text-muted)]">
                  Step 1 で規程を読み込むと、ここにルール候補が表示されます。
                </p>
              ) : (
                <>
                  <ul aria-label="抽出結果の件数" className="flex flex-wrap gap-1.5 text-[11px] font-semibold tabular-nums">
                    <li className="rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1 text-[var(--accent-strong)]">
                      {`ルール候補 ${draft.rules.length} 件`}
                    </li>
                    <li className="rounded-full border border-[var(--panel-border)] bg-[var(--surface)] px-2.5 py-1 text-[var(--text-secondary)]">
                      {`必須確認 ${draft.required_items.length} 件`}
                    </li>
                    <li className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-amber-900 dark:text-amber-200">
                      {`未抽出（手動確認対象）${draft.unextracted_clauses.length} 条`}
                    </li>
                    <li className="rounded-full px-1 py-1 font-normal text-[var(--text-muted)]">
                      {`有効 ${enabledRuleCount} 件`}
                    </li>
                  </ul>

                  {draft.ai_note && (
                    <p
                      role="note"
                      className="flex items-start gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] leading-relaxed text-amber-900 dark:text-amber-200"
                    >
                      <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="min-w-0 break-words">
                        {draft.ai_used && draft.ai_model ? `${draft.ai_model}: ` : ''}
                        {draft.ai_note}
                      </span>
                    </p>
                  )}

                  <div className="space-y-2 lg:max-h-[56dvh] lg:overflow-y-auto lg:overscroll-contain lg:pe-1">
                    {draft.rules.length === 0 && (
                      <p className="text-xs text-[var(--text-muted)]">
                        ルール候補は抽出されませんでした。手動で追加できます。
                      </p>
                    )}
                    {draft.rules.map((rule, index) => (
                      <RuleCandidateCard
                        key={rule.rule_id}
                        rule={rule}
                        idPrefix={`${baseId}-rule-${rule.rule_id}`}
                        deferred={index >= DEFERRED_RULE_INDEX}
                        matched={matchedRuleIds ? matchedRuleIds.has(rule.rule_id) : null}
                        advancedLabel={tx('workbench.pack_studio.rule.advanced', '詳細設定（正規表現を直接編集）')}
                        onChange={(patch) => handleRuleChange(rule.rule_id, patch)}
                        onRemove={() => handleRuleRemove(rule.rule_id)}
                      />
                    ))}
                  </div>

                  <PackStudioFormRuleBuilder
                    idPrefix={`${baseId}-form-rule`}
                    tx={tx}
                    onSubmit={handleFormRuleSubmit}
                  />

                  <button type="button" onClick={handleAddManualRule} className={`${SECONDARY_BUTTON} w-full`}>
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    ルールを手動追加
                  </button>

                  {masterRuleList.length > 0 && (
                    <section aria-labelledby={`${baseId}-master-rules`} className="space-y-1.5">
                      <h3 id={`${baseId}-master-rules`} className="text-xs font-semibold text-[var(--text-primary)]">
                        {fillTemplate(tx('workbench.pack_studio.master_rules.heading', 'マスター列の照合ルール（{n} 件）'), {
                          n: masterRuleList.length,
                        })}
                      </h3>
                      <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {tx(
                          'workbench.pack_studio.master_rules.desc',
                          'マスターを添えて審査すると、キー列で行を特定し、対象列の値を資料の記載と照合します。',
                        )}
                      </p>
                      <ul className="space-y-1.5">
                        {masterRuleList.map((rule) => (
                          <MasterColumnRuleRow
                            key={rule.rule_id}
                            rule={rule}
                            toleranceLabel={
                              rule.tolerance_percent > 0
                                ? fillTemplate(tx('workbench.pack_studio.master_rules.tolerance', '許容誤差 ±{n}%'), {
                                    n: rule.tolerance_percent,
                                  })
                                : tx('workbench.pack_studio.master_rules.exact', '完全一致')
                            }
                            removeLabel={fillTemplate(tx('workbench.pack_studio.remove_label', '{name} を削除'), {
                              name: rule.rule_id,
                            })}
                            removeText={tx('workbench.pack_studio.remove', '削除')}
                            onRemove={() => handleMasterRuleRemove(rule.rule_id)}
                          />
                        ))}
                      </ul>
                    </section>
                  )}

                  {guidelineList.length > 0 && (
                    <section aria-labelledby={`${baseId}-guidelines`} className="space-y-1.5">
                      <h3 id={`${baseId}-guidelines`} className="text-xs font-semibold text-[var(--text-primary)]">
                        {fillTemplate(tx('workbench.pack_studio.guidelines.heading', 'AI 文脈チェック観点（{n} 件）'), {
                          n: guidelineList.length,
                        })}
                      </h3>
                      <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {tx(
                          'workbench.pack_studio.guidelines.desc',
                          'Layer 2（AI 確認候補）の審査で、AI が文脈を確認する観点として使われます。',
                        )}
                      </p>
                      <ul className="space-y-1.5">
                        {guidelineList.map((guideline, index) => {
                          const itemLabel = fillTemplate(
                            tx('workbench.pack_studio.guidelines.item_label', 'AI 文脈チェック観点 {n}'),
                            { n: index + 1 },
                          )
                          // 観点は文言を編集できるため、文言ではなく並び順で識別する
                          const fieldId = `${baseId}-guideline-${index}`
                          return (
                            <li
                              key={fieldId}
                              className="flex min-w-0 items-start gap-2 rounded-xl border border-[var(--panel-border)] bg-[var(--surface)] px-2.5 py-2"
                            >
                              <label htmlFor={fieldId} className="sr-only">
                                {itemLabel}
                              </label>
                              <textarea
                                id={fieldId}
                                rows={2}
                                value={guideline}
                                maxLength={MAX_CONTEXT_GUIDELINE_CHARS}
                                onChange={(event) => handleGuidelineChange(index, event.target.value)}
                                className={`${COMPACT_INPUT} wb-field-auto-textarea min-w-0 flex-1 resize-y leading-relaxed`}
                              />
                              <button
                                type="button"
                                onClick={() => handleGuidelineRemove(index)}
                                aria-label={fillTemplate(tx('workbench.pack_studio.remove_label', '{name} を削除'), {
                                  name: itemLabel,
                                })}
                                className={`${DANGER_BUTTON} shrink-0`}
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                {tx('workbench.pack_studio.remove', '削除')}
                              </button>
                            </li>
                          )
                        })}
                      </ul>
                    </section>
                  )}

                  {draft.required_items.length > 0 && (
                    <div className="space-y-1.5">
                      <h3 className="text-xs font-semibold text-[var(--text-primary)]">必須確認項目</h3>
                      <ul className="space-y-1.5">
                        {draft.required_items.map((item) => (
                          <RequiredItemRow
                            key={item.rule_id}
                            item={item}
                            idPrefix={`${baseId}-req-${item.rule_id}`}
                            onToggle={(enabled) => handleRequiredItemToggle(item.rule_id, enabled)}
                          />
                        ))}
                      </ul>
                    </div>
                  )}

                  {draft.unextracted_clauses.length > 0 && (
                    <details className="group rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2">
                      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-semibold text-[var(--text-primary)]">
                        <span>{`未抽出の条項（手動確認対象）${draft.unextracted_clauses.length} 条`}</span>
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 transition group-open:rotate-180" aria-hidden="true" />
                      </summary>
                      <p className="mt-1.5 text-[11px] text-[var(--text-muted)]">
                        主観的・文脈依存のため正規表現に変換しなかった条項です。審査時は人が確認してください。
                      </p>
                      <ol className="mt-1.5 list-decimal space-y-1 ps-5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                        {draft.unextracted_clauses.map((clause, index) => (
                          <li key={`${index}-${clause.slice(0, 24)}`} className="break-words">
                            {clause}
                          </li>
                        ))}
                      </ol>
                    </details>
                  )}
                </>
              )}
            </section>

            {/* Step 3: ライブ当て試し & 公開 */}
            <section aria-labelledby={`${baseId}-step3`} className={`${SECTION_CARD} space-y-3 lg:col-span-4`}>
              <div className="min-w-0">
                <p className={STEP_KICKER}>Step 3</p>
                <h2 id={`${baseId}-step3`} className="text-sm font-semibold">
                  ライブ当て試し &amp; 公開
                </h2>
              </div>

              <div className="space-y-1">
                <label htmlFor={sampleId} className={FIELD_LABEL}>
                  試し当て用サンプル原稿
                </label>
                <textarea
                  id={sampleId}
                  rows={6}
                  value={sampleDocument}
                  onChange={(event) => {
                    setSampleDocument(event.target.value)
                    sampleTouchedRef.current = true
                  }}
                  placeholder="手元の原稿を貼り付けると、公開前にルールの当たり方を確認できます。"
                  className="wb-field-auto-textarea resize-y rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:border-[var(--accent)]"
                />
              </div>

              <button
                type="button"
                onClick={() => void handlePreview()}
                disabled={!draft || previewing || !sampleDocument.trim()}
                aria-busy={previewing}
                className={`${SECONDARY_BUTTON} w-full border-[var(--accent)]/45 text-[var(--accent-strong)]`}
              >
                <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
                {previewing ? '試し当て中…' : '今すぐ試し当て'}
              </button>

              {step3Errors.length > 0 && (
                <div
                  role="alert"
                  className="space-y-1 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-surface)] px-3 py-2 text-xs text-[var(--danger-text)]"
                >
                  <p className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    確認が必要な項目があります
                  </p>
                  <ul className="list-disc space-y-0.5 ps-5">
                    {step3Errors.map((message, index) => (
                      <li key={`${index}-${message}`} className="break-words">
                        {message}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {preview && <PreviewResults snapshot={preview} stale={previewStale} />}

              <div className="space-y-2 border-t border-[var(--panel-border)] pt-3">
                {canManageOrgPacks && draft && (
                  <fieldset
                    aria-describedby={`${scopeGroupId}-hint`}
                    className="space-y-1.5 rounded-xl border border-indigo-500/30 bg-indigo-500/[0.06] px-3 py-2.5"
                  >
                    <legend className="flex items-center gap-1.5 px-1 text-xs font-semibold text-[var(--text-primary)]">
                      <Building className="h-3.5 w-3.5 text-indigo-700 dark:text-indigo-300" aria-hidden="true" />
                      {tx('workbench.pack_studio.scope.label', '公開範囲')}
                    </legend>
                    {(['private', 'organization'] as const).map((option) => (
                      <label key={option} className="flex items-center gap-2 text-xs text-[var(--text-primary)]">
                        <input
                          type="radio"
                          name={scopeGroupId}
                          value={option}
                          checked={draftScope === option}
                          disabled={publishing}
                          onChange={() => handleScopeChange(option)}
                        />
                        {option === 'private'
                          ? tx('workbench.pack_studio.scope.private', '個人用 (private)')
                          : tx('workbench.pack_studio.scope.organization', '組織共有 (organization · org-)')}
                      </label>
                    ))}
                    <p id={`${scopeGroupId}-hint`} className="text-[10px] leading-relaxed text-[var(--text-muted)]">
                      {tx(
                        'workbench.pack_studio.scope.hint',
                        '組織共有 Pack は Entra ID でサインインした利用者だけに表示され、ID の先頭に org- が付きます。',
                      )}
                    </p>
                    {draftScope === 'organization' && (
                      <div className="space-y-1 pt-1">
                        <label htmlFor={changelogId} className={FIELD_LABEL}>
                          {tx('workbench.pack_studio.scope.changelog', '変更内容メモ（changelog・任意）')}
                        </label>
                        <input
                          id={changelogId}
                          type="text"
                          value={changelog}
                          maxLength={500}
                          disabled={publishing}
                          onChange={(event) => setChangelog(event.target.value)}
                          placeholder={tx(
                            'workbench.pack_studio.scope.changelog_placeholder',
                            '例: 二重価格表示のルールを追加',
                          )}
                          className={FIELD_INPUT}
                        />
                      </div>
                    )}
                  </fieldset>
                )}
                <button
                  type="button"
                  onClick={() => void handlePublish()}
                  disabled={!draft || publishing}
                  aria-busy={publishing}
                  className={`${PRIMARY_BUTTON} w-full`}
                >
                  <Rocket className="h-3.5 w-3.5" aria-hidden="true" />
                  {publishing
                    ? '公開中…'
                    : draftScope === 'organization'
                      ? tx('workbench.pack_studio.scope.publish_org', '組織共有 Pack として公開')
                      : '専用 Pack として公開'}
                </button>
                <p className="text-[10px] leading-relaxed text-[var(--text-muted)]">
                  有効なルール候補だけを含めて保存します。同じ Pack を再公開するとバージョンが上がります。
                </p>
              </div>

              {published && (
                <div className="space-y-2 rounded-2xl border border-[var(--success-border)] bg-[var(--success-surface)] px-3.5 py-3 text-xs text-[var(--success-text)]">
                  <p role="status" className="flex items-start gap-1.5 font-semibold">
                    <BadgeCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span className="min-w-0 break-words">{`「${published.name}」v${published.version} を公開しました。`}</span>
                  </p>
                  <p className="leading-relaxed">
                    審査画面の Pack 一覧から選択できます。本番環境へ配布する場合は JSON を書き出し、
                    <code className="mx-0.5 rounded bg-[var(--panel-strong)] px-1 font-mono text-[10px]">DOMAIN_PACKS_PATH</code>
                    の overlay に配置してください。
                  </p>
                  <button
                    type="button"
                    disabled={exportingId === published.id}
                    onClick={() => void handleExport(published.id, 'publish')}
                    className={SECONDARY_BUTTON}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    JSON を書き出す
                  </button>
                </div>
              )}
            </section>
          </div>
        </div>
      </div>
    </dialog>
  )
}
