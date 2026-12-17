import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { EvidenceChips, EvidenceInspectorDialog } from './EvidenceInspector'
import { CardEvidenceChips, NoteEvidenceChips } from '@/features/evidence/ProvenanceEvidence'
import { TranscriptMessage } from '@/features/chat/TranscriptMessage'
import { toChatMessageView } from '@/features/chat/chatMessages'
import {
  ApiError,
  type ChatMessage,
  type EvidenceLinkOut,
  type EvidenceOut,
} from '@/lib/api'

const getEvidence = vi.fn()
const getNoteEvidence = vi.fn()
const getCardEvidence = vi.fn()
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

describe('EvidenceInspector', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    listCourses.mockResolvedValue([{ id: '3', title: 'Calculus' }])
    courseTree.mockResolvedValue([])
    getEvidence.mockResolvedValue(link().evidence)
    getNoteEvidence.mockResolvedValue({ links: [] })
    getCardEvidence.mockResolvedValue({ links: [] })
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
    },
    {
      status: 401,
      code: 'unauthorized',
      requestId: 'req-auth-1',
      message: 'Your session expired. Sign in again.',
      confirm: 'Keep as reference only',
    },
    {
      status: 403,
      code: 'forbidden',
      requestId: 'req-forbidden-1',
      message: 'You do not have access to this action.',
      confirm: 'Keep as reference only',
    },
    {
      status: 413,
      code: 'payload_too_large',
      requestId: 'req-413-1',
      message: 'The request is too large.',
      confirm: 'Keep as reference only',
    },
  ])(
    'shows localized retention error with request id and Retry using the same client operation id ($code)',
    async ({ status, code, requestId, message, confirm }) => {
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
      expect(screen.getByRole('dialog', { name: 'Evidence p1' })).toHaveTextContent(
        'A limit describes behavior near a point.',
      )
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
    expect(truthCall?.[1]).toBeUndefined()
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
    expect(truthCall?.[1]).toBeUndefined()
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
