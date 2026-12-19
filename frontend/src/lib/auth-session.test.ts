import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { audioCacheName, audioStateKey } from './audio-offline'
import { bootSession, getCurrentUser, logoutSession, setCurrentUser } from './auth-session'
import { queryClient } from './query-client'
import { rememberSessionScope, resetSessionScopeForTests } from './session-scope'
import { installFakeCaches } from '@/test/caches'

const { apiFetch, tryRefreshSession } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  tryRefreshSession: vi.fn(),
}))

vi.mock('./api/client', () => ({
  apiFetch,
  tryRefreshSession,
  UNAUTHENTICATED_EVENT: 'nx:unauthenticated',
}))

const SCOPE = 'u:user-1:p:profile-a'
const USER = {
  id: 'user-1',
  email: 'ada@example.com',
  full_name: 'Ada',
  is_admin: true,
  is_active: true,
}

function setBridgeCode(code: string | null | Error): ReturnType<typeof vi.fn> {
  const issueShellCode = vi.fn()
  if (code instanceof Error) {
    issueShellCode.mockRejectedValue(code)
  } else {
    issueShellCode.mockResolvedValue(code)
  }
  window.pywebview = {
    api: {
      pick_folder: vi.fn().mockResolvedValue(null),
      issue_shell_code: issueShellCode,
    },
  }
  return issueShellCode
}

