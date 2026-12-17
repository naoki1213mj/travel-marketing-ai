import { fireEvent, render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import type { ReviewCase } from './lib/workbench-client'
import type { PendingHandoffDocument } from './lib/workbench-handoff'

const mockUseSSE = vi.fn()
const mockVoiceInputProps = vi.fn()
const mockVideoPreviewProps = vi.fn()
const mockRefineChatProps = vi.fn()
const mockFetchArchitectureSummary = vi.fn(async (): Promise<Record<string, unknown> | null> => null)

vi.mock('./hooks/useSSE', () => ({
  useSSE: () => mockUseSSE(),
}))

vi.mock('./hooks/useTheme', () => ({
  useTheme: () => ({
    theme: 'light',
    setTheme: vi.fn(),
  }),
}))

vi.mock('./hooks/useI18n', () => ({
  useI18n: () => ({
    locale: 'ja',
    setLocale: vi.fn(),
    t: (key: string) => {
      const labels: Record<string, string> = {
        'app.title': 'Travel Marketing AI',
        'status.running': 'Running',
        'panel.workflow': 'Workflow',
        'panel.composer': 'Composer',
        'panel.composer.subtitle': 'Composer subtitle',
        'action.new_conversation': 'New conversation',
        'action.new_conversation.confirm': 'Confirm new conversation',
        'panel.preview': 'Preview',
        'tab.plan': 'Plan',
        'tab.evaluation': 'Evaluation',
        'tab.brochure': 'Brochure',
        'tab.images': 'Images',
        'tab.video': 'Video',
        'input.send': 'Send',
        'input.placeholder': 'Placeholder',
        'input.label': 'Input',
        'refine.placeholder': 'Refine',
        'refine.label': 'Refine label',
        'export.plan': 'Export plan',
        'preview.pending.subtitle': 'Pending subtitle',
        'preview.pending.previous': 'Previous {n}',
        'preview.pending.viewing_previous': 'Viewing v{current} while v{pending} is generating',
        'preview.pending.return_live': 'Return to v{n}',
        'preview.pending.waiting': 'Waiting v{n}',
        'version.label': 'Version',
        'version.generating': 'Generating v{n}',
        'step.marketing_plan': 'Plan Generation',
      }
      return labels[key] ?? key
    },
  }),
}))

vi.mock('./hooks/useElapsedTime', () => ({
  useElapsedTime: () => 0,
}))

vi.mock('./lib/capabilities', () => ({
  fetchCapabilities: () => new Promise<null>(() => {}),
  isCapabilityAvailable: (_snapshot: unknown, key: string) => {
    if (key === 'voice_live') return false
    if (key === 'voice_talk_to_start') return true
    return null
  },
}))

vi.mock('./components/ArtifactTabs', () => ({
  ArtifactTabs: ({ tabs }: { tabs: Array<{ key: string; content: ReactNode }> }) => (
    <div>
      {/* 実装と同じく content=null のタブは表示しない */}
      {tabs.filter((tab) => tab.content !== null).map((tab) => (
        <div key={tab.key} data-testid={`tab-${tab.key}`}>
          {tab.content}
        </div>
      ))}
    </div>
  ),
}))

vi.mock('./components/VersionSelector', () => ({
  VersionSelector: ({
    versions,
    onChange,
    pendingVersion,
    onSelectPending,
  }: {
    versions: number[]
    onChange: (version: number) => void
    pendingVersion?: number | null
    onSelectPending?: () => void
  }) => (
    <div>
      {versions.map((version) => (
        <button key={version} type="button" onClick={() => onChange(version)}>
          v{version}
        </button>
      ))}
      {pendingVersion ? (
        <button type="button" onClick={onSelectPending}>
          pending-{pendingVersion}
        </button>
      ) : null}
    </div>
  ),
}))

vi.mock('./components/EvaluationPanel', () => ({
  EvaluationPanel: ({
    artifactVersion,
    evaluations,
    query,
    onRefine,
  }: {
    artifactVersion?: number
    evaluations?: unknown[]
    query?: string
    onRefine?: (feedback: string, artifactVersion?: number) => void
  }) => (
    <div>
      <div
        data-testid="evaluation-panel"
        data-version={artifactVersion ? String(artifactVersion) : ''}
        data-evaluations={String(evaluations?.length ?? 0)}
        data-query={query ?? ''}
      />
      {onRefine ? (
        <button type="button" onClick={() => onRefine('eval feedback', artifactVersion)}>
          Refine now
        </button>
      ) : null}
    </div>
  ),
}))

vi.mock('./components/ApprovalBanner', () => ({ ApprovalBanner: () => null }))
vi.mock('./components/BrochurePreview', () => ({ BrochurePreview: () => null }))
vi.mock('./components/ConversationHistory', () => ({ ConversationHistory: () => null }))
vi.mock('./components/ImageGallery', () => ({ ImageGallery: () => null }))
vi.mock('./components/InputForm', () => ({ InputForm: () => null }))
vi.mock('./components/LanguageSwitcher', () => ({ LanguageSwitcher: () => <div data-testid="language-switcher" /> }))
vi.mock('./components/MarkdownView', () => ({ MarkdownView: ({ content }: { content: string }) => <div>{content}</div> }))
vi.mock('./components/PdfUpload', () => ({ PdfUpload: () => null }))
vi.mock('./components/PipelineStepper', () => ({ PipelineStepper: () => null }))
vi.mock('./components/PlanVersionTabs', () => ({ PlanVersionTabs: () => null }))
vi.mock('./components/RefineChat', () => ({
  RefineChat: (props: { onSubmit: (message: string) => void; disabled?: boolean }) => {
    mockRefineChatProps(props)
    return (
      <button
        type="button"
        data-testid="refine-chat-trigger"
        onClick={() => props.onSubmit('もっと明るくして')}
        disabled={props.disabled ?? false}
      >
        refine
      </button>
    )
  },
}))
vi.mock('./components/SettingsPanel', () => ({ SettingsPanel: () => null }))
vi.mock('./components/ThemeToggle', () => ({ ThemeToggle: () => <div data-testid="theme-toggle" /> }))
vi.mock('./components/VideoPreview', () => ({
  VideoPreview: (props: { videoUrl?: string; statusMessage?: string; backgroundPending?: boolean }) => {
    mockVideoPreviewProps(props)
    return (
      <div
        data-testid="video-preview"
        data-video-url={props.videoUrl ?? ''}
        data-status-message={props.statusMessage ?? ''}
        data-background-pending={String(props.backgroundPending ?? false)}
      />
    )
  },
}))
vi.mock('./components/VoiceInput', () => ({
  VoiceInput: (props: {
    voiceLiveAvailable?: boolean
    voiceTalkToStartAvailable?: boolean
  }) => {
    mockVoiceInputProps(props)
    return null
  },
}))
vi.mock('./components/WorkflowAccordion', () => ({ WorkflowAccordion: () => null }))
vi.mock('./components/ReviewWorkbench', () => ({
  ReviewWorkbench: ({
    active,
    presenterMode,
    handoffDocument,
    onHandoffConsumed,
    onActiveCaseChange,
    onOpenArchitecture,
  }: {
    active?: boolean
    presenterMode?: boolean
    handoffDocument?: PendingHandoffDocument | null
    onHandoffConsumed?: (handoffId: number) => void
    onActiveCaseChange?: (activeCase: ReviewCase | null) => void
    onOpenArchitecture?: () => void
  }) => (
    <div
      data-testid="review-workbench"
      data-active={String(active)}
      data-presenter-mode={String(presenterMode)}
      data-handoff-id={handoffDocument ? String(handoffDocument.id) : ''}
      data-handoff-title={handoffDocument?.title ?? ''}
      data-handoff-domain={handoffDocument?.domainId ?? ''}
      data-handoff-source={handoffDocument?.sourceLabel ?? ''}
    >
      <pre data-testid="handoff-document">{handoffDocument?.document ?? ''}</pre>
      {handoffDocument ? (
        <button type="button" onClick={() => onHandoffConsumed?.(handoffDocument.id)}>
          mock-consume-handoff
        </button>
      ) : null}
      <button type="button" onClick={() => onActiveCaseChange?.(mockWorkbenchCase)}>
        mock-open-case
      </button>
      <button type="button" onClick={onOpenArchitecture}>
        mock-open-architecture
      </button>
    </div>
  ),
}))
vi.mock('./lib/workbench-client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./lib/workbench-client')>()),
  fetchArchitectureSummary: () => mockFetchArchitectureSummary(),
}))

