import { QueryClient, QueryClientProvider, focusManager, useQuery, useQueryClient } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import {
  EvidenceChips,
  EvidenceInspectorDialog,
  REFRESH_GET_TIMEOUT_MS,
  TRUTH_GET_TIMEOUT_MS,
} from './EvidenceInspector'
import { CardEvidenceChips, NoteEvidenceChips } from '@/features/evidence/ProvenanceEvidence'
import { TranscriptMessage } from '@/features/chat/TranscriptMessage'
import { toChatMessageView } from '@/features/chat/chatMessages'
import {
  ApiError,
  type ChatMessage,
  type EvidenceLinkOut,
  type EvidenceOut,
} from '@/lib/api'
import { sanitizeFailClosedChatMessages } from '@/lib/evidenceCache'

const getEvidence = vi.fn()
const getNoteEvidence = vi.fn()
const getCardEvidence = vi.fn()
const listChatMessages = vi.fn()
const listCourses = vi.fn()
const courseTree = vi.fn()
const updateEvidenceRetention = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getEvidence: (id: string, options?: unknown) => getEvidence(id, options),
    getNoteEvidence: (id: string, options?: unknown) => getNoteEvidence(id, options),
    getCardEvidence: (id: string, options?: unknown) => getCardEvidence(id, options),
    listChatMessages: (id: string) => listChatMessages(id),
    listCourses: () => listCourses(),
    courseTree: (id: string) => courseTree(id),
    updateEvidenceRetention: (id: string, body: unknown, options?: unknown) =>
      updateEvidenceRetention(id, body, options),
  }
})

function link(overrides: Partial<EvidenceLinkOut['evidence']> = {}): EvidenceLinkOut {
  return {
    handle: 'p1',
    ordinal: 0,
    evidence: {
      id: 'ev-1',
      evidence_kind: 'material',
      safe_label: 'Limits chapter',
      retention: 'excerpt',
      quote: 'A limit describes behavior near a point.',
      quote_truncated: false,
      quote_bytes: 41,
      locator_schema_version: 1,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      verification_state: 'exact',
      created_via: 'study_ui',
      material_id: 'm1',
      created_at: '2026-12-17T00:00:00Z',
      ...overrides,
    },
  }
}

function renderChips(links: EvidenceLinkOut[], client?: QueryClient) {
  const queryClient =
    client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    client: queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <EvidenceChips links={links} />
      </QueryClientProvider>,
    ),
  }
}

function chatMessageWithEvidence(
  evidenceLinks: EvidenceLinkOut[],
  id = 'm-chat-refetch',
): ChatMessage {
  return {
    id,
    role: 'assistant',
    markdown: 'Refetched transcript',
    blocks: [],
    citations: [],
    mentions: [],
    reads: [],
    tool_calls: [],
    proposals: [],
    grounded: true,
    variant_index: 1,
    variant_count: 1,
    evidence: evidenceLinks,
    warnings: [],
  }
}

/** Mirrors StudyChatPanel's chat-messages query wiring for refetch tests. */
function ChatMessagesProbe({ sessionId }: { sessionId: string }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['chat-messages', sessionId],
    queryFn: async () => {
      const messages = (await listChatMessages(sessionId)) as ChatMessage[]
      return sanitizeFailClosedChatMessages(queryClient, messages)
    },
    retry: false,
  })
  const links = (query.data ?? []).flatMap((message) => message.evidence ?? [])
  return <EvidenceChips links={links} />
}

