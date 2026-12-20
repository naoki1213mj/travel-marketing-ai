import type {
  EvidenceSourceRecord,
  IqLayerMode,
  IqLayerStatus,
  MasterCellCitation,
  MasterCitationSource,
  ReviewCase,
  ReviewFinding,
} from './workbench-client'

/** 正本台帳の実際の取得元: Fabric IQ へ実接続 / 添付したローカル Excel・CSV / なし */
export type LedgerProvenance = 'fabric_live' | 'local_excel' | 'local_csv' | 'none'
/** 会議・メールの合意の実際の入力元: ライブ Work IQ / 添付したデモ用会議メモ / なし */
export type MeetingProvenance = 'work_iq_live' | 'demo_note' | 'none'

/** 4IQ の各段で実際に何を使った（使う）か。UI のラベルはこの実績どおりにだけ表示する */
export interface IqProvenance {
  ledger: LedgerProvenance
  meeting: MeetingProvenance
  /** 案件で Web IQ を有効にする意図（再審査で引き継いで enable_web_iq を送る。④ のラベルには使わない） */
  webIq: boolean
  /** 直近の審査で Web IQ が実際に外部照会を実行したか（④ の「＋法令・Web IQ」はこの実績があるときだけ） */
  webIqExecuted: boolean
}

type ProvenanceCase = Pick<
  ReviewCase,
  'evidence_sources' | 'iq_layer_statuses' | 'master_dataset' | 'meeting_context_text' | 'enable_web_iq'
>

const FABRIC_TABLE_PREFIX = 'fabric:'
const WEB_IQ_QUERY_PREFIX = 'web iq'

function normalized(value: unknown): string {
  return typeof value === 'string' ? value.trim().toLowerCase() : ''
}

function enabledLayerStatus(statuses: IqLayerStatus[] | undefined, layer: IqLayerStatus['layer']): IqLayerStatus | null {
  return (statuses ?? []).find((status) => status.layer === layer && status.enabled) ?? null
}

function hasEvidence(sources: EvidenceSourceRecord[] | undefined, source: string, state?: string): boolean {
  return (sources ?? []).some((record) => record.source === source && (state === undefined || record.state === state))
}

function localLedgerKind(filename: string | undefined): LedgerProvenance {
  return normalized(filename).endsWith('.csv') ? 'local_csv' : 'local_excel'
}

function resolveLedger(activeCase: ProvenanceCase): LedgerProvenance {
  const status = enabledLayerStatus(activeCase.iq_layer_statuses, 'fabric_iq')
  const statusSource = normalized(status?.source)
  if (statusSource === 'fabric_iq' && normalized(status?.state) === 'grounded') return 'fabric_live'
  if (hasEvidence(activeCase.evidence_sources, 'fabric_iq', 'grounded')) return 'fabric_live'
  const localFile = activeCase.master_dataset?.filename
  if (statusSource === 'master_data' || hasEvidence(activeCase.evidence_sources, 'master_data')) {
    return localLedgerKind(localFile)
  }
  // ② を未実行のモードでも、添付済みの正本はサーバーが Fabric より優先して突合する
  if ((localFile ?? '').trim() && !normalized(localFile).startsWith(FABRIC_TABLE_PREFIX)) return localLedgerKind(localFile)
  return 'none'
}

function resolveMeeting(activeCase: ProvenanceCase): MeetingProvenance {
  const status = enabledLayerStatus(activeCase.iq_layer_statuses, 'work_iq')
  const statusSource = normalized(status?.source)
  if (statusSource === 'work_iq' && normalized(status?.state) === 'grounded') return 'work_iq_live'
  if (hasEvidence(activeCase.evidence_sources, 'work_iq', 'grounded')) return 'work_iq_live'
  if (statusSource === 'work_iq_demo_note' || hasEvidence(activeCase.evidence_sources, 'work_iq_demo_note')) {
    return 'demo_note'
  }
  // ③ を未実行のモードでも、添付した会議メモ（デモ用）は ③ を選ぶと照合に使われる
  return (activeCase.meeting_context_text ?? '').trim() ? 'demo_note' : 'none'
}

