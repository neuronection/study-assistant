import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { getSourceSlice, getSourceSummary } from '@/lib/api'
import {
  markProfileSettled,
  resetProfileGateForTests,
} from '@/lib/api/client'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  resetProfileGateForTests()
  markProfileSettled()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('source API client', () => {
  test('gets the source summary with cursor/limit query parameters', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ material_id: 'm1', units: [] }),
    )
    vi.stubGlobal('fetch', fetchMock)
    await getSourceSummary('m/1', { cursor: 'c1', limit: 50 })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/materials/m%2F1/source?cursor=c1&limit=50')
    expect(init).toBeDefined()
  })

  test('gets a bounded unit slice and normalizes hidden 404 errors', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          revision_id: 'r1',
          revision_key: 'sha',
          unit_key: 'code',
          start_byte: 0,
          end_byte: 4,
          unit_byte_length: 4,
          eof: true,
          text: 'code',
          locator: null,
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: 'source_not_found', message: 'missing' } },
          404,
        ),
      )
    vi.stubGlobal('fetch', fetchMock)
    const slice = await getSourceSlice('m1', 'unit/key', {
      start: 0,
      count: 65536,
    })
    expect(slice.text).toBe('code')
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      '/api/v1/materials/m1/source/units/unit%2Fkey?start=0&count=65536',
    )
    await expect(
      getSourceSlice('m1', 'code', { start: 0, count: 1 }),
    ).rejects.toMatchObject({ status: 404, code: 'source_not_found' })
  })
})
