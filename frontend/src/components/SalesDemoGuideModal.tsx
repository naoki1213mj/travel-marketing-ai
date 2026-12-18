import { Check, CircleHelp, Clapperboard, Copy, Link2, Play, X } from 'lucide-react'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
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
import type { DomainPackSummary } from '../lib/workbench-client'

type ShareView = 'customer' | 'admin'
type StepKey = 'pain' | 'redline' | 'office' | 'closing'
type CopyState = 'idle' | 'copied' | 'failed'

interface IndustryScript {
  id: string
  label: string
  accent: string
  persona: string
  talk: Record<StepKey, string>
}

interface DemoStep {
  key: StepKey
  time: string
  duration: string
  title: string
  action: string
}

interface SalesDemoGuideModalProps {
  open: boolean
  onClose: () => void
  /** 選んだ業種の Domain Pack を選択し、サンプル原稿を読み込む（モーダルは呼び出し側が閉じる） */
  onStartDemo: (domainId: string) => void
  /** 利用可能な Domain Pack。読込中・取得失敗（空）や未公開の業種では「今すぐ開始」を無効化する */
  domains?: DomainPackSummary[]
  /** 最初に表示する業種（既定: 先頭の重点業種） */
  initialDomainId?: string
}

const CLOSED_BY_ANY = { closedby: 'any' } as Record<string, string>
const HEX_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i
const COPY_FEEDBACK_MS = 4000

const DEMO_STEPS: readonly DemoStep[] = [
  {
    key: 'pain',
    time: '0:00',
    duration: 'PT0S',
    title: 'Before の痛み',
    action: '「この業種のデモを今すぐ開始」で原稿を表示（匿名化済みの顧客原稿をドロップしても可）',
  },
  {
    key: 'redline',
    time: '0:45',
    duration: 'PT45S',
    title: '根拠付き赤入れ',
    action: '「審査を実行」→ 赤入れビューで指摘をクリックし、根拠条文を見せる（通常画面の「サンプルで体験」なら 1 クリックで審査まで完了）',
  },
  {
    key: 'office',
    time: '1:45',
    duration: 'PT1M45S',
    title: 'Word 変更履歴＆原本維持',
    action: '「採用」→「採用した修正を反映」→「Word で出力（変更履歴付き）」と「Excel 指摘対応表」',
  },
  {
    key: 'closing',
    time: '2:30',
    duration: 'PT2M30S',
    title: '4 週間 PoC クロージング',
    action: '「PoC 評価センター」と「ROI / PoC 試算」を開き、数字で締める',
  },
]

