import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { DefaultsStep } from './DefaultsStep'

const assignTaskDefault = vi.fn()
const listModels = vi.fn()
const listProviders = vi.fn()
const listTaskDefaults = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    assignTaskDefault: (
      requires: string,
      modelId: string | null,
      fallback: string | null,
      scope: string
    ) => assignTaskDefault(requires, modelId, fallback, scope),
    listModels: (...args: unknown[]) => listModels(...args),
    listProviders: (...args: unknown[]) => listProviders(...args),
    listTaskDefaults: (...args: unknown[]) => listTaskDefaults(...args),
  }
})

const PROVIDER = {
  id: '1',
  name: 'OpenAI',
  is_local: false,
}

const MODELS = [
  {
    id: '11',
    provider_id: '1',
    external_id: 'gpt-4o',
    label: 'GPT-4o',
    caps: ['text', 'vision'],
    enabled: true,
    missing: false,
  },
  {
    id: '12',
    provider_id: '1',
    external_id: 'text-embedding-3-small',
    label: 'Embedding',
    caps: ['embeddings'],
    enabled: true,
    missing: false,
  },
  {
    id: '13',
    provider_id: '1',
    external_id: 'whisper-1',
    label: 'Whisper',
    caps: ['stt'],
    enabled: true,
    missing: false,
  },
  {
    id: '14',
    provider_id: '1',
    external_id: 'tts-1',
    label: 'TTS',
    caps: ['tts'],
    enabled: true,
    missing: false,
  },
]

function renderStep() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <DefaultsStep />
    </QueryClientProvider>
  )
}

describe('DefaultsStep', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listProviders.mockResolvedValue([PROVIDER])
    listModels.mockResolvedValue(MODELS)
    listTaskDefaults.mockResolvedValue([])
    assignTaskDefault.mockResolvedValue({})
  })

  test('auto-assigns every personal capability with an enabled model, omitting embeddings', async () => {
    renderStep()

    await waitFor(() => expect(assignTaskDefault).toHaveBeenCalledTimes(4))
    expect(assignTaskDefault).toHaveBeenCalledWith('text', '11', null, 'user')
    expect(assignTaskDefault).toHaveBeenCalledWith('vision', '11', null, 'user')
    expect(assignTaskDefault).toHaveBeenCalledWith('stt', '13', null, 'user')
    expect(assignTaskDefault).toHaveBeenCalledWith('tts', '14', null, 'user')
    expect(assignTaskDefault).not.toHaveBeenCalledWith(
      'embeddings',
      expect.anything(),
      expect.anything(),
      expect.anything()
    )
    expect(listModels).toHaveBeenCalledWith('user')
    expect(listProviders).toHaveBeenCalledWith('user')
    expect(listTaskDefaults).toHaveBeenCalledWith('user')
    expect(screen.queryByText('Embeddings')).not.toBeInTheDocument()
  })

  test('does not overwrite an existing default', async () => {
    listTaskDefaults.mockResolvedValue([
      { requires: 'text', model_id: '11', fallback_model_id: null },
    ])
    renderStep()

    await waitFor(() => expect(assignTaskDefault).toHaveBeenCalledTimes(3))
    expect(assignTaskDefault).not.toHaveBeenCalledWith(
      'text',
      expect.anything(),
      expect.anything(),
      expect.anything()
    )
  })
})
