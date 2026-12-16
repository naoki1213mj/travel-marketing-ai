import {
  Activity,
  Archive,
  BookOpenCheck,
  BrainCircuit,
  ChartColumn,
  Container,
  Database,
  Globe,
  KeyRound,
  Network,
  ShieldCheck,
  UserRound,
  Waypoints,
  Workflow,
  X,
  type LucideIcon,
} from 'lucide-react'
import {
  createElement,
  Fragment,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
  type RefObject,
  type SyntheticEvent,
} from 'react'
import { useElementBoxes, type ElementBox } from '../hooks/useElementBoxes'
import {
  ARCH_TEXT,
  BOUNDARY_NOTES,
  DATA_BOUNDARY_ROWS,
  DIFFERENCE_ROWS,
  FLOW_IDS,
  PHASES,
  costTotal,
  defaultFlowFor,
  deriveLiveProvenance,
  localize,
  resolveArchitecture,
  summaryEntries,
  type ArchFlow,
  type ArchLink,
  type ArchLocale,
  type ArchService,
  type Architecture,
  type ArchitectureSummary,
  type ArchitectureView,
  type CostExample,
  type FlowSelection,
  type FlowStep,
  type LiveProvenance,
  type LiveStatus,
  type ServiceIconName,
} from '../lib/architecture-data'
import {
  closeTopLayerDialog,
  isPointerOutsideDialog,
  openModalDialog,
  supportsDialogClosedBy,
  supportsTopLayerExit,
} from '../lib/top-layer-dialog'
import type { ReviewCase } from '../lib/workbench-client'
import './AzureArchitectureModal.css'

export type { ArchitectureSummary } from '../lib/architecture-data'

export interface AzureArchitectureModalProps {
  open: boolean
  onClose: () => void
  appMode: 'pipeline' | 'workbench'
  activeCase?: ReviewCase | null
  architectureSummary?: ArchitectureSummary | null
  locale?: 'ja' | 'en' | 'zh'
}

const ICONS: Record<ServiceIconName, LucideIcon> = {
  user: UserRound,
  entra: ShieldCheck,
  webiq: Globe,
  models: BrainCircuit,
  foundryIq: BookOpenCheck,
  fabric: ChartColumn,
  apim: Waypoints,
  containerApps: Container,
  cosmos: Database,
  keyVault: KeyRound,
  monitor: Activity,
  blob: Archive,
  logicApps: Workflow,
  network: Network,
}

const LIVE_GLYPH: Record<LiveStatus, string> = { used: '●', reference: '◐', idle: '○' }

/** 帯の見出しぶんの余白と、カードまわりの余白 */
const BAND_PADDING = { x: 14, top: 32, bottom: 14 }
const REGION_PADDING = { x: 16, top: 30, bottom: 16 }

type StepMarks = Map<string, number[]>

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high)

function centre(box: ElementBox) {
  return { x: (box.left + box.right) / 2, y: (box.top + box.bottom) / 2 }
}

/** 2 枚のカード中心を結ぶ直線が、最初のカードの縁と交わる点（少し隙間を空ける） */
function edgePoint(from: ElementBox, to: ElementBox, gap: number) {
  const a = centre(from)
  const b = centre(to)
  const dx = b.x - a.x
  const dy = b.y - a.y
  if (!dx && !dy) return a
  const scale = Math.min(
    dx ? ((from.right - from.left) / 2 + gap) / Math.abs(dx) : Infinity,
    dy ? ((from.bottom - from.top) / 2 + gap) / Math.abs(dy) : Infinity,
  )
  return { x: a.x + dx * scale, y: a.y + dy * scale }
}

function union(boxes: ElementBox[]): ElementBox | null {
  if (boxes.length === 0) return null
  return {
    left: Math.min(...boxes.map((box) => box.left)),
    right: Math.max(...boxes.map((box) => box.right)),
    top: Math.min(...boxes.map((box) => box.top)),
    bottom: Math.max(...boxes.map((box) => box.bottom)),
  }
}

const pad = (box: ElementBox, padding: { x: number; top: number; bottom: number }): ElementBox => ({
  left: box.left - padding.x,
  right: box.right + padding.x,
  top: box.top - padding.top,
  bottom: box.bottom + padding.bottom,
})

const rectStyle = (box: ElementBox): CSSProperties => ({
  left: box.left,
  top: box.top,
  width: box.right - box.left,
  height: box.bottom - box.top,
})

