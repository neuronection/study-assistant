import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  ApiError,
  createEvidence,
  getCardEvidence,
  getEvidence,
  getNoteEvidence,
  linkNoteEvidence,
  previewEvidence,
  sendChatMessage,
  sendSelectionTurn,
  setActiveProfile,
  updateEvidenceRetention,
} from '@/lib/api'
import { classifyPreviewFailure } from '@/features/chat/selection/selectionErrors'
import { resetProfileGateForTests, markProfileSettled } from './api/client'

beforeEach(() => {
  resetProfileGateForTests()
  markProfileSettled()
  document.cookie = 'sa_csrf=csrf-token; path=/'
  setActiveProfile('profile-1')
})

afterEach(() => {
  vi.unstubAllGlobals()
  setActiveProfile(null)
})

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

describe('evidence API wrappers', () => {
  test('preview posts the bounded body with profile/CSRF headers and no query params', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        approval_token: 'tok-1',
        expires_at: '2026-12-17T12:00:00Z',
        intent: 'ask',
        mode: 'fresh',
        chat_session_id: 's1',
        course_id: 'c1',
        node_id: null,
        question: 'why',
        retention: 'excerpt',
        evidence: {
          source: 'text',
          safe_label: 'Notes',
          retention: 'excerpt',
          quote: 'hello',
          quote_bytes: 5,
        },
        budget: {
          max_text_bytes: 65536,
          prompt_item_max_bytes: 4096,
          prompt_aggregate_max_bytes: 32768,
          prompt_allocated_bytes: 20,
          prompt_omitted: false,
          prompt_omitted_count: 0,
          truncated_selection: false,
          selection_prompt_bytes: 10,
        },
        provider: { available: true, label: 'Local', provider_key: 'local' },
        history: {
          mode: 'fresh',
          inherited_turns: 0,
          inherited_evidence_count: 0,
          disclosure_code: 'fresh',
        },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const body = {
      chat_session_id: 's1',
      mode: 'fresh' as const,
      intent: 'ask' as const,
      input: { kind: 'text' as const, text: 'hello', label: 'Notes' },
      retention: 'excerpt' as const,
      question: 'why',
    }
    const result = await previewEvidence(body)
    expect(result.approval_token).toBe('tok-1')
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/evidence/preview')
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual(body)
    const headers = new Headers(init.headers)
    expect(headers.get('X-Profile-Id')).toBe('profile-1')
    expect(headers.get('X-CSRF-Token')).toBe('csrf-token')
  })

  test('structured 429 preserves code, request id and Retry-After', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              code: 'preview_rate_limited',
              message: 'too many previews',
              request_id: 'req-body',
            },
          },
          429,
          { 'Retry-After': '9', 'X-Request-ID': 'req-header' },
        ),
      ),
    )
    await expect(
      previewEvidence({
        chat_session_id: 's1',
        mode: 'fresh',
        intent: 'ask',
        input: { kind: 'text', text: 'hello' },
        retention: 'excerpt',
        question: '',
      }),
    ).rejects.toMatchObject({
      status: 429,
      code: 'preview_rate_limited',
      requestId: 'req-body',
      retryAfterSeconds: 9,
      message: 'preview_rate_limited',
    })
  })

  test('string detail errors normalize by status and never surface raw detail', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'text exceeds 65536 UTF-8 bytes' }, 413)),
    )
    await expect(createEvidence({ text: 'x' })).rejects.toMatchObject({
      status: 413,
      code: 'evidence_too_large',
      message: 'evidence_too_large',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'bidi characters' }, 422)),
    )
    await expect(
      createEvidence({ text: 'x' }),
    ).rejects.toMatchObject({ status: 422, code: 'validation_error' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'key store missing' }, 503)),
    )
    await expect(
      createEvidence({ text: 'x' }),
    ).rejects.toMatchObject({ status: 503, code: 'evidence_unavailable' })
  })

  test('ASGI non-JSON 413 carries the header request id and payload code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('Request Entity Too Large', {
            status: 413,
            headers: { 'X-Request-ID': 'req-413' },
          }),
      ),
    )
    await expect(createEvidence({ text: 'x' })).rejects.toMatchObject({
      status: 413,
      code: 'payload_too_large',
      requestId: 'req-413',
    })
  })

  test('createEvidence sends retention and client_operation_id in the body only', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(
        {
          id: 'ev-1',
          evidence_kind: 'paste',
          safe_label: 'Notes',
          retention: 'excerpt',
          quote: 'hello',
          quote_truncated: false,
          quote_bytes: 5,
          locator_schema_version: 1,
          created_via: 'study_ui',
          created_at: '2026-12-17T00:00:00Z',
        },
        201,
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const created = await createEvidence({
      text: 'hello',
      label: 'Notes',
      retention: 'redacted',
      client_operation_id: 'sel-op-1',
    })
    expect(created.id).toBe('ev-1')
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/evidence')
    expect(JSON.parse(String(init.body))).toEqual({
      text: 'hello',
      label: 'Notes',
      retention: 'redacted',
      client_operation_id: 'sel-op-1',
    })
  })

  test('non-JSON preview 503 stays an ambiguous gateway failure, not evidence_unavailable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('Service Unavailable', {
            status: 503,
            headers: { 'X-Request-ID': 'req-503-preview' },
          }),
      ),
    )
    await expect(
      previewEvidence({
        chat_session_id: 's-1',
        mode: 'fresh',
        intent: 'ask',
        input: { kind: 'text', text: 'hello', label: 'Notes' },
        retention: 'excerpt',
        question: '',
      }),
    ).rejects.toMatchObject({
      status: 503,
      code: 'request_failed',
      requestId: 'req-503-preview',
    })
    const error = new ApiError('Service Unavailable', 503, null, {
      code: 'request_failed',
      requestId: 'req-503-preview',
    })
    expect(classifyPreviewFailure(error)).toMatchObject({
      kind: 'ambiguous',
      code: 'gateway_error',
      status: 503,
    })
  })

  test('getEvidence maps 404 to evidence_not_found and propagates abort', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'not found' }, 404)),
    )
    await expect(getEvidence('ev-missing')).rejects.toMatchObject({
      status: 404,
      code: 'evidence_not_found',
    })

    const abort = new DOMException('aborted', 'AbortError')
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(abort)))
    await expect(getEvidence('ev-1')).rejects.toBe(abort)
  })
})

