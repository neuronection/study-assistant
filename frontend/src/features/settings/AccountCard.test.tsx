import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import i18next from 'i18next'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { AccountCard } from './AccountCard'
import { audioCacheName, audioStateKey } from '@/lib/audio-offline'
import { rememberSessionScope, resetSessionScopeForTests } from '@/lib/session-scope'
import { installFakeCaches } from '@/test/caches'

const listMySessions = vi.fn()
const revokeMySession = vi.fn()
const revokeOtherSessions = vi.fn()
const changeMyPassword = vi.fn()
const deleteMyAccount = vi.fn()
const setCurrentUser = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listMySessions: () => listMySessions(),
    revokeMySession: (...args: unknown[]) => revokeMySession(...(args as [string])),
    revokeOtherSessions: () => revokeOtherSessions(),
    changeMyPassword: (...args: unknown[]) =>
      changeMyPassword(...(args as [string, string])),
    deleteMyAccount: (...args: unknown[]) => deleteMyAccount(...(args as [string])),
  }
})

vi.mock('@/lib/auth-session', () => ({
  getCurrentUser: vi.fn(),
  setCurrentUser: (...args: unknown[]) => setCurrentUser(...args),
}))

const SESSIONS = [
  {
    id: 'fam-1',
    client_label: 'Firefox on Linux',
    ip: '203.0.113.10',
    user_agent: 'Mozilla/5.0 Firefox/128.0 on Linux',
    last_seen_at: '2026-09-01T12:00:00Z',
    created_at: '2026-09-01T10:00:00Z',
    expires_at: '2099-10-01T10:00:00Z',
    revoked_at: null,
    current: true,
  },
  {
    id: 'fam-2',
    client_label: 'Phone',
    ip: null,
    user_agent: null,
    last_seen_at: null,
    created_at: null,
    expires_at: '2099-10-01T10:00:00Z',
    revoked_at: null,
    current: false,
  },
  {
    id: 'fam-3',
    client_label: 'Old laptop',
    ip: null,
    user_agent: null,
    last_seen_at: '2026-08-15T10:00:00Z',
    created_at: '2026-08-01T10:00:00Z',
    expires_at: '2026-09-01T10:00:00Z',
    revoked_at: '2026-08-15T10:00:00Z',
    current: false,
  },
]

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const result = render(
    <QueryClientProvider client={client}>
      <AccountCard />
    </QueryClientProvider>,
  )
  return { ...result, client }
}

function sessionRows(): HTMLElement[] {
  return Array.from(
    document.querySelectorAll<HTMLElement>('[data-as="account-session-row"]'),
  )
}

