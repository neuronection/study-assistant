import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}))

import { apiFetch, expectOk } from '@/lib/api/client'
import { StepUpProvider } from '@/components/auth/StepUpProvider'
import { resetStepUpController, resolveStepUp } from '@/components/auth/stepUpController'
import { stepUpChallengeFromDetail } from '@/lib/stepUpChallenge'
import de from '@/locales/de.json'
import el from '@/locales/el.json'
import en from '@/locales/en.json'
import es from '@/locales/es.json'
import fr from '@/locales/fr.json'
import zhHans from '@/locales/zh-Hans.json'

type Handler = (url: string, init: RequestInit | undefined) => Response | Promise<Response>

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function useFetch(handler: Handler): ReturnType<typeof vi.fn> {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init),
  )
  vi.stubGlobal('fetch', mock)
  return mock
}

function Gate({ onResult }: { onResult: (result: 'ok' | 'error') => void }) {
  return (
    <button
      type="button"
      onClick={async () => {
        const response = await apiFetch('/api/v1/admin/users/u-1', {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ is_admin: false }),
        })
        try {
          await expectOk(response)
          onResult('ok')
        } catch {
          onResult('error')
        }
      }}
    >
      run action
    </button>
  )
}

beforeEach(() => {
  resetStepUpController()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetStepUpController()
})

describe('step-up provider and 403 interceptor', () => {
  it('prompts for the password and retries the gated request once', async () => {
    const calls: string[] = []
    const bodies: unknown[] = []
    let adminCalls = 0
    useFetch((url, init) => {
      calls.push(url)
      if (url === '/api/v1/auth/step-up') {
        bodies.push(JSON.parse(String(init?.body)))
        return jsonResponse(200, {
          action: 'role_change',
          expires_at: '2026-12-13T12:00:00Z',
        })
      }
      if (url === '/api/v1/admin/users/u-1') {
        adminCalls += 1
        return adminCalls === 1
          ? jsonResponse(403, {
              detail: { code: 'step_up_required', action: 'role_change' },
            })
          : jsonResponse(200, { id: 'u-1', is_admin: false })
      }
      return jsonResponse(200, {})
    })

    let settle: (result: 'ok' | 'error') => void = () => undefined
    const result = new Promise<'ok' | 'error'>((resolve) => {
      settle = resolve
    })
    const user = userEvent.setup()
    render(
      <StepUpProvider>
        <Gate onResult={settle} />
      </StepUpProvider>,
    )

    await user.click(screen.getByRole('button', { name: 'run action' }))
    expect(await screen.findByTestId('step-up-modal')).toBeInTheDocument()
    await user.type(screen.getByLabelText('step_up.passwordLabel'), 'correct-horse')
    await user.click(screen.getByRole('button', { name: 'step_up.submit' }))

    await expect(result).resolves.toBe('ok')
    expect(calls).toEqual([
      '/api/v1/admin/users/u-1',
      '/api/v1/auth/step-up',
      '/api/v1/admin/users/u-1',
    ])
    expect(bodies[0]).toEqual({
      action: 'role_change',
      password: 'correct-horse',
    })
    await waitFor(() =>
      expect(screen.queryByTestId('step-up-modal')).not.toBeInTheDocument(),
    )
  })

  it('cancelling leaves the action untouched and does not retry', async () => {
    const calls: string[] = []
    useFetch((url) => {
      calls.push(url)
      return jsonResponse(403, {
        detail: { code: 'step_up_required', action: 'reset_credential' },
      })
    })

    let settle: (result: 'ok' | 'error') => void = () => undefined
    const result = new Promise<'ok' | 'error'>((resolve) => {
      settle = resolve
    })
    const user = userEvent.setup()
    render(
      <StepUpProvider>
        <Gate onResult={settle} />
      </StepUpProvider>,
    )

    await user.click(screen.getByRole('button', { name: 'run action' }))
    expect(await screen.findByTestId('step-up-modal')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'common.cancel' }))

    await expect(result).resolves.toBe('error')
    expect(calls).toEqual(['/api/v1/admin/users/u-1'])
  })

  it('renders its children when no challenge is pending', () => {
    render(
      <StepUpProvider>
        <span>child surface</span>
      </StepUpProvider>,
    )
    expect(screen.getByText('child surface')).toBeInTheDocument()
  })

  it('treats a typed denial as a challenge and anything else as no challenge', () => {
    expect(
      stepUpChallengeFromDetail({ code: 'step_up_required', action: 'role_change' }),
    ).toEqual({ code: 'step_up_required', action: 'role_change' })
    expect(stepUpChallengeFromDetail({ code: 'step_up_unavailable' })).toEqual({
      code: 'step_up_unavailable',
      action: '',
    })
    expect(stepUpChallengeFromDetail('forbidden')).toBeNull()
    expect(stepUpChallengeFromDetail({ code: 'other' })).toBeNull()
  })

  it('ships the step_up keys in all six locales', () => {
    for (const catalog of [en, de, el, es, fr, zhHans]) {
      expect(catalog.step_up.title).toBeTruthy()
      expect(catalog.step_up.passwordLabel).toBeTruthy()
      expect(catalog.step_up.submit).toBeTruthy()
      expect(catalog.step_up.actionRoleChange).toBeTruthy()
      expect(catalog.step_up.actionForceLogout).toBeTruthy()
    }
  })

  it('resolves false when no provider is mounted (never hangs)', async () => {
    resetStepUpController()
    await expect(
      resolveStepUp({ code: 'step_up_required', action: 'role_change' }),
    ).resolves.toBe(false)
  })
})