const INDUSTRY_SCRIPTS: readonly IndustryScript[] = [
  {
    id: 'real_estate',
    label: '不動産',
    accent: '#047857',
    persona: '不動産販売・仲介営業・広告審査・公正取引規約担当',
    talk: {
      pain: '物件広告・販売図面の公正競争規約チェックは担当者の経験頼みです。「完全」「日本一」「格安」といった特定用語や根拠のない値上がり断言がポータル掲載後に見つかると、掲載停止のリスクがあります。',
      redline:
        '分譲マンションの販売図面で審査を実行します。特定用語、資産価値の断言や契約を急がせる表現、建て替え・用途制限の軽視、免許番号・取引態様の仮表記が条文付きで赤入れされます。',
      office:
        '徒歩分数・坪換算と特定用語だけを修正し、間取り・販売価格・取引態様は一切変更しません。画像だけのページなど自動審査の対象外は、隠さず画面に明示されます。',
      closing:
        '「過去の物件広告 20〜50 件で PoC 評価センターを回し、4 週間で広告審査の差し戻し率と掲載までのリードタイムを実測しましょう。」',
    },
  },
  {
    id: 'legal_regulatory',
    label: '法令・規程・約款',
    accent: '#4f46e5',
    persona: '企業法務・コンプライアンス・自治体の例規担当',
    talk: {
      pain: '利用規約・約款・社内規程の改定チェックは、法務担当が条文を 1 本ずつ e-Gov で引き直す手作業です。「当社は一切の責任を負いません」のような全部免責や、「薬事法」のように改正で名称が変わった旧法令名が前年版の流用で残り、自治体では例規改定の影響調査に数週間かかります。',
      redline:
        '会員サービス利用規約・プライバシーポリシーの改定ドラフトで審査を実行します。消費者契約法で無効となる全部免責条項、個人情報保護法の包括的な利用目的・同意のない第三者提供、特定商取引法に触れる解約方法の制限、旧法令名称が根拠付きで赤入れされます。指摘カードには e-Gov 法令 API v2 で照合した公式条文（本則条文・施行日）が参照情報として付き、確認できなかった条文は「指定条文未確認」と明示されます。送るのは法令 ID だけで原稿本文は送信しません。',
      office:
        '採用した条項だけを反映し、Word 変更履歴（赤入れ＋根拠コメント）で出力します。会費・最低利用期間などの数値と条番号は一切変えません。承認は SHA-256 ハッシュ連鎖で記録し、承認後に 1 件でも変えると自動で失効するので、改定履歴の監査にそのまま使えます。',
      closing:
        '「過去の規約・約款・例規の改定案 20〜50 件と法務の指摘記録で PoC 評価センターを回し、4 週間で一次チェックの見逃し率と条文確認の工数を実測しましょう。」',
    },
  },
  {
    id: 'retail_cpg',
    label: '小売・EC',
    accent: '#0d9488',
    persona: '商品企画・販促・EC 運用・広告審査担当',
    talk: {
      pain: '店頭 POP や EC 商品ページの表現チェックは法務の手作業です。「業界No.1」「シミが消える」といった景表法・薬機法リスクがセール直前に見つかり、差し替え印刷とページ修正が発生しています。',
      redline:
        'UV 美容液の POP 原稿で審査を実行します。根拠のない最上級表現、化粧品の医薬品的効能、裏付け確認前の「効能評価試験済」、根拠期間のない二重価格や「今だけ」表記が条文付きで赤入れされます。',
      office:
        '粗利方針に合わせた「全店30%OFF」→「対象12店舗・15%OFF」の変更だけを反映し、他の商品説明には一切触れません。Excel 指摘対応表で法務と販促の確認記録も残せます。',
      closing:
        '「過去に差し戻しになった POP・LP を 20〜50 件ご用意ください。PoC 評価センターで検出率を測り、4 週間で繁忙期前の審査リードタイム短縮を検証します。」',
    },
  },
  {
    id: 'manufacturing',
    label: '製造業 B2B',
    accent: '#b45309',
    persona: 'B2B 技術営業・製品企画・品質保証・輸出管理担当',
    talk: {
      pain: '技術営業の提案書・仕様書は、品質保証と輸出管理の二重チェック待ちでなかなか出せません。「故障ゼロ」「メンテナンス完全不要」「各国規格に適合済み」といった断言が、契約後のクレームや該非判定漏れの火種になります。',
      redline:
        'エッジ制御装置の提案書で審査を実行します。算定根拠のない環境負荷ゼロ断言、絶対保証表現、該非判定・安全規格の未確認断言、未承認スペックの「旧型比◯倍」が根拠付きで赤入れされます。',
      office:
        '価格改定と環境表現だけを反映し、顧客固有の工場導入スケジュール欄は一切変更しません。Word / Excel の原本書式を保ったまま出力し、誰がどの版を承認したかを承認ハッシュで追跡できます。',
      closing:
        '「過去の提案書・仕様書 20〜50 件で、品質保証部門の指摘と AI の指摘を突き合わせましょう。4 週間で一次チェックをどこまで任せられるかを実測します。」',
    },
  },
  {
    id: 'insurance_fin',
    label: '保険・金融',
    accent: '#7c3aed',
    persona: '保険商品企画・募集文書審査・コンプライアンス・代理店指導担当',
    talk: {
      pain: '募集文書・パンフレットの審査はコンプライアンス部門の目視で数日待ちです。「元本保証」「実質タダ」のような断定的表現や為替リスク注記の漏れは、検査や代理店指導で最も重い指摘になります。',
      redline:
        '米ドル建て終身保険のパンフレットで審査を実行します。運用成果を確実視させる断定、免責条件を隠す表現、根拠のない他社比較、解約返戻金の誤認表現、管理番号の仮表記が根拠付きで赤入れされます。判断材料が足りない箇所は「要根拠確認」で人の判断へ回します。',
      office:
        '断定表現と為替リスク注記だけを修正し、引受保険会社名や保険料例の数値欄は一切変更しません。承認履歴は改ざん検知ハッシュ付きで監査証跡に残ります。',
      closing:
        '「過去の募集文書 20〜50 件と審査部の指摘記録で PoC 評価センターを回し、4 週間で一次審査の網羅率と所要日数を比較しましょう。」',
    },
  },
  {
    id: 'travel',
    label: '旅行・観光',
    accent: '#2563eb',
    persona: '旅行商品企画・マーケティング・法務審査担当',
    talk: {
      pain: 'ツアー企画書や広告の旅行業法・景表法チェックは属人的です。「最安値」「絶対安全」「子ども無料」のような条件抜けの表現が、昨年版の流用で毎シーズン紛れ込みます。',
      redline:
        '沖縄ファミリーツアー企画書で審査を実行します。根拠のない最上級・価格断定、安全性の絶対保証、条件や期日のない「今だけ」「子ども無料」、調査条件のない満足度訴求が条文付きで赤入れされます。',
      office:
        '広告予算 500万円→350万円の変更も、旅行条件や確認済みの価格箇所には触れず該当部分だけ差分更新します。Word 変更履歴と Excel 指摘対応表で、法務確認の記録もそのまま残せます。',
      closing:
        '「昨シーズンの企画書・広告 20〜50 件で PoC 評価センターを回し、法務確認の工数を 4 週間で実測しましょう。」',
    },
  },
  {
    id: 'proposal_review',
    label: '社内提案書テンプレート',
    accent: '#0f6cbd',
    persona: 'SE・ソリューションアーキテクト・営業マネージャー',
    talk: {
      pain: '提案書・見積りの最終チェックはベテラン SE の目視頼みです。旧製品名や「完全閉域」「GA 済み」といった過大表現、Fabric 常時稼働コストの記載漏れが提出直前に見つかり、差し戻しのたびに 1 案件 2〜3 時間が消えています。',
      redline:
        'サンプル提案書で審査を実行します。旧名称「Azure AI Foundry」、外部 Ingress なのに「完全閉域」、根拠のない ROI 断言、Preview 機能の GA 表現が根拠条文付きで赤入れされます。断定できない箇所は「要根拠確認」で保留し、AI が勝手に OK を出さない点を見せてください。',
      office:
        '採用した指摘だけを反映し、Word 変更履歴（赤入れ）で出力します。PowerPoint / Word の原本はレイアウトを崩さず該当箇所だけが書き換わります。「4 週間 PoC は Fabric なしで」という顧客の変更依頼も、該当セクションだけ差分更新できます。',
      closing:
        '「御社の過去提案書 20〜50 件を PoC 評価センターに入れ、見逃し率と誤検知率を実測しましょう。4 週間で審査時間と差し戻し件数の変化を数字で確認できます。」',
    },
  },
]