describe('evidence retention and provenance wrappers', () => {
  const maskedEvidence = {
    id: 'ev-1',
    evidence_kind: 'paste',
    safe_label: 'Limits chapter',
    retention: 'reference_only',
    quote: null,
    quote_truncated: false,
    quote_bytes: 41,
    locator_schema_version: 1,
    locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
    verification_state: null,
    created_via: 'study_ui',
    material_id: null,
    created_at: '2026-12-17T00:00:00Z',
  }

  test('updateEvidenceRetention PATCHes the bounded body with profile/CSRF headers and no query params', async () => {
    const fetchMock = vi.fn(async () => jsonResponse(maskedEvidence, 200))
    vi.stubGlobal('fetch', fetchMock)
    const updated = await updateEvidenceRetention('ev/1', {
      retention: 'reference_only',
      client_operation_id: 'ret-op-1',
    })
    expect(updated.retention).toBe('reference_only')
    expect(updated.quote).toBeNull()
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/evidence/ev%2F1/retention')
    expect(url).not.toContain('ret-op-1')
    expect(url).not.toContain('quote')
    expect(init.method).toBe('PATCH')
    expect(JSON.parse(String(init.body))).toEqual({
      retention: 'reference_only',
      client_operation_id: 'ret-op-1',
    })
    const headers = new Headers(init.headers)
    expect(headers.get('X-Profile-Id')).toBe('profile-1')
    expect(headers.get('X-CSRF-Token')).toBe('csrf-token')
    expect(headers.get('Content-Type')).toBe('application/json')

    const fetchNoOp = vi.fn(async () => jsonResponse(maskedEvidence, 200))
    vi.stubGlobal('fetch', fetchNoOp)
    await updateEvidenceRetention('ev-1', { retention: 'redacted' })
    const [, secondInit] = fetchNoOp.mock.calls[0] as unknown as [string, RequestInit]
    expect(JSON.parse(String(secondInit.body))).toEqual({ retention: 'redacted' })
  })

  test('updateEvidenceRetention forwards optional AbortSignal and propagates abort', async () => {
    const fetchMock = vi.fn(async () => jsonResponse(maskedEvidence, 200))
    vi.stubGlobal('fetch', fetchMock)
    const controller = new AbortController()
    await updateEvidenceRetention(
      'ev-1',
      { retention: 'redacted' },
      { signal: controller.signal },
    )
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(init.signal).toBe(controller.signal)

    const abort = new DOMException('aborted', 'AbortError')
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(abort)))
    await expect(
      updateEvidenceRetention(
        'ev-1',
        { retention: 'redacted' },
        { signal: controller.signal },
      ),
    ).rejects.toBe(abort)
  })

  test('retention errors preserve structured code/request id and hidden 404', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              code: 'retention_upgrade_forbidden',
              message: 'upgrade not allowed',
              request_id: 'req-upgrade',
            },
          },
          409,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'excerpt' }),
    ).rejects.toMatchObject({
      status: 409,
      code: 'retention_upgrade_forbidden',
      requestId: 'req-upgrade',
      message: 'retention_upgrade_forbidden',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'operation_conflict', message: 'x', request_id: 'req-conflict' } },
          409,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({ status: 409, code: 'operation_conflict', requestId: 'req-conflict' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'operation_unavailable', message: 'x', request_id: 'req-unavail' } },
          409,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({ status: 409, code: 'operation_unavailable', requestId: 'req-unavail' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'evidence_unavailable', message: 'x', request_id: 'req-store' } },
          503,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({ status: 503, code: 'evidence_unavailable', requestId: 'req-store' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'evidence_not_found', message: 'missing', request_id: 'req-404' } },
          404,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-missing', { retention: 'redacted' }),
    ).rejects.toMatchObject({ status: 404, code: 'evidence_not_found', requestId: 'req-404' })
  })

  test.each([
    { status: 401, code: 'unauthorized' },
    { status: 403, code: 'forbidden' },
    { status: 413, code: 'payload_too_large' },
  ])('retention $code preserves structured code and request id', async ({ status, code }) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code, message: 'raw detail', request_id: `req-${code}` } },
          status,
        ),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({
      status,
      code,
      requestId: `req-${code}`,
      message: code,
    })
  })

  test('retention string detail errors normalize without leaking raw server text', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'retention upgrade is forbidden' }, 409)),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'excerpt' }),
    ).rejects.toMatchObject({ code: 'retention_upgrade_forbidden', message: 'retention_upgrade_forbidden' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'operation result is unavailable' }, 409)),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({ code: 'operation_unavailable' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'key store missing' }, 503)),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({ code: 'evidence_unavailable' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'not found' }, 404)),
    )
    await expect(
      updateEvidenceRetention('ev-missing', { retention: 'redacted' }),
    ).rejects.toMatchObject({ code: 'evidence_not_found' })
  })

  test('ASGI non-JSON retention errors keep header request id and evidence_unavailable fail-closed code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('Service Unavailable', {
            status: 503,
            headers: { 'X-Request-ID': 'req-503-ret' },
          }),
      ),
    )
    await expect(
      updateEvidenceRetention('ev-1', { retention: 'redacted' }),
    ).rejects.toMatchObject({
      status: 503,
      code: 'evidence_unavailable',
      requestId: 'req-503-ret',
    })
  })

  test('getNoteEvidence and getCardEvidence GET provenance links with inherited headers and masking', async () => {
    const links = {
      links: [
        {
          handle: 'e0',
          ordinal: 0,
          evidence: {
            ...maskedEvidence,
            quote: 'preview',
            quote_truncated: true,
            quote_bytes: 5000,
          },
        },
      ],
    }
    const fetchMock = vi.fn(async () => jsonResponse(links, 200))
    vi.stubGlobal('fetch', fetchMock)
    const noteResult = await getNoteEvidence('n/1')
    expect(noteResult.links).toHaveLength(1)
    expect(noteResult.links[0]?.evidence.quote_truncated).toBe(true)
    const [noteUrl, noteInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(noteUrl).toBe('/api/v1/notes/n%2F1/evidence')
    expect(noteInit.method).toBeUndefined()
    const noteHeaders = new Headers(noteInit.headers)
    expect(noteHeaders.get('X-Profile-Id')).toBe('profile-1')
    expect(noteHeaders.get('X-CSRF-Token')).toBe('csrf-token')

    const cardResult = await getCardEvidence('card-1')
    expect(cardResult.links[0]?.handle).toBe('e0')
    const [cardUrl] = fetchMock.mock.calls[1] as unknown as [string, RequestInit]
    expect(cardUrl).toBe('/api/v1/flashcards/card-1/evidence')
  })

  test('provenance hidden 404 and string detail map to note/card codes without leaking', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'note_not_found', message: 'missing', request_id: 'req-note' } },
          404,
        ),
      ),
    )
    await expect(getNoteEvidence('n1')).rejects.toMatchObject({
      status: 404,
      code: 'note_not_found',
      requestId: 'req-note',
      message: 'note_not_found',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'card_not_found', message: 'missing', request_id: 'req-card' } },
          404,
        ),
      ),
    )
    await expect(getCardEvidence('c1')).rejects.toMatchObject({
      status: 404,
      code: 'card_not_found',
      requestId: 'req-card',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'flashcard not found' }, 404)),
    )
    await expect(getCardEvidence('c1')).rejects.toMatchObject({ code: 'card_not_found' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'note not found' }, 404)),
    )
    await expect(getNoteEvidence('n1')).rejects.toMatchObject({ code: 'note_not_found' })

    const abort = new DOMException('aborted', 'AbortError')
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(abort)))
    await expect(getNoteEvidence('n1')).rejects.toBe(abort)
    await expect(getCardEvidence('c1')).rejects.toBe(abort)
  })
})