/**
 * 案件で Web IQ を有効にする意図（再審査・正本の差し替え・2 稿目で enable_web_iq を送るか）。管理画面での明示的な有効化
 * またはこの端末で Web IQ 付きの審査を送った記憶（`enabledByClient`）、サーバーが記録した `enable_web_iq`、
 * 直近の審査で Web IQ の根拠ソース・送信クエリがあったかの順に判定する（foundry_only への切替や再読込で黙って無効化しない）。
 * 実際に Web IQ が動いたかの表示には使わない（`resolveWebIqExecuted` を使う）
 */
export function resolveWebIqEnabled(activeCase: ProvenanceCase | null, enabledByClient = false): boolean {
  if (enabledByClient) return true
  if (!activeCase) return false
  if (typeof activeCase.enable_web_iq === 'boolean') return activeCase.enable_web_iq
  if (hasEvidence(activeCase.evidence_sources, 'web_iq')) return true
  const webStatus = (activeCase.iq_layer_statuses ?? []).find((status) => status.layer === 'web_iq')
  return hasWebIqQuery(webStatus?.sent_queries)
}

function hasWebIqQuery(queries: string[] | undefined): boolean {
  return (queries ?? []).some((query) => normalized(query).startsWith(WEB_IQ_QUERY_PREFIX))
}

function hasSentQuery(queries: string[] | undefined): boolean {
  return (queries ?? []).some((query) => normalized(query) !== '')
}

const IDLE_LAYER_STATES: ReadonlySet<string> = new Set(['unused', 'disabled'])

/**
 * 直近の審査で Web IQ が実際に外部照会を実行したか（④ のラベルの根拠）。Web IQ の根拠ソースがあればそれを正とし、
 * 取得済み（grounded）か送信クエリを持つときだけ true。未接続のフォールバック（送信 0 件）は実行していないとみなす。
 * 根拠ソースがない旧サーバーでは、4IQ の実行状況（web_iq）が unused / disabled でなく Web IQ の送信クエリを持つときだけ true
 */
export function resolveWebIqExecuted(activeCase: ProvenanceCase | null): boolean {
  if (!activeCase) return false
  const records = (activeCase.evidence_sources ?? []).filter((record) => record.source === 'web_iq')
  if (records.length > 0) {
    return records.some((record) => normalized(record.state) === 'grounded' || hasSentQuery(record.sent_queries))
  }
  return (activeCase.iq_layer_statuses ?? []).some(
    (status) =>
      status.layer === 'web_iq' &&
      status.enabled &&
      !IDLE_LAYER_STATES.has(normalized(status.state)) &&
      hasWebIqQuery(status.sent_queries),
  )
}

/** 直近の審査結果（iq_layer_statuses・evidence_sources）と案件の添付状況から、4IQ 各段の実際の入力元を求める */
export function resolveIqProvenance(activeCase: ProvenanceCase | null, enabledWebIqByClient = false): IqProvenance {
  if (!activeCase) return { ledger: 'none', meeting: 'none', webIq: enabledWebIqByClient, webIqExecuted: false }
  return {
    ledger: resolveLedger(activeCase),
    meeting: resolveMeeting(activeCase),
    webIq: resolveWebIqEnabled(activeCase, enabledWebIqByClient),
    webIqExecuted: resolveWebIqExecuted(activeCase),
  }
}

const WEB_IQ_CASES_STORAGE_KEY = 'workbenchWebIqCaseIds'
const MAX_REMEMBERED_WEB_IQ_CASES = 100
const CASE_ID_RE = /^[\w.:-]{1,128}$/

function webIqCaseStorage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

/** この端末で Web IQ 付きの審査を送った案件 ID（ページを再読込しても ④ の再審査で Web IQ を引き継ぐ） */
export function loadWebIqCaseIds(): Set<string> {
  const storage = webIqCaseStorage()
  if (!storage) return new Set()
  try {
    const parsed: unknown = JSON.parse(storage.getItem(WEB_IQ_CASES_STORAGE_KEY) ?? '[]')
    if (!Array.isArray(parsed)) return new Set()
    const ids = parsed.filter((id): id is string => typeof id === 'string' && CASE_ID_RE.test(id))
    return new Set(ids.slice(-MAX_REMEMBERED_WEB_IQ_CASES))
  } catch {
    return new Set()
  }
}