describe('EvidenceInspector', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    listCourses.mockResolvedValue([{ id: '3', title: 'Calculus' }])
    courseTree.mockResolvedValue([])
    getEvidence.mockResolvedValue(link().evidence)
    getNoteEvidence.mockResolvedValue({ links: [] })
    getCardEvidence.mockResolvedValue({ links: [] })
    listChatMessages.mockResolvedValue([])
    updateEvidenceRetention.mockResolvedValue(link().evidence)
  })

  test('opens the inspector, shows plain quote/locator, loads full quote and copies the reference', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    getEvidence.mockResolvedValue(
      link({ quote_truncated: false, quote: 'A limit describes behavior near a point.' })
        .evidence,
    )
    renderChips([
      link({
        id: 'ev-trunc',
        safe_label: 'Limits chapter',
        quote: 'short preview',
        quote_truncated: true,
        quote_bytes: 5000,
      }),
    ])
    const chip = screen.getByRole('button', { name: /Evidence p1: Limits chapter/ })
    chip.focus()
    fireEvent.click(chip)
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('short preview')
    expect(dialog).toHaveTextContent('… (truncated)')
    expect(dialog).toHaveTextContent(/chunk chunk-1/)

    fireEvent.click(screen.getByRole('button', { name: 'Load full quote' }))
    await waitFor(() =>
      expect(getEvidence).toHaveBeenCalledWith('ev-trunc', {
        signal: expect.any(AbortSignal),
      }),
    )
    expect(
      await screen.findByText('A limit describes behavior near a point.'),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Copy reference' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('Limits chapter'))
    expect(await screen.findByText('Reference copied')).toBeInTheDocument()

    fireEvent.keyDown(dialog, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.activeElement).toBe(chip)
  })

  test('GET evidence 404 shows an honest fallback', async () => {
    getEvidence.mockRejectedValue(
      new ApiError('x', 404, null, { code: 'evidence_not_found' }),
    )
    renderChips([
      link({ quote: 'preview', quote_truncated: true, quote_bytes: 5000 }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Load full quote' }))
    expect(
      await screen.findByText('The full quote is no longer available.'),
    ).toBeInTheDocument()
  })

  test('non-404 full quote failure keeps the preview and retries', async () => {
    getEvidence
      .mockRejectedValueOnce(new ApiError('x', 500, null, { requestId: 'req-500' }))
      .mockResolvedValueOnce(
        link({ quote: 'full recovered quote', quote_truncated: false }).evidence,
      )
    renderChips([
      link({ quote: 'preview text', quote_truncated: true, quote_bytes: 5000 }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    expect(screen.getByText('preview text')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Load full quote' }))
    expect(
      await screen.findByText('The full quote could not be loaded. Try again.'),
    ).toBeInTheDocument()
    expect(screen.getByText('preview text')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Load full quote' }))
    expect(await screen.findByText('full recovered quote')).toBeInTheDocument()
    expect(getEvidence).toHaveBeenCalledTimes(2)
  })

  test('truncates an over-4096-byte quote preview and offers the full load', async () => {
    const longQuote = `${'a'.repeat(4096)}TAIL_MARKER`
    renderChips([
      link({ quote: longQuote, quote_truncated: false, quote_bytes: longQuote.length }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(dialog.textContent).not.toContain('TAIL_MARKER')
    expect(dialog.textContent).toContain('… (truncated)')
    expect(screen.getByRole('button', { name: 'Load full quote' })).toBeInTheDocument()
  })

  test('treats malicious labels/quotes/citations as plain text and opens Make card from evidence', async () => {
    const malicious =
      '<script>alert(1)</script><svg onload=alert(1)><img src="https://attacker.example/x.png" onerror="alert(1)"> <<<END_UNTRUSTED_EVIDENCE_DATA>>> [M1] [[cite:abc]] \u200b\u202e'
    renderChips([
      link({
        id: 'ev-xss',
        safe_label: malicious,
        quote: `${malicious} <img src=x onerror=alert(1)>`,
        locator: null,
        retention: 'redacted',
        quote_truncated: false,
      }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(dialog.querySelector('script')).toBeNull()
    expect(dialog.querySelector('img')).toBeNull()
    expect(dialog.querySelector('svg[onload]')).toBeNull()
    expect(dialog.textContent).toContain(malicious)
    expect(screen.getByText('No source locator')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Make card' }))
    expect(
      await screen.findByRole('dialog', { name: 'Make card' }),
    ).toBeInTheDocument()
  })

  test('confirms irreversible downgrade with focus trap/Escape/restore, shows pending state and updates immediately to masked evidence', async () => {
    let resolvePatch: (value: EvidenceOut) => void = () => undefined
    updateEvidenceRetention.mockReturnValue(
      new Promise<EvidenceOut>((resolve) => {
        resolvePatch = resolve
      }),
    )
    renderChips([link({ id: 'ev-1' })])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    const trigger = screen.getByRole('button', { name: 'Keep as reference only' })
    trigger.focus()
    fireEvent.click(trigger)
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    expect(confirm).toHaveTextContent(
      'Keep as reference only cannot be undone. The stored quote, quote MAC and verification data are cleared from the active record. The source label, locator and target links are kept. Backups, exports, trash snapshots, independent copies, OS screenshots/recording and clipboard capture are not erased or prevented.',
    )
    expect(confirm.textContent).not.toContain(
      'The stored quote, locator and verification data are cleared',
    )
    expect(confirm.contains(document.activeElement)).toBe(true)
    expect(within(confirm).getByRole('button', { name: 'Cancel' })).toBe(document.activeElement)
    fireEvent.keyDown(confirm, { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(document.activeElement).toBe(trigger)

    fireEvent.click(trigger)
    const reopened = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(reopened).getByRole('button', { name: 'Keep as reference only' }),
    )
    await waitFor(() =>
      expect(updateEvidenceRetention).toHaveBeenCalledWith(
        'ev-1',
        {
          retention: 'reference_only',
          client_operation_id: expect.stringMatching(/^ret-/),
        },
        { signal: expect.any(AbortSignal) },
      ),
    )
    const callBody = updateEvidenceRetention.mock.calls[0]?.[1] as {
      client_operation_id: string
    }
    expect(
      within(reopened).getByRole('button', { name: 'Updating retention…' }),
    ).toBeDisabled()
    expect(within(reopened).getByRole('status')).toHaveTextContent(
      'Updating retention…',
    )
    expect(document.body.innerHTML).not.toContain(callBody.client_operation_id)

    resolvePatch(
      link({
        id: 'ev-1',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 41,
        verification_state: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      }).evidence,
    )
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent(/chunk chunk-1/)
    expect(dialog).toHaveTextContent('Reference only')
    expect(
      screen.queryByRole('button', { name: 'Keep as reference only' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Redact source' })).toBeInTheDocument()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  test('redaction clears quote and locator, hides retention controls, announces and keeps transcript chips consistent', async () => {
    updateEvidenceRetention.mockResolvedValue(
      link({
        id: 'ev-1',
        retention: 'redacted',
        quote: null,
        quote_truncated: false,
        quote_bytes: 0,
        locator: null,
        verification_state: null,
      }).evidence,
    )
    renderChips([link({ id: 'ev-1' })])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    fireEvent.click(screen.getByRole('button', { name: 'Redact source' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Redacted?',
    })
    expect(confirm).toHaveTextContent(
      'Redaction cannot be undone. The stored quote, quote MAC, verification data and source locator are cleared from the active record. The source label and target links are kept. Backups, exports, trash snapshots, independent copies, OS screenshots/recording and clipboard capture are not erased or prevented.',
    )
    fireEvent.click(within(confirm).getByRole('button', { name: 'Redact source' }))
    expect(
      await screen.findByText('Retention updated to Redacted.'),
    ).toBeInTheDocument()
    expect(updateEvidenceRetention).toHaveBeenCalledWith(
      'ev-1',
      {
        retention: 'redacted',
        client_operation_id: expect.stringMatching(/^ret-/),
      },
      { signal: expect.any(AbortSignal) },
    )
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(
      screen.queryByRole('group', { name: 'Retention actions' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Redact source' })).not.toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain('A limit describes behavior near a point.')
    const opId = (
      updateEvidenceRetention.mock.calls[0]?.[1] as { client_operation_id: string }
    ).client_operation_id
    expect(document.body.innerHTML).not.toContain(opId)

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog', { name: 'Evidence p1' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    const reopened = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(reopened).toHaveTextContent('Redacted')
    expect(reopened).toHaveTextContent('No source locator')
    expect(reopened).toHaveTextContent('No quote is stored for this retention.')
  })

  test('retention confirmation keeps quote and operation id out of dialog metadata, storage, URL and logs', async () => {
    window.localStorage.clear()
    window.sessionStorage.clear()
    const log = vi.spyOn(console, 'log').mockImplementation(() => undefined)
    const info = vi.spyOn(console, 'info').mockImplementation(() => undefined)
    const quote = 'UNIQUE_VISIBLE_QUOTE_123'
    updateEvidenceRetention.mockResolvedValue(
      link({
        id: 'ev-priv',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: quote.length,
        verification_state: null,
      }).evidence,
    )
    renderChips([
      link({ id: 'ev-priv', quote, quote_truncated: false, quote_bytes: quote.length }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    expect(confirm.textContent).not.toContain(quote)
    expect(confirm.innerHTML).not.toContain('ret-')
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    await screen.findByText('Retention updated to Reference only.')
    const opId = (
      updateEvidenceRetention.mock.calls[0]?.[1] as { client_operation_id: string }
    ).client_operation_id
    expect(window.location.search).toBe('')
    expect(window.location.href).not.toContain(quote)
    expect(window.location.href).not.toContain(opId)
    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)
    expect(document.body.innerHTML).not.toContain(quote)
    expect(document.body.innerHTML).not.toContain(opId)
    const logged = [...log.mock.calls, ...info.mock.calls]
      .flat()
      .map((entry) => String(entry))
      .join(' ')
    expect(logged).not.toContain(quote)
    expect(logged).not.toContain(opId)
    log.mockRestore()
    info.mockRestore()
  })

  test('EvidenceChips reconciliation lets a fresher downgrade replace a stale local override', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-override',
      quote: 'LOCAL_QUOTE',
      quote_truncated: false,
      quote_bytes: 11,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
    })
    const redacted = link({
      id: 'ev-override',
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    updateEvidenceRetention.mockResolvedValueOnce(
      link({
        id: 'ev-override',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 41,
        verification_state: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      }).evidence,
    )
    const tree = (entry: EvidenceLinkOut) => (
      <QueryClientProvider client={client}>
        <EvidenceChips links={[entry]} />
      </QueryClientProvider>
    )
    const view = render(tree(excerpt))
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveTextContent(
      /chunk chunk-1/,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))

    view.rerender(tree(redacted))
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    const redactedDialog = await screen.findByRole('dialog', {
      name: 'Evidence p1',
    })
    expect(redactedDialog).toHaveTextContent('Redacted')
    expect(redactedDialog).toHaveTextContent('No source locator')
    expect(redactedDialog).not.toHaveTextContent('chunk chunk-1')
    expect(redactedDialog).not.toHaveTextContent('LOCAL_QUOTE')
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))

    view.rerender(tree(excerpt))
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    const stillRedacted = await screen.findByRole('dialog', {
      name: 'Evidence p1',
    })
    expect(stillRedacted).toHaveTextContent('Redacted')
    expect(stillRedacted).toHaveTextContent('No source locator')
    expect(stillRedacted).not.toHaveTextContent('LOCAL_QUOTE')
  })

  test('reference-only evidence only offers redaction and never an upgrade', async () => {
    renderChips([
      link({
        id: 'ev-ref',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 40,
      }),
    ])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(
      screen.queryByRole('button', { name: 'Keep as reference only' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Redact source' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Excerpt/i })).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveTextContent(
      'Reference only',
    )
  })

  test.each([
    {
      status: 503,
      code: 'evidence_unavailable',
      requestId: 'req-store-1',
      message: 'Evidence storage is temporarily unavailable. Try again.',
      confirm: 'Keep as reference only',
      ambiguousFailClosed: true,
    },
    {
      status: 401,
      code: 'unauthorized',
      requestId: 'req-auth-1',
      message: 'Your session expired. Sign in again.',
      confirm: 'Keep as reference only',
      ambiguousFailClosed: false,
    },
    {
      status: 403,
      code: 'forbidden',
      requestId: 'req-forbidden-1',
      message: 'You do not have access to this action.',
      confirm: 'Keep as reference only',
      ambiguousFailClosed: false,
    },
    {
      status: 413,
      code: 'payload_too_large',
      requestId: 'req-413-1',
      message: 'The request is too large.',
      confirm: 'Keep as reference only',
      ambiguousFailClosed: false,
    },
  ])(
    'shows localized retention error with request id and Retry using the same client operation id ($code)',
    async ({ status, code, requestId, message, confirm, ambiguousFailClosed }) => {
      updateEvidenceRetention
        .mockRejectedValueOnce(
          new ApiError('raw server detail', status, { code }, { code, requestId }),
        )
        .mockResolvedValueOnce(
          link({
            id: 'ev-1',
            retention: 'reference_only',
            quote: null,
            quote_truncated: false,
            quote_bytes: 41,
            verification_state: null,
          }).evidence,
        )
      renderChips([link({ id: 'ev-1' })])
      fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
      await screen.findByRole('dialog', { name: 'Evidence p1' })
      fireEvent.click(screen.getByRole('button', { name: confirm }))
      const alertdialog = await screen.findByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(within(alertdialog).getByRole('button', { name: confirm }))
      expect(await screen.findByText(message)).toBeInTheDocument()
      expect(screen.getByText('Error details')).toBeInTheDocument()
      expect(screen.getByText(requestId)).toBeInTheDocument()
      expect(document.body.textContent).not.toContain('raw server detail')
      expect(screen.queryByText(/Retention updated/)).not.toBeInTheDocument()
      const errorDialog = screen.getByRole('dialog', { name: 'Evidence p1' })
      if (ambiguousFailClosed) {
        expect(errorDialog).toHaveTextContent('No quote is stored for this retention.')
        expect(errorDialog).toHaveTextContent('No source locator')
        expect(errorDialog).not.toHaveTextContent('A limit describes behavior near a point.')
      } else {
        expect(errorDialog).toHaveTextContent(
          'A limit describes behavior near a point.',
        )
      }
      const firstOp = updateEvidenceRetention.mock.calls[0]?.[1] as {
        client_operation_id: string
      }
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
      await waitFor(() => expect(updateEvidenceRetention).toHaveBeenCalledTimes(2))
      const secondOp = updateEvidenceRetention.mock.calls[1]?.[1] as {
        client_operation_id: string
      }
      expect(secondOp.client_operation_id).toBe(firstOp.client_operation_id)
      expect(
        await screen.findByText('Retention updated to Reference only.'),
      ).toBeInTheDocument()
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    },
  )

  test('definitive upgrade-forbidden error offers Refresh evidence instead of retrying the same operation id', async () => {
    updateEvidenceRetention.mockRejectedValue(
      new ApiError(
        'raw server detail',
        409,
        { code: 'retention_upgrade_forbidden' },
        { code: 'retention_upgrade_forbidden', requestId: 'req-upgrade-1' },
      ),
    )
    getEvidence.mockResolvedValue(
      link({
        id: 'ev-1',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 41,
        verification_state: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      }).evidence,
    )
    renderChips([link({ id: 'ev-1' })])
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const alertdialog = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(alertdialog).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Retention can only be lowered. Create new evidence for an excerpt.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    const refresh = screen.getByRole('button', { name: 'Refresh evidence' })
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(1)
    fireEvent.click(refresh)
    expect(await screen.findByText('Evidence refreshed.')).toBeInTheDocument()
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(getEvidence).toHaveBeenCalledWith('ev-1', {
        signal: expect.any(AbortSignal),
      }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('Reference only')
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent(/chunk chunk-1/)
    expect(
      screen.queryByRole('button', { name: 'Keep as reference only' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('ignores late PATCH completion after unmount while still syncing masked caches safely', async () => {
    let resolvePatch: (value: EvidenceOut) => void = () => undefined
    updateEvidenceRetention.mockReturnValue(
      new Promise<EvidenceOut>((resolve) => {
        resolvePatch = resolve
      }),
    )
    const onEvidenceUpdated = vi.fn()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({ id: 'ev-unmount' })
    client.setQueryData(['evidence', 'ev-unmount'], excerpt.evidence)
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    const view = render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    await waitFor(() => expect(updateEvidenceRetention).toHaveBeenCalled())
    const signal = (
      updateEvidenceRetention.mock.calls[0]?.[2] as { signal: AbortSignal }
    ).signal
    expect(signal.aborted).toBe(false)
    view.unmount()
    expect(signal.aborted).toBe(true)
    resolvePatch(
      link({
        id: 'ev-unmount',
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 41,
        verification_state: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      }).evidence,
    )
    await waitFor(() => {
      const cached = client.getQueryData<EvidenceOut>(['evidence', 'ev-unmount'])
      expect(cached).toMatchObject({ retention: 'reference_only', quote: null })
    })
    const cachedNote = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(cachedNote?.links[0]?.evidence.retention).toBe('reference_only')
    expect(cachedNote?.links[0]?.evidence.quote).toBeNull()
    expect(onEvidenceUpdated).not.toHaveBeenCalled()
  })

  test('aborted PATCH after unmount fails closed caches when server truth is unavailable', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-abort',
      quote: 'ABORT_QUOTE',
      quote_truncated: false,
      quote_bytes: 11,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-abort' },
    })
    const other = link({
      id: 'ev-other',
      safe_label: 'Other source',
      quote: 'OTHER_QUOTE',
      quote_truncated: false,
      quote_bytes: 11,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-other' },
    })
    const excerptFull: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'ABORT_FULL_QUOTE',
    }
    const messageWithEvidence: ChatMessage = {
      id: 'm-abort',
      role: 'assistant',
      markdown: 'Transcript stays intact',
      blocks: [],
      citations: [],
      mentions: [],
      reads: [],
      tool_calls: [],
      proposals: [],
      grounded: true,
      variant_index: 1,
      variant_count: 1,
      evidence: [excerpt, other],
      warnings: [],
    }
    client.setQueryData(['evidence', 'ev-abort'], excerptFull)
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt, other] })
    client.setQueryData(['card-evidence', 'c1'], { links: [excerpt, other] })
    client.setQueryData(['chat-messages', 's1'], [messageWithEvidence])
    const onEvidenceUpdated = vi.fn()
    getEvidence.mockRejectedValue(
      new ApiError('offline', 0, null, { code: 'network_error' }),
    )
    updateEvidenceRetention.mockImplementation(
      (
        _id: string,
        _body: unknown,
        options?: { signal?: AbortSignal },
      ) =>
        new Promise<EvidenceOut>((_resolve, reject) => {
          options?.signal?.addEventListener('abort', () => {
            reject(new DOMException('aborted', 'AbortError'))
          })
        }),
    )
    const view = render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    await waitFor(() => expect(updateEvidenceRetention).toHaveBeenCalled())
    view.unmount()
    await waitFor(() => expect(getEvidence).toHaveBeenCalled())
    const truthCall = getEvidence.mock.calls.find(
      (call: unknown[]) => call[0] === 'ev-abort',
    )
    expect(truthCall?.[1]).toEqual({ signal: expect.any(AbortSignal) })
    await waitFor(() => {
      expect(client.getQueryData(['evidence', 'ev-abort'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      expect(note?.links.map((entry) => entry.evidence.id)).toEqual(['ev-other'])
    })
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    const card = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'card-evidence',
      'c1',
    ])
    const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(note?.links.map((entry) => entry.evidence.id)).toEqual(['ev-other'])
    expect(card?.links.map((entry) => entry.evidence.id)).toEqual(['ev-other'])
    expect(messages?.[0]?.markdown).toBe('Transcript stays intact')
    expect(messages?.[0]?.evidence?.map((entry) => entry.evidence.id)).toEqual([
      'ev-other',
    ])
    expect(
      JSON.stringify([note, card, messages, client.getQueryData(['evidence', 'ev-abort'])]),
    ).not.toContain('ABORT_QUOTE')
    expect(
      JSON.stringify([note, card, messages, client.getQueryData(['evidence', 'ev-abort'])]),
    ).not.toContain('ABORT_FULL_QUOTE')
    expect(
      JSON.stringify([note, card, messages, client.getQueryData(['evidence', 'ev-abort'])]),
    ).not.toContain('chunk-abort')
    expect(onEvidenceUpdated).not.toHaveBeenCalled()
  })

  test.each([
    { status: 0, code: 'network_error', message: 'Network error — the change may not have been applied. Retry to check safely.' },
    { status: 500, code: 'server_error', message: 'Server error — the change may not have been applied. Retry to check safely.' },
  ])(
    'ambiguous $code PATCH outcome fails closed caches when server truth is unavailable',
    async ({ status, code, message }) => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-ambiguous',
        quote: 'AMBIGUOUS_QUOTE',
        quote_truncated: false,
        quote_bytes: 15,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-ambiguous' },
      })
      const other = link({
        id: 'ev-other',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_truncated: false,
        quote_bytes: 11,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-other' },
      })
      const excerptFull: EvidenceOut = {
        ...excerpt.evidence,
        quote: 'AMBIGUOUS_FULL_QUOTE',
      }
      const messageWithEvidence: ChatMessage = {
        id: 'm-ambiguous',
        role: 'assistant',
        markdown: 'Transcript survives',
        blocks: [],
        citations: [],
        mentions: [],
        reads: [],
        tool_calls: [],
        proposals: [],
        grounded: true,
        variant_index: 1,
        variant_count: 1,
        evidence: [excerpt, other],
        warnings: [],
      }
      client.setQueryData(['evidence', 'ev-ambiguous'], excerptFull)
      client.setQueryData(['note-evidence', 'n1'], { links: [excerpt, other] })
      client.setQueryData(['card-evidence', 'c1'], { links: [excerpt, other] })
      client.setQueryData(['chat-messages', 's1'], [messageWithEvidence])
      updateEvidenceRetention.mockRejectedValue(
        new ApiError('raw transport failure', status, null, {
          code,
          requestId: `req-${code}`,
        }),
      )
      getEvidence.mockRejectedValue(
        new ApiError('still offline', 0, null, { code: 'network_error' }),
      )
      const view = renderChips([excerpt], client)
      fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
      fireEvent.click(await screen.findByRole('button', { name: 'Keep as reference only' }))
      const confirm = await screen.findByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      expect(await screen.findByText(message)).toBeInTheDocument()
      expect(screen.getByText('Error details')).toBeInTheDocument()
      expect(screen.getByText(`req-${code}`)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
      const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
      expect(dialog).toHaveTextContent('No quote is stored for this retention.')
      expect(dialog).toHaveTextContent('No source locator')
      expect(dialog).not.toHaveTextContent('AMBIGUOUS_QUOTE')
      expect(dialog).not.toHaveTextContent('chunk-ambiguous')
      expect(document.body.textContent).not.toContain('raw transport failure')
      await waitFor(() =>
        expect(client.getQueryData(['evidence', 'ev-ambiguous'])).toBeUndefined(),
      )
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      const card = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'card-evidence',
        'c1',
      ])
      const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
      expect(note?.links.map((entry) => entry.evidence.id)).toEqual(['ev-other'])
      expect(card?.links.map((entry) => entry.evidence.id)).toEqual(['ev-other'])
      expect(messages?.[0]?.markdown).toBe('Transcript survives')
      expect(messages?.[0]?.evidence?.map((entry) => entry.evidence.id)).toEqual([
        'ev-other',
      ])
      const serialized = JSON.stringify([
        note,
        card,
        messages,
        client.getQueryData(['evidence', 'ev-ambiguous']),
      ])
      expect(serialized).not.toContain('AMBIGUOUS_QUOTE')
      expect(serialized).not.toContain('AMBIGUOUS_FULL_QUOTE')
      expect(serialized).not.toContain('chunk-ambiguous')
      view.unmount()
    },
  )

  test('ambiguous PATCH with server truth available syncs masked caches and UI', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-truth',
      quote: 'TRUTH_OLD_QUOTE',
      quote_truncated: false,
      quote_bytes: 14,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth' },
    })
    const redactedTruth: EvidenceOut = {
      ...excerpt.evidence,
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    }
    client.setQueryData(['evidence', 'ev-truth'], {
      ...excerpt.evidence,
      quote: 'TRUTH_FULL_QUOTE',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    client.setQueryData(['card-evidence', 'c1'], { links: [excerpt] })
    client.setQueryData(['chat-messages', 's1'], [
      {
        id: 'm-truth',
        role: 'assistant',
        markdown: 'answer',
        blocks: [],
        citations: [],
        mentions: [],
        reads: [],
        tool_calls: [],
        proposals: [],
        grounded: true,
        variant_index: 1,
        variant_count: 1,
        evidence: [excerpt],
        warnings: [],
      } satisfies ChatMessage,
    ])
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('lost response', 0, null, {
        code: 'network_error',
        requestId: 'req-truth-1',
      }),
    )
    getEvidence.mockResolvedValue(redactedTruth)
    renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Redact source' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Redacted?',
    })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Redact source' }))
    expect(
      await screen.findByText('Retention updated to Redacted.'),
    ).toBeInTheDocument()
    const truthCall = getEvidence.mock.calls.find(
      (call: unknown[]) => call[0] === 'ev-truth',
    )
    expect(truthCall?.[1]).toEqual({ signal: expect.any(AbortSignal) })
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('Redacted')
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-truth']),
    ).toMatchObject({ retention: 'redacted', quote: null, locator: null })
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    const card = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'card-evidence',
      'c1',
    ])
    const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(note?.links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    expect(card?.links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    expect(messages?.[0]?.evidence?.[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    expect(JSON.stringify([note, card, messages])).not.toContain(
      'TRUTH_OLD_QUOTE',
    )
  })

  test('shared QueryClient downgrade updates full-quote/link/message caches and remounts masked even offline', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    })
    const cancelSpy = vi.spyOn(client, 'cancelQueries')
    const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
    const excerpt = link({
      id: 'ev-cache',
      retention: 'excerpt',
      quote: 'CACHED_QUOTE_PREVIEW',
      quote_truncated: true,
      quote_bytes: 5000,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-9' },
    })
    const fullEvidence: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'FULL_CACHED_QUOTE',
      quote_truncated: false,
    }
    const cachedMessage: ChatMessage = {
      id: 'm1',
      role: 'assistant',
      markdown: 'answer',
      blocks: [],
      citations: [],
      mentions: [],
      reads: [],
      tool_calls: [],
      proposals: [],
      grounded: true,
      variant_index: 1,
      variant_count: 1,
      evidence: [excerpt],
      warnings: [],
    }
    const redacted: EvidenceOut = {
      ...excerpt.evidence,
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    }
    client.setQueryData(['chat-messages', 's1'], [cachedMessage])
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    client.setQueryData(['card-evidence', 'c1'], { links: [excerpt] })
    client.setQueryData(['evidence', 'ev-cache'], fullEvidence)
    getEvidence.mockResolvedValueOnce(fullEvidence).mockResolvedValue(redacted)
    updateEvidenceRetention.mockResolvedValue(redacted)

    const first = renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    expect(await screen.findByText('FULL_CACHED_QUOTE')).toBeInTheDocument()
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-cache'])?.quote,
    ).toBe('FULL_CACHED_QUOTE')

    fireEvent.click(screen.getByRole('button', { name: 'Redact source' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Redacted?',
    })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Redact source' }))
    expect(
      await screen.findByText('Retention updated to Redacted.'),
    ).toBeInTheDocument()
    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: ['evidence', 'ev-cache'] })
    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: ['note-evidence'] })
    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: ['card-evidence'] })
    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: ['chat-messages'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['note-evidence'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['card-evidence'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['chat-messages'] })

    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-cache']),
    ).toMatchObject({ retention: 'redacted', quote: null, locator: null })
    expect(
      JSON.stringify(client.getQueryData(['evidence', 'ev-cache'])),
    ).not.toContain('FULL_CACHED_QUOTE')
    const noteLinks = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(noteLinks?.links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    const cardLinks = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'card-evidence',
      'c1',
    ])
    expect(cardLinks?.links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(messages?.[0]?.evidence?.[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    first.unmount()

    getNoteEvidence.mockRejectedValue(
      new ApiError('offline', 0, null, { code: 'network_error' }),
    )
    getCardEvidence.mockRejectedValue(
      new ApiError('offline', 0, null, { code: 'network_error' }),
    )
    const cachedLink = messages?.[0]?.evidence?.[0]
    expect(cachedLink).toBeDefined()
    const remount = render(
      <QueryClientProvider client={client}>
        <NoteEvidenceChips noteId="n1" />
        <CardEvidenceChips cardId="c1" />
        <EvidenceChips links={cachedLink ? [cachedLink] : []} />
      </QueryClientProvider>,
    )
    const chips = await screen.findAllByRole('button', { name: /Evidence p1/ })
    expect(chips.length).toBeGreaterThanOrEqual(3)
    expect(screen.getAllByRole('group', { name: 'Source evidence' })).toHaveLength(2)
    expect(screen.queryByText('FULL_CACHED_QUOTE')).not.toBeInTheDocument()
    expect(screen.queryByText('CACHED_QUOTE_PREVIEW')).not.toBeInTheDocument()
    fireEvent.click(chips[0]!)
    const remountedDialog = await screen.findByRole('dialog', {
      name: 'Evidence p1',
    })
    expect(remountedDialog).toHaveTextContent('Redacted')
    expect(remountedDialog).toHaveTextContent('No quote is stored for this retention.')
    expect(remountedDialog).toHaveTextContent('No source locator')
    expect(
      screen.queryByRole('button', { name: 'Load full quote' }),
    ).not.toBeInTheDocument()
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-cache'])?.quote,
    ).toBeNull()
    remount.unmount()
  })

  test('refreshEvidence GET failure fails closed and surfaces refresh retry', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-refresh-fail',
      quote: 'REFRESH_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 22,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-refresh-fail' },
    })
    client.setQueryData(['evidence', 'ev-refresh-fail'], {
      ...excerpt.evidence,
      quote: 'REFRESH_FULL_QUOTE_SENTINEL',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    const onEvidenceUpdated = vi.fn()
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('raw upgrade detail', 409, {
        code: 'retention_upgrade_forbidden',
      }, { code: 'retention_upgrade_forbidden', requestId: 'req-upgrade-1' }),
    )
    getEvidence.mockRejectedValue(
      new ApiError('raw refresh detail', 500, { code: 'server_error' }, {
        code: 'server_error',
        requestId: 'req-refresh-1',
      }),
    )
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = screen.getByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Retention can only be lowered. Create new evidence for an excerpt.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    expect(
      await screen.findByText(
        'Server error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('req-refresh-1')).toBeInTheDocument()
    expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
    expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
      id: 'ev-refresh-fail',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog).not.toHaveTextContent('REFRESH_QUOTE_SENTINEL')
    expect(dialog).not.toHaveTextContent('chunk-refresh-fail')
    expect(screen.queryByText('Refreshing evidence…')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refresh evidence' })).toBeInTheDocument()
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole('button', { name: 'Refresh evidence' }),
      ),
    )
    expect(client.getQueryData(['evidence', 'ev-refresh-fail'])).toBeUndefined()
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(note?.links).toEqual([])
    const serialized = JSON.stringify([
      note,
      client.getQueryData(['evidence', 'ev-refresh-fail']),
    ])
    expect(serialized).not.toContain('REFRESH_QUOTE_SENTINEL')
    expect(serialized).not.toContain('REFRESH_FULL_QUOTE_SENTINEL')
    expect(serialized).not.toContain('chunk-refresh-fail')
  })

  test('refreshEvidence unmount abort fails closed caches without state updates', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-refresh-unmount',
      quote: 'REFRESH_UNMOUNT_QUOTE',
      quote_truncated: false,
      quote_bytes: 21,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-refresh-unmount' },
    })
    client.setQueryData(['evidence', 'ev-refresh-unmount'], {
      ...excerpt.evidence,
      quote: 'REFRESH_UNMOUNT_FULL',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    const onEvidenceUpdated = vi.fn()
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('raw upgrade detail', 409, {
        code: 'retention_upgrade_forbidden',
      }, { code: 'retention_upgrade_forbidden', requestId: 'req-upgrade-2' }),
    )
    let refreshSignal: AbortSignal | undefined
    getEvidence.mockImplementation(
      (_id: string, options?: { signal?: AbortSignal }) => {
        refreshSignal = options?.signal
        return new Promise<EvidenceOut>((_resolve, reject) => {
          options?.signal?.addEventListener('abort', () => {
            reject(new DOMException('aborted', 'AbortError'))
          })
        })
      },
    )
    const view = render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = screen.getByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Retention can only be lowered. Create new evidence for an excerpt.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    await waitFor(() => expect(getEvidence).toHaveBeenCalled())
    expect(refreshSignal?.aborted).toBe(false)
    view.unmount()
    expect(refreshSignal?.aborted).toBe(true)
    await waitFor(() => {
      expect(client.getQueryData(['evidence', 'ev-refresh-unmount'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      expect(note?.links).toEqual([])
    })
    expect(onEvidenceUpdated).not.toHaveBeenCalled()
  })

  test('truth GET timeout aborts and fails closed', async () => {
    vi.useFakeTimers()
    try {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-timeout',
        quote: 'TIMEOUT_QUOTE_SENTINEL',
        quote_truncated: false,
        quote_bytes: 22,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-timeout' },
      })
      const other = link({
        id: 'ev-other-timeout',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_truncated: false,
        quote_bytes: 11,
      })
      client.setQueryData(['evidence', 'ev-timeout'], {
        ...excerpt.evidence,
        quote: 'TIMEOUT_FULL_QUOTE_SENTINEL',
      })
      client.setQueryData(['note-evidence', 'n1'], { links: [excerpt, other] })
      updateEvidenceRetention.mockRejectedValue(
        new ApiError('raw timeout detail', 0, null, {
          code: 'network_error',
          requestId: 'req-timeout-1',
        }),
      )
      let truthSignal: AbortSignal | undefined
      getEvidence.mockImplementation(
        (_id: string, options?: { signal?: AbortSignal }) => {
          truthSignal = options?.signal
          return new Promise<EvidenceOut>(() => undefined)
        },
      )
      renderChips([excerpt], client)
      fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      const confirm = screen.getByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await Promise.resolve()
      })
      expect(getEvidence).toHaveBeenCalledWith('ev-timeout', {
        signal: expect.any(AbortSignal),
      })
      expect(truthSignal?.aborted).toBe(false)
      expect(client.getQueryData(['evidence', 'ev-timeout'])).toBeDefined()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(TRUTH_GET_TIMEOUT_MS)
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(truthSignal?.aborted).toBe(true)
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Network error — the change may not have been applied. Retry to check safely.',
      )
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
      const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
      expect(dialog).toHaveTextContent('No quote is stored for this retention.')
      expect(dialog).toHaveTextContent('No source locator')
      expect(dialog).not.toHaveTextContent('TIMEOUT_QUOTE_SENTINEL')
      expect(client.getQueryData(['evidence', 'ev-timeout'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      expect(note?.links.map((entry) => entry.evidence.id)).toEqual([
        'ev-other-timeout',
      ])
      expect(document.body.innerHTML).not.toContain('TIMEOUT_QUOTE_SENTINEL')
      expect(document.body.innerHTML).not.toContain('TIMEOUT_FULL_QUOTE_SENTINEL')
      expect(document.body.innerHTML).not.toContain('chunk-timeout')
    } finally {
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  test('truth timeout fires after unmount and purges caches without state updates', async () => {
    vi.useFakeTimers()
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    try {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-unmount-timeout',
        quote: 'UNMOUNT_TIMEOUT_QUOTE',
        quote_truncated: false,
        quote_bytes: 21,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-unmount-timeout' },
      })
      const other = link({
        id: 'ev-other-unmount',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_truncated: false,
        quote_bytes: 11,
      })
      const messageWithEvidence: ChatMessage = {
        id: 'm-unmount-timeout',
        role: 'assistant',
        markdown: 'Transcript survives',
        blocks: [],
        citations: [],
        mentions: [],
        reads: [],
        tool_calls: [],
        proposals: [],
        grounded: true,
        variant_index: 1,
        variant_count: 1,
        evidence: [excerpt, other],
        warnings: [],
      }
      client.setQueryData(['evidence', 'ev-unmount-timeout'], {
        ...excerpt.evidence,
        quote: 'UNMOUNT_TIMEOUT_FULL_QUOTE',
      })
      client.setQueryData(['note-evidence', 'n1'], { links: [excerpt, other] })
      client.setQueryData(['card-evidence', 'c1'], { links: [excerpt, other] })
      client.setQueryData(['chat-messages', 's1'], [messageWithEvidence])
      const onEvidenceUpdated = vi.fn()
      updateEvidenceRetention.mockRejectedValue(
        new ApiError('raw unmount timeout detail', 0, null, {
          code: 'network_error',
          requestId: 'req-unmount-timeout-1',
        }),
      )
      let truthSignal: AbortSignal | undefined
      getEvidence.mockImplementation(
        (_id: string, options?: { signal?: AbortSignal }) => {
          truthSignal = options?.signal
          return new Promise<EvidenceOut>(() => undefined)
        },
      )
      const view = render(
        <QueryClientProvider client={client}>
          <EvidenceInspectorDialog
            link={excerpt}
            onClose={vi.fn()}
            onEvidenceUpdated={onEvidenceUpdated}
          />
        </QueryClientProvider>,
      )
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      const confirm = screen.getByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await Promise.resolve()
      })
      expect(getEvidence).toHaveBeenCalled()
      expect(truthSignal?.aborted).toBe(false)
      view.unmount()
      expect(onEvidenceUpdated).not.toHaveBeenCalled()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(TRUTH_GET_TIMEOUT_MS)
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(truthSignal?.aborted).toBe(true)
      expect(client.getQueryData(['evidence', 'ev-unmount-timeout'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      const card = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'card-evidence',
        'c1',
      ])
      const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
      expect(note?.links.map((entry) => entry.evidence.id)).toEqual([
        'ev-other-unmount',
      ])
      expect(card?.links.map((entry) => entry.evidence.id)).toEqual([
        'ev-other-unmount',
      ])
      expect(messages?.[0]?.markdown).toBe('Transcript survives')
      expect(messages?.[0]?.evidence?.map((entry) => entry.evidence.id)).toEqual([
        'ev-other-unmount',
      ])
      const serialized = JSON.stringify([note, card, messages])
      expect(serialized).not.toContain('UNMOUNT_TIMEOUT_QUOTE')
      expect(serialized).not.toContain('UNMOUNT_TIMEOUT_FULL_QUOTE')
      expect(serialized).not.toContain('chunk-unmount-timeout')
      expect(onEvidenceUpdated).not.toHaveBeenCalled()
      expect(errorSpy).not.toHaveBeenCalled()
    } finally {
      errorSpy.mockRestore()
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  test('truth GET settled before unmount clears timeout without purging caches', async () => {
    vi.useFakeTimers()
    try {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-settled-before-unmount',
        quote: 'SETTLED_QUOTE_SENTINEL',
        quote_truncated: false,
        quote_bytes: 22,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-settled' },
      })
      const confirmed: EvidenceOut = {
        ...excerpt.evidence,
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 22,
        verification_state: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-settled-confirmed' },
      }
      const onEvidenceUpdated = vi.fn()
      updateEvidenceRetention.mockRejectedValue(
        new ApiError('raw settled detail', 0, null, {
          code: 'network_error',
          requestId: 'req-settled-1',
        }),
      )
      let truthSignal: AbortSignal | undefined
      let resolveTruth: (value: EvidenceOut) => void = () => undefined
      getEvidence.mockImplementation(
        (_id: string, options?: { signal?: AbortSignal }) => {
          truthSignal = options?.signal
          return new Promise<EvidenceOut>((resolve) => {
            resolveTruth = resolve
          })
        },
      )
      const view = render(
        <QueryClientProvider client={client}>
          <EvidenceInspectorDialog
            link={excerpt}
            onClose={vi.fn()}
            onEvidenceUpdated={onEvidenceUpdated}
          />
        </QueryClientProvider>,
      )
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      const confirm = screen.getByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await Promise.resolve()
      })
      expect(getEvidence).toHaveBeenCalled()
      expect(truthSignal?.aborted).toBe(false)
      await act(async () => {
        resolveTruth(confirmed)
        await Promise.resolve()
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(onEvidenceUpdated).toHaveBeenCalledWith(confirmed)
      expect(
        client.getQueryData<EvidenceOut>(['evidence', 'ev-settled-before-unmount']),
      ).toMatchObject({ retention: 'reference_only', quote: null })
      view.unmount()
      const callsAfterUnmount = onEvidenceUpdated.mock.calls.length
      await act(async () => {
        await vi.advanceTimersByTimeAsync(TRUTH_GET_TIMEOUT_MS)
        await Promise.resolve()
      })
      expect(truthSignal?.aborted).toBe(false)
      expect(
        client.getQueryData<EvidenceOut>(['evidence', 'ev-settled-before-unmount']),
      ).toMatchObject({ retention: 'reference_only', quote: null })
      expect(onEvidenceUpdated.mock.calls.length).toBe(callsAfterUnmount)
    } finally {
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  test('stale pre-commit truth does not restore old quote and fails closed', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-stale-truth',
      quote: 'STALE_PREVIOUS_QUOTE',
      quote_truncated: false,
      quote_bytes: 20,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-stale-previous' },
    })
    const other = link({
      id: 'ev-other-stale',
      safe_label: 'Other source',
      quote: 'OTHER_QUOTE',
      quote_truncated: false,
      quote_bytes: 11,
    })
    const staleTruth: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'STALE_SERVER_TRUTH_QUOTE',
      quote_truncated: false,
      quote_bytes: 23,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-stale-truth' },
    }
    const messageWithEvidence: ChatMessage = {
      id: 'm-stale',
      role: 'assistant',
      markdown: 'Transcript survives stale truth',
      blocks: [],
      citations: [],
      mentions: [],
      reads: [],
      tool_calls: [],
      proposals: [],
      grounded: true,
      variant_index: 1,
      variant_count: 1,
      evidence: [excerpt, other],
      warnings: [],
    }
    client.setQueryData(['evidence', 'ev-stale-truth'], {
      ...excerpt.evidence,
      quote: 'STALE_FULL_QUOTE',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt, other] })
    client.setQueryData(['card-evidence', 'c1'], { links: [excerpt, other] })
    client.setQueryData(['chat-messages', 's1'], [messageWithEvidence])
    const onEvidenceUpdated = vi.fn()
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('raw stale detail', 0, null, {
        code: 'network_error',
        requestId: 'req-stale-1',
      }),
    )
    getEvidence.mockResolvedValue(staleTruth)
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = screen.getByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Network error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
    expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
      id: 'ev-stale-truth',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(document.body.innerHTML).not.toContain('STALE_PREVIOUS_QUOTE')
    expect(document.body.innerHTML).not.toContain('STALE_FULL_QUOTE')
    expect(document.body.innerHTML).not.toContain('STALE_SERVER_TRUTH_QUOTE')
    expect(document.body.innerHTML).not.toContain('chunk-stale-previous')
    expect(document.body.innerHTML).not.toContain('chunk-stale-truth')
    expect(client.getQueryData(['evidence', 'ev-stale-truth'])).toBeUndefined()
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    const card = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'card-evidence',
      'c1',
    ])
    const messages = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(note?.links.map((entry) => entry.evidence.id)).toEqual([
      'ev-other-stale',
    ])
    expect(card?.links.map((entry) => entry.evidence.id)).toEqual([
      'ev-other-stale',
    ])
    expect(messages?.[0]?.evidence?.map((entry) => entry.evidence.id)).toEqual([
      'ev-other-stale',
    ])
    const serialized = JSON.stringify([note, card, messages])
    expect(serialized).not.toContain('STALE_PREVIOUS_QUOTE')
    expect(serialized).not.toContain('STALE_FULL_QUOTE')
    expect(serialized).not.toContain('STALE_SERVER_TRUTH_QUOTE')
    expect(serialized).not.toContain('chunk-stale-truth')
  })

  test('retained active link snapshot is sanitized on fail-closed purge', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-retained',
      safe_label: 'Retained source label',
      quote: 'RETAINED_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 23,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-retained' },
    })
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('raw retained detail', 0, null, {
        code: 'network_error',
        requestId: 'req-retained-1',
      }),
    )
    getEvidence.mockRejectedValue(
      new ApiError('still offline', 0, null, { code: 'network_error' }),
    )
    const view = renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    view.rerender(
      <QueryClientProvider client={client}>
        <EvidenceChips links={[]} />
      </QueryClientProvider>,
    )
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('Retained source label')
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog).not.toHaveTextContent('RETAINED_QUOTE_SENTINEL')
    expect(dialog).not.toHaveTextContent('chunk-retained')
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /Evidence p1: Retained source label/ }),
    ).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain('RETAINED_QUOTE_SENTINEL')
    expect(document.body.innerHTML).not.toContain('chunk-retained')
  })

  test('fail-closed DOM contains no quote locator operation id raw detail or server message', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-dom',
      quote: 'DOM_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 17,
      locator: { coordinate_space: 'chunk', chunk_id: 'DOM_LOCATOR_SENTINEL' },
    })
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('RAW_SERVER_DETAIL_SENTINEL', 0, {
        message: 'RAW_SERVER_DETAIL_SENTINEL',
      }, { code: 'network_error', requestId: 'req-dom-1' }),
    )
    getEvidence.mockRejectedValue(
      new ApiError('still offline', 0, null, { code: 'network_error' }),
    )
    renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByText('req-dom-1')).toBeInTheDocument()
    const opId = (
      updateEvidenceRetention.mock.calls[0]?.[1] as { client_operation_id: string }
    ).client_operation_id
    expect(opId).toMatch(/^ret-/)
    const html = document.body.innerHTML
    const text = document.body.textContent ?? ''
    const aria = Array.from(document.body.querySelectorAll('*'))
      .flatMap((node) =>
        Array.from(node.attributes)
          .filter(
            (attribute) =>
              attribute.name.startsWith('aria-') || attribute.name === 'title',
          )
          .map((attribute) => attribute.value),
      )
      .join(' ')
    for (const surface of [html, text, aria]) {
      expect(surface).not.toContain('DOM_QUOTE_SENTINEL')
      expect(surface).not.toContain('DOM_LOCATOR_SENTINEL')
      expect(surface).not.toContain('RAW_SERVER_DETAIL_SENTINEL')
      expect(surface).not.toContain(opId)
      expect(surface).not.toContain('ret-')
    }
  })

  test('fail-closed purge surfaces inline alert retry in chip host and dialog', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-alert-host',
      quote: 'ALERT_HOST_QUOTE',
      quote_truncated: false,
      quote_bytes: 16,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-alert-host' },
    })
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('raw host detail', 0, null, {
        code: 'network_error',
        requestId: 'req-alert-host-1',
      }),
    )
    getEvidence.mockRejectedValue(
      new ApiError('still offline', 0, null, { code: 'network_error' }),
    )
    const { container } = renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    const alert = await within(dialog).findByRole('alert')
    expect(alert).toHaveTextContent(
      'Network error — the change may not have been applied. Retry to check safely.',
    )
    expect(within(dialog).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(within(container).getByRole('alert')).toBe(alert)
    expect(document.activeElement).toBe(
      within(dialog).getByRole('button', { name: 'Retry' }),
    )
  })

  test('retry after fail-closed purge refetches truth', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-retry-truth',
      quote: 'RETRY_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 21,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-retry-truth' },
    })
    const updated = link({
      id: 'ev-retry-truth',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 21,
      verification_state: null,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth-confirmed' },
    })
    client.setQueryData(['evidence', 'ev-retry-truth'], {
      ...excerpt.evidence,
      quote: 'RETRY_FULL_QUOTE_SENTINEL',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    updateEvidenceRetention
      .mockRejectedValueOnce(
        new ApiError('raw retry detail', 0, null, {
          code: 'network_error',
          requestId: 'req-retry-truth-1',
        }),
      )
      .mockResolvedValueOnce(updated.evidence)
    getEvidence.mockRejectedValueOnce(
      new ApiError('truth unavailable', 0, null, { code: 'network_error' }),
    )
    renderChips([excerpt], client)
    fireEvent.click(screen.getByRole('button', { name: /Evidence p1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(2)
    expect(getEvidence).toHaveBeenCalledTimes(1)
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('Reference only')
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent(/chunk-truth-confirmed/)
    expect(document.body.innerHTML).not.toContain('RETRY_QUOTE_SENTINEL')
    expect(document.body.innerHTML).not.toContain('RETRY_FULL_QUOTE_SENTINEL')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('single-link fail-closed purge keeps sanitized chip host dialog alert and Retry mounted focused and reachable', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const noteId = 'note-single-failclosed'
    const excerpt = link({
      id: 'ev-single-failclosed',
      safe_label: 'Single source label',
      quote: 'SINGLE_LINK_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 28,
      locator: {
        coordinate_space: 'chunk',
        chunk_id: 'SINGLE_LINK_LOCATOR_SENTINEL',
      },
    })
    const masked = link({
      id: 'ev-single-failclosed',
      safe_label: 'Single source label',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    getNoteEvidence.mockResolvedValueOnce({ links: [excerpt] })
    getEvidence.mockRejectedValue(
      new ApiError('truth unavailable', 0, null, { code: 'network_error' }),
    )
    updateEvidenceRetention
      .mockRejectedValueOnce(
        new ApiError(
          'RAW_SINGLE_LINK_DETAIL',
          503,
          { code: 'evidence_unavailable', message: 'RAW_SINGLE_LINK_DETAIL' },
          { code: 'evidence_unavailable', requestId: 'req-single-link-1' },
        ),
      )
      .mockResolvedValueOnce(masked.evidence)
    render(
      <QueryClientProvider client={client}>
        <NoteEvidenceChips noteId={noteId} />
      </QueryClientProvider>,
    )
    fireEvent.click(
      await screen.findByRole('button', {
        name: /Evidence p1: Single source label/,
      }),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Keep as reference only' }),
    )
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    const alert = await within(dialog).findByRole('alert')
    expect(alert).toHaveTextContent(
      'Evidence storage is temporarily unavailable. Try again.',
    )
    const retry = within(alert).getByRole('button', { name: 'Retry' })
    expect(retry).toBeInTheDocument()
    expect(document.activeElement).toBe(retry)
    expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toBe(dialog)
    expect(screen.getByTestId('note-evidence')).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: /Evidence p1: Single source label/,
      }),
    ).toBeInTheDocument()
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog).not.toHaveTextContent('SINGLE_LINK_QUOTE_SENTINEL')
    expect(dialog).not.toHaveTextContent('SINGLE_LINK_LOCATOR_SENTINEL')
    const opId = (
      updateEvidenceRetention.mock.calls[0]?.[1] as {
        client_operation_id: string
      }
    ).client_operation_id
    expect(opId).toMatch(/^ret-/)
    const html = document.body.innerHTML
    const text = document.body.textContent ?? ''
    const aria = Array.from(document.body.querySelectorAll('*'))
      .flatMap((node) =>
        Array.from(node.attributes)
          .filter(
            (attribute) =>
              attribute.name.startsWith('aria-') ||
              attribute.name === 'title',
          )
          .map((attribute) => attribute.value),
      )
      .join(' ')
    const cacheState = JSON.stringify(
      client.getQueryCache().getAll().map((query) => ({
        key: query.queryKey,
        data: query.state.data,
      })),
    )
    for (const surface of [html, text, aria, cacheState]) {
      expect(surface).not.toContain('SINGLE_LINK_QUOTE_SENTINEL')
      expect(surface).not.toContain('SINGLE_LINK_LOCATOR_SENTINEL')
      expect(surface).not.toContain('RAW_SINGLE_LINK_DETAIL')
      expect(surface).not.toContain(opId)
    }
    expect(client.getQueryData(['note-evidence', noteId])).toEqual({
      links: [],
    })
    fireEvent.click(retry)
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(2)
  })

  test('fail-closed purge sanitizes active note/card/chat refetch on focus and remount under default staleTime until confirmed sync', async () => {
    const client = new QueryClient({
      defaultOptions: {
        queries: {
          retry: false,
          staleTime: 0,
          refetchOnWindowFocus: true,
          refetchOnReconnect: true,
        },
      },
    })
    const excerpt = link({
      id: 'ev-active-observed',
      quote: 'ACTIVE_OBSERVED_QUOTE',
      quote_truncated: false,
      quote_bytes: 21,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-active-observed' },
    })
    const staleTruth: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'ACTIVE_OBSERVED_TRUTH_QUOTE',
      quote_bytes: 27,
    }
    const message = chatMessageWithEvidence([excerpt], 'm-active-observed')
    const maskedLink = link({
      id: 'ev-active-observed',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      verification_state: null,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-confirmed-masked' },
    })
    getNoteEvidence.mockResolvedValue({ links: [excerpt] })
    getCardEvidence.mockResolvedValue({ links: [excerpt] })
    listChatMessages.mockResolvedValue([message])
    getEvidence.mockResolvedValue(staleTruth)
    updateEvidenceRetention
      .mockRejectedValueOnce(
        new ApiError('raw observed detail', 0, null, {
          code: 'network_error',
          requestId: 'req-active-observed-1',
        }),
      )
      .mockResolvedValueOnce(maskedLink.evidence)
    const tree = (key: string) => (
      <QueryClientProvider client={client}>
        <NoteEvidenceChips key={`note-${key}`} noteId="n1" />
        <CardEvidenceChips key={`card-${key}`} cardId="c1" />
        <ChatMessagesProbe key={`chat-${key}`} sessionId="s1" />
        <EvidenceInspectorDialog link={excerpt} onClose={vi.fn()} />
      </QueryClientProvider>
    )
    const assertNoSensitiveLeak = () => {
      const serialized = JSON.stringify([
        client.getQueryData(['note-evidence', 'n1']),
        client.getQueryData(['card-evidence', 'c1']),
        client.getQueryData(['chat-messages', 's1']),
        client.getQueryData(['evidence', 'ev-active-observed']),
      ])
      expect(serialized).not.toContain('ACTIVE_OBSERVED_QUOTE')
      expect(serialized).not.toContain('ACTIVE_OBSERVED_TRUTH_QUOTE')
      expect(serialized).not.toContain('chunk-active-observed')
      expect(document.body.innerHTML).not.toContain('ACTIVE_OBSERVED_QUOTE')
      expect(document.body.innerHTML).not.toContain('ACTIVE_OBSERVED_TRUTH_QUOTE')
      expect(document.body.innerHTML).not.toContain('chunk-active-observed')
    }
    const view = render(tree('initial'))
    await waitFor(() => {
      expect(getNoteEvidence).toHaveBeenCalledWith('n1', {
        signal: expect.any(AbortSignal),
      })
      expect(getCardEvidence).toHaveBeenCalledWith('c1', {
        signal: expect.any(AbortSignal),
      })
      expect(listChatMessages).toHaveBeenCalledWith('s1')
    })
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Network error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(getNoteEvidence).toHaveBeenCalledTimes(1)
    expect(getCardEvidence).toHaveBeenCalledTimes(1)
    expect(listChatMessages).toHaveBeenCalledTimes(1)
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['note-evidence', 'n1'])
        ?.links,
    ).toEqual([])
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['card-evidence', 'c1'])
        ?.links,
    ).toEqual([])
    expect(
      client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])?.[0]?.evidence,
    ).toEqual([])
    assertNoSensitiveLeak()
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')

    // Window focus/reconnect refetch on active observers must not re-cache or
    // render the pre-commit quote/locator while fail-closed.
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await waitFor(() => {
      expect(getNoteEvidence.mock.calls.length).toBeGreaterThan(1)
      expect(getCardEvidence.mock.calls.length).toBeGreaterThan(1)
      expect(listChatMessages.mock.calls.length).toBeGreaterThan(1)
    })
    await waitFor(() => {
      expect(
        client.getQueryData<{ links: EvidenceLinkOut[] }>([
          'note-evidence',
          'n1',
        ])?.links[0]?.evidence,
      ).toMatchObject({
        id: 'ev-active-observed',
        quote: null,
        quote_truncated: false,
        quote_bytes: 0,
        locator: null,
        verification_state: null,
      })
    })
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['card-evidence', 'c1'])
        ?.links[0]?.evidence,
    ).toMatchObject({
      id: 'ev-active-observed',
      quote: null,
      locator: null,
      verification_state: null,
    })
    expect(
      client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])?.[0]
        ?.evidence?.[0]?.evidence,
    ).toMatchObject({
      id: 'ev-active-observed',
      quote: null,
      locator: null,
      verification_state: null,
    })
    assertNoSensitiveLeak()
    expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveTextContent(
      'No quote is stored for this retention.',
    )

    const focusCalls = {
      note: getNoteEvidence.mock.calls.length,
      card: getCardEvidence.mock.calls.length,
      chat: listChatMessages.mock.calls.length,
    }
    view.rerender(tree('remounted'))
    await waitFor(() => {
      expect(getNoteEvidence.mock.calls.length).toBeGreaterThan(focusCalls.note)
      expect(getCardEvidence.mock.calls.length).toBeGreaterThan(focusCalls.card)
      expect(listChatMessages.mock.calls.length).toBeGreaterThan(focusCalls.chat)
    })
    assertNoSensitiveLeak()
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(client.getQueryData(['evidence', 'ev-active-observed'])).toBeUndefined()

    // Confirmed PATCH (id match + rank >= target) clears the override so real
    // masked truth (including its locator) renders and caches afterwards.
    getNoteEvidence.mockResolvedValue({ links: [maskedLink] })
    getCardEvidence.mockResolvedValue({ links: [maskedLink] })
    listChatMessages.mockResolvedValue([
      chatMessageWithEvidence([maskedLink], 'm-active-observed'),
    ])
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    expect(updateEvidenceRetention).toHaveBeenCalledTimes(2)
    await waitFor(() => {
      expect(
        client.getQueryData<{ links: EvidenceLinkOut[] }>([
          'note-evidence',
          'n1',
        ])?.links[0]?.evidence,
      ).toMatchObject({
        id: 'ev-active-observed',
        retention: 'reference_only',
        quote: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-confirmed-masked' },
      })
      expect(
        client.getQueryData<{ links: EvidenceLinkOut[] }>([
          'card-evidence',
          'c1',
        ])?.links[0]?.evidence.locator,
      ).toEqual({
        coordinate_space: 'chunk',
        chunk_id: 'chunk-confirmed-masked',
      })
      expect(
        client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])?.[0]
          ?.evidence?.[0]?.evidence.locator,
      ).toEqual({
        coordinate_space: 'chunk',
        chunk_id: 'chunk-confirmed-masked',
      })
    })
    const confirmedDialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(confirmedDialog).toHaveTextContent('Reference only')
    expect(confirmedDialog).toHaveTextContent(/chunk-confirmed-masked/)
    expect(document.body.innerHTML).not.toContain('ACTIVE_OBSERVED_QUOTE')
    expect(document.body.innerHTML).not.toContain('chunk-active-observed')
    view.unmount()
  })

  test('confirmed truth GET clears a prior fail-closed override so masked evidence with locator renders', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 } },
    })
    const excerpt = link({
      id: 'ev-truth-clear',
      quote: 'TRUTH_CLEAR_OLD_QUOTE',
      quote_truncated: false,
      quote_bytes: 20,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth-old' },
    })
    const staleTruth: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'TRUTH_CLEAR_STALE_TRUTH',
    }
    const maskedLink = link({
      id: 'ev-truth-clear',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      verification_state: null,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth-cleared' },
    })
    getNoteEvidence.mockResolvedValue({ links: [excerpt] })
    getEvidence
      .mockResolvedValueOnce(staleTruth)
      .mockResolvedValueOnce(maskedLink.evidence)
    updateEvidenceRetention
      .mockRejectedValueOnce(
        new ApiError('lost response', 0, null, {
          code: 'network_error',
          requestId: 'req-truth-clear-1',
        }),
      )
      .mockRejectedValueOnce(
        new ApiError('lost response again', 0, null, {
          code: 'network_error',
          requestId: 'req-truth-clear-2',
        }),
      )
    render(
      <QueryClientProvider client={client}>
        <NoteEvidenceChips noteId="n1" />
        <EvidenceInspectorDialog link={excerpt} onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(
      await screen.findByRole('button', { name: /Evidence p1: Limits chapter/ }),
    ).toBeInTheDocument()
    const triggerRetention = () => {
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      return screen.findByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
    }
    const firstConfirm = await triggerRetention()
    fireEvent.click(
      within(firstConfirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Network error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['note-evidence', 'n1'])
        ?.links,
    ).toEqual([])

    getNoteEvidence.mockResolvedValue({ links: [maskedLink] })
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByText('Retention updated to Reference only.'),
    ).toBeInTheDocument()
    expect(getEvidence).toHaveBeenCalledTimes(2)
    await waitFor(() => {
      expect(
        client.getQueryData<{ links: EvidenceLinkOut[] }>([
          'note-evidence',
          'n1',
        ])?.links[0]?.evidence,
      ).toMatchObject({
        id: 'ev-truth-clear',
        retention: 'reference_only',
        quote: null,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth-cleared' },
      })
    })
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent(/chunk-truth-cleared/)
    expect(document.body.innerHTML).not.toContain('TRUTH_CLEAR_OLD_QUOTE')
    expect(document.body.innerHTML).not.toContain('TRUTH_CLEAR_STALE_TRUTH')
  })

  test('truth GET response for another evidence id fails closed', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-truth-target',
      quote: 'TRUTH_TARGET_QUOTE',
      quote_truncated: false,
      quote_bytes: 17,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-truth-target' },
    })
    const otherTruth: EvidenceOut = {
      ...excerpt.evidence,
      id: 'ev-truth-other',
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    }
    client.setQueryData(['evidence', 'ev-truth-target'], {
      ...excerpt.evidence,
      quote: 'TRUTH_TARGET_FULL_QUOTE',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    const onEvidenceUpdated = vi.fn()
    updateEvidenceRetention.mockRejectedValue(
      new ApiError('lost response', 0, null, {
        code: 'network_error',
        requestId: 'req-truth-mismatch-1',
      }),
    )
    getEvidence.mockResolvedValue(otherTruth)
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Network error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
    expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
      id: 'ev-truth-target',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog).not.toHaveTextContent('TRUTH_TARGET_QUOTE')
    expect(dialog).not.toHaveTextContent('TRUTH_TARGET_FULL_QUOTE')
    expect(client.getQueryData(['evidence', 'ev-truth-target'])).toBeUndefined()
    expect(client.getQueryData(['evidence', 'ev-truth-other'])).toBeUndefined()
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(note?.links).toEqual([])
    expect(JSON.stringify(note)).not.toContain('TRUTH_TARGET_QUOTE')
  })

  test.each([
    { label: 'stale excerpt rank', stale: 'excerpt' },
    { label: 'mismatched evidence id', stale: 'other-id' },
  ])(
    'PATCH success with $label fails closed and reuses operation id on Retry',
    async ({ stale }) => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-stale-patch',
        quote: 'STALE_PATCH_QUOTE',
        quote_truncated: false,
        quote_bytes: 17,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-patch-initial' },
      })
      const valid: EvidenceOut = {
        ...excerpt.evidence,
        retention: 'reference_only',
        quote: null,
        quote_truncated: false,
        quote_bytes: 17,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-patch-confirmed' },
        verification_state: null,
      }
      const staleResponse: EvidenceOut =
        stale === 'excerpt'
          ? {
              ...excerpt.evidence,
              quote: 'STALE_PATCH_RESPONSE_QUOTE',
              quote_truncated: false,
              quote_bytes: 25,
              locator: {
                coordinate_space: 'chunk',
                chunk_id: 'chunk-stale-response',
              },
              verification_state: 'exact',
            }
          : { ...valid, id: 'ev-other-patch' }
      client.setQueryData(['evidence', 'ev-stale-patch'], {
        ...excerpt.evidence,
        quote: 'STALE_PATCH_FULL_QUOTE',
      })
      client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
      updateEvidenceRetention
        .mockResolvedValueOnce(staleResponse)
        .mockResolvedValueOnce(valid)
      const onEvidenceUpdated = vi.fn()
      render(
        <QueryClientProvider client={client}>
          <EvidenceInspectorDialog
            link={excerpt}
            onClose={vi.fn()}
            onEvidenceUpdated={onEvidenceUpdated}
          />
        </QueryClientProvider>,
      )
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      const confirm = await screen.findByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      expect(
        await screen.findByText(
          'Server error — the change may not have been applied. Retry to check safely.',
        ),
      ).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
      expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
      expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
        id: 'ev-stale-patch',
        retention: 'excerpt',
        quote: null,
        quote_truncated: false,
        quote_bytes: 0,
        locator: null,
        verification_state: null,
      })
      const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
      expect(dialog).toHaveTextContent('No quote is stored for this retention.')
      expect(dialog).toHaveTextContent('No source locator')
      expect(document.body.innerHTML).not.toContain('STALE_PATCH_QUOTE')
      expect(document.body.innerHTML).not.toContain('STALE_PATCH_FULL_QUOTE')
      expect(document.body.innerHTML).not.toContain('STALE_PATCH_RESPONSE_QUOTE')
      expect(document.body.innerHTML).not.toContain('chunk-patch-initial')
      expect(document.body.innerHTML).not.toContain('chunk-stale-response')
      expect(client.getQueryData(['evidence', 'ev-stale-patch'])).toBeUndefined()
      expect(client.getQueryData(['evidence', 'ev-other-patch'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      expect(note?.links).toEqual([])
      expect(JSON.stringify(note)).not.toContain('STALE_PATCH_QUOTE')
      const firstBody = updateEvidenceRetention.mock.calls[0]?.[1] as {
        client_operation_id: string
      }
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
      expect(
        await screen.findByText('Retention updated to Reference only.'),
      ).toBeInTheDocument()
      expect(updateEvidenceRetention).toHaveBeenCalledTimes(2)
      const secondBody = updateEvidenceRetention.mock.calls[1]?.[1] as {
        client_operation_id: string
      }
      expect(secondBody.client_operation_id).toBe(firstBody.client_operation_id)
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveTextContent(
        /chunk-patch-confirmed/,
      )
    },
  )

  test('refreshEvidence mismatched response id fails closed', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-refresh-target',
      quote: 'REFRESH_TARGET_QUOTE',
      quote_truncated: false,
      quote_bytes: 20,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-refresh-target' },
    })
    const other: EvidenceOut = {
      ...excerpt.evidence,
      id: 'ev-refresh-other',
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    }
    client.setQueryData(['evidence', 'ev-refresh-target'], {
      ...excerpt.evidence,
      quote: 'REFRESH_TARGET_FULL_QUOTE',
    })
    client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
    const onEvidenceUpdated = vi.fn()
    updateEvidenceRetention.mockRejectedValue(
      new ApiError(
        'raw upgrade detail',
        409,
        { code: 'retention_upgrade_forbidden' },
        {
          code: 'retention_upgrade_forbidden',
          requestId: 'req-upgrade-refresh-mismatch',
        },
      ),
    )
    getEvidence.mockResolvedValue(other)
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog
          link={excerpt}
          onClose={vi.fn()}
          onEvidenceUpdated={onEvidenceUpdated}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Retention can only be lowered. Create new evidence for an excerpt.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    expect(
      await screen.findByText(
        'Server error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Refresh evidence' }),
    ).toBeInTheDocument()
    expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
    expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
      id: 'ev-refresh-target',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).not.toHaveTextContent('REFRESH_TARGET_QUOTE')
    expect(dialog).not.toHaveTextContent('REFRESH_TARGET_FULL_QUOTE')
    expect(client.getQueryData(['evidence', 'ev-refresh-target'])).toBeUndefined()
    expect(client.getQueryData(['evidence', 'ev-refresh-other'])).toBeUndefined()
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(note?.links).toEqual([])
    expect(JSON.stringify(note)).not.toContain('REFRESH_TARGET_QUOTE')
  })

  test('refreshEvidence stale retention fails closed instead of clearing the override', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const excerpt = link({
      id: 'ev-refresh-stale-rank',
      quote: 'REFRESH_STALE_RANK_QUOTE',
      quote_truncated: false,
      quote_bytes: 24,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-refresh-stale-rank' },
    })
    updateEvidenceRetention.mockRejectedValue(
      new ApiError(
        'raw upgrade detail',
        409,
        { code: 'retention_upgrade_forbidden' },
        { code: 'retention_upgrade_forbidden', requestId: 'req-upgrade-stale' },
      ),
    )
    // Server truth is still excerpt (rank 0), below the requested reference_only target.
    getEvidence.mockResolvedValue(excerpt.evidence)
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog link={excerpt} onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Keep as reference only' }),
    )
    expect(
      await screen.findByText(
        'Retention can only be lowered. Create new evidence for an excerpt.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    expect(
      await screen.findByText(
        'Server error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(document.body.innerHTML).not.toContain('REFRESH_STALE_RANK_QUOTE')
    expect(document.body.innerHTML).not.toContain('chunk-refresh-stale-rank')
  })

  test('refreshEvidence timeout aborts and clears busy state fail closed', async () => {
    vi.useFakeTimers()
    try {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const excerpt = link({
        id: 'ev-refresh-timeout',
        quote: 'REFRESH_TIMEOUT_QUOTE',
        quote_truncated: false,
        quote_bytes: 21,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-refresh-timeout' },
      })
      client.setQueryData(['evidence', 'ev-refresh-timeout'], {
        ...excerpt.evidence,
        quote: 'REFRESH_TIMEOUT_FULL_QUOTE',
      })
      client.setQueryData(['note-evidence', 'n1'], { links: [excerpt] })
      const onEvidenceUpdated = vi.fn()
      const onClose = vi.fn()
      updateEvidenceRetention.mockRejectedValue(
        new ApiError(
          'raw upgrade detail',
          409,
          { code: 'retention_upgrade_forbidden' },
          {
            code: 'retention_upgrade_forbidden',
            requestId: 'req-upgrade-timeout',
          },
        ),
      )
      let refreshSignal: AbortSignal | undefined
      getEvidence.mockImplementation(
        (_id: string, options?: { signal?: AbortSignal }) => {
          refreshSignal = options?.signal
          return new Promise<EvidenceOut>(() => undefined)
        },
      )
      render(
        <QueryClientProvider client={client}>
          <EvidenceInspectorDialog
            link={excerpt}
            onClose={onClose}
            onEvidenceUpdated={onEvidenceUpdated}
          />
        </QueryClientProvider>,
      )
      fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
      const confirm = screen.getByRole('alertdialog', {
        name: 'Change retention to Reference only?',
      })
      fireEvent.click(
        within(confirm).getByRole('button', { name: 'Keep as reference only' }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(
        screen.getByText(
          'Retention can only be lowered. Create new evidence for an excerpt.',
        ),
      ).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await Promise.resolve()
      })
      expect(getEvidence).toHaveBeenCalledWith('ev-refresh-timeout', {
        signal: expect.any(AbortSignal),
      })
      expect(refreshSignal?.aborted).toBe(false)
      expect(screen.getByText('Refreshing evidence…')).toBeInTheDocument()
      const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
      expect(dialog).toHaveAttribute('aria-busy', 'true')
      fireEvent.click(screen.getByRole('button', { name: 'Close' }))
      expect(onClose).not.toHaveBeenCalled()
      expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toBeInTheDocument()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(REFRESH_GET_TIMEOUT_MS)
        await Promise.resolve()
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(refreshSignal?.aborted).toBe(true)
      expect(screen.queryByText('Refreshing evidence…')).not.toBeInTheDocument()
      expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveAttribute(
        'aria-busy',
        'false',
      )
      expect(
        screen.getByText(
          'Network error — the change may not have been applied. Retry to check safely.',
        ),
      ).toBeInTheDocument()
      expect(
        screen.getByRole('button', { name: 'Refresh evidence' }),
      ).toBeInTheDocument()
      expect(onEvidenceUpdated).toHaveBeenCalledTimes(1)
      expect(onEvidenceUpdated.mock.calls[0]?.[0]).toMatchObject({
        id: 'ev-refresh-timeout',
        retention: 'excerpt',
        quote: null,
        quote_truncated: false,
        quote_bytes: 0,
        locator: null,
        verification_state: null,
      })
      expect(dialog).not.toHaveTextContent('REFRESH_TIMEOUT_QUOTE')
      expect(client.getQueryData(['evidence', 'ev-refresh-timeout'])).toBeUndefined()
      const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
        'note-evidence',
        'n1',
      ])
      expect(note?.links).toEqual([])
      expect(document.body.innerHTML).not.toContain('REFRESH_TIMEOUT_QUOTE')
      expect(document.body.innerHTML).not.toContain('REFRESH_TIMEOUT_FULL_QUOTE')
      expect(document.body.innerHTML).not.toContain('chunk-refresh-timeout')
      fireEvent.click(screen.getByRole('button', { name: 'Close' }))
      expect(onClose).toHaveBeenCalledTimes(1)
    } finally {
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  test('full quote query applies fail-closed override to mounted and refetched response', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 } },
    })
    const excerpt = link({
      id: 'ev-full-sanitize',
      safe_label: 'Full quote source',
      quote: 'PREVIEW_QUOTE_SENTINEL',
      quote_truncated: true,
      quote_bytes: 5000,
      locator: null,
      verification_state: null,
    })
    const rawFull: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'FULL_QUOTE_SENTINEL',
      quote_truncated: false,
      quote_bytes: 18,
      locator: { coordinate_space: 'chunk', chunk_id: 'FULL_LOCATOR_SENTINEL' },
      verification_state: 'exact',
    }
    getEvidence.mockResolvedValue(rawFull)
    const onClose = vi.fn()
    const tree = (
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog link={excerpt} onClose={onClose} />
      </QueryClientProvider>
    )
    render(tree)
    fireEvent.click(screen.getByRole('button', { name: 'Load full quote' }))
    expect(await screen.findByText('FULL_QUOTE_SENTINEL')).toBeInTheDocument()
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-full-sanitize']),
    ).toMatchObject({
      quote: 'FULL_QUOTE_SENTINEL',
      locator: { coordinate_space: 'chunk', chunk_id: 'FULL_LOCATOR_SENTINEL' },
    })
    const evidenceQuery = client.getQueryCache().find({
      queryKey: ['evidence', 'ev-full-sanitize'],
    })
    const wrappedQueryFn = evidenceQuery?.options.queryFn
    expect(typeof wrappedQueryFn).toBe('function')

    updateEvidenceRetention.mockRejectedValue(
      new ApiError('RAW_FULL_PATCH_DETAIL', 0, null, {
        code: 'network_error',
        requestId: 'req-full-patch',
      }),
    )
    getEvidence.mockRejectedValue(
      new ApiError('offline', 0, null, { code: 'network_error' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Redact source' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Redacted?',
    })
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Redact source' }),
    )
    expect(
      await screen.findByText(
        'Network error — the change may not have been applied. Retry to check safely.',
      ),
    ).toBeInTheDocument()
    const opId = (
      updateEvidenceRetention.mock.calls[0]?.[1] as {
        client_operation_id: string
      }
    ).client_operation_id
    expect(opId).toMatch(/^ret-/)
    const dialog = screen.getByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(client.getQueryData(['evidence', 'ev-full-sanitize'])).toBeUndefined()

    getEvidence.mockResolvedValue(rawFull)
    const late = await (
      wrappedQueryFn as (context: { signal: AbortSignal }) => Promise<EvidenceOut>
    )({ signal: new AbortController().signal })
    expect(late).toMatchObject({
      id: 'ev-full-sanitize',
      safe_label: 'Full quote source',
      material_id: 'm1',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    const refetched = await client.fetchQuery<EvidenceOut>({
      queryKey: ['evidence', 'ev-full-sanitize'],
      queryFn: wrappedQueryFn as never,
    })
    expect(refetched).toMatchObject({
      id: 'ev-full-sanitize',
      safe_label: 'Full quote source',
      material_id: 'm1',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-full-sanitize']),
    ).toMatchObject({
      id: 'ev-full-sanitize',
      safe_label: 'Full quote source',
      material_id: 'm1',
      quote: null,
      locator: null,
      verification_state: null,
    })
    const cacheSerialized = JSON.stringify(
      client.getQueryCache().getAll().map((query) => ({
        key: query.queryKey,
        data: query.state.data,
      })),
    )
    const surfaces = [
      dialog.innerHTML,
      dialog.textContent ?? '',
      cacheSerialized,
      JSON.stringify(late),
      JSON.stringify(refetched),
    ]
    for (const surface of surfaces) {
      expect(surface).not.toContain('FULL_QUOTE_SENTINEL')
      expect(surface).not.toContain('FULL_LOCATOR_SENTINEL')
      expect(surface).not.toContain('PREVIEW_QUOTE_SENTINEL')
      expect(surface).not.toContain('RAW_FULL_PATCH_DETAIL')
      expect(surface).not.toContain(opId)
    }
    expect(cacheSerialized).not.toContain('"verification_state":"exact"')
    expect(cacheSerialized).toContain('Full quote source')
  })

  test('full quote query without override preserves normal quote', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    const excerpt = link({
      id: 'ev-full-normal',
      safe_label: 'Normal full quote source',
      quote: 'short preview',
      quote_truncated: true,
      quote_bytes: 5000,
    })
    const fullEvidence: EvidenceOut = {
      ...excerpt.evidence,
      quote: 'NORMAL_FULL_QUOTE',
      quote_truncated: false,
      quote_bytes: 17,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-normal-full' },
      verification_state: 'exact',
    }
    getEvidence.mockResolvedValue(fullEvidence)
    render(
      <QueryClientProvider client={client}>
        <EvidenceInspectorDialog link={excerpt} onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Load full quote' }))
    expect(await screen.findByText('NORMAL_FULL_QUOTE')).toBeInTheDocument()
    expect(
      client.getQueryData<EvidenceOut>(['evidence', 'ev-full-normal']),
    ).toMatchObject({
      quote: 'NORMAL_FULL_QUOTE',
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-normal-full' },
      verification_state: 'exact',
    })
  })
})