const FAQ_ITEMS: readonly { question: string; answer: string }[] = [
  {
    question: '「Microsoft 365 Copilot（Word / Copilot Studio）でも同じことができないの？」',
    answer:
      '日常の下書きや要約は Microsoft 365 Copilot が最適で、本ワークベンチは競合ではなく「対外公開前の公式審査・赤入れ・監査承認」を担う補完関係です。Copilot Studio でも定型フローは組めますが、本ワークベンチは ①決定的ルール・計算検証・e-Gov 公式法令（本則条文・施行日参照）と画像ページ等の審査対象外表示を最初から統合し、②全文再生成せず OOXML レベルで原本書式を保った局所パッチと Word 変更履歴（赤入れ＋コメント）を出力、③1 件ずつの採否と SHA-256 承認ハッシュ（変更時自動失効）、過去 20〜50 件の PoC 定量評価まで一貫統制できる点が違いです。なお任意の AI 言い換え・文脈チェックは確率的な補助指摘として人の確認前提で扱います。',
  },
  {
    question: '「AI が勝手に『適法』と判断しない？」',
    answer:
      'しません。根拠条文が見つからない指摘は「要根拠確認」として保留し、一括採用の対象からも外します。採否と最終承認は必ず人が行い、承認記録は改ざん検知ハッシュ付きで残ります。画像だけのページや自動判定できない持ち込み規程は「審査対象外」「手動確認」として画面に明示します。',
  },
  {
    question: '「機密文書をクラウドに上げても大丈夫？」',
    answer:
      '本番推奨構成は Japan East リージョンの閉域構成（Private Endpoint・VNet 統合）です。「案件を削除」でアプリと API から即座に削除され、保管した原本ファイルも現行参照から消去されます。なお、本番で Blob の論理削除・バージョン管理や Cosmos DB のバックアップを有効化する場合は、保持ポリシー（旧バージョンはライフサイクル管理ルールを設定しない限り残存）に従って管理されます。審査ワークベンチは外部 Web 検索を使わず、原稿本文を外部検索へ送信しません（e-Gov 法令照合で送るのは法令 ID だけです）。なお、このデモ環境は検証用のため、機密原稿ではなくサンプルか匿名化済みの原稿をお使いください。',
  },
  {
    question: '「精度は本当に出るの？」',
    answer:
      '内蔵の評価セット 35 件（7 業種 × 5 件）は回帰テスト用で、御社での精度を約束するものではありません。本番の判断は、御社の過去原稿 20〜50 件と実際の指摘記録を PoC 評価センターに入れ、見逃し率と誤検知率を実測してから行いましょう。',
  },
]

