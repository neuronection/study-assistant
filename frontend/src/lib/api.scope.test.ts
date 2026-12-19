import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { markProfileSettled, resetProfileGateForTests } from './api/client'
import {
  aiBasePath,
  aiKeys,
  assignTask,
  assignTaskDefault,
  createModel,
  createProvider,
  deleteModel,
  deleteProvider,
  discoverModels,
  listModels,
  listPresets,
  listProviders,
  listRemoteModels,
  listTaskDefaults,
  listTasks,
  setupProviderPreset,
  testProvider,
  updateModel,
  updateProvider,
} from './api'

function fetchMock() {
  return vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => {
    void _input
    void _init
    return new Response('{}', { status: 200 })
  })
}

beforeEach(() => {
  resetProfileGateForTests()
  markProfileSettled()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AI settings scope client', () => {
  test('routes personal calls to /me/ai and system calls to /ai', async () => {
    const mock = fetchMock()
    vi.stubGlobal('fetch', mock)

    await listProviders('user')
    await listPresets('user')
    await listModels('user')
    await listTasks('user')
    await listTaskDefaults('user')
    await setupProviderPreset(
      'openai',
      { api_key: 'sk-user', options: { bind_chat: true, bind_vision: true, bind_stt: true, bind_decision: true } },
      'user'
    )
    await testProvider('p1', 'user')
    await updateProvider('p1', { name: 'Mine', enabled: true }, 'user')
    await deleteProvider('p1', 'user')
    await discoverModels('p1', 'user')
    await listRemoteModels('p1', 'user')
    await createModel({ provider_id: 'p1', external_id: 'm', caps: ['text'] }, 'user')
    await updateModel('m1', { enabled: false }, 'user')
    await deleteModel('m1', 'user')
    await assignTask('chat', 'm1', null, 'user')
    await assignTaskDefault('text', 'm1', null, 'user')

    const urls = mock.mock.calls.map((call) => String(call[0] ?? ''))
    expect(urls).toEqual([
      '/api/v1/me/ai/providers',
      '/api/v1/me/ai/providers/presets',
      '/api/v1/me/ai/models',
      '/api/v1/me/ai/tasks',
      '/api/v1/me/ai/tasks/defaults',
      '/api/v1/me/ai/providers/openai/setup',
      '/api/v1/me/ai/providers/p1/test',
      '/api/v1/me/ai/providers/p1',
      '/api/v1/me/ai/providers/p1',
      '/api/v1/me/ai/providers/p1/models',
      '/api/v1/me/ai/providers/p1/remote-models',
      '/api/v1/me/ai/models',
      '/api/v1/me/ai/models/m1',
      '/api/v1/me/ai/models/m1',
      '/api/v1/me/ai/tasks/chat',
      '/api/v1/me/ai/tasks/defaults/text',
    ])
  })

  test('system defaults stay pinned to /ai and never fall back to personal', async () => {
    const mock = fetchMock()
    vi.stubGlobal('fetch', mock)

    await listProviders()
    await listModels('system')
    await listTasks()
    await listTaskDefaults('system')
    await assignTaskDefault('text', null, null, 'system')

    expect(mock.mock.calls.map((call) => String(call[0] ?? ''))).toEqual([
      '/api/v1/ai/providers',
      '/api/v1/ai/models',
      '/api/v1/ai/tasks',
      '/api/v1/ai/tasks/defaults',
      '/api/v1/ai/tasks/defaults/text',
    ])
  })

  test('query keys and base paths are scope-specific', () => {
    expect(aiBasePath('user')).toBe('/api/v1/me/ai')
    expect(aiBasePath('system')).toBe('/api/v1/ai')
    expect(aiKeys.providers('user')).toEqual(['providers', 'user'])
    expect(aiKeys.providers('system')).toEqual(['providers', 'system'])
    expect(aiKeys.models('user')).toEqual(['models', 'user'])
    expect(aiKeys.tasks('system')).toEqual(['tasks', 'system'])
    expect(aiKeys.taskDefaults('user')).toEqual(['task-defaults', 'user'])
    expect(aiKeys.remoteModels('user', 'p1')).toEqual(['remote-models', 'user', 'p1'])
  })

  test('createProvider requires explicit system scope and never writes personal scope', async () => {
    const mock = fetchMock()
    vi.stubGlobal('fetch', mock)
    await expect(
      createProvider(
        {
          name: 'Personal custom',
          type: 'openai_compatible',
          base_url: 'http://localhost:1234/v1',
        },
        'user'
      )
    ).rejects.toThrow('personal providers are created from preset setup only')
    expect(mock).not.toHaveBeenCalled()

    await createProvider(
      { name: 'System custom', type: 'openai_compatible', base_url: 'http://localhost:1234/v1' },
      'system'
    )
    expect(String(mock.mock.calls[0]?.[0])).toBe('/api/v1/ai/providers')
  })
})
