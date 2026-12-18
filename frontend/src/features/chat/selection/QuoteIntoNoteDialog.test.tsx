import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { QuoteIntoNoteDialog } from './QuoteIntoNoteDialog'
import { ApiError } from '@/lib/api'

const createEvidence = vi.fn()
const createNote = vi.fn()
const linkNoteEvidence = vi.fn()
const previewEvidence = vi.fn()
const sendChatMessage = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    createEvidence: (body: unknown) => createEvidence(body),
    createNote: (body: unknown) => createNote(body),
    linkNoteEvidence: (noteId: string, ids: string[]) =>
      linkNoteEvidence(noteId, ids),
    previewEvidence: (...args: unknown[]) => previewEvidence(...(args as [])),
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...(args as [])),
  }
})

const SOURCE = {
  materialId: '7',
  title: 'Limits notes',
  courseId: '3',
  nodeId: null,
  extractionVersion: 2,
}

function renderDialog(props: Partial<Parameters<typeof QuoteIntoNoteDialog>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onInsertQuote = vi.fn(() => true)
  const onClose = vi.fn()
  const view = render(
    <QueryClientProvider client={client}>
      <QuoteIntoNoteDialog
        open
        onClose={onClose}
        selectionText="A limit describes behavior near a point."
        source={SOURCE}
        noteId="42"
        onInsertQuote={onInsertQuote}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { ...view, client, onInsertQuote, onClose }
}

describe('QuoteIntoNoteDialog', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    createEvidence.mockResolvedValue({ id: 'ev-1' })
    linkNoteEvidence.mockResolvedValue({
      note_id: '42',
      created: 1,
      links: [{ evidence_id: 'ev-1', handle: 'e0', ordinal: 0 }],
    })
    createNote.mockResolvedValue({ id: 'note-1', title: 'Quote — Limits notes' })
  })

  test('source selections send source_selection to evidence API without client text or label', async () => {
    renderDialog({
      source: {
        ...SOURCE,
        materialId: 'm1',
        source: {
          materialId: 'm1',
          revisionId: 'rev-1',
          revisionKey: 'sha-1',
          unitKey: 'code',
          startByte: 6,
          endByte: 10,
        },
      },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    await waitFor(() => expect(createEvidence).toHaveBeenCalledTimes(1))
    expect(createEvidence).toHaveBeenCalledWith({
      source_selection: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
      retention: 'excerpt',
      client_operation_id: expect.stringMatching(/^sel-/),
    })
    const body = createEvidence.mock.calls[0]?.[0] as Record<string, unknown>
    expect(body).not.toHaveProperty('text')
    expect(body).not.toHaveProperty('label')
  })

  test('open-note flow creates evidence, links it then inserts the quote once', async () => {
    const { onInsertQuote, client } = renderDialog()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    await waitFor(() => expect(onInsertQuote).toHaveBeenCalledWith(
      'A limit describes behavior near a point.',
    ))
    expect(createEvidence).toHaveBeenCalledWith(
      expect.objectContaining({
        text: 'A limit describes behavior near a point.',
        label: 'Limits notes',
        retention: 'excerpt',
        client_operation_id: expect.stringMatching(/^sel-/),
      }),
    )
    expect(linkNoteEvidence).toHaveBeenCalledWith('42', ['ev-1'])
    expect(onInsertQuote).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Quote inserted and source saved.')).toBeInTheDocument()
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['note-evidence', '42'] })
  })

  test('evidence-create failure offers insert-without-evidence fallback and retry provenance without duplicating the quote', async () => {
    createEvidence
      .mockRejectedValueOnce(new ApiError('x', 503, null, { code: 'evidence_unavailable' }))
      .mockResolvedValueOnce({ id: 'ev-2' })
    const { onInsertQuote } = renderDialog()
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText(/You can still insert the quote without saved source evidence/),
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: 'Insert quote without saved source evidence' }),
    )
    expect(onInsertQuote).toHaveBeenCalledTimes(1)
    expect(
      screen.getByText(
        'Quote inserted; source link was not saved — Retry provenance.',
      ),
    ).toBeInTheDocument()
    const firstOp = createEvidence.mock.calls[0][0].client_operation_id
    fireEvent.click(screen.getByRole('button', { name: 'Retry saving source' }))
    await waitFor(() => expect(linkNoteEvidence).toHaveBeenCalledWith('42', ['ev-2']))
    expect(createEvidence.mock.calls[1][0].client_operation_id).toBe(firstOp)
    expect(onInsertQuote).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Quote inserted and source saved.')).toBeInTheDocument()
  })

  test('link failure inserts the plain quote once, retains evidence and retries only the link', async () => {
    linkNoteEvidence
      .mockRejectedValueOnce(new ApiError('x', 404, null, { code: 'evidence_not_found' }))
      .mockResolvedValueOnce({ note_id: '42', created: 0, links: [] })
    const { onInsertQuote } = renderDialog()
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText(
        'Quote inserted; source evidence link not saved — Retry link.',
      ),
    ).toBeInTheDocument()
    expect(onInsertQuote).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Quote inserted and source saved.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry link' }))
    await waitFor(() => expect(linkNoteEvidence).toHaveBeenCalledTimes(2))
    expect(linkNoteEvidence.mock.calls[1]).toEqual(['42', ['ev-1']])
    expect(createEvidence).toHaveBeenCalledTimes(1)
    expect(onInsertQuote).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Quote inserted and source saved.')).toBeInTheDocument()
  })

  test('standalone single-target form creates a note with quote body and evidence_ids', async () => {
    const { client } = renderDialog({ noteId: null })
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    expect(screen.getByRole('dialog', { name: 'Create note from quote' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Note title (optional)'), {
      target: { value: 'My quote note' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create note' }))
    await waitFor(() => expect(createNote).toHaveBeenCalled())
    expect(createNote).toHaveBeenCalledWith({
      title: 'My quote note',
      body_md:
        '> A limit describes behavior near a point.\n\n— [Limits notes](sa-material://7)',
      course_id: '3',
      node_id: null,
      evidence_ids: ['ev-1'],
    })
    expect(await screen.findByText('Note created.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open note' })).toHaveAttribute(
      'href',
      '/note/note-1',
    )
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['note-evidence', 'note-1'] })
  })

  test('standalone ambiguous note outcome warns to check Notes and never auto-retries', async () => {
    createNote.mockRejectedValue(new TypeError('network'))
    renderDialog({ noteId: null })
    fireEvent.click(screen.getByRole('button', { name: 'Create note' }))
    expect(
      await screen.findByText(
        'The note may have been created — check Notes before retrying.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Notes' })).toHaveAttribute(
      'href',
      '/notes',
    )
    expect(createNote).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('button', { name: 'Retry creating note' })).not.toBeInTheDocument()
  })

  test('standalone evidence failure falls back to creating the note without evidence, then retries provenance with a link', async () => {
    createEvidence
      .mockRejectedValueOnce(new ApiError('x', 503, null, { code: 'evidence_unavailable' }))
      .mockResolvedValueOnce({ id: 'ev-3' })
    renderDialog({ noteId: null })
    fireEvent.click(screen.getByRole('button', { name: 'Create note' }))
    expect(
      await screen.findByText(/You can still create the note without saved source evidence/),
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: 'Create note without saved source evidence' }),
    )
    await waitFor(() => expect(createNote).toHaveBeenCalled())
    expect(createNote.mock.calls[0][0]).not.toHaveProperty('evidence_ids')
    expect(
      await screen.findByText('Note created without saved source evidence.'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry saving source' }))
    await waitFor(() => expect(linkNoteEvidence).toHaveBeenCalledWith('note-1', ['ev-3']))
    expect(await screen.findByText('Source evidence linked.')).toBeInTheDocument()
    expect(createNote).toHaveBeenCalledTimes(1)
  })

  test('standalone partial failure keeps evidence id for retrying only the note call', async () => {
    createNote
      .mockRejectedValueOnce(new ApiError('x', 422, null, { code: 'validation_error' }))
      .mockResolvedValueOnce({ id: 'note-2' })
    renderDialog({ noteId: null })
    fireEvent.click(screen.getByRole('button', { name: 'Create note' }))
    expect(
      await screen.findByText('Some input was not valid. Check the fields and try again.', {
        exact: false,
      }),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry creating note' }))
    await waitFor(() => expect(createNote).toHaveBeenCalledTimes(2))
    expect(createEvidence).toHaveBeenCalledTimes(1)
    expect(createNote.mock.calls[1][0].evidence_ids).toEqual(['ev-1'])
  })

  test('cancel after an evidence failure reports failure and creates no note or preview', async () => {
    createEvidence.mockRejectedValue(
      new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
    )
    const onClose = vi.fn()
    renderDialog({ onClose })
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText(/You can still insert the quote without saved source evidence/),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledWith({ succeeded: false })
    expect(createNote).not.toHaveBeenCalled()
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('a failed or no-op insertion is not claimed as inserted and can be retried', async () => {
    const onInsertQuote = vi
      .fn()
      .mockReturnValueOnce(false)
      .mockReturnValueOnce(true)
    const onClose = vi.fn()
    renderDialog({ onInsertQuote, onClose })
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText('The quote could not be inserted. Try again.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Quote inserted and source saved.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry insert' }))
    expect(await screen.findByText('Quote inserted and source saved.')).toBeInTheDocument()
    expect(onInsertQuote).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledWith({ succeeded: true })
  })

  test('async insertion waits for the result before claiming insertion', async () => {
    const box: { resolve?: (value: boolean) => void } = {}
    const onInsertQuote = vi.fn(
      () =>
        new Promise<boolean>((resolve) => {
          box.resolve = resolve
        }),
    )
    renderDialog({ onInsertQuote })
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    await waitFor(() => expect(onInsertQuote).toHaveBeenCalled())
    expect(screen.queryByText('Quote inserted and source saved.')).not.toBeInTheDocument()
    box.resolve?.(true)
    expect(await screen.findByText('Quote inserted and source saved.')).toBeInTheDocument()
  })

  test('keeps the dialog note target stable when the noteId prop changes while open', async () => {
    const onInsertQuote = vi.fn(() => true)
    const { rerender, client } = renderDialog({ onInsertQuote })
    rerender(
      <QueryClientProvider client={client}>
        <QuoteIntoNoteDialog
          open
          onClose={vi.fn()}
          selectionText="A limit describes behavior near a point."
          source={SOURCE}
          noteId={null}
          onInsertQuote={onInsertQuote}
        />
      </QueryClientProvider>,
    )
    expect(screen.getByRole('dialog', { name: 'Quote into note' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    await waitFor(() => expect(onInsertQuote).toHaveBeenCalled())
    expect(createNote).not.toHaveBeenCalled()
  })

  test('retention help, target selection and no preview/provider calls', async () => {
    renderDialog({ onInsertQuote: vi.fn(() => true) })
    fireEvent.click(screen.getByRole('button', { name: 'Insert quote' }))
    await screen.findByText('Quote inserted and source saved.')
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('shows retention help and blocks oversized selections', async () => {
    const first = renderDialog({ selectionText: 'x'.repeat(66000) })
    expect(screen.getByText(/This selection is too large/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Insert quote' })).toBeDisabled()
    first.unmount()
    renderDialog({ noteId: null })
    fireEvent.change(screen.getByLabelText('Retention'), {
      target: { value: 'reference_only' },
    })
    expect(
      screen.getAllByText('Saves only the source reference; the quote text is not stored.').length,
    ).toBeGreaterThan(0)
  })
})
