import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  claimStagedSelection,
  consumeStagedSelection,
  discardStagedSelection,
  getStagedSelection,
  listStagedSelections,
} from './api/stagedSelections'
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

const ITEM = {
  id: 'receipt-1',
  status: 'staged',
  expire_reason: null,
  created_via: 'external_harness',
  client_id: 'claude-code',
  client_kind: 'harness',
  intent: 'explain',
  selection_kind: 'text',
  has_question: true,
  byte_size: 42,
  suggested_course_id: 'course-1',
  suggested_node_id: null,
  claim_path: '/selections?receipt=receipt-1',
  result_evidence_id: null,
  created_at: '2026-12-20T10:00:00Z',
  expires_at: '2026-12-20T10:10:00Z',
  claimed_at: null,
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

describe('Study staged selections API wrapper', () => {
  test('lists staged selections with encoded filters and never caches the response', async () => {
    const fetchMock = fetchMockReturning({ items: [ITEM], next_cursor: 'next' })
    vi.stubGlobal('fetch', fetchMock)
    const result = await listStagedSelections({
      status: 'pending',
      limit: 50,
      cursor: 'abc+/=',
    })
    expect(result.items[0].id).toBe('receipt-1')
    const { url, init } = callOf(fetchMock)
    expect(url).toBe(
      '/api/v1/staged-selections?status=pending&limit=50&cursor=abc%2B%2F%3D',
    )
    expect(init.cache).toBe('no-store')
    expect(init.method).toBeUndefined()
    expect(new Headers(init.headers).get('X-Profile-Id')).toBe('profile-1')
  })

  test('lists without a query string when unparameterized', async () => {
    const fetchMock = fetchMockReturning({ items: [], next_cursor: null })
    vi.stubGlobal('fetch', fetchMock)
    await expect(listStagedSelections()).resolves.toEqual({
      items: [],
      next_cursor: null,
    })
    expect(callOf(fetchMock).url).toBe('/api/v1/staged-selections')
  })

  test('gets one staged selection by encoded receipt id with no-store', async () => {
    const fetchMock = fetchMockReturning(ITEM)
    vi.stubGlobal('fetch', fetchMock)
    await expect(getStagedSelection('receipt/1')).resolves.toEqual(ITEM)
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/staged-selections/receipt%2F1')
    expect(init.cache).toBe('no-store')
  })

  test('claims with POST JSON containing only the nonce, CSRF header and no-store', async () => {
    document.cookie = 'sa_csrf=csrf-token'
    const fetchMock = fetchMockReturning({
      receipt_id: 'receipt-1',
      status: 'claimed',
      expires_at: '2026-12-20T10:10:00Z',
      intent: 'explain',
      selection: { kind: 'text', text: 'secret', redacted: false },
      client: { client_id: 'claude-code', client_kind: 'harness' },
      created_via: 'external_harness',
      provenance: { created_via: 'external_harness', client_binding_id: 'b-1' },
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(
      claimStagedSelection('receipt-1', { claim_nonce: 'A'.repeat(43) }),
    ).resolves.toMatchObject({ receipt_id: 'receipt-1', status: 'claimed' })
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/staged-selections/receipt-1/claim')
    expect(init.method).toBe('POST')
    expect(init.cache).toBe('no-store')
    expect(JSON.parse(String(init.body))).toEqual({
      claim_nonce: 'A'.repeat(43),
    })
    const headers = new Headers(init.headers)
    expect(headers.get('Content-Type')).toBe('application/json')
    expect(headers.get('X-CSRF-Token')).toBe('csrf-token')
    expect(url).not.toContain('secret')
  })

  test('consumes with POST JSON containing only nonce and retention', async () => {
    document.cookie = 'sa_csrf=csrf-token'
    const fetchMock = fetchMockReturning({
      receipt_id: 'receipt-1',
      status: 'consumed',
      result_evidence_id: 'ev-1',
      retention: 'reference_only',
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(
      consumeStagedSelection('receipt-1', {
        claim_nonce: 'B'.repeat(43),
        retention: 'reference_only',
      }),
    ).resolves.toMatchObject({
      status: 'consumed',
      result_evidence_id: 'ev-1',
      retention: 'reference_only',
    })
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/staged-selections/receipt-1/consume')
    expect(init.method).toBe('POST')
    expect(init.cache).toBe('no-store')
    expect(JSON.parse(String(init.body))).toEqual({
      claim_nonce: 'B'.repeat(43),
      retention: 'reference_only',
    })
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-token')
  })

  test('discards with POST JSON empty body and no-store', async () => {
    document.cookie = 'sa_csrf=csrf-token'
    const fetchMock = fetchMockReturning({
      receipt_id: 'receipt-1',
      status: 'discarded',
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(discardStagedSelection('receipt-1')).resolves.toEqual({
      receipt_id: 'receipt-1',
      status: 'discarded',
    })
    const { url, init } = callOf(fetchMock)
    expect(url).toBe('/api/v1/staged-selections/receipt-1/discard')
    expect(init.method).toBe('POST')
    expect(init.cache).toBe('no-store')
    expect(JSON.parse(String(init.body))).toEqual({})
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json')
  })

  test('propagates structured API errors without leaking receipt content', async () => {
    const fetchMock = fetchMockReturning(
      {
        detail: {
          code: 'receipt_expired',
          message: 'receipt expired',
          request_id: 'req-exp',
        },
      },
      410,
    )
    vi.stubGlobal('fetch', fetchMock)
    await expect(
      claimStagedSelection('receipt-1', { claim_nonce: 'C'.repeat(43) }),
    ).rejects.toMatchObject({
      status: 410,
      code: 'receipt_expired',
      requestId: 'req-exp',
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(
      (await fetchMock.mock.results[0]?.value) instanceof Response,
    ).toBe(true)
    expect(ApiError.prototype instanceof Error).toBe(true)
  })
})
