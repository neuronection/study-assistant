import { describe, expect, test, vi } from 'vitest'

import { ApiError, type SourceSliceOut } from '@/lib/api'
import {
  classifySourceError,
  fetchPagedSourceSummary,
  fetchSourceUnitText,
  type SourceSliceFetcher,
} from './sourceState'

const summary = {
  material_id: 'm1',
  revision_id: 'rev-1',
  revision_key: 'sha-1',
  format_id: 'code',
  projector_version: '1',
  projection_status: 'ready',
  refusal_code: null,
  truncated: false,
  capabilities: {
    read_only: true,
    selection: true,
    outputs_hidden: false,
    symbols: false,
  },
  units: [],
  next_cursor: null,
}

function unitFor(text: string) {
  return {
    unit_key: 'code',
    ordinal: 0,
    kind: 'code',
    bytes: new TextEncoder().encode(text).length,
    line_count: 1,
  }
}

function boundaryFetcher(text: string, calls: Array<Record<string, number>>): SourceSliceFetcher {
  const encoder = new TextEncoder()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  const encoded = encoder.encode(text)
  return async (_materialId, _unitKey, params = {}) => {
    const start = params.start ?? 0
    const count = params.count ?? 0
    calls.push({ start, count })
    const end = Math.min(start + count, encoded.length)
    const validUtf8 = () => {
      try {
        decoder.decode(encoded.slice(0, end))
        return true
      } catch {
        return false
      }
    }
    const splitsCrlf =
      end > 0 &&
      end < encoded.length &&
      encoded[end - 1] === 0x0d &&
      encoded[end] === 0x0a
    if (!validUtf8() || splitsCrlf) {
      throw new ApiError('invalid range', 422, null, {
        code: 'invalid_source_range',
      })
    }
    const slice: SourceSliceOut = {
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: start,
      end_byte: end,
      unit_byte_length: encoded.length,
      eof: end >= encoded.length,
      text: decoder.decode(encoded.slice(start, end)),
      locator: null,
    }
    return slice
  }
}

describe('fetchSourceUnitText', () => {
  test('retries count-1..count-4 when the 65,536 boundary splits a 4-byte character', async () => {
    const text = `${'a'.repeat(65534)}😀tail`
    const calls: Array<Record<string, number>> = []
    const result = await fetchSourceUnitText(
      'm1',
      summary as never,
      unitFor(text) as never,
      { fetchSlice: boundaryFetcher(text, calls) },
    )
    expect(result).toBe(text)
    expect(calls.slice(0, 3)).toEqual([
      { start: 0, count: 65536 },
      { start: 0, count: 65535 },
      { start: 0, count: 65534 },
    ])
    expect(calls[calls.length - 1]).toEqual({ start: 65534, count: 65536 })
  })

  test('retries when the 65,536 boundary splits a CRLF terminator', async () => {
    const text = `${'a'.repeat(65535)}\r\ntail`
    const calls: Array<Record<string, number>> = []
    const result = await fetchSourceUnitText(
      'm1',
      summary as never,
      unitFor(text) as never,
      { fetchSlice: boundaryFetcher(text, calls) },
    )
    expect(result).toBe(text)
    expect(calls.slice(0, 2)).toEqual([
      { start: 0, count: 65536 },
      { start: 0, count: 65535 },
    ])
    expect(calls[calls.length - 1]).toEqual({ start: 65535, count: 65536 })
  })

  test('surfaces invalid_source_range after four boundary adjustments', async () => {
    const unit = unitFor('abc')
    const fetchSlice = vi.fn().mockRejectedValue(
      new ApiError('invalid range', 422, null, {
        code: 'invalid_source_range',
      }),
    )
    await expect(
      fetchSourceUnitText('m1', summary as never, unit as never, { fetchSlice }),
    ).rejects.toMatchObject({ code: 'invalid_source_range', status: 422 })
    expect(fetchSlice.mock.calls.map((call) => call[2])).toEqual([
      { start: 0, count: 65536 },
      { start: 0, count: 65535 },
      { start: 0, count: 65534 },
      { start: 0, count: 65533 },
      { start: 0, count: 65532 },
    ])
  })

  test.each([
    ['revision_id', { revision_id: 'rev-2' }],
    ['revision_key', { revision_key: 'sha-2' }],
    ['unit_key', { unit_key: 'other' }],
    ['unit_byte_length', { unit_byte_length: 99 }],
    ['non-contiguous start', { start_byte: 1 }],
    ['past unit bytes', { end_byte: 99 }],
    ['non-progress without eof', { end_byte: 0, eof: false, text: '' }],
    ['premature eof', { end_byte: 4, eof: true, text: 'line' }],
  ] as const)('rejects a response with %s mismatch', async (_name, overrides) => {
    const text = 'line1\nline2'
    const len = new TextEncoder().encode(text).length
    const unit = unitFor(text)
    const fetchSlice: SourceSliceFetcher = async () => ({
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: len,
      unit_byte_length: len,
      eof: true,
      text,
      locator: null,
      ...overrides,
    })
    await expect(
      fetchSourceUnitText('m1', summary as never, unit as never, { fetchSlice }),
    ).rejects.toMatchObject({ code: 'invalid_source_response', status: 422 })
  })

  test('rejects completion without eof and marks validation errors non-retryable', async () => {
    const text = 'line1'
    const len = new TextEncoder().encode(text).length
    const unit = unitFor(text)
    const fetchSlice: SourceSliceFetcher = async () => ({
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: len,
      unit_byte_length: len,
      eof: false,
      text,
      locator: null,
    })
    await expect(
      fetchSourceUnitText('m1', summary as never, unit as never, { fetchSlice }),
    ).rejects.toMatchObject({ code: 'invalid_source_response' })
    const emptyEof: SourceSliceFetcher = async () => ({
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: 0,
      unit_byte_length: len,
      eof: true,
      text: '',
      locator: null,
    })
    await expect(
      fetchSourceUnitText('m1', summary as never, unit as never, {
        fetchSlice: emptyEof,
      }),
    ).rejects.toMatchObject({ code: 'invalid_source_response' })
    expect(
      classifySourceError(
        new ApiError('bad', 422, null, { code: 'invalid_source_range' }),
      ),
    ).toEqual({
      kind: 'error',
      code: 'invalid_source_range',
      retryable: false,
    })
  })
})