function marksOf(flow: ArchFlow | undefined) {
  const links: StepMarks = new Map()
  const services: StepMarks = new Map()
  flow?.steps.forEach((step, index) => {
    for (const link of step.links ?? []) links.set(link, [...(links.get(link) ?? []), index + 1])
    for (const service of step.services ?? []) services.set(service, [...(services.get(service) ?? []), index + 1])
  })
  return { links, services }
}

/** 流れ（または選択中の手順）に関わるサービス */
function participants(architecture: Architecture, flow: ArchFlow | undefined, activeStep: number | null) {
  const ids = new Set<string>()
  const steps = flow ? (activeStep ? [flow.steps[activeStep - 1]].filter(Boolean) : flow.steps) : []
  for (const step of steps) {
    for (const service of step.services ?? []) ids.add(service)
    for (const id of step.links ?? []) {
      const link = architecture.links.find((entry) => entry.id === id)
      if (link) {
        ids.add(link.from)
        ids.add(link.to)
      }
    }
  }
  return ids
}

/** 手順が指すサービス: 明示した先、なければ最後の接続の到着先 */
function stepTarget(architecture: Architecture, step: FlowStep): string {
  const link = architecture.links.find((entry) => entry.id === step.links?.at(-1))
  return step.target ?? step.services?.[0] ?? link?.to ?? architecture.services[0].id
}

function ServiceIcon({ name, className }: { name: ServiceIconName; className: string }) {
  return (
    <span className={className} data-icon={name} aria-hidden="true">
      {createElement(ICONS[name], { strokeWidth: 1.75, 'aria-hidden': true, focusable: false })}
    </span>
  )
}

function ServicePopover({
  id,
  service,
  view,
  locale,
  live,
  anchorFor,
  frame,
  onClose,
}: {
  id: string
  service: ArchService
  view: ArchitectureView
  locale: ArchLocale
  live: LiveStatus | undefined
  anchorFor: (id: string) => HTMLElement | undefined
  frame: RefObject<HTMLDivElement | null>
  onClose: (returnFocus: boolean) => void
}) {
  const text = ARCH_TEXT[locale]
  const ref = useRef<HTMLDivElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const titleId = useId()

  useLayoutEffect(() => {
    const place = () => {
      const element = ref.current
      const anchor = anchorFor(service.id)
      const bounds = frame.current?.getBoundingClientRect()
      // 狭い図では詳細をカードの直下に積むため、位置指定しない
      if (!element || !anchor || !bounds || getComputedStyle(element).position !== 'absolute') return
      const target = anchor.getBoundingClientRect()
      const width = element.offsetWidth
      const height = element.offsetHeight
      const gap = 12
      const right = target.right + gap
      const left = target.left - gap - width
      // カードの横に出して線が隠れないようにする。図の下半分のカードは上向きに開く
      const beside = right + width <= bounds.right ? right : left >= bounds.left ? left : null
      const lower = target.top + target.height / 2 > bounds.top + bounds.height / 2
      const x = beside ?? clamp(target.left, bounds.left, Math.max(bounds.left, bounds.right - width))
      const y = beside === null ? target.bottom + gap : lower ? target.bottom + 4 - height : target.top - 4
      element.style.left = `${x - bounds.left}px`
      element.style.top = `${clamp(y, bounds.top, Math.max(bounds.top, bounds.bottom - height)) - bounds.top}px`
    }
    place()
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [anchorFor, frame, service])

  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true })
    const element = ref.current
    if (element && typeof element.scrollIntoView === 'function') element.scrollIntoView({ block: 'nearest' })
  }, [service])

  const note = view === 'demo' ? service.production : service.demo
  return (
    <div
      ref={ref}
      id={id}
      className="arch-popover"
      role="dialog"
      aria-labelledby={titleId}
      data-arch-popover={service.id}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          // 外側のモーダルまで閉じないよう、Esc はここで止める
          event.preventDefault()
          event.stopPropagation()
          onClose(true)
        }
      }}
    >
      <div className="arch-popover-head">
        <ServiceIcon name={service.icon} className="arch-popover-icon" />
        <div className="arch-popover-title">
          <h3 id={titleId} ref={headingRef} tabIndex={-1}>
            {localize(service.name, locale)}
          </h3>
          <p>{service.product}</p>
        </div>
        <button type="button" className="arch-quiet-button" onClick={() => onClose(true)}>
          {text.close}
        </button>
      </div>
      <p className="arch-popover-role">{service.role}</p>
      <ul className="arch-popover-points">
        {service.points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
      {live ? (
        <p className="arch-popover-live" data-status={live}>
          <span className="arch-live-dot" data-status={live} aria-hidden="true" />
          {text.liveOnNode}: {text.liveStatus[live]}
        </p>
      ) : null}
      {note ? (
        <div className="arch-popover-note" data-view={view}>
          <span className="arch-badge" data-tone={view === 'demo' ? 'production' : 'demo'}>
            {text.popoverNote[view]}
          </span>
          <p>{note}</p>
        </div>
      ) : null}
    </div>
  )
}