function saveWebIqCaseIds(ids: Set<string>): void {
  const storage = webIqCaseStorage()
  if (!storage) return
  try {
    storage.setItem(WEB_IQ_CASES_STORAGE_KEY, JSON.stringify(Array.from(ids).slice(-MAX_REMEMBERED_WEB_IQ_CASES)))
  } catch {
    // 容量超過・保存不可の環境では、このセッションの記憶だけで続行する
  }
}

/** Web IQ 付きで審査した案件を端末に記録する（最近のものを末尾へ移し、上限を超えた古い案件から忘れる） */
export function rememberWebIqCaseId(caseId: string): void {
  if (!CASE_ID_RE.test(caseId)) return
  const ids = loadWebIqCaseIds()
  ids.delete(caseId)
  ids.add(caseId)
  saveWebIqCaseIds(ids)
}

/** 削除した案件の Web IQ の記録を端末から消す */
export function forgetWebIqCaseId(caseId: string): void {
  const ids = loadWebIqCaseIds()
  if (ids.delete(caseId)) saveWebIqCaseIds(ids)
}

function iqLayerVariant(mode: IqLayerMode, provenance: IqProvenance): string {
  switch (mode) {
    case 'foundry_fabric':
      return provenance.ledger === 'fabric_live'
        ? 'live'
        : provenance.ledger === 'local_excel'
          ? 'excel'
          : provenance.ledger === 'local_csv'
            ? 'csv'
            : ''
    case 'foundry_fabric_work':
      return provenance.meeting === 'work_iq_live' ? 'live' : provenance.meeting === 'demo_note' ? 'demo' : ''
    case 'full_4iq':
      // 「＋法令・Web IQ」は実際に外部照会を実行したときだけ。有効でも未接続・送信 0 件・未実行なら e-Gov のラベルに留める
      return provenance.webIqExecuted ? 'web' : provenance.webIq ? 'web_idle' : ''
    default:
      return ''
  }
}

/**
 * 4IQ 積み上げバーの段の翻訳キー（`_source` / `_hint` を付けて副題・説明に使う）。実際に使った入力元どおりに
 * 「② ＋Fabric IQ」「② ＋正本台帳（Excel）」「③ ＋会議メモ（デモ）」「④ ＋現行法令（e-Gov）」などへ切り替える
 */
export function iqLayerLabelKey(mode: IqLayerMode, provenance: IqProvenance): string {
  const variant = iqLayerVariant(mode, provenance)
  return `workbench.iq_layer.${mode}${variant ? `_${variant}` : ''}`
}

/**
 * 正本セル出典の取得元。サーバーが返した `source` を優先し、旧サーバーでは Fabric のテーブル名（`Fabric:` 始まり）と
 * 案件の正本の取得元から推定する
 */
export function resolveCitationSource(
  citation: Pick<MasterCellCitation, 'source' | 'filename'> | null | undefined,
  ledger: LedgerProvenance,
): MasterCitationSource {
  const explicit = normalized(citation?.source)
  if (explicit === 'fabric_iq' || explicit === 'master_data') return explicit
  if (normalized(citation?.filename).startsWith(FABRIC_TABLE_PREFIX)) return 'fabric_iq'
  return ledger === 'fabric_live' ? 'fabric_iq' : 'master_data'
}

/**
 * 個別指摘の正本の取得元。正本突合の指摘（evidence_source が master_data / fabric_iq）だけが対象で、
 * サーバーは突合の指摘を一律 master_data と記録するため、`master_citation.source` と案件の取得元で Fabric IQ を区別する
 */
export function resolveMasterSource(
  finding: Pick<ReviewFinding, 'evidence_source' | 'master_citation'>,
  ledger: LedgerProvenance,
): MasterCitationSource | null {
  const kind = normalized(finding.evidence_source)
  if (kind !== 'master_data' && kind !== 'fabric_iq') return null
  if (kind === 'fabric_iq' && !normalized(finding.master_citation?.source)) return 'fabric_iq'
  return resolveCitationSource(finding.master_citation, ledger)
}

export interface SentQueryItem {
  label: string
  query: string
}

/**
 * ライブ Work IQ を正常に照会したが、該当する会議メモ・メールが 0 件だった根拠ソースか（4IQ の実行状況の work_iq が
 * no_match）。根拠ソース自体は判定に使わないため state は grounded 以外だが、「Work IQ 未使用」（未実行・取得失敗）とは
 * 区別して「Work IQ 照会済み（該当なし）」と表示する（外部送信クエリの欄と根拠ソースの一覧で同じ表示にする）
 */
