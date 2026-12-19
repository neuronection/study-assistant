import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ApiError } from '@/lib/api'
import type { Provider } from '@/lib/api'

import { ReRunSetupDialog } from './ReRunSetupDialog'

const listPresets = vi.fn()
const listTaskDefaults = vi.fn()
const setupMutation = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listPresets: () => listPresets(),
    listTaskDefaults: () => listTaskDefaults(),
    setupProviderPreset: (presetKey: string, body: unknown, scope: string) =>
      setupMutation(presetKey, body, scope),
  }
})

const PRESETS: Record<string, unknown> = {
  openai: {
    name: 'OpenAI',
    type: 'openai_compatible',
    base_url: 'https://api.openai.com/v1',
    fixed_base: false,
    local: false,
    key_url: null,
    preferred_model: { id: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', caps: ['text', 'tools', 'vision'] },
    curated_models: ['gpt-5.6-terra', 'gpt-5.6-luna', 'whisper-1'],
    stt_model: 'whisper-1',
    decision_models: null,
    decision_default: null,
    provisional: null,
    steps: null,
    free_tier_note: null,
  },
  gemini: {
    name: 'Google Gemini',
    type: 'google',
    base_url: 'https://generativelanguage.googleapis.com',
    fixed_base: true,
    local: false,
    key_url: null,
    preferred_model: { id: 'gemini-3.8-flash', name: 'Gemini 3.8 Flash', caps: ['text', 'tools', 'vision'] },
    curated_models: ['gemini-3.8-flash'],
    stt_model: null,
    decision_models: null,
    decision_default: null,
    provisional: null,
    steps: null,
    free_tier_note: null,
  },
  openrouter: {
    name: 'OpenRouter',
    type: 'openai_compatible',
    base_url: 'https://openrouter.ai/api/v1',
    fixed_base: false,
    local: false,
    key_url: null,
    preferred_model: { id: 'openrouter/auto', name: 'Auto (best match)', caps: ['text', 'tools'] },
    curated_models: ['openrouter/auto'],
    stt_model: null,
    decision_models: [
      {
        id: 'openrouter.jev-latest',
        name: 'Jev via OpenRouter (latest)',
        transport: 'systemone',
        caps: ['tool-dispatch', 'boolean-gate', 'choice', 'score'],
        provisional: true,
      },
    ],
    decision_default: 'openrouter.jev-latest',
    provisional: null,
    steps: null,
    free_tier_note: null,
  },
}

const PROVIDER: Provider = {
  id: '3',
  name: 'Google Gemini',
  type: 'google',
  base_url: 'https://generativelanguage.googleapis.com',
  preset_key: 'gemini',
  enabled: true,
  is_local: false,
  country: null,
  masked_key: '••••xv4s',
  status: null,
  created_at: '',
  scope: 'system',
}

const TASK_DEFAULTS = [
  { requires: 'text', model_id: null, fallback_model_id: null, model_label: null, fallback_model_label: null },
  { requires: 'vision', model_id: '42', fallback_model_id: null, model_label: 'gemini-2.5-flash', fallback_model_label: null },
  { requires: 'stt', model_id: null, fallback_model_id: null, model_label: null, fallback_model_label: null },
  { requires: 'embeddings', model_id: null, fallback_model_id: null, model_label: null, fallback_model_label: null },
  { requires: 'decision', model_id: null, fallback_model_id: null, model_label: null, fallback_model_label: null },
]

function renderDialog(provider: Provider = PROVIDER, scope: 'system' | 'user' = 'system') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ReRunSetupDialog provider={provider} scope={scope} onClose={() => {}} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  listPresets.mockReset()
  listTaskDefaults.mockReset()
  setupMutation.mockReset()
  listPresets.mockResolvedValue(PRESETS)
  listTaskDefaults.mockResolvedValue(TASK_DEFAULTS)
})

