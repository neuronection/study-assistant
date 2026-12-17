import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { CardEvidenceChips, NoteEvidenceChips } from './ProvenanceEvidence'
import { ApiError, type EvidenceLinkOut } from '@/lib/api'

const getNoteEvidence = vi.fn()
const getCardEvidence = vi.fn()
const getEvidence = vi.fn()
const updateEvidenceRetention = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getNoteEvidence: (noteId: string) => getNoteEvidence(noteId),
    getCardEvidence: (cardId: string) => getCardEvidence(cardId),
    getEvidence: (id: string) => getEvidence(id),
    updateEvidenceRetention: (id: string, body: unknown) =>
      updateEvidenceRetention(id, body),
  }
})

function makeLink(overrides: Partial<EvidenceLinkOut['evidence']> = {}): EvidenceLinkOut {
  return {
    handle: 'e0',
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

function renderWithClient(
  node: React.ReactNode,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  return {
    client,
    ...render(<QueryClientProvider client={client}>{node}</QueryClientProvider>),
  }
}

describe('NoteEvidenceChips and CardEvidenceChips', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    getNoteEvidence.mockResolvedValue({ links: [] })
    getCardEvidence.mockResolvedValue({ links: [] })
    getEvidence.mockResolvedValue(makeLink().evidence)
    updateEvidenceRetention.mockResolvedValue(makeLink().evidence)
  })

  test('shows a loading placeholder then note evidence chips without Make card; supports full quote and plain-text XSS', async () => {
    let resolve: (value: { links: EvidenceLinkOut[] }) => void = () => undefined
    getNoteEvidence.mockReturnValue(
      new Promise<{ links: EvidenceLinkOut[] }>((done) => {
        resolve = done
      }),
    )
    getEvidence.mockResolvedValue(
      makeLink({ quote: 'full quote text', quote_truncated: false }).evidence,
    )
    const malicious = '<script>alert(1)</script><img src="https://attacker.example/x.png" onerror="alert(1)">'
    renderWithClient(<NoteEvidenceChips noteId="note-1" />)
    expect(screen.getByTestId('note-evidence-loading')).toBeInTheDocument()
    expect(screen.getByText('Loading source evidence…')).toBeInTheDocument()
    resolve({
      links: [
        makeLink({
          id: 'ev-trunc',
          safe_label: malicious,
          quote: `${malicious} preview tail`,
          quote_truncated: true,
          quote_bytes: 5000,
        }),
      ],
    })
    const chip = await screen.findByRole('button', { name: /Evidence e0/ })
    expect(getNoteEvidence).toHaveBeenCalledWith('note-1')
    expect(screen.queryByTestId('note-evidence-loading')).not.toBeInTheDocument()
    fireEvent.click(chip)
    const dialog = await screen.findByRole('dialog', { name: 'Evidence e0' })
    expect(dialog.querySelector('script')).toBeNull()
    expect(dialog.querySelector('img')).toBeNull()
    expect(dialog.textContent).toContain('… (truncated)')
    expect(screen.queryByRole('button', { name: 'Make card' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy reference' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Load full quote' }))
    expect(await screen.findByText('full quote text')).toBeInTheDocument()
  })

  test('renders masked reference-only/redacted evidence as returned and never shows MAC fields', async () => {
    const withSecret = {
      ...makeLink({
        id: 'ev-masked',
        retention: 'redacted',
        quote: null,
        quote_bytes: 0,
        locator: null,
        verification_state: null,
      }).evidence,
      quote_mac: 'SECRET_QUOTE_MAC',
      mac_key_version: 3,
    }
    getNoteEvidence.mockResolvedValue({
      links: [{ ...makeLink(), evidence: withSecret }],
    })
    renderWithClient(<NoteEvidenceChips noteId="note-1" />)
    fireEvent.click(await screen.findByRole('button', { name: /Evidence e0: Limits chapter/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Evidence e0' })
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(dialog).toHaveTextContent('No source locator')
    expect(dialog).toHaveTextContent('Redacted')
    expect(screen.queryByRole('button', { name: 'Load full quote' })).not.toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain('SECRET_QUOTE_MAC')
    expect(document.body.innerHTML).not.toContain('mac_key_version')
  })

  test('empty links and hidden 404 responses render nothing without leaking', async () => {
    const { unmount } = renderWithClient(<NoteEvidenceChips noteId="note-empty" />)
    await waitFor(() => expect(getNoteEvidence).toHaveBeenCalledWith('note-empty'))
    await waitFor(() =>
      expect(screen.queryByTestId('note-evidence-loading')).not.toBeInTheDocument(),
    )
    expect(screen.queryByTestId('note-evidence')).not.toBeInTheDocument()
    expect(screen.queryByText('Source evidence is unavailable.')).not.toBeInTheDocument()
    unmount()

    getNoteEvidence.mockRejectedValueOnce(
      new ApiError('missing', 404, null, { code: 'note_not_found', requestId: 'req-note-404' }),
    )
    const note404 = renderWithClient(<NoteEvidenceChips noteId="note-hidden" />)
    await waitFor(() => expect(getNoteEvidence).toHaveBeenCalledWith('note-hidden'))
    await waitFor(() =>
      expect(screen.queryByTestId('note-evidence-loading')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText('Source evidence is unavailable.')).not.toBeInTheDocument()
    expect(document.body.textContent).not.toContain('req-note-404')
    note404.unmount()

    getCardEvidence.mockRejectedValueOnce(
      new ApiError('missing', 404, null, { code: 'card_not_found', requestId: 'req-card-404' }),
    )
    const card404 = renderWithClient(<CardEvidenceChips cardId="card-hidden" />)
    await waitFor(() => expect(getCardEvidence).toHaveBeenCalledWith('card-hidden'))
    await waitFor(() =>
      expect(screen.queryByTestId('card-evidence-loading')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText('Source evidence is unavailable.')).not.toBeInTheDocument()
    card404.unmount()
  })

  test('non-404 errors show a discreet fallback without raw detail and recover via Retry', async () => {
    getNoteEvidence
      .mockRejectedValueOnce(
        new ApiError(
          'raw server detail SECRET_DETAIL',
          500,
          { code: 'server_error', message: 'SECRET_DETAIL' },
          { code: 'server_error', requestId: 'req-secret-1' },
        ),
      )
      .mockResolvedValueOnce({ links: [makeLink()] })
    renderWithClient(<NoteEvidenceChips noteId="note-retry" />)
    expect(await screen.findByText('Source evidence is unavailable.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('SECRET_DETAIL')
    expect(document.body.textContent).not.toContain('req-secret-1')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByRole('button', { name: /Evidence e0: Limits chapter/ }),
    ).toBeInTheDocument()
    expect(getNoteEvidence).toHaveBeenCalledTimes(2)
  })

  test('provenance non-hidden 404 shows unavailable retry with links empty', async () => {
    getNoteEvidence
      .mockResolvedValueOnce({ links: [] })
      .mockRejectedValueOnce(
        new ApiError(
          'raw provenance detail',
          404,
          { code: 'request_failed' },
          { code: 'request_failed', requestId: 'req-provenance-1' },
        ),
      )
    const { client } = renderWithClient(
      <NoteEvidenceChips noteId="note-retry-empty" />,
    )
    await waitFor(() =>
      expect(
        client.getQueryData(['note-evidence', 'note-retry-empty']),
      ).toEqual({ links: [] }),
    )
    await act(async () => {
      await client.invalidateQueries({
        queryKey: ['note-evidence', 'note-retry-empty'],
      })
    })
    expect(await screen.findByText('Source evidence is unavailable.')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Source evidence is unavailable.',
    )
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('raw provenance detail')
    expect(document.body.textContent).not.toContain('req-provenance-1')
  })

  test('cached masked chips still render alongside unavailable retry on refetch failure', async () => {
    const masked = makeLink({
      id: 'ev-masked-cached',
      retention: 'redacted',
      quote: null,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    getNoteEvidence
      .mockResolvedValueOnce({ links: [masked] })
      .mockRejectedValueOnce(
        new ApiError(
          'raw provenance detail',
          500,
          { code: 'server_error' },
          { code: 'server_error', requestId: 'req-provenance-2' },
        ),
      )
    const { client } = renderWithClient(
      <NoteEvidenceChips noteId="note-cached-error" />,
    )
    expect(
      await screen.findByRole('button', { name: /Evidence e0: Limits chapter/ }),
    ).toBeInTheDocument()
    await act(async () => {
      await client.invalidateQueries({
        queryKey: ['note-evidence', 'note-cached-error'],
      })
    })
    expect(await screen.findByText('Source evidence is unavailable.')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /Evidence e0: Limits chapter/ }),
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: /Evidence e0: Limits chapter/ }),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Evidence e0' })
    expect(dialog).toHaveTextContent('Redacted')
    expect(dialog).toHaveTextContent('No quote is stored for this retention.')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('raw provenance detail')
  })

  test('card provenance uses id-scoped server-state query keys and the card id', async () => {
    getCardEvidence.mockResolvedValue({ links: [makeLink({ safe_label: 'Card source' })] })
    const { client } = renderWithClient(<CardEvidenceChips cardId="card-9" />)
    expect(
      await screen.findByRole('button', { name: /Evidence e0: Card source/ }),
    ).toBeInTheDocument()
    expect(getCardEvidence).toHaveBeenCalledWith('card-9')
    const keys = client.getQueryCache().getAll().map((query) => query.queryKey)
    expect(keys).toContainEqual(['card-evidence', 'card-9'])
    const serializedKeys = JSON.stringify(keys)
    expect(serializedKeys).not.toContain('draft')
    expect(serializedKeys).not.toContain('quote')
    expect(serializedKeys).not.toContain('token')
  })

  test('note provenance query keys are scoped by id and refetch for a different note', async () => {
    getNoteEvidence.mockResolvedValue({ links: [makeLink({ safe_label: 'First note source' })] })
    const { client, rerender } = renderWithClient(<NoteEvidenceChips noteId="note-1" />)
    expect(
      await screen.findByRole('button', { name: /Evidence e0: First note source/ }),
    ).toBeInTheDocument()
    getNoteEvidence.mockResolvedValue({ links: [makeLink({ safe_label: 'Second note source' })] })
    rerender(
      <QueryClientProvider client={client}>
        <NoteEvidenceChips noteId="note-2" />
      </QueryClientProvider>,
    )
    expect(
      await screen.findByRole('button', { name: /Evidence e0: Second note source/ }),
    ).toBeInTheDocument()
    expect(getNoteEvidence).toHaveBeenCalledWith('note-1')
    expect(getNoteEvidence).toHaveBeenCalledWith('note-2')
    expect(client.getQueryCache().getAll().map((query) => query.queryKey)).toContainEqual([
      'note-evidence',
      'note-2',
    ])
  })
})