describe('note evidence and chat send wrapper compatibility', () => {
  test('linkNoteEvidence posts evidence_ids and parses 201/200 links and structured errors', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            note_id: 'n1',
            created: 1,
            links: [{ evidence_id: 'ev-1', handle: 'e0', ordinal: 0 }],
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({ note_id: 'n1', created: 0, links: [] }, 200),
      )
    vi.stubGlobal('fetch', fetchMock)
    const created = await linkNoteEvidence('n1', ['ev-1'])
    expect(created.created).toBe(1)
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/notes/n1/evidence')
    expect(JSON.parse(String(init.body))).toEqual({ evidence_ids: ['ev-1'] })
    const replay = await linkNoteEvidence('n1', ['ev-1'])
    expect(replay.created).toBe(0)

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'note_evidence_limit', message: 'cap', request_id: 'r1' } },
          409,
        ),
      ),
    )
    await expect(linkNoteEvidence('n1', ['ev-1'])).rejects.toMatchObject({
      status: 409,
      code: 'note_evidence_limit',
      requestId: 'r1',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'evidence_not_found', message: 'missing', request_id: 'r2' } },
          404,
        ),
      ),
    )
    await expect(linkNoteEvidence('n1', ['ev-missing'])).rejects.toMatchObject({
      status: 404,
      code: 'evidence_not_found',
      requestId: 'r2',
    })
  })

  test('linkNoteEvidence string 413/422 normalize without raw message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'Request Entity Too Large' }, 413)),
    )
    await expect(linkNoteEvidence('n1', ['ev-1'])).rejects.toMatchObject({
      code: 'payload_too_large',
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'bad' }, 422)),
    )
    await expect(linkNoteEvidence('n1', ['ev-1'])).rejects.toMatchObject({
      code: 'validation_error',
    })
  })

  test('sendChatMessage stays backward compatible and sends selection options only when given', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        user_message: {
          id: 'u1',
          role: 'user',
          markdown: 'hi',
          blocks: [],
          citations: [],
          mentions: [],
          reads: [],
          tool_calls: [],
          proposals: {},
          grounded: null,
          variant_index: 1,
          variant_count: 1,
        },
        job_id: 'j1',
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    await sendChatMessage('s1', 'hi')
    let body = JSON.parse(String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body))
    expect(body).toEqual({ content: 'hi' })

    await sendChatMessage('s1', 'hi', [{ kind: 'note', id: 'n1' }])
    body = JSON.parse(String((fetchMock.mock.calls[1] as unknown as [string, RequestInit])[1].body))
    expect(body).toEqual({ content: 'hi', attachments: [{ kind: 'note', id: 'n1' }] })

    await sendSelectionTurn({
      sessionId: 's1',
      content: 'why',
      mode: 'fresh',
      intent: 'theory',
      input: { kind: 'text', text: 'hello', label: 'Notes' },
      retention: 'excerpt',
      approval_token: 'tok',
      client_operation_id: 'sel-op',
    })
    body = JSON.parse(String((fetchMock.mock.calls[2] as unknown as [string, RequestInit])[1].body))
    expect(body).toEqual({
      content: 'why',
      mode: 'fresh',
      intent: 'theory',
      input: { kind: 'text', text: 'hello', label: 'Notes' },
      retention: 'excerpt',
      approval_token: 'tok',
      client_operation_id: 'sel-op',
    })

    await sendSelectionTurn({
      sessionId: 's1',
      content: 'explain',
      mode: 'fresh',
      intent: 'ask',
      input: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
      retention: 'excerpt',
      approval_token: 'tok2',
      client_operation_id: 'sel-op-2',
    })
    body = JSON.parse(String((fetchMock.mock.calls[3] as unknown as [string, RequestInit])[1].body))
    expect(body).toEqual({
      content: 'explain',
      mode: 'fresh',
      intent: 'ask',
      input: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
      retention: 'excerpt',
      approval_token: 'tok2',
      client_operation_id: 'sel-op-2',
    })
  })

  test('createEvidence sends source_selection without text or label and normalizes stale/range errors', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          id: 'ev-1',
          evidence_kind: 'material',
          safe_label: 'main.py:1',
          retention: 'excerpt',
          locator_schema_version: 2,
          created_via: 'study_ui',
          created_at: '2026-12-18T00:00:00Z',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: 'source_revision_stale', message: 'stale' } },
          409,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: 'invalid_source_range', message: 'bad range' } },
          422,
        ),
      )
    vi.stubGlobal('fetch', fetchMock)
    await createEvidence({
      source_selection: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
      retention: 'excerpt',
      client_operation_id: 'sel-op',
    })
    const sent = JSON.parse(
      String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body),
    )
    expect(sent).toEqual({
      source_selection: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
      retention: 'excerpt',
      client_operation_id: 'sel-op',
    })
    expect(sent).not.toHaveProperty('text')
    expect(sent).not.toHaveProperty('label')

    await expect(
      createEvidence({
        source_selection: {
          kind: 'source_selection',
          material_id: 'm1',
          revision_id: 'rev-1',
          unit_key: 'code',
          start_byte: 6,
          end_byte: 10,
        },
      }),
    ).rejects.toMatchObject({ status: 409, code: 'source_revision_stale' })
    await expect(
      createEvidence({
        source_selection: {
          kind: 'source_selection',
          material_id: 'm1',
          revision_id: 'rev-1',
          unit_key: 'code',
          start_byte: 6,
          end_byte: 10,
        },
      }),
    ).rejects.toMatchObject({ status: 422, code: 'invalid_source_range' })
  })
})
