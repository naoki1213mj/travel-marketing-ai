import { fireEvent, render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import type { ReviewCase } from './lib/workbench-client'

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
        'panel.workflow.subtitle': 'Workflow subtitle',
        'panel.workflow.hint.progress': 'Progress hint',
        'panel.workflow.hint.approval': 'Approval hint',
        'panel.workflow.hint.rounds': 'Rounds hint',
        'panel.composer': 'Composer',
        'panel.composer.subtitle': 'Composer subtitle',
        'action.new_conversation': 'New conversation',
        'action.new_conversation.confirm': 'Confirm new conversation',
        'panel.preview': 'Preview',
        'panel.preview.subtitle': 'Preview subtitle',
        'panel.preview.hint.version': 'Version hint',
        'panel.preview.hint.plan': 'Plan hint',
        'panel.preview.hint.assets': 'Assets hint',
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
      {tabs.map((tab) => (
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
vi.mock('./components/LanguageSwitcher', () => ({ LanguageSwitcher: () => null }))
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
vi.mock('./components/ThemeToggle', () => ({ ThemeToggle: () => null }))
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
    onActiveCaseChange,
    onOpenArchitecture,
  }: {
    active?: boolean
    onActiveCaseChange?: (activeCase: ReviewCase | null) => void
    onOpenArchitecture?: () => void
  }) => (
    <div data-testid="review-workbench" data-active={String(active)}>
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
      expect(screen.getByRole('heading', { level: 1, name: 'app.workbench_title' })).toBeInTheDocument()
      expect(within(screen.getByRole('main')).getByTestId('review-workbench')).toHaveAttribute('data-active', 'true')
      expect(document.title).toBe('mode.workbench | Travel Marketing AI')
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

    render(<App />)

    expect(screen.getByRole('link', { name: 'a11y.skip_to_main' })).toHaveAttribute('href', '#main-content')
    const main = screen.getByRole('main')
    expect(main).toHaveAttribute('id', 'main-content')
    expect(main).toHaveAttribute('tabindex', '-1')
    // スキップリンクは URL ハッシュ（承認ポータルの token 保持）を書き換えずに main へフォーカスする
    fireEvent.click(screen.getByRole('link', { name: 'a11y.skip_to_main' }))
    expect(main).toHaveFocus()
    expect(window.location.hash).toBe('')

    const nav = screen.getByRole('navigation', { name: 'mode.nav_label' })
    expect(within(nav).getByRole('button', { name: 'mode.pipeline' })).toHaveAttribute('aria-current', 'page')
    expect(document.title).toBe('mode.pipeline | Travel Marketing AI')

    fireEvent.click(within(nav).getByRole('button', { name: 'mode.workbench' }))
    expect(within(nav).getByRole('button', { name: 'mode.workbench' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('button', { name: 'mode.pipeline' })).not.toHaveAttribute('aria-current')
    expect(document.title).toBe('mode.workbench | Travel Marketing AI')
    expect(within(main).getByTestId('review-workbench')).toHaveAttribute('data-active', 'true')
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

  it('renders explicit workflow and preview header hints', () => {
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

    expect(screen.getByText('Progress hint')).toBeInTheDocument()
    expect(screen.getByText('Approval hint')).toBeInTheDocument()
    expect(screen.getByText('Rounds hint')).toBeInTheDocument()
    expect(screen.getByText('Version hint')).toBeInTheDocument()
    expect(screen.getByText('Plan hint')).toBeInTheDocument()
    expect(screen.getByText('Assets hint')).toBeInTheDocument()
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

    render(<App />)

    expect(screen.getByTestId('evaluation-panel')).toHaveAttribute(
      'data-query',
      '北海道プランを改善して\n\n価格を強く出しすぎないで',
    )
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