const mockWorkbenchCase: ReviewCase = {
  case_id: 'case-arch',
  domain_id: 'travel',
  pack_version: '1.0.0',
  revision: 3,
  title: '春の沖縄キャンペーン',
  source_filename: 'plan.docx',
  original_document: '本文',
  revised_document: '',
  custom_regulations: '',
  status: 'reviewed',
  evidence_sources: [
    { source: 'pack_rule', state: 'deterministic', title: '旅行 Pack ルールセット v1.0.0', excerpt: '', used_in_verdict: true },
  ],
  findings: [],
  last_diff: '',
  apply_audit: null,
  storage_backend: 'cosmos',
  has_preserved_source_binary: true,
  source_binary_ext: 'docx',
  created_at: '2026-12-16T00:00:00+00:00',
  updated_at: '2026-12-16T00:00:00+00:00',
}

function buildState(overrides: Record<string, unknown>) {
  return {
    status: 'idle',
    conversationId: null,
    managerApprovalPolling: false,
    backgroundUpdatesPending: false,
    hasManagerApprovalPhase: false,
    agentProgress: null,
    toolEvents: [],
    textContents: [],
    images: [],
    approvalRequest: null,
    metrics: null,
    error: null,
    versions: [],
    currentVersion: 0,
    pendingVersion: null,
    settings: {
      model: 'gpt-5-4-mini',
      temperature: 0.7,
      max_tokens: 2000,
      top_p: 1,
    },
    conversationSettings: {
      workIqEnabled: false,
      workIqSourceScope: ['meeting_notes', 'emails', 'teams_chats', 'documents_notes'],
    },
    draftConversationSettings: {
      workIqEnabled: false,
      workIqSourceScope: ['meeting_notes', 'emails', 'teams_chats', 'documents_notes'],
    },
    workIq: {
      workIqEnabled: false,
      workIqSourceScope: ['meeting_notes', 'emails', 'teams_chats', 'documents_notes'],
      status: 'off',
    },
    userMessages: [],
    ...overrides,
  }
}