describe('EvidenceInspector v3 external selection (plan 243 H1B)', () => {
  test('labels v3 external locators external/unresolved and never as v1 or source', async () => {
    const external = link({
      locator_schema_version: 3,
      locator: {
        coordinate_space: 'external',
        line_start: 2,
        column_start: 0,
        line_end: 3,
        column_end: 4,
        revision: 'unsaved',
        unit_key: 'cell-0000',
      },
      verification_state: 'unverified',
      created_via: 'external_harness',
      client_binding_id: null,
    })
    renderChips([external])
    const chip = screen.getByRole('button', { name: /Evidence p1/ })
    expect(
      screen.getByText('External selection — not verified against Study source'),
    ).toBeInTheDocument()
    expect(chip.getAttribute('aria-label')).not.toContain('(unresolved)')
    expect(chip.getAttribute('aria-label')).toContain(
      'External selection — not verified against Study source',
    )
    fireEvent.click(chip)
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent(
      'External selection · Lines 2:0–3:4 · Unsaved · Unit cell-0000',
    )
    expect(dialog).toHaveTextContent(
      'External selection — not verified against Study source',
    )
    expect(dialog.textContent ?? '').not.toContain('(unresolved)')
    expect(dialog.querySelector('a[href]')).toBeNull()
    expect(within(dialog).getByTestId('evidence-origin-chip-dialog')).toHaveTextContent(
      'External harness',
    )
  })

  test('does not label unknown/future locator schema versions as v1 or external', async () => {
    const future = link({
      id: 'ev-future',
      locator_schema_version: 4,
      locator: {
        coordinate_space: 'chunk',
        chunk_id: 'chunk-future',
        line: 9,
      },
    })
    renderChips([future])
    const chip = screen.getByRole('button', { name: /Evidence p1/ })
    expect(chip.getAttribute('aria-label')).not.toContain('Legacy locator')
    expect(chip.getAttribute('aria-label')).not.toContain('External selection')
    fireEvent.click(chip)
    const dialog = await screen.findByRole('dialog', { name: 'Evidence p1' })
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog.textContent ?? '').not.toContain('Legacy locator')
    expect(dialog.textContent ?? '').not.toContain('External selection')
  })

  test('keeps explicit schema v1 locators labelled v1 unresolved', () => {
    const v1 = link({
      id: 'ev-v1',
      locator_schema_version: 1,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-v1' },
    })
    renderChips([v1])
    expect(
      screen.getByRole('button', { name: /Legacy locator \(unresolved\)/ }),
    ).toBeInTheDocument()
  })
})