const SHARE_VIEWS: readonly { id: ShareView; label: string; hint: string; copyLabel: string }[] = [
  {
    id: 'customer',
    label: '顧客・現場向け（日常ビュー）',
    hint: '審査ワークベンチだけを開き、管理・提案ツールは表示しません。',
    copyLabel: '顧客共有用 URL をコピー',
  },
  {
    id: 'admin',
    label: 'SE・管理者向け（全ツール）',
    hint: '業種切替タブ・Pack Studio・PoC 評価・ROI・AI 詳細設定まで表示します。',
    copyLabel: 'SE 用 URL をコピー',
  },
]

function scriptFor(domainId: string | undefined): IndustryScript {
  return INDUSTRY_SCRIPTS.find((script) => script.id === domainId) ?? INDUSTRY_SCRIPTS[0]
}

function baseAppUrl(): URL {
  const url = new URL(window.location.href)
  url.search = ''
  url.hash = ''
  return url
}

/** 顧客向けは業種だけを指定したクリーンな日常ビュー、SE・管理者向けは ?admin=1 を付ける */
function buildShareUrl(domainId: string, view: ShareView): string {
  const url = baseAppUrl()
  url.searchParams.set('domain', domainId)
  if (view === 'admin') url.searchParams.set('admin', '1')
  return url.toString()
}

/** 旅行企画の Microsoft 4IQ マルチエージェント ショーケース（審査ワークベンチとは独立した URL） */
function buildShowcaseUrl(): string {
  const url = baseAppUrl()
  url.searchParams.set('mode', 'showcase')
  return url.toString()
}