describe('fetchPagedSourceSummary', () => {
  test('merges notebook summary pages and preserves revision and ordering', async () => {
    const page1 = {
      ...summary,
      format_id: 'notebook',
      capabilities: { ...summary.capabilities, outputs_hidden: true },
      units: [
        {
          unit_key: 'cell-0000',
          ordinal: 0,
          kind: 'notebook_code',
          bytes: 3,
          line_count: 1,
        },
      ],
      next_cursor: 'cursor-1',
    }
    const page2 = {
      ...page1,
      units: [
        {
          unit_key: 'cell-0001',
          ordinal: 1,
          kind: 'notebook_markdown',
          bytes: 0,
          line_count: 1,
        },
      ],
      next_cursor: null,
    }
    const fetchSummary = vi
      .fn()
      .mockResolvedValueOnce(page1)
      .mockResolvedValueOnce(page2)
    const merged = await fetchPagedSourceSummary('m1', {
      fetchSummary: fetchSummary as never,
    })
    expect(merged.next_cursor).toBeNull()
    expect(merged.revision_key).toBe('sha-1')
    expect(merged.units.map((unit) => unit.unit_key)).toEqual([
      'cell-0000',
      'cell-0001',
    ])
    expect(fetchSummary.mock.calls[1]?.[1]).toEqual({
      cursor: 'cursor-1',
      limit: 200,
    })
  })

  test('rejects cross-page revision changes and invalid notebook unit keys', async () => {
    const wrongMaterial = {
      ...summary,
      material_id: 'other-material',
    }
    await expect(
      fetchPagedSourceSummary('m1', {
        fetchSummary: vi.fn().mockResolvedValue(wrongMaterial) as never,
      }),
    ).rejects.toMatchObject({ code: 'invalid_source_response' })

    const invalidKey = {
      ...summary,
      format_id: 'notebook',
      capabilities: { ...summary.capabilities, outputs_hidden: true },
      units: [
        {
          unit_key: 'bad-key',
          ordinal: 0,
          kind: 'notebook_code',
          bytes: 0,
          line_count: 1,
        },
      ],
      next_cursor: null,
    }
    await expect(
      fetchPagedSourceSummary('m1', {
        fetchSummary: vi.fn().mockResolvedValue(invalidKey) as never,
      }),
    ).rejects.toMatchObject({ code: 'invalid_source_response' })

    const changing = {
      ...summary,
      format_id: 'notebook',
      capabilities: { ...summary.capabilities, outputs_hidden: true },
      units: [],
      next_cursor: 'cursor-1',
    }
    const changedPage = { ...changing, revision_key: 'sha-2', next_cursor: null }
    await expect(
      fetchPagedSourceSummary('m1', {
        fetchSummary: vi
          .fn()
          .mockResolvedValueOnce(changing)
          .mockResolvedValueOnce(changedPage) as never,
      }),
    ).rejects.toMatchObject({ code: 'invalid_source_response' })
  })
})