describe('ReRunSetupDialog', () => {
  test('uses the stored key and pre-selects the curated models', async () => {
    setupMutation.mockResolvedValue({ ok: true })
    renderDialog()
    expect(await screen.findByText(/uses the stored key for/i)).toBeInTheDocument()
    const card = await screen.findByRole('button', { pressed: true, name: /gemini-3\.8-flash/i })
    expect(card).toBeInTheDocument()
    expect(screen.getByText(/existing assignments and models are never removed/i)).toBeInTheDocument()
  })

  test('shows fill rows with the current values; stt row hidden without a preset stt model', async () => {
    renderDialog()
    expect(await screen.findByText(/fill the empty default chat model/i)).toBeInTheDocument()
    expect(await screen.findByText('now: unset')).toBeInTheDocument()
    expect(screen.getByText(/fill the empty default vision model/i)).toBeInTheDocument()
    expect(screen.getByText('now: gemini-2.5-flash')).toBeInTheDocument()
    expect(screen.queryByText(/fill the empty default transcription model/i)).not.toBeInTheDocument()
  })

  test('apply posts setup with the stored key, curated ids and bind toggles', async () => {
    setupMutation.mockResolvedValue({ ok: true })
    renderDialog()
    await screen.findByText(/uses the stored key for/i)
    await screen.findByRole('button', { pressed: true, name: /gemini-3\.8-flash/i })
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() =>
      expect(setupMutation).toHaveBeenCalledWith('gemini', {
        api_key: null,
        options: {
          curated_ids: ['gemini-3.8-flash'],
          bind_chat: true,
          bind_vision: true,
          bind_stt: true,
          bind_embeddings: true,
          bind_decision: false,
        },
      }, 'system')
    )
  })

  test('presets declaring decision models show the decision switch defaulted on (five-bind body)', async () => {
    setupMutation.mockResolvedValue({ ok: true })
    const openrouter: Provider = {
      ...PROVIDER,
      id: '5',
      name: 'OpenRouter',
      type: 'openai_compatible',
      preset_key: 'openrouter',
    }
    renderDialog(openrouter)
    await screen.findByText(/uses the stored key for/i)

    const decisionSwitch = await screen.findByRole('switch', {
      name: /set the default decision model/i,
    })
    expect(decisionSwitch).toHaveAttribute('aria-checked', 'true')
    // ADR-0036 §3: the review reads the single default slot like any
    // capability row (chat and decision both read unset in this fixture).
    expect(screen.getAllByText('now: unset').length).toBeGreaterThan(0)
    await screen.findByRole('button', { pressed: true, name: /openrouter\/auto/i })

    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await waitFor(() =>
      expect(setupMutation).toHaveBeenCalledWith('openrouter', {
        api_key: null,
        options: {
          curated_ids: ['openrouter/auto'],
          bind_chat: true,
          bind_vision: true,
          bind_stt: true,
          bind_embeddings: true,
          bind_decision: true,
        },
      }, 'system')
    )
  })

  test('deselecting a curated card drops it from curated_ids', async () => {
    setupMutation.mockResolvedValue({ ok: true })
    const first = renderDialog()
    await screen.findByText(/uses the stored key for/i)
    fireEvent.click(await screen.findByRole('button', { name: /gemini-3\.8-flash/i }))
    expect(screen.getByRole('button', { name: /gemini-3\.8-flash/i })).toHaveAttribute('aria-pressed', 'false')
    first.unmount()

    const openai: Provider = { ...PROVIDER, id: '4', name: 'OpenAI', type: 'openai_compatible', preset_key: 'openai' }
    const second = renderDialog(openai)
    await screen.findByText(/uses the stored key for/i)
    expect(await screen.findByRole('button', { pressed: true, name: /whisper-1/i })).toBeInTheDocument()
    expect(screen.getByText(/fill the empty default transcription model/i)).toBeInTheDocument()
    second.unmount()
    expect(setupMutation).not.toHaveBeenCalled()
  })

  test('classified error routes through i18n with the vendor hint', async () => {
    setupMutation.mockRejectedValue(
      new ApiError('setup failed: 422', 422, {
        code: 'invalid_key',
        suspected_vendor: 'openrouter',
        detail: 'Incorrect API key provided',
      })
    )
    renderDialog()
    await screen.findByText(/uses the stored key for/i)
    await screen.findByRole('button', { pressed: true, name: /gemini-3\.8-flash/i })
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(
      await screen.findByText('The API key was rejected — check it and try again.')
    ).toBeInTheDocument()
    expect(
      screen.getByText('This looks like a openrouter key pasted into the wrong field.')
    ).toBeInTheDocument()
  })
})

describe('ReRunSetupDialog personal scope', () => {
  test('pins scope to user and omits bind_embeddings from re-run payload', async () => {
    setupMutation.mockResolvedValue({ ok: true })
    const personal: Provider = { ...PROVIDER, scope: 'user' }
    renderDialog(personal, 'user')
    await screen.findByText(/uses the stored key for/i)
    await screen.findByRole('button', { pressed: true, name: /gemini-3\.8-flash/i })
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() =>
      expect(setupMutation).toHaveBeenCalledWith(
        'gemini',
        {
          api_key: null,
          options: {
            curated_ids: ['gemini-3.8-flash'],
            bind_chat: true,
            bind_vision: true,
            bind_stt: true,
            bind_decision: false,
          },
        },
        'user'
      )
    )
    const body = setupMutation.mock.calls[0][1] as {
      options: Record<string, unknown>
    }
    expect(body.options).not.toHaveProperty('bind_embeddings')
  })
})

describe('ReRunSetupDialog personal curated models', () => {
  test('personal review omits embedding curated models and payload curated_ids', async () => {
    listPresets.mockResolvedValue({
      ...PRESETS,
      openai: {
        ...(PRESETS.openai as Record<string, unknown>),
        curated_models: ['gpt-5.6-terra', 'whisper-1', 'text-embedding-3-small'],
      },
    })
    setupMutation.mockResolvedValue({ ok: true })
    const personal: Provider = {
      ...PROVIDER,
      id: '4',
      name: 'OpenAI',
      type: 'openai_compatible',
      preset_key: 'openai',
      scope: 'user',
    }
    renderDialog(personal, 'user')
    await screen.findByText(/uses the stored key for/i)
    expect(await screen.findByRole('button', { name: /gpt-5.6-terra/i })).toBeInTheDocument()
    expect(screen.queryByText('text-embedding-3-small')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /text-embedding-3-small/i })).not.toBeInTheDocument()

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /gpt-5.6-terra/i })).toHaveAttribute(
        'aria-pressed',
        'true'
      )
    )
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await waitFor(() =>
      expect(setupMutation).toHaveBeenCalledWith(
        'openai',
        expect.objectContaining({
          options: expect.objectContaining({
            curated_ids: expect.not.arrayContaining(['text-embedding-3-small']),
          }),
        }),
        'user'
      )
    )
    const body = setupMutation.mock.calls[0][1] as {
      options: { curated_ids: string[]; bind_embeddings?: boolean }
    }
    expect(body.options.curated_ids).not.toContain('text-embedding-3-small')
    expect(body.options).not.toHaveProperty('bind_embeddings')
  })
})