function Diagram({
  architecture,
  flow,
  openNode,
  activeStep,
  liveNodes,
  locale,
  onOpen,
  onClose,
}: {
  architecture: Architecture
  flow: ArchFlow | undefined
  openNode: string | null
  activeStep: number | null
  liveNodes: Partial<Record<string, LiveStatus>> | undefined
  locale: ArchLocale
  onOpen: (id: string, opener: HTMLElement) => void
  onClose: (returnFocus: boolean) => void
}) {
  const text = ARCH_TEXT[locale]
  const { containerRef, boxes, register, elementFor } = useElementBoxes<string>()
  const baseId = useId()
  const markerId = `arch-${baseId.replace(/[^a-zA-Z0-9_-]/g, '')}`
  const popoverId = `${markerId}-popover`
  const { services, links, bands } = architecture

  // レイアウト前（または非表示中）は全カードの大きさが 0 になり、線の向きが決まらない
  const placed = Object.values(boxes).some((box) => box && box.right > box.left) ? boxes : {}
  const boxOf = (id: string): ElementBox | undefined => placed[id]
  const marks = marksOf(flow)
  const involved = participants(architecture, flow, activeStep)
  const activeLinks = new Set(activeStep && flow ? (flow.steps[activeStep - 1]?.links ?? []) : [])
  const inRegion = new Set(bands.filter((band) => band.inRegion).map((band) => band.id))
  const regionColumns = union(
    services.filter((service) => service.band && inRegion.has(service.band)).flatMap((service) => boxOf(service.id) ?? []),
  )
  const bandBoxes = bands.flatMap((band) => {
    const members = union(services.filter((service) => service.band === band.id).flatMap((service) => boxOf(service.id) ?? []))
    if (!members) return []
    const spanned = band.inRegion && regionColumns ? { ...members, left: regionColumns.left, right: regionColumns.right } : members
    return [{ band, box: pad(spanned, BAND_PADDING) }]
  })
  const region = union(bandBoxes.filter((entry) => entry.band.inRegion).map((entry) => entry.box))
  const regionBox = region ? pad(region, REGION_PADDING) : null
  const bandStarts = new Set(bands.flatMap((band) => services.find((service) => service.band === band.id)?.id ?? []))
  const regionStart = services.find((service) => service.band && inRegion.has(service.band))?.id

  useEffect(() => {
    if (!openNode) return
    // 詳細の外を押す・フォーカスを外へ移すと詳細を閉じ、隠れたカードにキーボードが乗らないようにする
    const outside = (event: Event) => {
      const target = event.target as Node
      if (!document.getElementById(popoverId)?.contains(target) && !elementFor(openNode)?.contains(target)) {
        onClose(false)
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
    }
  }, [openNode, onClose, popoverId, elementFor])

  const linePoints = (link: ArchLink) => {
    const from = boxOf(link.from)
    const to = boxOf(link.to)
    return from && to ? { start: edgePoint(from, to, 3), end: edgePoint(to, from, 4) } : null
  }
  const nameOf = (id: string) => {
    const service = services.find((entry) => entry.id === id)
    return service ? localize(service.name, locale) : id
  }
  const describe = (id: string) => {
    const connected = links.flatMap((link) => (link.from === id ? [link.to] : link.to === id ? [link.from] : [])).map(nameOf)
    const parts = connected.length ? [`${text.connectsTo}: ${connected.join('、')}`] : []
    const live = liveNodes?.[id]
    if (live) parts.push(`${text.liveOnNode}: ${text.liveStatus[live]}`)
    return parts.join(' / ')
  }

  return (
    <div
      ref={containerRef}
      className="arch-diagram"
      data-architecture={architecture.id}
      data-flow={flow?.id}
      data-step={activeStep ?? undefined}
      style={{ '--arch-columns': architecture.columns } as CSSProperties}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && openNode) {
          event.preventDefault()
          event.stopPropagation()
          onClose(true)
        }
      }}
    >
      {regionBox ? (
        <div className="arch-region" style={rectStyle(regionBox)} aria-hidden="true">
          <span className="arch-region-title">{localize(architecture.regionTitle, locale)}</span>
        </div>
      ) : null}
      {bandBoxes.map(({ band, box }) => (
        <div key={band.id} className="arch-band" data-band={band.id} style={rectStyle(box)} aria-hidden="true">
          <span className="arch-band-title">{localize(band.title, locale)}</span>
        </div>
      ))}
      <svg className="arch-lines" aria-hidden="true" focusable="false">
        <defs>
          <marker
            id={`${markerId}-arrow`}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="9"
            markerHeight="9"
            markerUnits="userSpaceOnUse"
            orient="auto-start-reverse"
          >
            <path d="M0,1 L9,5 L0,9 z" className="arch-arrow" />
          </marker>
          <marker
            id={`${markerId}-flow`}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="11"
            markerHeight="11"
            markerUnits="userSpaceOnUse"
            orient="auto-start-reverse"
          >
            <path d="M0,1 L9,5 L0,9 z" className="arch-arrow arch-arrow--flow" />
          </marker>
        </defs>
        {links.map((link) => {
          const points = linePoints(link)
          if (!points) return null
          const steps = marks.links.get(link.id)
          const state = !flow ? 'all' : steps ? (activeStep === null || activeLinks.has(link.id) ? 'on' : 'muted') : 'off'
          return (
            <line
              key={link.id}
              data-link={link.id}
              x1={points.start.x}
              y1={points.start.y}
              x2={points.end.x}
              y2={points.end.y}
              className={`arch-line arch-line--${state}${link.optional ? ' arch-line--optional' : ''}`}
              markerEnd={state === 'off' ? undefined : `url(#${markerId}-${state === 'all' ? 'arrow' : 'flow'})`}
            />
          )
        })}
      </svg>
      {services.map((service) => {
        const [column, row] = service.cell
        const steps = marks.services.get(service.id)
        const expanded = openNode === service.id
        const live = liveNodes?.[service.id]
        const description = describe(service.id)
        return (
          <Fragment key={service.id}>
            <button
              type="button"
              className="arch-node"
              ref={register(service.id)}
              style={{ '--column': column === 1 ? 1 : column + 1, '--row': row } as CSSProperties}
              data-service={service.id}
              data-band={service.band}
              data-dim={flow && !involved.has(service.id) ? '' : undefined}
              data-band-start={bandStarts.has(service.id) ? '' : undefined}
              data-region-start={regionStart === service.id ? '' : undefined}
              data-optional={service.optional ? '' : undefined}
              data-disabled={service.disabled ? '' : undefined}
              data-live-status={live}
              aria-haspopup="dialog"
              aria-expanded={expanded}
              aria-controls={expanded ? popoverId : undefined}
              aria-describedby={description ? `${markerId}-${service.id}-desc` : undefined}
              onClick={(event) => (expanded ? onClose(false) : onOpen(service.id, event.currentTarget))}
            >
              <ServiceIcon name={service.icon} className="arch-node-icon" />
              <span className="arch-node-text">
                <b>{localize(service.name, locale)}</b>
                <small>{service.caption}</small>
                {service.upgrade || service.disabled || service.optional ? (
                  <span className="arch-node-badges">
                    {service.upgrade ? (
                      <span className="arch-node-badge" data-kind="upgrade">
                        {service.upgrade}
                      </span>
                    ) : null}
                    {service.disabled ? (
                      <span className="arch-node-badge" data-kind="disabled">
                        {text.disabledBadge}
                      </span>
                    ) : service.optional ? (
                      <span className="arch-node-badge" data-kind="optional">
                        {text.optionalBadge}
                      </span>
                    ) : null}
                  </span>
                ) : null}
              </span>
              {live ? <span className="arch-live-dot arch-live-dot--node" data-status={live} aria-hidden="true" /> : null}
              {steps ? (
                <span className="arch-step-marks arch-step-marks--node" aria-hidden="true">
                  {steps.map((step) => (
                    <span key={step} className="arch-step-mark" data-step-mark={step} data-active={activeStep === step ? '' : undefined}>
                      {step}
                    </span>
                  ))}
                </span>
              ) : null}
            </button>
            {description ? (
              <span id={`${markerId}-${service.id}-desc`} className="visually-hidden">
                {description}
              </span>
            ) : null}
            {expanded ? (
              <ServicePopover
                id={popoverId}
                service={service}
                view={architecture.id}
                locale={locale}
                live={live}
                anchorFor={elementFor}
                frame={containerRef}
                onClose={onClose}
              />
            ) : null}
          </Fragment>
        )
      })}
      {flow
        ? links.map((link) => {
            const points = linePoints(link)
            const steps = marks.links.get(link.id)
            if (!points || !steps) return null
            const dx = points.end.x - points.start.x
            const dy = points.end.y - points.start.y
            // 番号の幅に対して線が短いと線と矢印が隠れるため、横向きなら上、縦向きなら右に寄せる
            const short = Math.hypot(dx, dy) < steps.length * 28 + 48
            const upright = Math.abs(dy) > Math.abs(dx)
            return (
              <span
                key={link.id}
                className={`arch-step-marks${short && upright ? ' arch-step-marks--beside' : ''}`}
                aria-hidden="true"
                style={{
                  left: (points.start.x + points.end.x) / 2 + (short && upright ? 8 : 0),
                  top: (points.start.y + points.end.y) / 2 - (short && !upright ? 24 : 0),
                }}
              >
                {steps.map((step) => (
                  <span key={step} className="arch-step-mark" data-step-mark={step} data-active={activeStep === step ? '' : undefined}>
                    {step}
                  </span>
                ))}
              </span>
            )
          })
        : null}
    </div>
  )
}