describe('AccountCard', () => {
  beforeEach(() => {
    resetSessionScopeForTests()
    listMySessions.mockReset()
    revokeMySession.mockReset()
    revokeOtherSessions.mockReset()
    changeMyPassword.mockReset()
    deleteMyAccount.mockReset()
    setCurrentUser.mockReset()
    listMySessions.mockResolvedValue(SESSIONS)
    revokeMySession.mockResolvedValue(undefined)
    revokeOtherSessions.mockResolvedValue({ revoked: 1 })
    changeMyPassword.mockResolvedValue({
      id: 'u-admin',
      email: 'ada@example.com',
      full_name: 'Ada Lovelace',
      is_admin: true,
      is_active: true,
    })
    deleteMyAccount.mockResolvedValue(undefined)
  })

  afterEach(async () => {
    vi.unstubAllGlobals()
    await i18next.changeLanguage('en')
  })

  test('signing out the current session purges the scoped audio cache', async () => {
    const scope = 'u:user-1:p:profile-a'
    const storage = installFakeCaches()
    rememberSessionScope(scope)
    await storage.open(audioCacheName(scope))
    window.localStorage.setItem(audioStateKey(scope), 'state')

    renderCard()
    await screen.findByText('Firefox on Linux')
    const rows = sessionRows()
    fireEvent.click(within(rows[0]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))

    await waitFor(() => expect(setCurrentUser).toHaveBeenCalledWith(null))
    await waitFor(async () =>
      expect(await caches.keys()).not.toContain(audioCacheName(scope))
    )
    expect(window.localStorage.getItem(audioStateKey(scope))).toBeNull()
  })

  test('lists sessions with the current marker and revoked state', async () => {
    renderCard()
    await screen.findByText('Firefox on Linux')
    const rows = sessionRows()
    expect(rows).toHaveLength(3)
    expect(screen.getByText('this device')).toBeInTheDocument()
    expect(rows[0]).toHaveAttribute('aria-current', 'true')
    expect(screen.getByText('Phone')).toBeInTheDocument()
    expect(screen.getByText('Old laptop')).toBeInTheDocument()
    const revokedBadge = rows[2].querySelector('[data-as="account-session-revoked"]')
    expect(revokedBadge).toHaveTextContent('Signed out')
    expect(rows[2].querySelector('[data-as="account-session-badges"]')).toBeNull()
    expect(rows[2]).toHaveAttribute('data-revoked', 'true')
    expect(within(rows[2]).queryByRole('button')).toBeNull()
    expect(screen.getAllByRole('button', { name: /^Sign out — / })).toHaveLength(2)
  })

  test('renders session IP, device, last seen, created and expiry with graceful nulls', async () => {
    renderCard()
    await screen.findByText('Firefox on Linux')
    const rows = sessionRows()
    const current = rows[0]
    expect(within(current).getByText('IP 203.0.113.10')).toBeInTheDocument()
    expect(
      within(current).getByText('Device Mozilla/5.0 Firefox/128.0 on Linux'),
    ).toBeInTheDocument()
    expect(within(current).getByText(/^Last seen /)).not.toHaveTextContent(
      /—$/,
    )
    expect(within(current).getByText(/^Signed in /)).toBeInTheDocument()
    expect(within(current).getByText(/^Expires /)).toBeInTheDocument()

    const other = rows[1]
    expect(within(other).getByText('Phone')).toBeInTheDocument()
    expect(within(other).getByText('IP —')).toBeInTheDocument()
    expect(within(other).getByText('Device —')).toBeInTheDocument()
    expect(within(other).getByText('Last seen —')).toBeInTheDocument()
  })

  test('sign out other sessions calls the endpoint, keeps the current session and refetches', async () => {
    listMySessions
      .mockResolvedValueOnce(SESSIONS)
      .mockResolvedValueOnce(
        SESSIONS.map((session) =>
          session.id === 'fam-2'
            ? {
                ...session,
                revoked_at: '2026-09-02T10:00:00Z',
                ip: null,
                user_agent: null,
              }
            : session,
        ),
      )
    const events = vi.fn()
    window.addEventListener('nx:unauthenticated', events)
    renderCard()
    await screen.findByText('Phone')
    fireEvent.click(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    )
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText('Sign out other sessions?'),
    ).toBeInTheDocument()
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Sign out other sessions' }),
    )

    await waitFor(() => expect(revokeOtherSessions).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(listMySessions).toHaveBeenCalledTimes(2))
    expect(setCurrentUser).not.toHaveBeenCalled()
    expect(events).not.toHaveBeenCalled()
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Other sessions signed out.',
    )
    expect(within(sessionRows()[0]).getByText('this device')).toBeInTheDocument()
    expect(sessionRows()[1]).toHaveAttribute('data-revoked', 'true')
    expect(screen.getByRole('heading', { name: 'Sessions' })).toHaveFocus()
    window.removeEventListener('nx:unauthenticated', events)
  })

  test('declining the sign-out-others dialog calls nothing and restores focus', async () => {
    renderCard()
    await screen.findByText('Phone')
    const opener = screen.getByRole('button', {
      name: 'Sign out other sessions',
    })
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(revokeOtherSessions).not.toHaveBeenCalled()
    expect(setCurrentUser).not.toHaveBeenCalled()
    expect(opener).toHaveFocus()
  })

  test('sign out other sessions is disabled with a hint when only the current session is active', async () => {
    listMySessions.mockResolvedValue([SESSIONS[0]])
    renderCard()
    await screen.findByText('Firefox on Linux')
    const button = screen.getByRole('button', {
      name: 'Sign out other sessions',
    })
    expect(button).toBeDisabled()
    const hint = screen.getByText('No other active sessions to sign out.')
    expect(button).toHaveAttribute('aria-describedby', hint.id)
    fireEvent.click(button)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  test('sign out other sessions ignores revoked and expired sessions', async () => {
    listMySessions.mockResolvedValue([
      SESSIONS[0],
      {
        ...SESSIONS[1],
        id: 'fam-expired',
        client_label: 'Expired phone',
        expires_at: '2020-01-01T00:00:00Z',
      },
      SESSIONS[2],
    ])
    renderCard()
    await screen.findByText('Expired phone')
    const button = screen.getByRole('button', {
      name: 'Sign out other sessions',
    })
    expect(button).toBeDisabled()
    expect(
      screen.getByText('No other active sessions to sign out.'),
    ).toBeInTheDocument()
  })

  test('disables sign out other sessions while the request is pending', async () => {
    let settle: () => void = () => {}
    revokeOtherSessions.mockImplementation(
      () =>
        new Promise<{ revoked: number }>((resolve) => {
          settle = () => resolve({ revoked: 1 })
        }),
    )
    renderCard()
    await screen.findByText('Phone')
    fireEvent.click(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Sign out other sessions' }),
    )
    const busy = await screen.findByRole('button', {
      name: 'Signing out other sessions…',
    })
    expect(busy).toBeDisabled()
    expect(busy).toHaveAttribute('aria-busy', 'true')
    settle()
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Sign out other sessions' }),
      ).toBeEnabled(),
    )
  })

  test('a failed sign out other sessions shows an error and stays signed in', async () => {
    const { ApiError } = await import('@/lib/api')
    revokeOtherSessions.mockRejectedValue(new ApiError('nope', 500))
    renderCard()
    await screen.findByText('Phone')
    fireEvent.click(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Sign out other sessions' }),
    )
    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent('Could not sign out other sessions — try again.')
    expect(setCurrentUser).not.toHaveBeenCalled()
    expect(within(sessionRows()[0]).getByText('this device')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    ).toBeEnabled()
    expect(screen.getByRole('heading', { name: 'Sessions' })).toHaveFocus()
  })

  test('does not announce other sessions signed out when the server revokes zero', async () => {
    revokeOtherSessions.mockResolvedValue({ revoked: 0 })
    renderCard()
    await screen.findByText('Phone')
    fireEvent.click(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Sign out other sessions' }),
    )
    await waitFor(() => expect(revokeOtherSessions).toHaveBeenCalledTimes(1))
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('No other sessions were signed out.')
    expect(status).not.toHaveTextContent(/^Other sessions signed out\.$/)
    expect(setCurrentUser).not.toHaveBeenCalled()
  })

  test('a successful revoke announces the result and keeps focus on the list', async () => {
    listMySessions
      .mockResolvedValueOnce(SESSIONS)
      .mockResolvedValueOnce(
        SESSIONS.map((session) =>
          session.id === 'fam-2'
            ? { ...session, revoked_at: '2026-09-02T10:00:00Z' }
            : session,
        ),
      )
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    fireEvent.click(within(rows[1]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))

    await waitFor(() =>
      expect(sessionRows()[1]).toHaveAttribute('data-revoked', 'true'),
    )
    expect(within(sessionRows()[1]).queryByRole('button')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Session signed out.')
    expect(screen.getByRole('heading', { name: 'Sessions' })).toHaveFocus()
  })

  test('revoking a session asks for confirmation first', async () => {
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    fireEvent.click(within(rows[1]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Sign out this session?')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(revokeMySession).toHaveBeenCalledWith('fam-2'))
  })

  test('marks the row whose revoke is in flight', async () => {
    let settle: () => void = () => {}
    revokeMySession.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          settle = resolve
        }),
    )
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    fireEvent.click(within(rows[1]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    const busy = await within(rows[1]).findByRole('button', {
      name: 'Signing out… — Phone',
    })
    expect(busy).toBeDisabled()
    expect(busy).toHaveAttribute('aria-busy', 'true')
    expect(within(rows[0]).getByRole('button', { name: /Sign out/ })).toBeEnabled()
    settle()
    await waitFor(() => expect(revokeMySession).toHaveBeenCalledWith('fam-2'))
  })

  test('declining the confirm dialog revokes nothing and restores focus', async () => {
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    const opener = within(rows[1]).getByRole('button', { name: /Sign out/ })
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(revokeMySession).not.toHaveBeenCalled()
    expect(opener).toHaveFocus()
  })

  test('localizes the confirm Cancel action in Greek', async () => {
    await i18next.changeLanguage('el')
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    const opener = within(rows[1]).getByRole('button')
    fireEvent.click(opener)
    let dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('button', { name: 'Ακύρωση' }),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ακύρωση' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    const others = screen.getByRole('button', {
      name: 'Αποσύνδεση άλλων συνεδριών',
    })
    fireEvent.click(others)
    dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('button', { name: 'Ακύρωση' }),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ακύρωση' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(revokeMySession).not.toHaveBeenCalled()
    expect(revokeOtherSessions).not.toHaveBeenCalled()
  })

  test('revoking the current session warns and signs the app out', async () => {
    renderCard()
    await screen.findByText('Firefox on Linux')
    const rows = sessionRows()
    fireEvent.click(within(rows[0]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText(/you will be signed out here/i),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(revokeMySession).toHaveBeenCalledWith('fam-1'))
    await waitFor(() => expect(setCurrentUser).toHaveBeenCalledWith(null))
  })

  test('a failed session listing shows an accessible error with Retry and recovers', async () => {
    let resolveRetry: (sessions: typeof SESSIONS) => void = () => {}
    listMySessions
      .mockRejectedValueOnce(new Error('boom secret detail'))
      .mockImplementationOnce(
        () =>
          new Promise<typeof SESSIONS>((resolve) => {
            resolveRetry = resolve
          }),
      )
    renderCard()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Something went wrong — try again.')
    expect(alert).not.toHaveTextContent('boom')
    expect(alert).not.toHaveTextContent('secret detail')
    expect(sessionRows()).toHaveLength(0)
    expect(
      screen.queryByRole('button', { name: 'Sign out other sessions' }),
    ).not.toBeInTheDocument()
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(listMySessions).toHaveBeenCalledTimes(2))
    const busy = await screen.findByRole('button', {
      name: 'Loading sessions…',
    })
    expect(busy).toBeDisabled()
    expect(busy).toHaveAttribute('aria-busy', 'true')
    resolveRetry(SESSIONS)
    expect(await screen.findByText('Firefox on Linux')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(sessionRows()).toHaveLength(3)
    expect(
      screen.getByRole('button', { name: 'Sign out other sessions' }),
    ).toBeInTheDocument()
  })

  test('a failed revoke surfaces the generic error', async () => {
    const { ApiError } = await import('@/lib/api')
    revokeMySession.mockRejectedValue(new ApiError('nope', 500))
    renderCard()
    await screen.findByText('Phone')
    const rows = sessionRows()
    fireEvent.click(within(rows[1]).getByRole('button', { name: /Sign out/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent('Something went wrong — try again.')
  })

  test('password change gates below 10 characters and clears on success', async () => {
    renderCard()
    const current = screen.getByLabelText('Current password')
    const next = screen.getByLabelText('New password')
    const submit = screen.getByRole('button', { name: 'Change password' })
    expect(submit).toBeDisabled()
    fireEvent.change(next, { target: { value: 'short' } })
    expect(submit).toBeDisabled()
    fireEvent.change(current, { target: { value: 'old-secret-1' } })
    fireEvent.change(next, { target: { value: 'new-secret-12' } })
    expect(submit).toBeEnabled()
    fireEvent.click(submit)
    await waitFor(() =>
      expect(changeMyPassword).toHaveBeenCalledWith('old-secret-1', 'new-secret-12'),
    )
    await waitFor(() => expect(current).toHaveValue(''))
    await waitFor(() => expect(next).toHaveValue(''))
    expect(await screen.findByText('Password changed.')).toBeInTheDocument()
    expect(setCurrentUser).toHaveBeenCalledWith(
      expect.objectContaining({ email: 'ada@example.com' }),
    )
  })

  test('wrong current password surfaces a friendly error', async () => {
    const { ApiError } = await import('@/lib/api')
    changeMyPassword.mockRejectedValue(new ApiError('Invalid password', 403))
    renderCard()
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'wrong' },
    })
    fireEvent.change(screen.getByLabelText('New password'), {
      target: { value: 'new-secret-12' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByText('Incorrect password.')).toBeInTheDocument()
  })

  test('delete account requires the password confirmation', async () => {
    renderCard()
    const del = screen.getByLabelText('Confirm with your password')
    const submit = screen.getByRole('button', { name: 'Delete account' })
    expect(submit).toBeDisabled()
    fireEvent.change(del, { target: { value: 'hunter2-long-enough' } })
    expect(submit).toBeEnabled()
    fireEvent.click(submit)
    await waitFor(() =>
      expect(deleteMyAccount).toHaveBeenCalledWith('hunter2-long-enough'),
    )
    await waitFor(() => expect(setCurrentUser).toHaveBeenCalledWith(null))
  })

  test('delete account clears cached personal AI settings', async () => {
    const { client } = renderCard()
    client.setQueryData(['providers', 'user'], [
      { id: 'p-old', name: 'Old Account Provider', masked_key: '••••old1' },
    ])
    await screen.findByText('Firefox on Linux')
    fireEvent.change(screen.getByLabelText('Confirm with your password'), {
      target: { value: 'hunter2-long-enough' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Delete account' }))
    await waitFor(() => expect(deleteMyAccount).toHaveBeenCalled())
    await waitFor(() =>
      expect(client.getQueryData(['providers', 'user'])).toBeUndefined()
    )
  })
})