describe('logoutSession', () => {
  beforeEach(() => {
    resetSessionScopeForTests()
    setCurrentUser(null)
    window.localStorage.clear()
    apiFetch.mockReset().mockResolvedValue(new Response(null, { status: 204 }))
    tryRefreshSession.mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  test('purges the scoped audio cache and state before announcing the loss', async () => {
    const storage = installFakeCaches()
    rememberSessionScope(SCOPE)
    await storage.open(audioCacheName(SCOPE))
    window.localStorage.setItem(audioStateKey(SCOPE), 'state')
    window.localStorage.setItem('sa-first-event.local.first_review', '1')
    setCurrentUser({
      id: 'user-1',
      email: 'ada@example.com',
      full_name: 'Ada',
      is_admin: true,
      is_active: true,
    })

    await logoutSession()

    expect(getCurrentUser()).toBeNull()
    expect(await caches.keys()).not.toContain(audioCacheName(SCOPE))
    expect(window.localStorage.getItem(audioStateKey(SCOPE))).toBeNull()
    expect(
      window.localStorage.getItem('sa-first-event.local.first_review'),
    ).toBeNull()
  })

  test('clears the shared query cache on logout and on a user switch', async () => {
    const key = ['providers', 'user']
    setCurrentUser(USER)
    queryClient.setQueryData(key, [{ name: 'Old Account Provider', masked_key: '••••old1' }])

    await logoutSession()
    expect(queryClient.getQueryData(key)).toBeUndefined()

    setCurrentUser(USER)
    queryClient.setQueryData(key, [{ name: 'First User Provider' }])
    setCurrentUser({ ...USER, id: 'user-2', email: 'grace@example.com' })
    expect(queryClient.getQueryData(key)).toBeUndefined()
  })
})

describe('bootSession', () => {
  const consoleSpies: Array<ReturnType<typeof vi.spyOn>> = []

  beforeEach(() => {
    resetSessionScopeForTests()
    setCurrentUser(null)
    window.localStorage.clear()
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/')
    delete window.pywebview
    apiFetch.mockReset()
    tryRefreshSession.mockReset().mockResolvedValue(false)
    for (const method of ['log', 'info', 'warn', 'error'] as const) {
      consoleSpies.push(vi.spyOn(console, method).mockImplementation(() => {}))
    }
  })

  afterEach(() => {
    for (const spy of consoleSpies) spy.mockRestore()
    consoleSpies.splice(0)
    delete window.pywebview
    vi.unstubAllGlobals()
  })

  test('exchanges a one-time pywebview bridge code in a same-origin JSON body', async () => {
    const code = 'one-time-code-0123456789'
    const issueShellCode = setBridgeCode(code)
    let meCalls = 0
    apiFetch.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/me') {
        meCalls += 1
        if (meCalls === 1) return new Response(null, { status: 401 })
        return new Response(JSON.stringify(USER), { status: 200 })
      }
      if (url === '/api/v1/auth/desktop/exchange') {
        return new Response(JSON.stringify(USER), { status: 200 })
      }
      return new Response(null, { status: 404 })
    })

    expect(await bootSession()).toBe(true)
    expect(getCurrentUser()).toEqual(USER)
    expect(issueShellCode).toHaveBeenCalledTimes(1)
    const exchangeCalls = apiFetch.mock.calls.filter(
      ([url]) => url === '/api/v1/auth/desktop/exchange',
    )
    expect(exchangeCalls).toHaveLength(1)
    const init = exchangeCalls[0][1] as RequestInit
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json')
    expect(JSON.parse(String(init.body))).toEqual({ code })
    expect(window.location.search).toBe('')
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
    const logged = consoleSpies
      .flatMap((spy) => spy.mock.calls)
      .flat(2)
      .map((value: unknown) => String(value))
      .join('\n')
    expect(logged).not.toContain(code)
  })

  test('falls back to the login gate without a pywebview bridge or code', async () => {
    apiFetch.mockResolvedValue(new Response(null, { status: 401 }))

    expect(await bootSession()).toBe(false)
    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(apiFetch.mock.calls[0][0]).toBe('/api/v1/auth/me')
    expect(window.sessionStorage.length).toBe(0)

    apiFetch.mockClear()
    window.pywebview = {}
    expect(await bootSession()).toBe(false)
    expect(apiFetch).toHaveBeenCalledTimes(1)

    apiFetch.mockClear()
    setBridgeCode(null)
    expect(await bootSession()).toBe(false)
    expect(apiFetch).toHaveBeenCalledTimes(1)

    apiFetch.mockClear()
    setBridgeCode(new Error('bridge unavailable'))
    expect(await bootSession()).toBe(false)
    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(getCurrentUser()).toBeNull()
  })

  test('re-arms the shell after restart when desktop exchange answers 403', async () => {
    const exchangeCode = 'exchange-code-0123456789'
    const rearmCode = 'rearm-code-0123456789'
    const issueShellCode = setBridgeCode(exchangeCode)
    issueShellCode
      .mockReset()
      .mockResolvedValueOnce(exchangeCode)
      .mockResolvedValueOnce(rearmCode)
    let meCalls = 0
    apiFetch.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/me') {
        meCalls += 1
        if (meCalls === 1) return new Response(null, { status: 403 })
        return new Response(JSON.stringify(USER), { status: 200 })
      }
      if (url === '/api/v1/auth/desktop/exchange') {
        return new Response(JSON.stringify({ detail: 'Already authenticated' }), {
          status: 403,
        })
      }
      if (url === '/api/v1/shell/exchange') {
        return new Response(JSON.stringify({ detail: 'Shell armed' }), { status: 200 })
      }
      return new Response(null, { status: 404 })
    })

    expect(await bootSession()).toBe(true)
    expect(getCurrentUser()).toEqual(USER)
    expect(issueShellCode).toHaveBeenCalledTimes(2)
    expect(apiFetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/auth/me',
      '/api/v1/auth/desktop/exchange',
      '/api/v1/shell/exchange',
      '/api/v1/auth/me',
    ])
    const exchangeInit = apiFetch.mock.calls[1][1] as RequestInit
    expect(exchangeInit.method).toBe('POST')
    expect(exchangeInit.credentials).toBe('same-origin')
    expect(new Headers(exchangeInit.headers).get('Content-Type')).toBe('application/json')
    expect(JSON.parse(String(exchangeInit.body))).toEqual({ code: exchangeCode })
    const rearmInit = apiFetch.mock.calls[2][1] as RequestInit
    expect(rearmInit.method).toBe('POST')
    expect(rearmInit.credentials).toBe('same-origin')
    expect(new Headers(rearmInit.headers).get('Content-Type')).toBe('application/json')
    expect(JSON.parse(String(rearmInit.body))).toEqual({ code: rearmCode })
    expect(window.location.search).toBe('')
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
    const logged = consoleSpies
      .flatMap((spy) => spy.mock.calls)
      .flat(2)
      .map((value: unknown) => String(value))
      .join('\n')
    expect(logged).not.toContain(exchangeCode)
    expect(logged).not.toContain(rearmCode)
  })

  test('falls back to login when shell re-arm or exchange code is refused', async () => {
    const issueShellCode = setBridgeCode('first-code')
    issueShellCode
      .mockReset()
      .mockResolvedValueOnce('first-code')
      .mockResolvedValueOnce('second-code')
    apiFetch.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/me') return new Response(null, { status: 403 })
      if (url === '/api/v1/auth/desktop/exchange') {
        return new Response(JSON.stringify({ detail: 'Already authenticated' }), {
          status: 403,
        })
      }
      if (url === '/api/v1/shell/exchange') return new Response(null, { status: 403 })
      return new Response(null, { status: 404 })
    })

    expect(await bootSession()).toBe(false)
    expect(getCurrentUser()).toBeNull()
    expect(apiFetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/auth/me',
      '/api/v1/auth/desktop/exchange',
      '/api/v1/shell/exchange',
    ])

    apiFetch.mockReset()
    issueShellCode.mockReset().mockResolvedValue('wrong-code')
    apiFetch.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/me') return new Response(null, { status: 403 })
      if (url === '/api/v1/auth/desktop/exchange') return new Response(null, { status: 401 })
      return new Response(null, { status: 404 })
    })
    expect(await bootSession()).toBe(false)
    expect(apiFetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/auth/me',
      '/api/v1/auth/desktop/exchange',
    ])
    expect(issueShellCode).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.length).toBe(0)
  })

  test('live session short-circuits before requesting a bridge code', async () => {
    const issueShellCode = setBridgeCode('unused-code')
    apiFetch.mockResolvedValue(new Response(JSON.stringify(USER), { status: 200 }))

    expect(await bootSession()).toBe(true)
    expect(issueShellCode).not.toHaveBeenCalled()
    expect(apiFetch).toHaveBeenCalledTimes(1)
  })
})
