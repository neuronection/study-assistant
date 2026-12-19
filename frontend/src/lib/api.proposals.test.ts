import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  approveProposal,
  getProposal,
  listProposals,
  rejectProposal,
} from './api/proposals'
import {
  ApiError,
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

const PROPOSAL = {
  id: 'proposal-1',
  kind: 'note',
  status: 'pending',
  created_via: 'external_harness',
  client_id: 'claude-code',
  client_kind: 'harness',
  binding_id: 'binding-1',
  course_id: 'course-1',
  course_title: 'Calculus',
  node_id: null,
  node_title: null,
  preview: {
    kind: 'note',
    title: 'Derivative notes',
    body_md: 'A derivative measures change.',
    body_truncated: false,
    tags: [],
    card_kind: null,
    front_md: null,
    back_md: null,
    front_truncated: false,
    back_truncated: false,
  },
  evidence_links: [],
  approval_path: '/proposals?proposal=proposal-1',
  result_kind: null,
  result_id: null,
  stale_reason: null,
  created_at: '2026-12-19T10:00:00Z',
  expires_at: '2026-12-26T10:00:00Z',
  decided_at: null,
}

beforeEach(() => {
  resetProfileGateForTests()
  markProfileSettled()
  setActiveProfile('profile-1')
})

afterEach(() => {
  setActiveProfile(null)
  document.cookie = 'sa_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  vi.unstubAllGlobals()
})

describe('Study proposals API wrapper', () => {
  test('lists proposals with encoded filters and never caches the response', async () => {
    const fetchMock = fetchMockReturning({ items: [PROPOSAL], next_cursor: 'next' })
    vi.stubGlobal('fetch', fetchMock)
    const result = await listProposals({
      status: 'pending',
      kind: 'note',
      course_id: 'course 1',
      node_id: 'node/2',
      limit: 25,
      cursor: 'abc+/=',
    })
    expect(result.items[0].id).toBe('proposal-1')
    const { url, init } = callOf(fetchMock)
    expect(url).toBe(
      '/api/v1/proposals?status=pending&kind=note&course_id=course+1&node_id=node%2F2&limit=25&cursor=abc%2B%2F%3D',
    )
    expect(init.cache).toBe('no-store')
    expect(init.method).toBeUndefined()
    expect(new Headers(init.headers).get('X-Profile-Id')).toBe('profile-1')
  })

  test('lists proposals without a query string when unparameterized', async () => {
    const fetchMock = fetchMockReturning({ items: [], next_cursor: null })
    vi.stubGlobal('fetch', fetchMock)
    await expect(listProposals()).resolves.toEqual({ items: [], next_cursor: null })
    expect(callOf(fetchMock).url).toBe('/api/v1/proposals')
  })

  test('gets one proposal by encoded id with no-store', async () => {
    const fetchMock = fetchMockReturning(PROPOSAL)
    vi.stubGlobal('fetch', fetchMock)
    await expect(getProposal('proposal/1')).resolves.toEqual(PROPOSAL)
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/proposals/proposal%2F1')
    expect(init.cache).toBe('no-store')
  })

  test('approves and rejects with POST, CSRF header and no request body', async () => {
    document.cookie = 'sa_csrf=csrf-token'
    const fetchMock = fetchMockReturning({ ...PROPOSAL, status: 'approved' })
    vi.stubGlobal('fetch', fetchMock)
    await expect(approveProposal('proposal-1')).resolves.toMatchObject({
      status: 'approved',
    })
    let call = callOf(fetchMock)
    expect(call.url).toBe('/api/v1/proposals/proposal-1/approve')
    expect(call.init.method).toBe('POST')
    expect(call.init.body).toBeUndefined()
    expect(call.init.cache).toBe('no-store')
    const headers = new Headers(call.init.headers)
    expect(headers.get('X-CSRF-Token')).toBe('csrf-token')
    expect(headers.get('Content-Type')).toBeNull()

    const rejectMock = fetchMockReturning({ ...PROPOSAL, status: 'rejected' })
    vi.stubGlobal('fetch', rejectMock)
    await expect(rejectProposal('proposal-1')).resolves.toMatchObject({
      status: 'rejected',
    })
    call = callOf(rejectMock)
    expect(call.url).toBe('/api/v1/proposals/proposal-1/reject')
    expect(call.init.method).toBe('POST')
    expect(call.init.body).toBeUndefined()
    expect(call.init.cache).toBe('no-store')
  })

  test('surfaces structured conflict errors with code and request id', async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            detail: {
              code: 'proposal_stale',
              message: 'proposal is stale',
              request_id: 'req-conflict',
            },
          }),
          { status: 409 },
        ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const error = await approveProposal('proposal-1').catch((caught) => caught)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 409,
      code: 'proposal_stale',
      requestId: 'req-conflict',
      message: 'proposal is stale',
    })
  })
})