export function isWorkIqNoMatchRecord(
  record: Pick<EvidenceSourceRecord, 'source' | 'state'>,
  statuses: IqLayerStatus[] | undefined,
): boolean {
  if (normalized(record.source) !== 'work_iq' || normalized(record.state) === 'grounded') return false
  return (statuses ?? []).some(
    (status) => status.layer === 'work_iq' && status.enabled && normalized(status.state) === 'no_match',
  )
}

/**
 * 外部へ実際に送信したクエリ。根拠ソース（evidence_sources）に加え、4IQ 各レイヤーの実行状況（iq_layer_statuses）の
 * 送信クエリも統合する（Foundry IQ の検索が 0 件で根拠ソースに残らなかった場合も漏らさない）。同じクエリは 1 回だけ示す
 */
export function collectSentQueries(
  sources: EvidenceSourceRecord[],
  statuses: IqLayerStatus[],
  sourceLabel: (source: EvidenceSourceRecord) => string,
  layerLabel: (status: IqLayerStatus) => string,
): SentQueryItem[] {
  const seen = new Set<string>()
  const items: SentQueryItem[] = []
  const push = (label: string, raw: unknown) => {
    const query = typeof raw === 'string' ? raw.trim() : ''
    if (!query || seen.has(query)) return
    seen.add(query)
    items.push({ label, query })
  }
  for (const source of sources) {
    for (const raw of source.sent_queries ?? []) push(sourceLabel(source), raw)
  }
  for (const status of statuses) {
    for (const raw of status.sent_queries ?? []) push(layerLabel(status), raw)
  }
  return items
}

const PLAIN_NUMBER_RE = /^\d+(?:\.\d+)?$/
const GROUPED_NUMBER_RE = /^\d{1,3}(?:,\d{3})+(?:\.\d+)?$/
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/
const DIGIT_RE = /[0-9０-９]/
// 表示用の期待値に付く単位換算・補足（「→」「≒」「（道路距離 …）」「% まで」など）
const DISPLAY_DECORATION_RE = /[\s→⇒≒~〜()（）[\]【】:：%％]|->/
const MAX_INITIAL_CELL_CHARS = 120

export function isNumericCellKind(cellKind: string | undefined): boolean {
  return normalized(cellKind) === 'number'
}

/**
 * パーセント書式のセル（Excel の内部値は 0.05 = 5%）。画面から「5」と書き込むと 500% になる 100 倍化事故を防ぐため、
 * ライブ編集の対象にしない（Excel 側で編集して正本を添付し直す）
 */
export function isPercentCellKind(cellKind: string | undefined): boolean {
  return normalized(cellKind) === 'percent'
}

/** 数値セルへ書き込める値（半角数字と小数点のみ。負数・桁区切り・単位は不可） */
export function isValidNumericCellInput(value: string): boolean {
  return PLAIN_NUMBER_RE.test(value.trim())
}

/**
 * 正本セル書き換えの初期値。サーバーが返したセルの生値（`raw_cell_value`）を使い、旧サーバーでは表示用の期待値が
 * そのままセル値として安全に使える場合（数値・日付・単位や補足のない語）だけ使う。「道路距離 640m → 徒歩 8分」のような
 * 表示文字列は初期値にしない（空欄から入力させる）
 */
export function initialMasterCellValue(citation: Pick<MasterCellCitation, 'raw_cell_value' | 'cell_kind' | 'expected_value'>): string {
  if (typeof citation.raw_cell_value === 'string') return citation.raw_cell_value.trim()
  const expected = (citation.expected_value ?? '').trim()
  if (!expected || expected.length > MAX_INITIAL_CELL_CHARS) return ''
  if (PLAIN_NUMBER_RE.test(expected)) return expected
  if (GROUPED_NUMBER_RE.test(expected)) return expected.replace(/,/g, '')
  if (isNumericCellKind(citation.cell_kind)) return ''
  if (ISO_DATE_RE.test(expected)) return expected
  return !DIGIT_RE.test(expected) && !DISPLAY_DECORATION_RE.test(expected) ? expected : ''
}
