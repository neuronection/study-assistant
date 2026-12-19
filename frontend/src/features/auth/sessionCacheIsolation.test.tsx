import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { aiKeys, type Provider } from '@/lib/api'
import { UNAUTHENTICATED_EVENT } from '@/lib/api/client'

import { SessionGate } from './SessionGate'

const { bootSession, apiFetch } = vi.hoisted(() => ({
  bootSession: vi.fn(),
  apiFetch: vi.fn(),
}))

vi.mock('@/lib/auth-session', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/auth-session')>()
  return {
    ...actual,
    bootSession: (...args: unknown[]) =>
      bootSession(...(args as [])),
  }
})

vi.mock('@/lib/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/client')>()
  return {
    ...actual,
    apiFetch: (...args: unknown[]) => apiFetch(...(args as [RequestInfo, RequestInit?])),
  }
})

vi.mock('@/lib/use-identity-mode', () => ({
  useIdentityMode: () => ({
    identityMode: 'server',
    isDesktop: false,
    registrationOpen: true,
    registrationClosed: null,
    isPending: false,
    isError: false,
  }),
}))

function CachedProviderProbe() {
  const providers = useQuery({
    queryKey: aiKeys.providers('user'),
    queryFn: () => new Promise<Provider[]>(() => {}),
    staleTime: Infinity,
    gcTime: Infinity,
  })
  return (
    <div data-testid="provider-probe">
      {providers.data
        ? providers.data.map((provider) => `${provider.name}|${provider.masked_key ?? ''}`).join(',')
        : 'empty'}
    </div>
  )
}

const OLD_PROVIDER: Provider = {
  id: 'p-old',
  name: 'Old Account Provider',
  type: 'openai_compatible',
  base_url: 'https://old.example/v1',
  preset_key: 'openai',
  enabled: true,
  is_local: false,
  country: null,
  masked_key: '••••old1',
  status: null,
  created_at: '',
  scope: 'user',
}

describe('session cache isolation', () => {
  beforeEach(() => {
    bootSession.mockReset()
    apiFetch.mockReset()
    window.localStorage.clear()
  })

  it('clears personal AI caches on logout and a different-user login before refetch', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(aiKeys.providers('user'), [OLD_PROVIDER])
    client.setQueryData(aiKeys.models('user'), [{ id: 'old-model' }])
    client.setQueryData(aiKeys.tasks('user'), [{ task: 'chat' }])
    client.setQueryData(aiKeys.taskDefaults('user'), [{ requires: 'text' }])

    bootSession.mockResolvedValueOnce(true)
    render(
      <QueryClientProvider client={client}>
        <SessionGate>
          <CachedProviderProbe />
        </SessionGate>
      </QueryClientProvider>
    )

    expect(await screen.findByText(/Old Account Provider/)).toBeInTheDocument()
    expect(screen.getByTestId('provider-probe')).toHaveTextContent('••••old1')

    bootSession.mockResolvedValue(false)
    window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))

    expect(await screen.findByRole('button', { name: /sign in|anmelden/i })).toBeInTheDocument()
    expect(client.getQueryData(aiKeys.providers('user'))).toBeUndefined()
    expect(client.getQueryData(aiKeys.models('user'))).toBeUndefined()
    expect(client.getQueryData(aiKeys.tasks('user'))).toBeUndefined()
    expect(client.getQueryData(aiKeys.taskDefaults('user'))).toBeUndefined()
    expect(screen.queryByText(/Old Account Provider/)).not.toBeInTheDocument()
    expect(screen.queryByText(/old1/)).not.toBeInTheDocument()

    client.setQueryData(aiKeys.providers('user'), [OLD_PROVIDER])
    apiFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 'user-new' }), { status: 200 })
    )
    bootSession.mockResolvedValueOnce(true)

    fireEvent.change(screen.getByLabelText(/email/i), {
      target: { value: 'new@example.com' },
    })
    fireEvent.change(screen.getByLabelText(/^password$/i), {
      target: { value: 'correct-horse-battery' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }))

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        '/api/v1/auth/login',
        expect.objectContaining({ method: 'POST' })
      )
    )
    expect(await screen.findByTestId('provider-probe')).toHaveTextContent('empty')
    expect(client.getQueryData(aiKeys.providers('user'))).toBeUndefined()
    expect(screen.queryByText(/Old Account Provider/)).not.toBeInTheDocument()
    expect(screen.queryByText(/old1/)).not.toBeInTheDocument()
  })
})