/** 番号付き手順を図の上に置き、図の線上の番号の意味がいつでも読めるようにする */
function FlowSteps({
  architecture,
  flow,
  locale,
  activeStep,
  onActivate,
  onOpen,
}: {
  architecture: Architecture
  flow: ArchFlow
  locale: ArchLocale
  activeStep: number | null
  onActivate: (step: number | null) => void
  onOpen: (id: string, opener: HTMLElement) => void
}) {
  const id = useId()
  return (
    <section className="arch-steps" aria-labelledby={id} data-flow={flow.id}>
      <h3 id={id} className="visually-hidden">
        {ARCH_TEXT[locale].flows[flow.id]}
      </h3>
      <ol>
        {flow.steps.map((step, index) => (
          <li key={step.text}>
            <button
              type="button"
              aria-haspopup="dialog"
              data-step={index + 1}
              data-active={activeStep === index + 1 ? '' : undefined}
              onMouseEnter={() => onActivate(index + 1)}
              onMouseLeave={() => onActivate(null)}
              onFocus={() => onActivate(index + 1)}
              onBlur={() => onActivate(null)}
              onClick={(event) => onOpen(stepTarget(architecture, step), event.currentTarget)}
            >
              <span className="arch-step-mark" aria-hidden="true">
                {index + 1}
              </span>
              <span>{step.text}</span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  )
}

function LiveStrip({ activeCase, live, locale }: { activeCase: ReviewCase; live: LiveProvenance; locale: ArchLocale }) {
  const text = ARCH_TEXT[locale]
  const id = useId()
  return (
    <section className="arch-live" aria-labelledby={id}>
      <div className="arch-live-head">
        <h3 id={id}>
          <span className="arch-live-pulse" aria-hidden="true" />
          {text.liveTitle}
        </h3>
        <p className="arch-live-case">{text.liveCase(activeCase.title || activeCase.case_id, activeCase.revision)}</p>
      </div>
      <ul className="arch-live-items">
        {live.items.map((item) => (
          <li
            key={item.id}
            data-live-item={item.id}
            data-status={item.status}
            data-warning={item.warning ? '' : undefined}
            title={item.detail || undefined}
          >
            <span className="arch-live-glyph" aria-hidden="true">
              {LIVE_GLYPH[item.status]}
            </span>
            <span>{item.label}</span>
          </li>
        ))}
      </ul>
      <p className="arch-live-legend">{text.liveLegend}</p>
    </section>
  )
}

/** 例ごとの月額をサービス別に示す */
function CostBreakdown({
  id,
  title,
  example,
  locale,
  panelRef,
  onClose,
}: {
  id: string
  title: string
  example: CostExample
  locale: ArchLocale
  panelRef: RefObject<HTMLDivElement | null>
  onClose: () => void
}) {
  const text = ARCH_TEXT[locale]
  const lines = [...example.lines].sort((a, b) => b.usd - a.usd)
  return (
    <div ref={panelRef} id={id} className="arch-cost-breakdown" role="region" aria-labelledby={`${id}-title`}>
      <div className="arch-cost-head">
        <h3 id={`${id}-title`} tabIndex={-1}>
          {title}
        </h3>
        <button type="button" className="arch-quiet-button" onClick={onClose}>
          {text.close}
        </button>
      </div>
      <table className="arch-table arch-cost-table">
        <thead>
          <tr>
            <th scope="col">{text.costCols[0]}</th>
            <th scope="col" className="arch-numeric">
              {text.costCols[1]}
            </th>
            <th scope="col">{text.costCols[2]}</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <tr key={line.service}>
              <th scope="row">
                <span className="arch-cost-service">
                  <ServiceIcon name={line.icon} className="arch-cost-icon" />
                  <span>{line.service}</span>
                </span>
              </th>
              <td className="arch-numeric" data-label={text.costCols[1]}>
                {text.monthly(line.usd)}
              </td>
              <td className="arch-cost-basis" data-label={text.costCols[2]}>
                {line.basis}
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">{text.costTotal}</th>
            <td className="arch-numeric" data-label={text.costCols[1]}>
              {text.monthly(costTotal(example))}
            </td>
            <td />
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** デモ → PoC → 本番を 1 本の道筋で示す。費用の話になるまで閉じておき、金額を押すと内訳を開く */
function Phases({ locale }: { locale: ArchLocale }) {
  const text = ARCH_TEXT[locale]
  const [expanded, setExpanded] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const id = useId()
  const panelRef = useRef<HTMLDivElement>(null)
  const openersRef = useRef(new Map<string, HTMLButtonElement>())
  const chosen = PHASES.flatMap((phase) => phase.examples.map((example) => ({ phase, example }))).find(
    (entry) => entry.example.id === selected,
  )

  useEffect(() => {
    const element = panelRef.current
    if (!element) return
    if (typeof element.scrollIntoView === 'function') element.scrollIntoView({ block: 'nearest' })
    element.querySelector<HTMLElement>('h3')?.focus({ preventScroll: true })
  }, [selected])

  function closeBreakdown() {
    const opener = selected ? openersRef.current.get(selected) : undefined
    setSelected(null)
    opener?.focus()
  }

  return (
    <section className="arch-section arch-costs" aria-labelledby={`${id}-toggle`}>
      <h2 className="arch-section-title">
        <button
          type="button"
          id={`${id}-toggle`}
          className="arch-costs-toggle"
          aria-expanded={expanded}
          aria-controls={expanded ? `${id}-body` : undefined}
          onClick={() => {
            setExpanded((value) => !value)
            setSelected(null)
          }}
        >
          {text.costTitle}
        </button>
      </h2>
      {expanded ? (
        <div id={`${id}-body`} className="arch-costs-body">
          <ol className="arch-phases">
            {PHASES.map((phase) => (
              <li key={phase.id} aria-current={phase.id === 'demo' ? 'step' : undefined}>
                <h3>{localize(phase.title, locale)}</h3>
                <p>{phase.text}</p>
                <ul className="arch-phase-costs">
                  {phase.examples.map((example) => (
                    <li key={example.id}>
                      <button
                        type="button"
                        className="arch-cost-button"
                        data-cost-example={example.id}
                        aria-expanded={selected === example.id}
                        aria-controls={selected === example.id ? `${id}-breakdown` : undefined}
                        ref={(element) => {
                          if (element) openersRef.current.set(example.id, element)
                          else openersRef.current.delete(example.id)
                        }}
                        onClick={() => setSelected((current) => (current === example.id ? null : example.id))}
                      >
                        <b>{text.monthly(costTotal(example))}</b>
                        <span>{example.label}</span>
                      </button>
                    </li>
                  ))}
                </ul>
                {phase.id === 'demo' ? <span className="arch-phase-current">{text.currentStage}</span> : null}
              </li>
            ))}
          </ol>
          <p className="arch-note">{text.costNote}</p>
          {chosen ? (
            <CostBreakdown
              id={`${id}-breakdown`}
              title={`${localize(chosen.phase.title, locale)}・${chosen.example.label}`}
              example={chosen.example}
              locale={locale}
              panelRef={panelRef}
              onClose={closeBreakdown}
            />
          ) : null}
        </div>
      ) : null}
    </section>
  )
}

function ArchitectureContent({
  appMode,
  activeCase,
  summary,
  locale,
  dismissLayerRef,
}: {
  appMode: 'pipeline' | 'workbench'
  activeCase: ReviewCase | null
  summary: ArchitectureSummary | null
  locale: ArchLocale
  dismissLayerRef: RefObject<(() => boolean) | null>
}) {
  const text = ARCH_TEXT[locale]
  const [view, setView] = useState<ArchitectureView>('demo')
  const [flowId, setFlowId] = useState<FlowSelection>(() => defaultFlowFor(appMode))
  const [openNode, setOpenNode] = useState<string | null>(null)
  const [activeStep, setActiveStep] = useState<number | null>(null)
  const openerRef = useRef<HTMLElement | null>(null)
  const mapTitleId = useId()
  const boundaryTitleId = useId()
  const differencesTitleId = useId()
  const settingsTitleId = useId()

  const architecture = useMemo(() => resolveArchitecture(view, summary), [view, summary])
  const flow = flowId === 'all' ? undefined : architecture.flows.find((entry) => entry.id === flowId)
  const live = useMemo(
    () => (activeCase ? deriveLiveProvenance(activeCase, summary, locale) : null),
    [activeCase, summary, locale],
  )
  const showLive = Boolean(live && activeCase && view === 'demo')
  const settings = summary && view === 'demo' ? summaryEntries(summary, locale) : []

  const closeNode = useCallback((returnFocus: boolean) => {
    setOpenNode(null)
    if (returnFocus && openerRef.current?.isConnected) openerRef.current.focus()
  }, [])

  const openService = useCallback((id: string, source: HTMLElement) => {
    openerRef.current = source
    setOpenNode(id)
  }, [])

  useEffect(() => {
    dismissLayerRef.current = openNode
      ? () => {
          closeNode(true)
          return true
        }
      : null
    return () => {
      dismissLayerRef.current = null
    }
  }, [dismissLayerRef, openNode, closeNode])

  function chooseFlow(next: FlowSelection) {
    setFlowId(next)
    setActiveStep(null)
    setOpenNode(null)
  }

  function showView(next: ArchitectureView) {
    if (next === view) return
    setView(next)
    setActiveStep(null)
    setOpenNode(null)
  }

  return (
    <div className="arch-body">
      <section className="arch-stage" aria-labelledby={mapTitleId}>
        <h2 id={mapTitleId} className="visually-hidden">
          {text.mapTitle}
        </h2>
        <div className="arch-views" role="group" aria-label={text.viewGroup}>
          {(['demo', 'production'] as ArchitectureView[]).map((id) => (
            <button key={id} type="button" data-view={id} aria-pressed={view === id} onClick={() => showView(id)}>
              {text.views[id]}
            </button>
          ))}
        </div>
        <div className="arch-flows" role="group" aria-label={text.flowGroup}>
          {(['all', ...FLOW_IDS] as FlowSelection[]).map((id) => (
            <button key={id} type="button" data-flow={id} aria-pressed={flowId === id} onClick={() => chooseFlow(id)}>
              {text.flows[id]}
            </button>
          ))}
        </div>
        {flow ? (
          <FlowSteps
            architecture={architecture}
            flow={flow}
            locale={locale}
            activeStep={activeStep}
            onActivate={setActiveStep}
            onOpen={openService}
          />
        ) : null}
        {showLive && live && activeCase ? <LiveStrip activeCase={activeCase} live={live} locale={locale} /> : null}
        <div className="arch-map">
          <Diagram
            key={view}
            architecture={architecture}
            flow={flow}
            openNode={openNode}
            activeStep={activeStep}
            liveNodes={showLive ? live?.nodes : undefined}
            locale={locale}
            onOpen={openService}
            onClose={closeNode}
          />
        </div>
        <p className="arch-note">{text.legend}</p>
      </section>

      <section className="arch-section" aria-labelledby={boundaryTitleId}>
        <h2 id={boundaryTitleId} className="arch-section-title">
          {text.boundaryTitle}
        </h2>
        <ul className="arch-callouts">
          {BOUNDARY_NOTES.map((note) => (
            <li key={localize(note, 'ja')}>{localize(note, locale)}</li>
          ))}
        </ul>
        <table className="arch-table arch-boundary-table">
          <thead>
            <tr>
              {text.boundaryCols.map((col) => (
                <th key={col} scope="col">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {DATA_BOUNDARY_ROWS.map((row) => (
              <tr key={row.data} data-external={row.external ? '' : undefined}>
                <th scope="row">{row.data}</th>
                <td data-label={text.boundaryCols[1]}>{row.destination}</td>
                <td data-label={text.boundaryCols[2]} data-current={view === 'demo' ? '' : undefined}>
                  {row.demo}
                </td>
                <td data-label={text.boundaryCols[3]} data-current={view === 'production' ? '' : undefined}>
                  {row.production}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="arch-section" aria-labelledby={differencesTitleId}>
        <h2 id={differencesTitleId} className="arch-section-title">
          {text.differencesTitle}
        </h2>
        <table className="arch-table arch-differences-table">
          <thead>
            <tr>
              {text.differencesCols.map((col) => (
                <th key={col} scope="col">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {DIFFERENCE_ROWS.map((row) => (
              <tr key={row.item}>
                <th scope="row">{row.item}</th>
                <td data-label={text.differencesCols[1]} data-current={view === 'demo' ? '' : undefined}>
                  {row.demo}
                </td>
                <td data-label={text.differencesCols[2]} data-current={view === 'production' ? '' : undefined}>
                  {row.production}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {settings.length > 0 ? (
        <section className="arch-section" aria-labelledby={settingsTitleId}>
          <h2 id={settingsTitleId} className="arch-section-title">
            {text.settingsTitle}
          </h2>
          <dl className="arch-settings">
            {settings.map((entry) => (
              <div key={entry.key} data-setting={entry.key}>
                <dt>{entry.label}</dt>
                <dd>{entry.value}</dd>
              </div>
            ))}
          </dl>
        </section>
      ) : null}

      <Phases locale={locale} />
    </div>
  )
}

/**
 * Azure 構成図モーダル。ネイティブ <dialog> をトップレイヤーで開き、
 * デモ環境と本番推奨構成を、処理の流れ・今回の案件の実経路・データ境界・費用の目安とあわせて示す。
 */
export function AzureArchitectureModal({
  open,
  onClose,
  appMode,
  activeCase = null,
  architectureSummary = null,
  locale = 'ja',
}: AzureArchitectureModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const pressedOutsideRef = useRef(false)
  const openRef = useRef(open)
  const dismissLayerRef = useRef<(() => boolean) | null>(null)
  const baseId = useId()
  const titleId = `${baseId}-title`
  const descId = `${baseId}-desc`
  const text = ARCH_TEXT[locale]

  // 開くたびに中身（表示中の構成・流れ・詳細）を初期状態へ戻す
  const [session, setSession] = useState(open ? 1 : 0)
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) setSession((value) => value + 1)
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

  const handleCancel = (event: SyntheticEvent<HTMLDialogElement>) => {
    // 詳細パネルが開いていれば、Esc はそれだけを閉じる
    if (dismissLayerRef.current?.()) {
      event.preventDefault()
      return
    }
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

  return (
    <dialog
      ref={dialogRef}
      className="wb-modal arch-modal"
      aria-labelledby={titleId}
      aria-describedby={descId}
      {...({ closedby: 'any' } as Record<string, string>)}
      onCancel={handleCancel}
      onClose={handleClose}
      onPointerDown={handlePointerDown}
      onPointerUp={handlePointerUp}
    >
      <div className="arch-shell">
        <header className="arch-header">
          <div className="arch-header-text">
            <p className="arch-kicker">{text.kicker}</p>
            <h1 id={titleId} ref={headingRef} tabIndex={-1} className="arch-title">
              {text.title}
            </h1>
            <p id={descId} className="arch-subtitle">
              {text.subtitle}
            </p>
          </div>
          <button type="button" className="arch-close" onClick={onClose} aria-label={text.closeModal}>
            <X aria-hidden="true" />
          </button>
        </header>
        {session > 0 ? (
          <ArchitectureContent
            key={session}
            appMode={appMode}
            activeCase={activeCase}
            summary={architectureSummary}
            locale={locale}
            dismissLayerRef={dismissLayerRef}
          />
        ) : null}
      </div>
    </dialog>
  )
}
