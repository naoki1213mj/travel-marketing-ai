import { Layers, RefreshCw } from 'lucide-react'
import type { IqLayerMode } from '../lib/workbench-client'
import { iqLayerLabelKey, type IqProvenance } from '../lib/workbench-iq'

/** Foundry IQ → ＋マスター → ＋会議メモ → ＋現行法令（Web IQ は実際に照会したときだけ）の順に積み上げる */
const IQ_LAYER_MODES: readonly IqLayerMode[] = ['foundry_only', 'foundry_fabric', 'foundry_fabric_work', 'full_4iq']

interface WorkbenchIqLayerBarProps {
  /** 表示中の案件の審査に使った積み上げモード */
  mode: IqLayerMode
  /** 再審査中の切替先（押したボタンだけに進行表示を出す） */
  pendingMode: IqLayerMode | null
  /** 各段で実際に使った（使う）入力元。ラベルはこの実績どおりにだけ表示し、動いていない IQ を名乗らない */
  provenance: IqProvenance
  /** 処理中・承認依頼中は切り替えない */
  disabled: boolean
  onSelect: (mode: IqLayerMode) => void
  t: (key: string) => string
}

/**
 * 4IQ の積み上げを 1 クリックで切り替えて再審査する 1 行のセグメントコントロール。
 * ライブデモで「① → ② → ③ → ④」と根拠が積み上がる違いを見せる。選択中までの段は塗りつぶして積み上げを示す。
 * 段名（① 文書知識 / ② ＋マスター / ③ ＋会議メモ / ④ ＋現行法令）は短く固定し、実際に使った取得元を副題で示す。
 * ② は Fabric IQ / 添付 Excel / 添付 CSV / 未添付、③ は Work IQ / デモ用メモ / 未接続、④ は直近の審査で Web IQ が
 * 実際に外部照会を実行したときだけ「e-Gov＋Web IQ」（既定・未接続・送信 0 件は「e-Gov API」）。詳しい説明は title に出す。
 */
export function WorkbenchIqLayerBar({ mode, pendingMode, provenance, disabled, onSelect, t }: WorkbenchIqLayerBarProps) {
  const activeIndex = Math.max(0, IQ_LAYER_MODES.indexOf(mode))
  return (
    <div
      role="group"
      aria-label={t('workbench.iq_layer.group_label')}
      data-iq-layer-mode={mode}
      className="flex min-w-0 items-stretch gap-1.5"
    >
      <span className="hidden shrink-0 items-center gap-1 text-[11px] font-semibold text-[var(--text-muted)] sm:inline-flex">
        <Layers className="h-3.5 w-3.5" aria-hidden="true" />
        {t('workbench.iq_layer.caption')}
      </span>
      <div className="grid min-w-0 flex-1 grid-cols-2 gap-0.5 rounded-xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-0.5 @md:grid-cols-4">
        {IQ_LAYER_MODES.map((layerMode, index) => {
          const pressed = layerMode === mode
          const stacked = index <= activeIndex
          const pending = pendingMode === layerMode
          const labelKey = iqLayerLabelKey(layerMode, provenance)
          return (
            <button
              key={layerMode}
              type="button"
              aria-pressed={pressed}
              aria-busy={pending || undefined}
              data-iq-label-key={labelKey}
              disabled={disabled}
              title={t(`${labelKey}_hint`)}
              onClick={() => {
                if (!pressed) onSelect(layerMode)
              }}
              className={`flex min-w-0 flex-col items-start rounded-[10px] px-2 py-1 text-left leading-tight transition disabled:cursor-not-allowed disabled:opacity-60 motion-safe:active:scale-[0.98] ${
                pressed
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)] shadow-sm'
                  : stacked
                    ? 'bg-[var(--accent-soft)] text-[var(--accent-strong)] hover:opacity-90'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--panel-bg)] hover:text-[var(--text-primary)]'
              }`}
            >
              <span className="flex w-full min-w-0 items-center gap-1 text-[11px] font-semibold">
                <span className="min-w-0 truncate whitespace-nowrap">{t(labelKey)}</span>
                {pending && <RefreshCw className="h-3 w-3 shrink-0 motion-safe:animate-spin" aria-hidden="true" />}
              </span>{' '}
              <span className={`w-full min-w-0 truncate text-[10px] ${pressed ? 'opacity-90' : 'opacity-75'}`}>
                {t(`${labelKey}_source`)}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}