/**
 * 営業・SE 向けの 3 分デモ台本と顧客共有 URL。
 * 初めて触る同僚でも、業種を選んで「今すぐ開始」→ 台本どおりに話せば顧客デモを完走できるようにする。
 * ネイティブ <dialog closedby="any"> で表示し、closedby 非対応ブラウザ (Safari) は外側クリックのフォールバックで閉じる。
 */
export function SalesDemoGuideModal({
  open,
  onClose,
  onStartDemo,
  domains,
  initialDomainId,
}: SalesDemoGuideModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const urlInputRef = useRef<HTMLInputElement>(null)
  const openRef = useRef(open)
  const pressedOutsideRef = useRef(false)

  const baseId = useId()
  const titleId = `${baseId}-title`
  const descId = `${baseId}-desc`
  const industryName = `${baseId}-industry`
  const shareName = `${baseId}-share`
  const scriptHeadingId = `${baseId}-script`
  const shareHeadingId = `${baseId}-share-heading`
  const shareUrlId = `${baseId}-share-url`
  const faqHeadingId = `${baseId}-faq`
  const startHintId = `${baseId}-start-hint`

  const [selectedId, setSelectedId] = useState(() => scriptFor(initialDomainId).id)
  const [shareView, setShareView] = useState<ShareView>('customer')
  const [copyState, setCopyState] = useState<CopyState>('idle')

  // 開き直すたびに、表示中の Pack の業種と既定の共有ビューへ戻す
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setSelectedId(scriptFor(initialDomainId).id)
      setShareView('customer')
      setCopyState('idle')
    }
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
    if (copyState === 'idle') return
    const timer = window.setTimeout(() => setCopyState('idle'), COPY_FEEDBACK_MS)
    return () => window.clearTimeout(timer)
  }, [copyState])

  const script = scriptFor(selectedId)
  const pack = domains?.find((d) => d.id === script.id)
  const accent = pack && HEX_COLOR.test(pack.accent_color) ? pack.accent_color : script.accent
  // 業務パックの一覧が読込中・取得失敗（空）の間や、選んだ業種が未公開のときはデモを開始させない
  const availableDomainIds = (domains ?? []).map((d) => d.id)
  const packAvailable = availableDomainIds.includes(script.id)
  const startDisabled = !packAvailable
  const startHint =
    availableDomainIds.length === 0
      ? '業務パックを読み込み中です…'
      : !packAvailable
        ? `選択した業種パックが利用できません。この環境には ${script.label} の Domain Pack が公開されていません。`
        : ''
  const shareOption = SHARE_VIEWS.find((view) => view.id === shareView) ?? SHARE_VIEWS[0]
  const shareUrl = buildShareUrl(script.id, shareView)
  const showcaseUrl = buildShowcaseUrl()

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

  const handleCopy = async () => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable')
      await navigator.clipboard.writeText(shareUrl)
      setCopyState('copied')
    } catch {
      // クリップボード API が使えない環境では URL を選択状態にし、手動コピーを案内する
      urlInputRef.current?.select()
      setCopyState('failed')
    }
  }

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
      className="wb-modal m-auto w-[min(96vw,1040px)] overflow-hidden rounded-[28px] border border-[var(--panel-border)] p-0 text-[var(--text-primary)] shadow-[0_30px_80px_rgba(15,23,42,0.35)]"
    >
      <div className="flex max-h-[min(92dvh,960px)] min-w-0 flex-col">
        <header className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--panel-border)] px-4 pb-4 pt-5 sm:px-6">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-[var(--accent-strong)]">
              Sales / SE Enablement
            </p>
            <h1
              id={titleId}
              ref={headingRef}
              tabIndex={-1}
              className="mt-1 text-base font-semibold leading-snug text-balance focus:outline-none sm:text-lg"
            >
              3 分デモ台本・顧客共有 URL
            </h1>
            <p id={descId} className="mt-1.5 text-xs leading-relaxed text-pretty text-[var(--text-secondary)]">
              7 業種から選んで「今すぐ開始」を押し、台本どおりに 4 ステップを話せば、初めてでも 3 分で顧客デモを完走できます。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="3 分デモ台本を閉じる"
            className="inline-flex shrink-0 items-center justify-center rounded-full p-1.5 text-[var(--text-muted)] transition hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </header>

        <div className="min-h-0 min-w-0 flex-1 space-y-5 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
          <fieldset className="min-w-0">
            <legend className="text-xs font-semibold text-[var(--text-primary)]">業種を選ぶ</legend>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {INDUSTRY_SCRIPTS.map((industry) => {
                const industryPack = domains?.find((d) => d.id === industry.id)
                const dot =
                  industryPack && HEX_COLOR.test(industryPack.accent_color) ? industryPack.accent_color : industry.accent
                return (
                  <label
                    key={industry.id}
                    className="inline-flex cursor-pointer items-center gap-2 rounded-full border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-1.5 text-xs font-semibold text-[var(--text-secondary)] transition hover:text-[var(--text-primary)] has-[:checked]:border-[var(--accent)]/60 has-[:checked]:bg-[var(--accent-soft)] has-[:checked]:text-[var(--accent-strong)] has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--accent)]"
                  >
                    <input
                      type="radio"
                      name={industryName}
                      value={industry.id}
                      checked={selectedId === industry.id}
                      onChange={() => {
                        setSelectedId(industry.id)
                        setCopyState('idle')
                      }}
                      className="sr-only"
                    />
                    <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ background: dot }} />
                    <span className="whitespace-nowrap">{industry.label}</span>
                  </label>
                )
              })}
            </div>
          </fieldset>

          <section
            aria-labelledby={scriptHeadingId}
            style={{ '--demo-accent': accent } as CSSProperties}
            className="rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-4"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 id={scriptHeadingId} className="flex items-center gap-2 text-sm font-semibold">
                  <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-full bg-[var(--demo-accent)]" />
                  {script.label} の 3 分デモ台本
                </h2>
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">想定する聞き手: {script.persona}</p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <button
                  type="button"
                  onClick={() => {
                    if (!startDisabled) onStartDemo(script.id)
                  }}
                  disabled={startDisabled}
                  aria-describedby={startHint ? startHintId : undefined}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] shadow-[0_8px_20px_rgba(14,116,144,0.22)] transition hover:opacity-95 disabled:opacity-45 disabled:shadow-none"
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>この業種のデモを今すぐ開始</span>
                </button>
                {startHint && (
                  <p id={startHintId} className="text-[11px] text-amber-800 dark:text-amber-300">
                    {startHint}
                  </p>
                )}
              </div>
            </div>

            <ol className="mt-4 grid gap-3 lg:grid-cols-2">
              {DEMO_STEPS.map((step, index) => (
                <li key={step.key} className="min-w-0 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-bg)] p-3">
                  <div className="flex items-center gap-2">
                    <time
                      dateTime={step.duration}
                      className="inline-flex shrink-0 items-center rounded-full border border-[var(--demo-accent)] px-2 py-0.5 font-mono text-[11px] font-semibold tabular-nums text-[var(--text-primary)]"
                    >
                      {step.time}
                    </time>
                    <h3 className="text-xs font-semibold">
                      <span className="visually-hidden">ステップ {index + 1}: </span>
                      {step.title}
                    </h3>
                  </div>
                  <p className="mt-2 break-words text-xs leading-relaxed text-[var(--text-primary)]">{script.talk[step.key]}</p>
                  <p className="mt-2 flex items-start gap-1.5 break-words text-[11px] leading-relaxed text-[var(--text-muted)]">
                    <Clapperboard className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>操作: {step.action}</span>
                  </p>
                </li>
              ))}
            </ol>
          </section>

          <section aria-labelledby={shareHeadingId} className="rounded-2xl border border-[var(--panel-border)] p-4">
            <h2 id={shareHeadingId} className="flex items-center gap-2 text-sm font-semibold">
              <Link2 className="h-4 w-4 text-[var(--accent-strong)]" aria-hidden="true" />
              顧客・同僚への共有 URL
            </h2>
            <fieldset className="mt-3 min-w-0">
              <legend className="visually-hidden">共有する画面の種類</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {SHARE_VIEWS.map((view) => (
                  <label
                    key={view.id}
                    className="flex cursor-pointer items-start gap-2 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-3 text-xs transition has-[:checked]:border-[var(--accent)]/60 has-[:checked]:bg-[var(--accent-soft)]"
                  >
                    <input
                      type="radio"
                      name={shareName}
                      value={view.id}
                      checked={shareView === view.id}
                      onChange={() => {
                        setShareView(view.id)
                        setCopyState('idle')
                      }}
                      className="mt-0.5"
                    />
                    <span className="min-w-0">
                      <span className="block font-semibold text-[var(--text-primary)]">{view.label}</span>
                      <span className="mt-0.5 block text-[11px] leading-relaxed text-[var(--text-secondary)]">{view.hint}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <label htmlFor={shareUrlId} className="visually-hidden">
                共有 URL
              </label>
              <input
                id={shareUrlId}
                ref={urlInputRef}
                type="url"
                readOnly
                value={shareUrl}
                onFocus={(event) => event.currentTarget.select()}
                className="min-w-0 flex-1 basis-[280px] rounded-xl border border-[var(--input-border)] bg-[var(--input-bg)] px-3 py-1.5 font-mono text-[11px] text-[var(--text-primary)] focus:border-[var(--accent)] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleCopy()}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-[var(--accent)]/50 bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-strong)] transition hover:border-[var(--accent)]"
              >
                {copyState === 'copied' ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{shareOption.copyLabel}</span>
              </button>
            </div>
            <p aria-live="polite" className="mt-1.5 min-h-4 text-[11px] text-[var(--text-secondary)]">
              {copyState === 'copied'
                ? 'コピーしました。チャットやメールにそのまま貼り付けられます。'
                : copyState === 'failed'
                  ? 'クリップボードにコピーできませんでした。URL を選択したので Ctrl+C（⌘+C）でコピーしてください。'
                  : ''}
            </p>
            <p className="mt-2 border-t border-[var(--panel-border)] pt-2 text-[11px] leading-relaxed text-[var(--text-secondary)]">
              旅行企画の Microsoft 4IQ マルチエージェント ショーケースは、審査ワークベンチとは別の URL（
              <code className="font-mono">?mode=showcase</code>）で案内します。{' '}
              <a
                href={showcaseUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="font-semibold text-[var(--accent-strong)] underline underline-offset-2"
              >
                4IQ ショーケースを開く ↗
              </a>
            </p>
          </section>

          <section aria-labelledby={faqHeadingId}>
            <h2 id={faqHeadingId} className="flex items-center gap-2 text-sm font-semibold">
              <CircleHelp className="h-4 w-4 text-[var(--accent-strong)]" aria-hidden="true" />
              顧客からよく出る 4 つの質問と誠実な返し方
            </h2>
            <div className="mt-2 space-y-2">
              {FAQ_ITEMS.map((item) => (
                <details
                  key={item.question}
                  className="group rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] px-3 py-2 text-xs"
                >
                  <summary className="cursor-pointer font-semibold text-[var(--text-primary)] marker:text-[var(--text-muted)]">
                    {item.question}
                  </summary>
                  <p className="mt-2 break-words leading-relaxed text-[var(--text-secondary)]">{item.answer}</p>
                </details>
              ))}
            </div>
          </section>
        </div>
      </div>
    </dialog>
  )
}
