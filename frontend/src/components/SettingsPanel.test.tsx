import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  DEFAULT_CONVERSATION_SETTINGS,
  DEFAULT_SETTINGS,
  SettingsPanel,
  normalizeModelSettings,
  type ImageModel,
} from './SettingsPanel'

const translations: Record<string, string> = {
  'settings.title': 'モデル設定',
  'settings.image.title': '画像生成設定',
  'settings.manager.title': '上司承認設定',
  'settings.model': 'モデル',
  'settings.model.desc': '使用する推論モデル',
  'settings.temperature': 'Temperature',
  'settings.temperature.desc': '値が高いほど創造的な出力',
  'settings.maxTokens': '最大トークン数',
  'settings.topP': 'Top P',
  'settings.iqResults': 'IQ 検索結果数',
  'settings.iqThreshold': 'IQ スコア閾値',
  'settings.image.model': '画像モデル',
  'settings.image.model.desc': '画像生成に使用するモデル',
  'settings.image.quality': '画質',
  'settings.image.quality.desc': '高画質ほど生成に時間がかかります',
  'settings.image.width': '幅 (px)',
  'settings.image.width.desc': 'MAI-Image-2.7 / 2.7-Flash / 2: 最小 768px',
  'settings.image.height': '高さ (px)',
  'settings.image.height.desc': 'MAI-Image-2.7 / 2.7-Flash / 2: 最小 768px',
  'settings.image.mai.constraint': 'constraint',
  'settings.image.flux.note': 'flux note',
  'settings.manager.enabled': '上司承認を有効化',
  'settings.manager.enabled.desc': 'desc',
  'settings.manager.email': '上司メールアドレス',
  'settings.manager.email.desc': 'メール説明',
  'settings.manager.email.placeholder': 'manager@example.com',
  'settings.manager.email.invalid': 'invalid',
  'settings.workiq.title': 'Work IQ',
  'settings.workiq.enabled': 'Work IQ を有効化',
  'settings.workiq.enabled.desc': 'Work IQ 説明',
  'settings.workiq.runtime': 'Work IQ ランタイム',
  'settings.workiq.runtime.desc': 'Work IQ ランタイム説明',
  'settings.workiq.runtime.foundry_tool': 'Foundry tool',
  'settings.workiq.runtime.graph_prefetch': 'Graph 先読み',
  'settings.workiq.status': '状態',
  'settings.workiq.status.off': 'オフ',
  'settings.workiq.status.ready': '次の会話で確認',
  'settings.workiq.status.enabled': 'この会話で有効',
  'settings.workiq.status.sign_in_required': 'サインインが必要',
  'settings.workiq.status.consent_required': '管理者の同意が必要',
  'settings.workiq.status.unavailable': '現在利用できません',
  'settings.workiq.message.off': 'Work IQ はオフです',
  'settings.workiq.message.ready': '次の会話で確認します',
  'settings.workiq.message.enabled': 'この会話で使用します',
  'settings.workiq.message.sign_in_required': 'サインインしてください',
  'settings.workiq.message.consent_required': '同意が必要です',
  'settings.workiq.message.unavailable': '利用できません',
  'settings.workiq.locked': '新しい会話を開始してください',
  'settings.workiq.sources': '参照ソース',
  'settings.workiq.source.meeting_notes': '会議メモ',
  'settings.workiq.source.emails': 'メール',
  'settings.workiq.source.teams_chats': 'Teams チャット',
  'settings.workiq.source.documents_notes': 'ドキュメント/ノート',
  'settings.reset': 'デフォルトに戻す',
}

function t(key: string): string {
  return translations[key] ?? key
}

