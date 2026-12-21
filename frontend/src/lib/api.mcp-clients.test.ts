import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  getMcpServerDescriptor,
  listMcpClientAudit,
  listMcpClients,
  pairMcpClient,
  revokeMcpClient,
  rotateMcpClient,
} from './api/mcp-clients'
import { listMcpInfo } from './api/ai'
import {
  markProfileSettled,
  resetProfileGateForTests,
  setActiveProfile,
} from './api/client'

function fetchMockReturning(payload: unknown, status = 200) {
  return vi.fn(
    async () => new Response(JSON.stringify(payload), { status }),
  )
}

function callOf(fetchMock: { mock: { calls: readonly unknown[][] } }): {
  url: string
  init: RequestInit
} {
  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
  return { url, init }
}

beforeEach(() => {
  resetProfileGateForTests()
  markProfileSettled()
  setActiveProfile('profile-1')
})

afterEach(() => {
  setActiveProfile(null)
  vi.unstubAllGlobals()
})

describe('connected clients API wrapper', () => {
  test('listMcpClients GETs the session management list', async () => {
    const fetchMock = fetchMockReturning([])
    vi.stubGlobal('fetch', fetchMock)
    await expect(listMcpClients()).resolves.toEqual([])
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/me/mcp-clients')
    expect(init.method).toBeUndefined()
  })

  test('getMcpServerDescriptor GETs the canonical descriptor route', async () => {
    const descriptor = {
      name: 'study-assistant',
      version: '0.18.0',
      command: 'python -m studyassistant mcp',
      transport: 'stdio',
      instructions: 'local only',
      remote_enabled: false,
      local_only: true,
      stage_enabled: false,
      stage_platform_supported: true,
      descriptor_path: '/api/v1/mcp-server/descriptor',
      pairing_path: '/api/v1/me/mcp-clients/pair',
      exchange_path: '/api/v1/me/mcp-clients/exchange',
      tools: [],
    }
    const fetchMock = fetchMockReturning(descriptor)
    vi.stubGlobal('fetch', fetchMock)
    await expect(getMcpServerDescriptor()).resolves.toEqual(descriptor)
    expect(callOf(fetchMock).url).toBe('/api/v1/mcp-server/descriptor')
  })

  test('historical listMcpInfo helper reads the canonical descriptor route', async () => {
    const descriptor = {
      name: 'study-assistant',
      version: '0.18.0',
      command: 'python -m studyassistant mcp',
      transport: 'stdio',
      instructions: 'local only',
      remote_enabled: false,
      local_only: true,
      stage_enabled: false,
      stage_platform_supported: true,
      descriptor_path: '/api/v1/mcp-server/descriptor',
      pairing_path: '/api/v1/me/mcp-clients/pair',
      exchange_path: '/api/v1/me/mcp-clients/exchange',
      tools: [],
    }
    const fetchMock = fetchMockReturning(descriptor)
    vi.stubGlobal('fetch', fetchMock)
    await expect(listMcpInfo()).resolves.toEqual(descriptor)
    expect(callOf(fetchMock).url).toBe('/api/v1/mcp-server/descriptor')
  })

  test('pairMcpClient POSTs JSON to /pair and never calls /exchange', async () => {
    const body = {
      client_id: 'claude-code',
      client_kind: 'harness' as const,
      client_label: 'Claude Code',
      scopes: ['study.read' as const],
      allowed_course_ids: ['course-1'],
      allowed_node_ids: null,
      ttl_seconds: 300,
    }
    const result = {
      code: 'PAIRING_CODE_ONCE',
      client_id: 'claude-code',
      client_kind: 'harness',
      scopes: ['study.read'],
      expires_at: '2026-12-19T10:05:00Z',
    }
    const fetchMock = fetchMockReturning(result)
    vi.stubGlobal('fetch', fetchMock)
    await expect(pairMcpClient(body)).resolves.toEqual(result)
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/me/mcp-clients/pair')
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual(body)
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(
      (fetchMock.mock.calls as unknown[][]).some(([calledUrl]) =>
        String(calledUrl).includes('/exchange'),
      ),
    ).toBe(false)
  })

  test('rotateMcpClient POSTs to the binding rotate route with no body', async () => {
    const token = {
      binding_id: 'b-1',
      token: 'TOKEN_ONCE',
      client_id: 'claude-code',
      client_kind: 'harness',
      profile_id: 'profile-1',
      scopes: ['study.read'],
      expires_at: '2027-01-18T10:00:00Z',
      epoch: 2,
    }
    const fetchMock = fetchMockReturning(token)
    vi.stubGlobal('fetch', fetchMock)
    await expect(rotateMcpClient('b-1')).resolves.toEqual(token)
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/me/mcp-clients/b-1/rotate')
    expect(init.method).toBe('POST')
    expect(init.body).toBeUndefined()
  })

  test('revokeMcpClient POSTs to the binding revoke route', async () => {
    const revoked = { id: 'b-1', status: 'revoked' }
    const fetchMock = fetchMockReturning(revoked)
    vi.stubGlobal('fetch', fetchMock)
    await expect(revokeMcpClient('b-1')).resolves.toEqual(revoked)
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/me/mcp-clients/b-1/revoke')
    expect(init.method).toBe('POST')
  })

  test('listMcpClientAudit encodes optional binding_id and limit query params', async () => {
    const fetchMock = fetchMockReturning([])
    vi.stubGlobal('fetch', fetchMock)
    await listMcpClientAudit()
    expect(callOf(fetchMock).url).toBe('/api/v1/me/mcp-clients/audit')
    fetchMock.mockClear()
    await listMcpClientAudit('b-1', 25)
    expect(callOf(fetchMock).url).toBe(
      '/api/v1/me/mcp-clients/audit?binding_id=b-1&limit=25',
    )
  })

  test('surface errors as ApiError with status and request id', async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            detail: { code: 'epoch_unavailable', message: 'not ready', request_id: 'req-9' },
          }),
          { status: 503, headers: { 'X-Request-ID': 'req-header' } },
        ),
    )
    vi.stubGlobal('fetch', fetchMock)
    await expect(listMcpClients()).rejects.toMatchObject({
      status: 503,
      code: 'epoch_unavailable',
      requestId: 'req-9',
    })
  })

  test('the browser module exposes no exchange call', async () => {
    const api = await import('./api/mcp-clients')
    const exported = Object.keys(api)
    expect(exported.some((name) => /exchange/i.test(name))).toBe(false)
    const functions = Object.values(api).filter(
      (value) => typeof value === 'function',
    ) as Array<(...args: unknown[]) => unknown>
    for (const fn of functions) {
      expect(fn.toString()).not.toContain('/exchange')
    }
  })
})
