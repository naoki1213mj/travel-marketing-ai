import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import type { ReviewCase } from './lib/workbench-client'

const mockUseSSE = vi.fn()
const mockVoiceInputProps = vi.fn()
const mockVideoPreviewProps = vi.fn()
const mockRefineChatProps = vi.fn()
const mockFetchArchitectureSummary = vi.fn(async (): Promise<Record<string, unknown> | null> => null)
// B2: 保留中の Work IQ 要求の自動再開を検証するときだけ、本物の useSSE と送信関数の spy を使う
const realSSE = vi.hoisted(() => ({
  enabled: false,
  connectSSE: vi.fn(async () => 'started' as const),
  sendApproval: vi.fn(async () => 'started' as const),
}))

vi.mock('./hooks/useSSE', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./hooks/useSSE')>()
  return {
    useSSE: () => (realSSE.enabled ? actual.useSSE() : mockUseSSE()),
  }
})

vi.mock('./lib/sse-client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./lib/sse-client')>()),
  connectSSE: realSSE.connectSSE,
  sendApproval: realSSE.sendApproval,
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
vi.mock('./components/SettingsPanel', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./components/SettingsPanel')>()),
  SettingsPanel: () => null,
}))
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
    presenterMode,
    onActiveCaseChange,
    onOpenArchitecture,
  }: {
    presenterMode?: boolean
    onActiveCaseChange?: (activeCase: ReviewCase | null) => void
    onOpenArchitecture?: () => void
  }) => (
    <div data-testid="review-workbench" data-presenter-mode={String(presenterMode)}>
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
const mockWorkbenchReviewPortalProps = vi.fn()
vi.mock('./components/WorkbenchReviewPortal', () => ({
  WorkbenchReviewPortal: (props: { caseId: string; reviewerToken: string }) => {
    mockWorkbenchReviewPortalProps(props)
    // 承認 token は DOM に出さない（実装と同じく props でだけ受け渡す）
    return <div data-testid="workbench-review-portal" data-case-id={props.caseId} />
  },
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

// MSAL リダイレクト前に旅行ショーケースが sessionStorage へ退避する Work IQ 要求（useSSE と同じ形式）
const PENDING_WORKIQ_CONVERSATION_SETTINGS = { workIqEnabled: true, workIqSourceScope: ['emails'] }
const PENDING_WORKIQ_REQUESTS: Record<string, Record<string, unknown>> = {
  workIqPendingChatRequest: {
    message: '沖縄の家族旅行を企画して',
    settings: {},
    conversationSettings: PENDING_WORKIQ_CONVERSATION_SETTINGS,
  },
  workIqPendingApprovalRequest: {
    threadId: 'conv-pending-沖縄',
    response: 'approve',
    settings: {},
    conversationSettings: PENDING_WORKIQ_CONVERSATION_SETTINGS,
  },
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
    mockUseSSE.mockClear()
    mockVoiceInputProps.mockClear()
    mockVideoPreviewProps.mockClear()
    mockRefineChatProps.mockClear()
    mockFetchArchitectureSummary.mockClear()
    mockWorkbenchReviewPortalProps.mockClear()
    realSSE.connectSSE.mockClear()
    realSSE.sendApproval.mockClear()
    // 既定起動は審査ワークベンチのため、旅行 4IQ ショーケースの検証は ?mode=pipeline（旧エイリアス）で明示的に開く
    window.history.replaceState({}, '', '/?mode=pipeline')
  })

  afterEach(() => {
    realSSE.enabled = false
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/')
  })

  it('opens the Azure architecture modal from the standalone 4IQ showcase header', async () => {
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
    window.history.replaceState({}, '', '/?mode=showcase')

    render(<App />)
    const dialog = document.querySelector('dialog.arch-modal') as HTMLDialogElement
    expect(dialog).not.toHaveAttribute('open')
    // 構成サマリはモーダルを開くまで取得しない
    expect(mockFetchArchitectureSummary).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'app.architecture.open' }))
    expect(dialog).toHaveAttribute('open')
    const modal = screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })
    expect(await within(modal).findByText('arch-test-model')).toBeInTheDocument()
    expect(within(modal).queryByText('今回の審査で実際に使った経路')).not.toBeInTheDocument()
    fireEvent.click(within(modal).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))
    expect(dialog).not.toHaveAttribute('open')
  })

  it('highlights the live workbench case path from the admin header and the evidence panel', async () => {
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
    window.history.replaceState({}, '', '/?admin=1')

    render(<App />)
    const dialog = document.querySelector('dialog.arch-modal') as HTMLDialogElement

    // ワークベンチで案件を開いた状態では、今回の案件の実経路を示す
    fireEvent.click(screen.getByRole('button', { name: 'mock-open-case' }))
    fireEvent.click(screen.getByRole('button', { name: 'app.architecture.open' }))
    expect(dialog).toHaveAttribute('open')
    const liveModal = screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })
    expect(await within(liveModal).findByText('arch-test-model')).toBeInTheDocument()
    expect(within(liveModal).getByText('今回の審査で実際に使った経路')).toBeInTheDocument()
    expect(within(liveModal).getByText('案件「春の沖縄キャンペーン」 rev.3')).toBeInTheDocument()
    fireEvent.click(within(liveModal).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))

    // 根拠ソース欄（ワークベンチ）からも同じモーダルを開ける
    fireEvent.click(screen.getByRole('button', { name: 'mock-open-architecture' }))
    expect(dialog).toHaveAttribute('open')
    expect(mockFetchArchitectureSummary).toHaveBeenCalledTimes(1)
  })

  it.each(['/?admin=1&arch=open', '/?mode=showcase&arch=open'])(
    'auto-opens the architecture modal from the ?arch=open query parameter at %s',
    (url) => {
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
      window.history.replaceState({}, '', url)

      render(<App />)
      expect(document.querySelector('dialog.arch-modal')).toHaveAttribute('open')
      expect(screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })).toBeInTheDocument()
      expect(mockFetchArchitectureSummary).toHaveBeenCalledTimes(1)
    },
  )

  it.each(['/?arch=open', '/?domain=real_estate&arch=open', '/?admin=0&arch=open'])(
    'ignores ?arch=open on the daily review workbench at %s',
    (url) => {
      window.history.replaceState({}, '', url)

      render(<App />)

      expect(screen.getByTestId('review-workbench')).toHaveAttribute('data-presenter-mode', 'false')
      expect(document.querySelector('dialog.arch-modal')).not.toHaveAttribute('open')
      expect(screen.queryByRole('dialog', { name: 'Azure 構成と処理の流れ' })).not.toBeInTheDocument()
      expect(mockFetchArchitectureSummary).not.toHaveBeenCalled()
    },
  )

  it('strips admin and arch queries on admin exit, keeps domain and hash, and moves focus to a surviving control', () => {
    window.history.replaceState({}, '', '/?domain=real_estate&admin=1&arch=open#evidence')

    render(<App />)
    const dialog = document.querySelector('dialog.arch-modal') as HTMLDialogElement
    expect(dialog).toHaveAttribute('open')
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Azure 構成と処理の流れ' })).getByRole('button', { name: 'アーキテクチャ図を閉じる' }))
    expect(dialog).not.toHaveAttribute('open')

    const exit = screen.getByRole('button', { name: 'app.admin.exit' })
    exit.focus()
    fireEvent.click(exit)

    expect(screen.getByTestId('review-workbench')).toHaveAttribute('data-presenter-mode', 'false')
    expect(screen.queryByRole('button', { name: 'app.admin.exit' })).not.toBeInTheDocument()
    expect(window.location.search).toBe('?domain=real_estate')
    expect(window.location.hash).toBe('#evidence')
    // 押したボタンが消えてもフォーカスを body へ落とさず、残る表示設定ボタンへ移す
    expect(document.activeElement).not.toBe(document.body)
    expect(screen.getByRole('button', { name: 'app.display_settings' })).toHaveFocus()
    expect(dialog).not.toHaveAttribute('open')
  })

  it.each(['workIqPendingChatRequest', 'workIqPendingApprovalRequest'])(
    'never resumes a pending Travel %s from sessionStorage on the daily review workbench',
    async (storageKey) => {
      realSSE.enabled = true
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
        new Response(JSON.stringify({ status: 'awaiting_approval', input: '沖縄', messages: [] }), { status: 200 }),
      )
      window.sessionStorage.setItem(storageKey, JSON.stringify(PENDING_WORKIQ_REQUESTS[storageKey]))
      window.history.replaceState({}, '', '/')

      try {
        render(<App />)
        expect(screen.getByTestId('review-workbench')).toBeInTheDocument()
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 20))
        })

        // 日常の審査ワークベンチでは旅行ショーケースの SSE hook 自体をマウントしない
        expect(realSSE.connectSSE).not.toHaveBeenCalled()
        expect(realSSE.sendApproval).not.toHaveBeenCalled()
        expect(fetchSpy).not.toHaveBeenCalled()
        // 保留中の要求はショーケースを開いたときに再開できるよう残しておく
        expect(window.sessionStorage.getItem(storageKey)).toContain('沖縄')
      } finally {
        fetchSpy.mockRestore()
      }
    },
  )

  it('resumes a pending Travel Work IQ chat request only inside the standalone showcase', async () => {
    realSSE.enabled = true
    window.sessionStorage.setItem(
      'workIqPendingChatRequest',
      JSON.stringify(PENDING_WORKIQ_REQUESTS.workIqPendingChatRequest),
    )
    window.history.replaceState({}, '', '/?mode=showcase')

    render(<App />)

    await waitFor(() => expect(realSSE.connectSSE).toHaveBeenCalledTimes(1))
    expect(realSSE.connectSSE.mock.calls[0]?.[0]).toBe('沖縄の家族旅行を企画して')
    expect(realSSE.sendApproval).not.toHaveBeenCalled()
  })

  it.each(['/', '/?focus=1', '/?domain=legal_regulatory', '/?mode=workbench', '/?admin=0'])(
    'renders only the clean Review Workbench at %s (no showcase tab, no admin toggle, no architecture button)',
    (url) => {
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
      window.history.replaceState({}, '', url)

      render(<App />)

      expect(screen.getByRole('heading', { level: 1, name: 'app.unified_title' })).toBeInTheDocument()
      expect(within(screen.getByRole('main')).getByTestId('review-workbench')).toHaveAttribute('data-presenter-mode', 'false')
      // 旅行ショーケースの SSE hook は日常の審査画面でマウントしない
      expect(mockUseSSE).not.toHaveBeenCalled()
      expect(document.title).toBe('app.unified_title')
      expect(document.title).not.toContain('Travel Marketing AI')
      // 旅行ショーケースの切替タブ・制作 UI・管理用ボタンは日常の審査画面に一切出さない
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
      expect(screen.queryByText('Workflow')).not.toBeInTheDocument()
      expect(screen.queryByTestId('tab-plan')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'app.presenter.toggle' })).not.toBeInTheDocument()
      expect(screen.queryByText('app.admin.badge')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'app.admin.exit' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'app.architecture.open' })).not.toBeInTheDocument()
      // 言語・テーマは表示設定パネルを開くまで並べない
      expect(screen.queryByTestId('language-switcher')).not.toBeInTheDocument()
      expect(screen.queryByTestId('theme-toggle')).not.toBeInTheDocument()
    },
  )

  it.each(['/?mode=showcase', '/?mode=pipeline', '/?mode=Showcase&domain=travel'])(
    'renders only the standalone Travel 4IQ showcase at %s',
    (url) => {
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
      window.history.replaceState({}, '', url)

      render(<App />)

      expect(screen.getByRole('heading', { level: 1, name: 'app.showcase_title' })).toBeInTheDocument()
      expect(document.title).toBe('app.showcase_title')
      expect(screen.getByText('Workflow')).toBeInTheDocument()
      // 審査ワークベンチや作業モード切替タブとは混在させない
      expect(screen.queryByTestId('review-workbench')).not.toBeInTheDocument()
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
      expect(screen.queryByText('app.admin.badge')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'app.architecture.open' })).toBeInTheDocument()
    },
  )

  it('renders only the standalone reviewer portal at /?review_case_id=c1#reviewer_token=tok1 without the SSE hook or creator controls', () => {
    window.history.replaceState({}, '', '/?review_case_id=c1#reviewer_token=tok1')

    render(<App />)

    const portal = within(screen.getByRole('main')).getByTestId('workbench-review-portal')
    expect(portal).toHaveAttribute('data-case-id', 'c1')
    expect(portal).not.toHaveTextContent('tok1')
    expect(mockWorkbenchReviewPortalProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ caseId: 'c1', reviewerToken: 'tok1' }),
    )
    expect(screen.getByRole('heading', { level: 1, name: 'workbench.portal.title' })).toBeInTheDocument()
    expect(document.title).toBe('workbench.portal.title | app.unified_title')
    // 承認者ポータルは単独で開き、旅行ショーケースの SSE hook も作成者向けの審査ワークベンチもマウントしない
    expect(mockUseSSE).not.toHaveBeenCalled()
    expect(screen.queryByTestId('review-workbench')).not.toBeInTheDocument()
    expect(screen.queryByText('Workflow')).not.toBeInTheDocument()
    expect(screen.queryByText('app.admin.badge')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'app.architecture.open' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'app.display_settings' })).not.toBeInTheDocument()
    // 承認 token は URL ハッシュにだけ残し、クエリ文字列へ移さない
    expect(window.location.search).toBe('?review_case_id=c1')
    expect(window.location.hash).toBe('#reviewer_token=tok1')
  })

  it('restores the reviewer portal once after the Entra sign-in redirect returns to the base path, ignoring stale entries', () => {
    window.sessionStorage.setItem(
      'workbenchReviewPortalReturn',
      JSON.stringify({ caseId: 'c2', reviewerToken: 'tok2', savedAt: Date.now() }),
    )
    window.history.replaceState({}, '', '/')

    const { unmount } = render(<App />)

    expect(screen.getByTestId('workbench-review-portal')).toHaveAttribute('data-case-id', 'c2')
    expect(mockWorkbenchReviewPortalProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ caseId: 'c2', reviewerToken: 'tok2' }),
    )
    expect(window.location.search).toBe('?review_case_id=c2')
    expect(window.location.hash).toBe('#reviewer_token=tok2')
    expect(window.sessionStorage.getItem('workbenchReviewPortalReturn')).toBeNull()
    unmount()

    window.sessionStorage.setItem(
      'workbenchReviewPortalReturn',
      JSON.stringify({ caseId: 'c3', reviewerToken: 'tok3', savedAt: Date.now() - 60 * 60 * 1000 }),
    )
    window.history.replaceState({}, '', '/')
    render(<App />)
    expect(screen.queryByTestId('workbench-review-portal')).not.toBeInTheDocument()
    expect(screen.getByTestId('review-workbench')).toBeInTheDocument()
    expect(window.sessionStorage.getItem('workbenchReviewPortalReturn')).toBeNull()
  })

  it('provides a skip link and a single main landmark without rewriting the URL hash', () => {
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
  })

  it.each(['admin', 'presenter', 'demo'])(
    'enables the admin / SE tools with ?%s=1 and returns to the clean view on exit',
    (key) => {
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
      window.history.replaceState({}, '', `/?domain=real_estate&${key}=1`)

      render(<App />)

      const workbench = within(screen.getByRole('main')).getByTestId('review-workbench')
      expect(workbench).toHaveAttribute('data-presenter-mode', 'true')
      expect(screen.getByText('app.admin.badge')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'app.architecture.open' })).toBeInTheDocument()
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument()

      // 通常表示へ戻ると管理用の導線を閉じ、共有しても管理モードで開かない URL に整える
      fireEvent.click(screen.getByRole('button', { name: 'app.admin.exit' }))
      expect(workbench).toHaveAttribute('data-presenter-mode', 'false')
      expect(screen.queryByText('app.admin.badge')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'app.architecture.open' })).not.toBeInTheDocument()
      expect(window.location.search).toBe('?domain=real_estate')
    },
  )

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

  it('keeps the showcase standalone without any cross-app handoff into the Review Workbench', () => {
    mockCompletedPipelineWithBrochure('<html><body><h1>沖縄ブローシャ</h1><p>海の旅</p></body></html>')

    render(<App />)

    expect(within(screen.getByTestId('tab-plan')).getByRole('button', { name: 'Export plan' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /pipeline\.handoff/ })).not.toBeInTheDocument()
    expect(screen.queryByTestId('review-workbench')).not.toBeInTheDocument()
  })


  it('resets a completed showcase on Escape only when nothing else handled the key, never from the workbench', () => {
    const reset = vi.fn()
    mockCompletedPipelineWithBrochure('<html><body><p>本文</p></body></html>', reset)
    window.history.replaceState({}, '', '/')

    const { unmount } = render(<App />)

    // 審査ワークベンチ表示中の Esc は、ショーケースの会話を消さない
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(reset).not.toHaveBeenCalled()
    unmount()

    window.history.replaceState({}, '', '/?mode=showcase')
    render(<App />)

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

    fireEvent.blur(trigger, { relatedTarget: screen.getByRole('button', { name: 'app.architecture.open' }) })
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

  it('keeps pipeline pane headers free of tutorial hint chips and always offers evaluation tools in the standalone showcase', () => {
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
    // 4IQ ショーケースは単独のデモ面なので、Foundry Evaluations の評価タブと JSON 一括出力を常に出す
    expect(screen.getByTestId('tab-evaluation')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'export.bundle' })).toBeInTheDocument()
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