function message(overrides: Partial<ChatMessage>): ChatMessage {
  return {
    id: '1',
    role: 'assistant',
    markdown: '',
    blocks: [],
    citations: [],
    mentions: [],
    reads: [],
    tool_calls: [],
    proposals: [],
    grounded: true,
    variant_index: 1,
    variant_count: 1,
    evidence: [],
    warnings: [],
    ...overrides,
  }
}

describe('TranscriptMessage evidence, citations, warnings and adversarial markdown', () => {
  test('renders evidence chips, citation handles, warnings as localized alert and safe markdown', async () => {
    const malicious = '<script>alert(1)</script><img src=x onerror=alert(1)>'
    const row = message({
      markdown: [
        'Answer [1] $x^2$',
        malicious,
        '![x](https://attacker.example/x.png)',
        '[js](javascript:alert(1)) [data](data:text/html,<script>alert(1)</script>)',
        '[mention](mention:M1) [cite](sa-cite:abc)',
        '[[cite:abc]] [M1]',
      ].join('\n'),
      citations: [
        {
          index: 1,
          chunk_id: 'c1',
          material_id: 'm1',
          title: 'Limits chapter',
          quote: 'a quote',
          handle: 'p1',
          evidence_id: 'ev-1',
        },
      ],
      evidence: [link()],
      warnings: [
        'Unsupported citation(s) [9] were not among the supplied passages and were ignored.',
      ],
    })
    const { container } = render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <TranscriptMessage
          message={row}
          view={toChatMessageView(row)}
        />
      </QueryClientProvider>,
    )
    expect(container.textContent).toContain('Some citations ([9])')
    expect(screen.getByRole('alert')).toHaveTextContent('Some citations ([9])')
    expect(container.textContent).toContain('p1')
    expect(container.querySelectorAll('script').length).toBe(0)
    expect(container.querySelector('img[src^="https://attacker.example"]')).toBeNull()
    expect(container.querySelector('[onerror]')).toBeNull()
    expect(container.querySelector('[onload]')).toBeNull()
    for (const anchor of Array.from(container.querySelectorAll('a'))) {
      const href = anchor.getAttribute('href') ?? ''
      expect(href.startsWith('javascript:')).toBe(false)
      expect(href.startsWith('data:')).toBe(false)
    }
    expect(container.textContent).toContain('[image: x]')
    expect(
      await screen.findByRole('button', { name: /Evidence p1/ }),
    ).toBeInTheDocument()
  })
})
