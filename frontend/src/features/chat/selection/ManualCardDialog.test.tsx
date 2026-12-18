import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ManualCardDialog } from './ManualCardDialog'
import { ApiError } from '@/lib/api'
import { utf8ByteLength } from '@/lib/selectionLabel'

const createEvidence = vi.fn()
const createFlashcard = vi.fn()
const listCourses = vi.fn()
const courseTree = vi.fn()
const dueFlashcards = vi.fn()
const previewEvidence = vi.fn()
const sendChatMessage = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    createEvidence: (body: unknown) => createEvidence(body),
    createFlashcard: (body: unknown) => createFlashcard(body),
    listCourses: () => listCourses(),
    courseTree: (id: string) => courseTree(id),
    dueFlashcards: () => dueFlashcards(),
    previewEvidence: (...args: unknown[]) => previewEvidence(...(args as [])),
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...(args as [])),
  }
})

const SOURCE = { title: 'Limits notes', courseId: '3', nodeId: null }

function renderDialog(
  props: Partial<Parameters<typeof ManualCardDialog>[0]> = {},
  probe?: ReactNode,
  cachedCourses?: Array<{ id: string; title: string }>,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (cachedCourses !== undefined) {
    client.setQueryData(['courses'], cachedCourses)
  }
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const onClose = vi.fn()
  const view = render(
    <QueryClientProvider client={client}>
      <ManualCardDialog
        open
        onClose={onClose}
        selectionText="A limit describes behavior near a point."
        source={SOURCE}
        {...props}
      />
      {probe}
    </QueryClientProvider>,
  )
  return { ...view, client, invalidate, onClose }
}

function DueReviewProbe() {
  const due = useQuery({
    queryKey: ['cards-due'],
    queryFn: () => dueFlashcards(),
  })
  return (
    <div data-testid="due-review">
      {(due.data ?? []).map((card: { front_md: string }) => card.front_md).join(',')}
    </div>
  )
}