describe('SettingsPanel', () => {
  it('renders separated buttons for model, image, and manager settings', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    expect(screen.getByRole('button', { name: /モデル設定/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /画像生成設定/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /上司承認設定/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Work IQ/ })).toBeTruthy()
  })

  it('passes GPT-5.5 through when the deployment-backed model is selected', () => {
    const onChange = vi.fn()
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        gpt55Available
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /モデル設定/ }))

    const modelSelect = screen.getByLabelText('モデル')
    expect(screen.getByRole('option', { name: 'GPT-5.5 (configured deployment)' })).toHaveValue('gpt-5.5')

    fireEvent.change(modelSelect, { target: { value: 'gpt-5.5' } })

    expect(onChange).toHaveBeenCalledWith({
      ...DEFAULT_SETTINGS,
      model: 'gpt-5.5',
    })
  })

  it('hides GPT-5.5 when backend capabilities report it unavailable', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        gpt55Available={false}
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /モデル設定/ }))

    expect(screen.queryByRole('option', { name: 'GPT-5.5 (configured deployment)' })).toBeNull()
  })

  it('shows Model Router only when backend capabilities report it available', () => {
    const onChange = vi.fn()
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        modelRouterAvailable
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /モデル設定/ }))
    const modelSelect = screen.getByLabelText('モデル')

    expect(screen.getByRole('option', { name: 'Model Router (configured deployment)' })).toHaveValue('model-router')
    fireEvent.change(modelSelect, { target: { value: 'model-router' } })

    expect(onChange).toHaveBeenCalledWith({
      ...DEFAULT_SETTINGS,
      model: 'model-router',
    })
  })

  it('resets GPT-5.5 model settings back to the safe default without touching other sections', () => {
    const onChange = vi.fn()
    const settings = {
      ...DEFAULT_SETTINGS,
      model: 'gpt-5.5',
      temperature: 1.4,
      maxTokens: 8192,
      imageModel: 'MAI-Image-2' as const,
      managerApprovalEnabled: true,
      managerEmail: 'manager@example.com',
    }

    render(
      <SettingsPanel
        settings={settings}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /モデル設定/ }))
    fireEvent.click(screen.getByRole('button', { name: 'デフォルトに戻す' }))

    expect(onChange).toHaveBeenCalledWith({
      ...settings,
      model: DEFAULT_SETTINGS.model,
      marketingPlanRuntime: DEFAULT_SETTINGS.marketingPlanRuntime,
      temperature: DEFAULT_SETTINGS.temperature,
      maxTokens: DEFAULT_SETTINGS.maxTokens,
      topP: DEFAULT_SETTINGS.topP,
      iqSearchResults: DEFAULT_SETTINGS.iqSearchResults,
      iqScoreThreshold: DEFAULT_SETTINGS.iqScoreThreshold,
    })
  })

  it('shows only the selected manager settings section', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /上司承認設定/ }))

    expect(screen.getByText('上司承認を有効化')).toBeTruthy()
    expect(screen.queryByLabelText('モデル')).toBeNull()
    expect(screen.queryByLabelText('画像モデル')).toBeNull()
  })

  it('updates the Work IQ runtime from the Work IQ panel', () => {
    const onChange = vi.fn()
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={{ ...DEFAULT_CONVERSATION_SETTINGS, workIqEnabled: true }}
        workIqStatus="ready"
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Work IQ/ }))
    fireEvent.change(screen.getByLabelText('Work IQ ランタイム'), { target: { value: 'graph_prefetch' } })

    expect(onChange).toHaveBeenCalledWith({
      ...DEFAULT_SETTINGS,
      workIqRuntime: 'graph_prefetch',
    })
  })

  it('shows quality controls for GPT Image 2', () => {
    const onChange = vi.fn()
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /画像生成設定/ }))
    fireEvent.change(screen.getByLabelText('画像モデル'), { target: { value: 'gpt-image-2' } })

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ imageModel: 'gpt-image-2' }))
    expect(screen.getByLabelText('画質')).toBeInTheDocument()
    expect(screen.queryByLabelText('幅 (px)')).toBeNull()
  })

  it('defaults to GPT Image 2.6 Flare and lists all 8 image models newest first', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /画像生成設定/ }))

    expect(DEFAULT_SETTINGS.imageModel).toBe('gpt-image-2.6-flare')
    expect(screen.getByLabelText('画像モデル')).toHaveValue('gpt-image-2.6-flare')
    const options = Array.from(
      (screen.getByLabelText('画像モデル') as HTMLSelectElement).options,
      option => option.value,
    )
    expect(options).toEqual([
      'gpt-image-2.6-flare',
      'gpt-image-2.6-sunburst',
      'FLUX.2-pro',
      'MAI-Image-2.7-Flash',
      'MAI-Image-2.7',
      'gpt-image-2',
      'gpt-image-1.5',
      'MAI-Image-2',
    ])
  })

  it.each<[ImageModel, 'gpt' | 'mai' | 'flux']>([
    ['gpt-image-2.6-flare', 'gpt'],
    ['gpt-image-2.6-sunburst', 'gpt'],
    ['FLUX.2-pro', 'flux'],
    ['MAI-Image-2.7-Flash', 'mai'],
    ['MAI-Image-2.7', 'mai'],
  ])('selects %s and shows only its model-specific image controls', (imageModel, family) => {
    const onChange = vi.fn()
    const { rerender } = render(
      <SettingsPanel
        settings={{ ...DEFAULT_SETTINGS, imageModel: 'gpt-image-1.5' }}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /画像生成設定/ }))
    fireEvent.change(screen.getByLabelText('画像モデル'), { target: { value: imageModel } })
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ imageModel }))

    rerender(
      <SettingsPanel
        settings={onChange.mock.calls[0][0]}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="off"
        onChange={onChange}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    const hasQuality = screen.queryByLabelText('画質') !== null
    const hasWidth = screen.queryByLabelText(/幅 \(px\)/) !== null
    const hasHeight = screen.queryByLabelText(/高さ \(px\)/) !== null
    expect(hasQuality).toBe(family === 'gpt')
    expect(hasWidth).toBe(family === 'mai')
    expect(hasHeight).toBe(family === 'mai')
    expect(screen.queryByText('constraint') !== null).toBe(family === 'mai')
    expect(screen.queryByText('flux note') !== null).toBe(family === 'flux')
    if (family === 'mai') {
      const widthSlider = screen.getByLabelText(/幅 \(px\)/)
      expect(widthSlider).toHaveAttribute('min', '768')
      expect(widthSlider).toHaveAttribute('max', '1024')
      expect(widthSlider).toHaveAttribute('step', '16')
    }
  })

  it('keeps every supported image model and falls back to the default for unknown stored values', () => {
    for (const imageModel of [
      'gpt-image-2.6-flare',
      'gpt-image-2.6-sunburst',
      'FLUX.2-pro',
      'MAI-Image-2.7-Flash',
      'MAI-Image-2.7',
      'gpt-image-2',
      'gpt-image-1.5',
      'MAI-Image-2',
    ] as const) {
      expect(normalizeModelSettings({ ...DEFAULT_SETTINGS, imageModel }).imageModel).toBe(imageModel)
    }
    expect(
      normalizeModelSettings({ ...DEFAULT_SETTINGS, imageModel: 'dall-e-3' as ImageModel }).imageModel,
    ).toBe(DEFAULT_SETTINGS.imageModel)
  })

  it('sanitizes persisted image quality and clamps image dimensions to the 768-1024 / 16px range (N3)', () => {
    const tooLarge = normalizeModelSettings({ ...DEFAULT_SETTINGS, imageQuality: 'bogus', imageWidth: 9999, imageHeight: 100 })
    expect(tooLarge.imageQuality).toBe('medium')
    expect(tooLarge.imageWidth).toBe(1024)
    expect(tooLarge.imageHeight).toBe(768)

    const tooSmall = normalizeModelSettings({ ...DEFAULT_SETTINGS, imageWidth: 100, imageHeight: 9999 })
    expect(tooSmall.imageWidth).toBe(768)
    expect(tooSmall.imageHeight).toBe(1024)

    const offStep = normalizeModelSettings({ ...DEFAULT_SETTINGS, imageQuality: 'high', imageWidth: 801, imageHeight: 900 })
    expect(offStep.imageQuality).toBe('high')
    expect(offStep.imageWidth).toBe(800)
    expect(offStep.imageHeight).toBe(896)

    const invalid = normalizeModelSettings({
      ...DEFAULT_SETTINGS,
      imageQuality: undefined as unknown as string,
      imageWidth: Number.NaN,
      imageHeight: '900' as unknown as number,
    })
    expect(invalid.imageQuality).toBe('medium')
    expect(invalid.imageWidth).toBe(1024)
    expect(invalid.imageHeight).toBe(1024)
  })

  it('disables the Work IQ toggle when the conversation is locked', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="sign_in_required"
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        workIqLocked
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Work IQ/ }))

    expect(screen.getByRole('checkbox')).toBeDisabled()
    expect(screen.getByLabelText('Work IQ ランタイム')).toBeDisabled()
    expect(screen.getByText('新しい会話を開始してください')).toBeInTheDocument()
    expect(screen.getByText('サインインが必要')).toBeInTheDocument()
  })

  it('disables the Work IQ toggle when backend capabilities report it unavailable', () => {
    render(
      <SettingsPanel
        settings={DEFAULT_SETTINGS}
        conversationSettings={DEFAULT_CONVERSATION_SETTINGS}
        workIqStatus="ready"
        workIqAvailable={false}
        onChange={() => {}}
        onConversationSettingsChange={() => {}}
        t={t}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Work IQ/ }))

    expect(screen.getByRole('checkbox')).toBeDisabled()
    expect(screen.getByLabelText('Work IQ ランタイム')).toBeDisabled()
    expect(screen.getByText('現在利用できません')).toBeInTheDocument()
  })
})