describe('App', () => {
  beforeEach(() => {
    mockVoiceInputProps.mockClear()
    mockVideoPreviewProps.mockClear()
    mockRefineChatProps.mockClear()
    mockFetchArchitectureSummary.mockClear()
    // 既定起動は審査ワークベンチのため、制作パイプラインの検証は ?mode=pipeline で明示的に開く
    window.history.replaceState({}, '', '/?mode=pipeline')
  })

  afterEach(() => {
    window.history.replaceState({}, '', '/')
  })

  it('opens the Azure architecture modal from the header in both modes and highlights the live workbench case path', async () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    mockFetchArchitectureSummary.mockResolvedValueOnce({ storage_backend: 'cosmos', default_model: 'arch-test-model' })
    window.history.replaceState({}, '', '/?mode=pipeline&presenter=1')

    render(<App />)
    const dialog = document.querySelector('dialog.arch-modal') as HTMLDialogElement
    const openButton = screen.getByRole('button', { name: 'app.architecture.open' })
    expect(dialog).not.toHaveAttribute('open')
    // 構成サマリはモーダルを開くまで取得しない
    expect(mockFetchArchitectureSummary).not.toHaveBeenCalled()

    fireEvent.click(openButton)
    expect(dialog).toHaveAttribute('open')
    const modal = screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })
    expect(await within(modal).findByText('arch-test-model')).toBeInTheDocument()
    expect(within(modal).queryByText('今回の審査で実際に使った経路')).not.toBeInTheDocument()
    fireEvent.click(within(modal).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))
    expect(dialog).not.toHaveAttribute('open')

    // ワークベンチで案件を開いた状態では、今回の案件の実経路を示す
    fireEvent.click(within(screen.getByRole('navigation', { name: 'mode.nav_label' })).getByRole('button', { name: 'mode.workbench' }))
    fireEvent.click(screen.getByRole('button', { name: 'mock-open-case' }))
    fireEvent.click(screen.getByRole('button', { name: 'app.architecture.open' }))
    expect(dialog).toHaveAttribute('open')
    const liveModal = screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })
    expect(within(liveModal).getByText('今回の審査で実際に使った経路')).toBeInTheDocument()
    expect(within(liveModal).getByText('案件「春の沖縄キャンペーン」 rev.3')).toBeInTheDocument()
    fireEvent.click(within(liveModal).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))

    // 根拠ソース欄（ワークベンチ）からも同じモーダルを開ける
    fireEvent.click(screen.getByRole('button', { name: 'mock-open-architecture' }))
    expect(dialog).toHaveAttribute('open')
    expect(mockFetchArchitectureSummary).toHaveBeenCalledTimes(1)
  })

  it('auto-opens the architecture modal from the ?arch=open query parameter', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    const originalUrl = window.location.href
    window.history.replaceState({}, '', '/?arch=open')
    try {
      render(<App />)
      expect(document.querySelector('dialog.arch-modal')).toHaveAttribute('open')
      expect(screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })).toBeInTheDocument()
      expect(mockFetchArchitectureSummary).toHaveBeenCalledTimes(1)
    } finally {
      window.history.replaceState({}, '', originalUrl)
    }
  })

  it('opens the workbench directly and hides the pipeline mode switcher with ?focus=1', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    const originalUrl = window.location.href
    window.history.replaceState({}, '', '/?focus=1')
    try {
      render(<App />)
      expect(screen.queryByRole('navigation', { name: 'mode.nav_label' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'mode.pipeline' })).not.toBeInTheDocument()
      expect(screen.getByRole('heading', { level: 1, name: 'app.unified_title' })).toBeInTheDocument()
      expect(within(screen.getByRole('main')).getByTestId('review-workbench')).toHaveAttribute('data-active', 'true')
      expect(document.title).toBe('mode.workbench | app.unified_title')
    } finally {
      window.history.replaceState({}, '', originalUrl)
    }
  })

  it('provides a skip link, a single main landmark, aria-current mode navigation, and per-view titles', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    window.history.replaceState({}, '', '/')

    render(<App />)

    expect(screen.getByRole('link', { name: 'a11y.skip_to_main' })).toHaveAttribute('href', '#main-content')
    const main = screen.getByRole('main')
    expect(main).toHaveAttribute('id', 'main-content')
    expect(main).toHaveAttribute('tabindex', '-1')
    // スキップリンクは URL ハッシュ（承認ポータルの token 保持）を書き換えずに main へフォーカスする
    fireEvent.click(screen.getByRole('link', { name: 'a11y.skip_to_main' }))
    expect(main).toHaveFocus()
    expect(window.location.hash).toBe('')

    // 主業務（審査）を先頭に置き、制作（旅行サンプル）は 2 番目
    const nav = screen.getByRole('navigation', { name: 'mode.nav_label' })
    expect(within(nav).getAllByRole('button').map((button) => button.textContent)).toEqual(['mode.workbench', 'mode.pipeline'])
    expect(within(nav).getByRole('button', { name: 'mode.workbench' })).toHaveAttribute('aria-current', 'page')
    expect(document.title).toBe('mode.workbench | app.unified_title')

    fireEvent.click(within(nav).getByRole('button', { name: 'mode.pipeline' }))
    expect(within(nav).getByRole('button', { name: 'mode.pipeline' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('button', { name: 'mode.workbench' })).not.toHaveAttribute('aria-current')
    expect(document.title).toBe('mode.pipeline | app.unified_title')
    // ビューを切り替えても製品名（h1）は変わらない
    expect(screen.getByRole('heading', { level: 1, name: 'app.unified_title' })).toBeInTheDocument()
    expect(within(main).getByTestId('review-workbench')).toHaveAttribute('data-active', 'false')
  })

  it('opens Review Workbench by default with the industry-neutral product title and a clean staff header', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    window.history.replaceState({}, '', '/')

    render(<App />)

    expect(screen.getByRole('heading', { level: 1, name: 'app.unified_title' })).toBeInTheDocument()
    const workbench = within(screen.getByRole('main')).getByTestId('review-workbench')
    expect(workbench).toHaveAttribute('data-active', 'true')
    expect(workbench).toHaveAttribute('data-presenter-mode', 'false')
    expect(document.title).toBe('mode.workbench | app.unified_title')
    expect(document.title).not.toContain('Travel Marketing AI')
    expect(screen.getByRole('button', { name: 'app.presenter.toggle' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('button', { name: 'app.architecture.open' })).not.toBeInTheDocument()
    // 言語・テーマは表示設定パネルを開くまで並べない
    expect(screen.queryByTestId('language-switcher')).not.toBeInTheDocument()
    expect(screen.queryByTestId('theme-toggle')).not.toBeInTheDocument()
  })

  it('reveals presenter-only controls when the Sales & Admin toggle is switched on', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    window.history.replaceState({}, '', '/')

    render(<App />)

    const toggle = screen.getByRole('button', { name: 'app.presenter.toggle' })
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'app.architecture.open' })).toBeInTheDocument()
    expect(screen.getByTestId('review-workbench')).toHaveAttribute('data-presenter-mode', 'true')

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('button', { name: 'app.architecture.open' })).not.toBeInTheDocument()
  })

  it('starts in presenter mode from the ?demo=1 query parameter', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({}),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    window.history.replaceState({}, '', '/?demo=1')

    render(<App />)

    expect(screen.getByRole('button', { name: 'app.presenter.toggle' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'app.architecture.open' })).toBeInTheDocument()
  })

  it('keeps language and theme in a display settings disclosure that closes on Escape and outside click', () => {
    const reset = vi.fn()
    mockUseSSE.mockReturnValue({
      state: buildState({ status: 'completed' }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset,
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    const trigger = screen.getByRole('button', { name: 'app.display_settings' })
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(trigger)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    const panel = screen.getByRole('group', { name: 'app.display_settings' })
    expect(within(panel).getByTestId('language-switcher')).toBeInTheDocument()
    expect(within(panel).getByTestId('theme-toggle')).toBeInTheDocument()

    // パネル内の Esc は閉じるだけで、完了後の Esc リセットへは伝播させない
    fireEvent.keyDown(trigger, { key: 'Escape' })
    expect(screen.queryByRole('group', { name: 'app.display_settings' })).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(reset).not.toHaveBeenCalled()

    fireEvent.click(trigger)
    fireEvent.pointerDown(screen.getByRole('main'))
    expect(screen.queryByRole('group', { name: 'app.display_settings' })).not.toBeInTheDocument()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('hands the drafted plan off to the formal Review Workbench in one click', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-handoff',
        textContents: [
          { agent: 'marketing-plan-agent', content: '# **春の沖縄** キャンペーン\n\n## 概要\n家族向けの 3 泊 4 日プラン' },
        ],
        versions: [
          {
            textContents: [
              { agent: 'marketing-plan-agent', content: '# **春の沖縄** キャンペーン\n\n## 概要\n家族向けの 3 泊 4 日プラン' },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        userMessages: ['沖縄の春プランを企画して'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.queryByTestId('review-workbench')).not.toBeInTheDocument()
    fireEvent.click(within(screen.getByTestId('tab-plan')).getByRole('button', { name: 'pipeline.handoff.button' }))

    const workbench = screen.getByTestId('review-workbench')
    expect(workbench).toHaveAttribute('data-active', 'true')
    expect(within(screen.getByRole('navigation', { name: 'mode.nav_label' })).getByRole('button', { name: 'mode.workbench' }))
      .toHaveAttribute('aria-current', 'page')
    expect(workbench).toHaveAttribute('data-handoff-id', '1')
    expect(workbench).toHaveAttribute('data-handoff-title', '春の沖縄 キャンペーン')
    expect(workbench).toHaveAttribute('data-handoff-domain', 'travel')
    expect(workbench).toHaveAttribute('data-handoff-source', 'pipeline.handoff.source_plan')
    expect(screen.getByTestId('handoff-document').textContent).toBe('# **春の沖縄** キャンペーン\n\n## 概要\n家族向けの 3 泊 4 日プラン')

    // ワークベンチが取り込んだら引き渡しペイロードを解放する
    fireEvent.click(screen.getByRole('button', { name: 'mock-consume-handoff' }))
    expect(workbench).toHaveAttribute('data-handoff-id', '')
  })

  it('hands brochure copy off to Review Workbench as clean readable text', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-brochure-handoff',
        textContents: [
          { agent: 'marketing-plan-agent', content: '# Plan v1' },
          {
            agent: 'brochure-gen-agent',
            content_type: 'html',
            content: '<html><head><title>Doc</title><style>.x{color:red}</style></head><body><h1>沖縄ブローシャ</h1><p>海と<br>空の  旅</p><ul><li>特典A</li><li>特典B</li></ul><script>alert(1)</script></body></html>',
          },
        ],
        versions: [
          {
            textContents: [{ agent: 'marketing-plan-agent', content: '# Plan v1' }],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        userMessages: ['沖縄'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    fireEvent.click(within(screen.getByTestId('tab-brochure')).getByRole('button', { name: 'pipeline.handoff.brochure_button' }))

    const workbench = screen.getByTestId('review-workbench')
    expect(workbench).toHaveAttribute('data-active', 'true')
    expect(workbench).toHaveAttribute('data-handoff-title', '沖縄ブローシャ')
    expect(workbench).toHaveAttribute('data-handoff-source', 'pipeline.handoff.source_brochure')
    expect(screen.getByTestId('handoff-document').textContent).toBe('沖縄ブローシャ\n海と\n空の 旅\n- 特典A\n- 特典B')
  })

  function mockCompletedPipelineWithBrochure(brochureHtml: string, reset = vi.fn()) {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-brochure-edge',
        textContents: [
          { agent: 'marketing-plan-agent', content: '# 春の沖縄 キャンペーン\n\n家族向けプラン' },
          { agent: 'brochure-gen-agent', content_type: 'html', content: brochureHtml },
        ],
        versions: [
          {
            textContents: [{ agent: 'marketing-plan-agent', content: '# 春の沖縄 キャンペーン\n\n家族向けプラン' }],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        userMessages: ['沖縄'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset,
      startNewConversation: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
  }

  it('keeps brochure table cells separated and SVG text, and flags visuals as text-only in the handoff label', () => {
    mockCompletedPipelineWithBrochure(
      '<html><body><h1>春の沖縄</h1><svg viewBox="0 0 10 10"><rect width="10" height="10"/><text x="0" y="5">今だけ</text></svg>'
        + '<table><tr><th>泊数</th><th>割引</th></tr><tr><td>1</td><td>20% OFF</td></tr></table><img src="hero.png" alt="海"></body></html>',
    )

    render(<App />)

    fireEvent.click(within(screen.getByTestId('tab-brochure')).getByRole('button', { name: 'pipeline.handoff.brochure_button' }))

    const handoffText = screen.getByTestId('handoff-document').textContent
    expect(handoffText).toBe('春の沖縄\n\n今だけ\n\n泊数 | 割引\n1 | 20% OFF')
    expect(handoffText).not.toContain('120% OFF')
    expect(screen.getByTestId('review-workbench')).toHaveAttribute('data-handoff-source', 'pipeline.handoff.source_brochure_visual')
  })

  it('warns visibly instead of handing off an image-only brochure with no extractable text', () => {
    mockCompletedPipelineWithBrochure(
      '<html><head><title></title></head><body><img src="hero.png" alt="海"><svg><rect width="10" height="10"/></svg><table><tr><td><img src="a.png"></td><td><img src="b.png"></td></tr></table><ul><li><img src="c.png"></li></ul></body></html>',
    )

    render(<App />)

    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    fireEvent.click(within(screen.getByTestId('tab-brochure')).getByRole('button', { name: 'pipeline.handoff.brochure_button' }))

    expect(within(screen.getByTestId('tab-brochure')).getByRole('alert')).toHaveTextContent('pipeline.handoff.brochure_empty')
    expect(screen.queryByTestId('review-workbench')).not.toBeInTheDocument()
    expect(within(screen.getByRole('navigation', { name: 'mode.nav_label' })).getByRole('button', { name: 'mode.pipeline' }))
      .toHaveAttribute('aria-current', 'page')
  })

  it('ignores further handoff clicks until the pending handoff is consumed', () => {
    mockCompletedPipelineWithBrochure('<html><body><h1>沖縄ブローシャ</h1><p>海の旅</p></body></html>')

    render(<App />)

    fireEvent.click(within(screen.getByTestId('tab-plan')).getByRole('button', { name: 'pipeline.handoff.button' }))
    const workbench = screen.getByTestId('review-workbench')
    expect(workbench).toHaveAttribute('data-handoff-id', '1')

    // 審査完了前に制作画面へ戻っても、両方の送信ボタンは送信中のまま押せない
    const nav = screen.getByRole('navigation', { name: 'mode.nav_label' })
    fireEvent.click(within(nav).getByRole('button', { name: 'mode.pipeline' }))
    const pendingPlanButton = within(screen.getByTestId('tab-plan')).getByRole('button', { name: 'pipeline.handoff.pending' })
    const pendingBrochureButton = within(screen.getByTestId('tab-brochure')).getByRole('button', { name: 'pipeline.handoff.pending' })
    expect(pendingPlanButton).toBeDisabled()
    expect(pendingBrochureButton).toBeDisabled()
    fireEvent.click(pendingPlanButton)
    fireEvent.click(pendingBrochureButton)
    expect(workbench).toHaveAttribute('data-handoff-id', '1')
    expect(workbench).toHaveAttribute('data-handoff-title', '春の沖縄 キャンペーン')
    expect(within(nav).getByRole('button', { name: 'mode.pipeline' })).toHaveAttribute('aria-current', 'page')

    fireEvent.click(screen.getByRole('button', { name: 'mock-consume-handoff' }))
    expect(workbench).toHaveAttribute('data-handoff-id', '')
    fireEvent.click(within(screen.getByTestId('tab-brochure')).getByRole('button', { name: 'pipeline.handoff.brochure_button' }))
    expect(workbench).toHaveAttribute('data-handoff-id', '2')
    expect(workbench).toHaveAttribute('data-handoff-source', 'pipeline.handoff.source_brochure')
  })

  it('resets a completed pipeline on Escape only in Create mode when nothing else handled the key', () => {
    const reset = vi.fn()
    mockCompletedPipelineWithBrochure('<html><body><p>本文</p></body></html>', reset)
    window.history.replaceState({}, '', '/')

    render(<App />)

    // 審査ワークベンチ表示中の Esc は、裏の制作会話を消さない
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(reset).not.toHaveBeenCalled()

    fireEvent.click(within(screen.getByRole('navigation', { name: 'mode.nav_label' })).getByRole('button', { name: 'mode.pipeline' }))

    // 他の要素が Esc を処理済み（defaultPrevented）の場合もリセットしない
    const preventEscape = (event: KeyboardEvent) => event.preventDefault()
    window.addEventListener('keydown', preventEscape, { capture: true })
    fireEvent.keyDown(document.body, { key: 'Escape' })
    window.removeEventListener('keydown', preventEscape, { capture: true })
    expect(reset).not.toHaveBeenCalled()

    // 表示設定を開いている間もリセットしない
    const trigger = screen.getByRole('button', { name: 'app.display_settings' })
    fireEvent.click(trigger)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(reset).not.toHaveBeenCalled()
    fireEvent.click(trigger)

    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(reset).toHaveBeenCalledTimes(1)
  })

  it('closes display settings when focus leaves the disclosure', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({ status: 'idle' }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    const trigger = screen.getByRole('button', { name: 'app.display_settings' })
    fireEvent.click(trigger)
    const panel = screen.getByRole('group', { name: 'app.display_settings' })

    // パネル内へのフォーカス移動では閉じない
    fireEvent.blur(trigger, { relatedTarget: within(panel).getByTestId('theme-toggle') })
    expect(screen.getByRole('group', { name: 'app.display_settings' })).toBeInTheDocument()

    fireEvent.blur(trigger, { relatedTarget: screen.getByRole('button', { name: 'app.presenter.toggle' }) })
    expect(screen.queryByRole('group', { name: 'app.display_settings' })).not.toBeInTheDocument()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('keeps the live pending version selected while a newer version is generating', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'running',
        conversationId: 'conv-1',
        agentProgress: {
          agent: 'marketing-plan-agent',
          status: 'running',
          step: 2,
          total_steps: 5,
        },
        backgroundUpdatesPending: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v1',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [
              {
                version: 1,
                round: 1,
                createdAt: '2026-04-03T00:00:00Z',
                result: {
                  builtin: {
                    relevance: { score: 4, reason: 'good' },
                  },
                },
              },
            ],
          },
        ],
        currentVersion: 1,
        pendingVersion: {
          version: 2,
          textOffset: 1,
          imageOffset: 0,
          toolEventOffset: 0,
        },
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを改善して'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.queryByTestId('evaluation-panel')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'v1' }))

    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-version', '1')
    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-evaluations', '1')

    fireEvent.click(screen.getByRole('button', { name: 'pending-2' }))

    expect(screen.queryByTestId('evaluation-panel')).toBeNull()
  })

  it('keeps committed version videos visible while a newer pending version is generating', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'running',
        conversationId: 'conv-video-versions',
        agentProgress: {
          agent: 'brochure-gen-agent',
          status: 'running',
          step: 4,
          total_steps: 5,
        },
        textContents: [
          { agent: 'marketing-plan-agent', content: '# Plan v1' },
          { agent: 'video-gen-agent', content_type: 'video', content: 'https://example.com/v1.mp4' },
          { agent: 'marketing-plan-agent', content: '# Plan v2' },
          { agent: 'video-gen-agent', content_type: 'video', content: 'https://example.com/v2.mp4' },
          { agent: 'marketing-plan-agent', content: '# Plan v3 draft' },
        ],
        versions: [
          {
            textContents: [
              { agent: 'marketing-plan-agent', content: '# Plan v1' },
              { agent: 'video-gen-agent', content_type: 'video', content: 'https://example.com/v1.mp4' },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
          {
            textContents: [
              { agent: 'marketing-plan-agent', content: '# Plan v1' },
              { agent: 'video-gen-agent', content_type: 'video', content: 'https://example.com/v1.mp4' },
              { agent: 'marketing-plan-agent', content: '# Plan v2' },
              { agent: 'video-gen-agent', content_type: 'video', content: 'https://example.com/v2.mp4' },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 2,
        pendingVersion: {
          version: 3,
          textOffset: 4,
          imageOffset: 0,
          toolEventOffset: 0,
        },
        userMessages: ['初回', '改善', 'さらに改善'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.getByTestId('video-preview')).toHaveAttribute('data-video-url', '')

    fireEvent.click(screen.getByRole('button', { name: 'v1' }))

    expect(screen.getByTestId('video-preview')).toHaveAttribute('data-video-url', 'https://example.com/v1.mp4')

    fireEvent.click(screen.getByRole('button', { name: 'v2' }))

    expect(screen.getByTestId('video-preview')).toHaveAttribute('data-video-url', 'https://example.com/v2.mp4')
  })

  it('does not show the latest video background-pending placeholder on an older selected version', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-video-pending-scope',
        backgroundUpdatesPending: true,
        textContents: [
          { agent: 'marketing-plan-agent', content: '# Plan v1' },
        ],
        versions: [
          {
            textContents: [
              { agent: 'marketing-plan-agent', content: '# Plan v1' },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
          {
            textContents: [
              { agent: 'marketing-plan-agent', content: '# Plan v1' },
              { agent: 'marketing-plan-agent', content: '# Plan v2' },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        userMessages: ['初回', '改善'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      updateConversationSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.getByTestId('video-preview')).toHaveAttribute('data-background-pending', 'false')
  })

  it('keeps the latest committed evaluation visible after generation completes', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-1',
        agentProgress: {
          agent: 'video-gen-agent',
          status: 'completed',
          step: 5,
          total_steps: 5,
        },
        backgroundUpdatesPending: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v1',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [
              {
                version: 1,
                round: 1,
                createdAt: '2026-04-03T00:00:00Z',
                result: {
                  builtin: {
                    relevance: { score: 4, reason: 'good' },
                  },
                },
              },
            ],
          },
        ],
        currentVersion: 1,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを改善して'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-version', '1')
    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-evaluations', '1')
  })

  it('shows the in-flight plan during second manager approval by default', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'approval',
        conversationId: 'conv-manager-2',
        agentProgress: {
          agent: 'approval',
          status: 'running',
          step: 3,
          total_steps: 5,
        },
        managerApprovalPolling: true,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: true,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v1',
          },
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v2',
          },
        ],
        images: [],
        approvalRequest: {
          prompt: '上司承認を待っています',
          conversation_id: 'conv-manager-2',
          plan_markdown: '# Plan v2',
          approval_scope: 'manager',
          manager_email: 'manager@example.com',
        },
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [
              {
                version: 1,
                round: 1,
                createdAt: '2026-04-03T00:00:00Z',
                result: {
                  builtin: {
                    relevance: { score: 4, reason: 'good' },
                  },
                },
              },
            ],
          },
        ],
        currentVersion: 1,
        pendingVersion: {
          version: 2,
          textOffset: 1,
          imageOffset: 0,
          toolEventOffset: 0,
        },
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを改善して'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(screen.queryByTestId('evaluation-panel')).toBeNull()
    expect(screen.getAllByText('# Plan v2').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: 'v1' }))

    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-version', '1')
    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute('data-evaluations', '1')
  })

  it('keeps pipeline pane headers free of tutorial hint chips and hides evaluation tools for daily staff', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-hints',
        agentProgress: null,
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v1',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを改善して'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    for (const key of [
      'panel.workflow.subtitle',
      'panel.workflow.hint.progress',
      'panel.workflow.hint.approval',
      'panel.workflow.hint.rounds',
      'panel.preview.subtitle',
      'panel.preview.hint.version',
      'panel.preview.hint.plan',
      'panel.preview.hint.assets',
    ]) {
      expect(screen.queryByText(key)).not.toBeInTheDocument()
    }
    // 評価記録がなく商談・管理モードでもなければ、評価タブと JSON 一括出力は出さない
    expect(screen.queryByTestId('tab-evaluation')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'export.bundle' })).not.toBeInTheDocument()
  })

  it('passes voice capability gates to the Talk to start control', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'idle',
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      updateConversationSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    expect(mockVoiceInputProps).toHaveBeenCalledWith(expect.objectContaining({
      voiceLiveAvailable: false,
      voiceTalkToStartAvailable: true,
    }))
  })

  it('passes version-scoped user intent to the evaluation panel', () => {
    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-query-history',
        agentProgress: null,
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v2',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v2',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 2,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: [
          '北海道プランを改善して',
          '価格を強く出しすぎないで',
          '価格訴求を控えて高級感を強めて',
        ],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })
    window.history.replaceState({}, '', '/?mode=pipeline&presenter=1')

    render(<App />)

    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute(
      'data-query',
      '北海道プランを改善して\n\n価格を強く出しすぎないで',
    )
    // 商談・管理モードでは評価記録がなくても評価タブと JSON 一括出力を出す
    expect(screen.getByRole('button', { name: 'export.bundle' })).toBeInTheDocument()
  })

  it('sends evaluation refinements with explicit refine context', () => {
    const sendMessage = vi.fn()

    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-refine-context',
        agentProgress: null,
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v2',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v2',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [
              {
                version: 2,
                round: 1,
                createdAt: '2026-04-03T00:00:00Z',
                result: {
                  builtin: {
                    relevance: { score: 4, reason: 'good' },
                  },
                },
              },
            ],
          },
        ],
        currentVersion: 2,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを改善して', '価格を強く出しすぎないで'],
      }),
      sendMessage,
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Refine now' }))

    expect(sendMessage).toHaveBeenCalledWith('eval feedback', {
      conversationId: 'conv-refine-context',
      refineContext: {
        source: 'evaluation',
        artifactVersion: 2,
      },
    })
  })

  it('sends post-completion refinements with explicit post_completion refine context', () => {
    /*
     * Bug fix 2026-05-05: completed 状態の RefineChat が refineContext なしで送信
     * していたため、backend で `is_eval_feedback=False` 経路に流れて余分な `done` が
     * 発行され v3/v5 の重複 round が発生していた。frontend が必ず
     * `source: 'post_completion'` を付けて backend が eval branch に入ることを保証する。
     */
    const sendMessage = vi.fn()

    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-post-completion',
        agentProgress: null,
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v2',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [{ agent: 'marketing-plan-agent', content: '# Plan v1' }],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
          {
            textContents: [{ agent: 'marketing-plan-agent', content: '# Plan v2' }],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 2,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['北海道プランを企画して'],
      }),
      sendMessage,
      approve: vi.fn(),
      reset: vi.fn(),
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    // RefineChat mock の trigger button をクリックして onSubmit('もっと明るくして') を呼ぶ
    fireEvent.click(screen.getByTestId('refine-chat-trigger'))

    expect(sendMessage).toHaveBeenCalledWith('もっと明るくして', {
      conversationId: 'conv-post-completion',
      refineContext: {
        source: 'post_completion',
        artifactVersion: 2,
      },
    })
  })

  it('starts a new conversation without requiring a page reload', () => {
    const startNewConversation = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm')

    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'completed',
        conversationId: 'conv-new-session',
        agentProgress: null,
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan v1',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan v1',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['別の企画を始めたい'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation,
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'New conversation' }))

    expect(confirmSpy).not.toHaveBeenCalled()
    expect(startNewConversation).toHaveBeenCalledTimes(1)

    confirmSpy.mockRestore()
  })

  it('asks for confirmation before replacing an unfinished conversation', () => {
    const startNewConversation = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm')
      .mockReturnValueOnce(false)
      .mockReturnValueOnce(true)

    mockUseSSE.mockReturnValue({
      state: buildState({
        status: 'running',
        conversationId: 'conv-in-progress',
        agentProgress: {
          agent: 'marketing-plan-agent',
          status: 'running',
          step: 2,
          total_steps: 5,
        },
        managerApprovalPolling: false,
        backgroundUpdatesPending: false,
        hasManagerApprovalPhase: false,
        toolEvents: [],
        textContents: [
          {
            agent: 'marketing-plan-agent',
            content: '# Plan draft',
          },
        ],
        images: [],
        approvalRequest: null,
        metrics: null,
        error: null,
        versions: [
          {
            textContents: [
              {
                agent: 'marketing-plan-agent',
                content: '# Plan draft',
              },
            ],
            images: [],
            toolEvents: [],
            metrics: null,
            evaluations: [],
          },
        ],
        currentVersion: 1,
        pendingVersion: null,
        settings: {
          model: 'gpt-5-4-mini',
          temperature: 0.7,
          max_tokens: 2000,
          top_p: 1,
        },
        userMessages: ['まだ実行中'],
      }),
      sendMessage: vi.fn(),
      approve: vi.fn(),
      reset: vi.fn(),
      startNewConversation,
      restoreVersion: vi.fn(),
      updateSettings: vi.fn(),
      restoreConversation: vi.fn(),
      saveEvaluation: vi.fn(),
    })

    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    expect(confirmSpy).toHaveBeenCalledWith('Confirm new conversation')
    expect(startNewConversation).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    expect(startNewConversation).toHaveBeenCalledTimes(1)

    confirmSpy.mockRestore()
  })
})