describe('ManualCardDialog', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    listCourses.mockResolvedValue([
      { id: '3', title: 'Calculus' },
      { id: '4', title: 'Algebra' },
    ])
    courseTree.mockImplementation((id: string) =>
      Promise.resolve([
        {
          id: 'root',
          title: 'Root',
          is_root: true,
          children: [
            { id: id === '4' ? 'n4' : 'n1', title: id === '4' ? 'Groups' : 'Limits', is_root: false, children: [] },
          ],
        },
      ]),
    )
    dueFlashcards.mockResolvedValue([])
    createEvidence.mockResolvedValue({
      id: 'ev-1',
      safe_label: 'Limits notes',
      retention: 'excerpt',
      quote: 'A limit describes behavior near a point.',
    })
    createFlashcard.mockResolvedValue({ id: 'card-1', front_md: 'x', back_md: 'y' })
  })

  test('enforces 2000-char front/back and 65,536-byte selection limits', async () => {
    const first = renderDialog()
    const front = screen.getByLabelText('Front')
    fireEvent.change(front, { target: { value: 'x'.repeat(2001) } })
    expect(
      screen.getByText('Front and back must be at most 2000 characters.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create card' })).toBeDisabled()
    fireEvent.change(front, { target: { value: 'ok front' } })
    const back = screen.getByLabelText('Back')
    fireEvent.change(back, { target: { value: 'y'.repeat(2001) } })
    expect(screen.getByRole('button', { name: 'Create card' })).toBeDisabled()
    fireEvent.change(back, { target: { value: 'ok back' } })
    expect(screen.getByRole('button', { name: 'Create card' })).toBeEnabled()
    first.unmount()

    const second = renderDialog({ selectionText: 'x'.repeat(66000) })
    expect(utf8ByteLength('x'.repeat(66000))).toBeGreaterThan(65536)
    expect(
      screen.getByText(/This selection is too large/),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create card' })).toBeDisabled()
    second.unmount()
  })

  test('creates evidence with client_operation_id then creates a card with evidence_ids and invalidates review caches', async () => {
    const { invalidate } = renderDialog()
    expect(screen.getByLabelText('Front')).toHaveValue(
      'A limit describes behavior near a point.',
    )
    fireEvent.change(screen.getByLabelText('Back'), {
      target: { value: 'Near a point, not at it.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['card-evidence', 'card-1'] })
    expect(createEvidence).toHaveBeenCalledWith({
      text: 'A limit describes behavior near a point.',
      label: 'Limits notes',
      retention: 'excerpt',
      client_operation_id: expect.stringMatching(/^sel-/),
    })
    expect(createFlashcard).toHaveBeenCalledWith({
      kind: 'card_basic',
      front_md: 'A limit describes behavior near a point.',
      back_md: 'Near a point, not at it.',
      course_id: '3',
      node_id: null,
      evidence_ids: ['ev-1'],
    })
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ['cards'] }),
    )
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['cards-due'] })
    expect(await screen.findByText('Card created.')).toBeInTheDocument()
  })

  test('uses plain promises without creating React Query mutations', async () => {
    const { client, invalidate } = renderDialog()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(client.getMutationCache().getAll()).toHaveLength(0)
    expect(invalidate).toHaveBeenCalled()
  })

  test('retries only the card call after a definitive card failure and reuses the evidence id', async () => {
    createFlashcard
      .mockRejectedValueOnce(new ApiError('x', 422, null, { code: 'validation_error' }))
      .mockResolvedValueOnce({ id: 'card-1' })
    renderDialog()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    expect(
      await screen.findByText('Some input was not valid. Check the fields and try again.', {
        exact: false,
      }),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry creating card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalledTimes(2))
    expect(createEvidence).toHaveBeenCalledTimes(1)
    expect(createFlashcard.mock.calls[1][0]).toMatchObject({
      evidence_ids: ['ev-1'],
    })
  })

  test('ambiguous card outcome warns to check Review and never auto-retries', async () => {
    createFlashcard.mockRejectedValue(new TypeError('network'))
    renderDialog()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    expect(
      await screen.findByText('The card may have been created — check Review before retrying.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Review' })).toHaveAttribute(
      'href',
      '/review',
    )
    expect(createFlashcard).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('button', { name: 'Retry creating card' })).not.toBeInTheDocument()
  })

  test('evidence failure offers honest fallback create-without-evidence and retry provenance with the same client_operation_id', async () => {
    createEvidence
      .mockRejectedValueOnce(new ApiError('x', 503, null, { code: 'evidence_unavailable' }))
      .mockResolvedValueOnce({ id: 'ev-2' })
    renderDialog()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    expect(
      await screen.findByText('Saving the source evidence failed.'),
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: 'Create card without saved source evidence' }),
    )
    await waitFor(() =>
      expect(createFlashcard).toHaveBeenCalledWith(
        expect.not.objectContaining({ evidence_ids: expect.anything() }),
      ),
    )
    expect(
      await screen.findByText('Card created without saved source evidence.'),
    ).toBeInTheDocument()
    expect(createFlashcard).toHaveBeenCalledTimes(1)
    const firstOp = createEvidence.mock.calls[0][0].client_operation_id

    fireEvent.click(screen.getByRole('button', { name: 'Retry saving source' }))
    await waitFor(() => expect(createEvidence).toHaveBeenCalledTimes(2))
    expect(createEvidence.mock.calls[1][0].client_operation_id).toBe(firstOp)
    expect(
      await screen.findByText(
        'Source saved, but it could not be linked to the existing card.',
      ),
    ).toBeInTheDocument()
    expect(createFlashcard).toHaveBeenCalledTimes(1)
  })

  test('failed provenance retry after create-without-evidence stays created and never re-offers card creation', async () => {
    createEvidence
      .mockRejectedValueOnce(new ApiError('x', 503, null, { code: 'evidence_unavailable' }))
      .mockRejectedValueOnce(new ApiError('x', 503, null, { code: 'evidence_unavailable' }))
    renderDialog()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    expect(await screen.findByText('Saving the source evidence failed.')).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: 'Create card without saved source evidence' }),
    )
    expect(
      await screen.findByText('Card created without saved source evidence.'),
    ).toBeInTheDocument()
    expect(createFlashcard).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Retry saving source' }))
    expect(
      await screen.findByText('Evidence storage is temporarily unavailable. Try again.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Card created without saved source evidence.')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Create card without saved source evidence' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry saving source' })).toBeInTheDocument()
    expect(createFlashcard).toHaveBeenCalledTimes(1)
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('source course wins over first-course fallback when courses are already cached', async () => {
    listCourses.mockResolvedValue([
      { id: '4', title: 'Algebra' },
      { id: '3', title: 'Calculus' },
    ])
    renderDialog(
      { source: { title: 'Limits notes', courseId: '3', nodeId: null } },
      undefined,
      [
        { id: '4', title: 'Algebra' },
        { id: '3', title: 'Calculus' },
      ],
    )
    const courseSelect = screen.getByLabelText('Course')
    expect(courseSelect).toHaveValue('3')
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(createFlashcard.mock.calls[0][0]).toMatchObject({
      course_id: '3',
    })
  })

  test('falls back to the first course when there is no source course', async () => {
    renderDialog(
      { source: { title: 'Standalone note', courseId: null, nodeId: null } },
      undefined,
      [
        { id: '4', title: 'Algebra' },
        { id: '3', title: 'Calculus' },
      ],
    )
    expect(screen.getByLabelText('Course')).toHaveValue('4')
  })

  test('changing the course resets the node target and defaults target from the source', async () => {
    renderDialog({
      source: { title: 'Limits notes', courseId: '3', nodeId: 'n1' },
    })
    const nodeSelect = await screen.findByLabelText('Target topic')
    await screen.findByRole('option', { name: /Limits/ })
    expect(nodeSelect).toHaveValue('n1')
    const courseSelect = screen.getByLabelText('Course')
    fireEvent.change(courseSelect, { target: { value: '4' } })
    expect(courseSelect).toHaveValue('4')
    expect(screen.getByLabelText('Target topic')).toHaveValue('')
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(createFlashcard.mock.calls[0][0]).toMatchObject({
      course_id: '4',
      node_id: null,
    })
  })

  test('uses existing evidence directly when making a card from the evidence inspector', async () => {
    renderDialog({
      existingEvidence: {
        id: 'ev-existing',
        evidence_kind: 'paste',
        safe_label: 'Limits note',
        retention: 'excerpt',
        quote: 'existing quote',
        quote_truncated: false,
        quote_bytes: 14,
        locator_schema_version: 1,
        created_via: 'study_ui',
        created_at: '2026-12-17T00:00:00Z',
      },
      initialFront: 'existing quote',
    })
    expect(screen.getByLabelText('Front')).toHaveValue('existing quote')
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'back' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(createEvidence).not.toHaveBeenCalled()
    expect(createFlashcard.mock.calls[0][0].evidence_ids).toEqual(['ev-existing'])
  })

  test('invalidating cards-due makes the created card visible to the review query', async () => {
    dueFlashcards
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([
        {
          id: 'card-1',
          front_md: 'A limit describes behavior near a point.',
          back_md: 'Near a point, not at it.',
        },
      ])
    const { invalidate } = renderDialog({}, <DueReviewProbe />)
    expect(await screen.findByTestId('due-review')).toHaveTextContent('')
    fireEvent.change(screen.getByLabelText('Back'), {
      target: { value: 'Near a point, not at it.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() =>
      expect(screen.getByTestId('due-review')).toHaveTextContent(
        'A limit describes behavior near a point.',
      ),
    )
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['cards-due'] })
  })

  test('source selections send source_selection to evidence API without client text or label', async () => {
    renderDialog({
      source: {
        materialId: 'm1',
        title: 'main.py',
        courseId: '3',
        nodeId: null,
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
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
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

  test('shows retention help and sends the chosen retention', async () => {
    renderDialog()
    fireEvent.change(screen.getByLabelText('Retention'), {
      target: { value: 'redacted' },
    })
    expect(
      screen.getByText(
        'Saves only the source reference; neither the quote text nor the source locator is stored.',
      ),
    ).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Back'), { target: { value: 'answer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create card' }))
    await waitFor(() => expect(createFlashcard).toHaveBeenCalled())
    expect(createEvidence.mock.calls[0][0].retention).toBe('redacted')
  })
})
