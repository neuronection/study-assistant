import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, expectTypeOf, test, vi } from 'vitest'

import type { ExtractionView } from './ExtractionView'
import type { MaterialDetailBody } from './MaterialDetailBody'
import { SelectionSurface } from './SelectionSurface'
import type { QuoteIntoNoteDialog } from '@/features/chat/selection/QuoteIntoNoteDialog'
import { useSelectionStore } from './selectionActions'
import { StudyChatProvider } from '@/features/chat/useStudyChat'
import { ApiError } from '@/lib/api'
import { useChatStore } from '@/lib/chat-store'

const listCourses = vi.fn()
const listChatSessions = vi.fn()
const courseTree = vi.fn()
const previewEvidence = vi.fn()
const createEvidence = vi.fn()
const linkNoteEvidence = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => listCourses(),
    listChatSessions: () => listChatSessions(),
    courseTree: (id: string) => courseTree(id),
    previewEvidence: (...args: unknown[]) => previewEvidence(...(args as [])),
    createEvidence: (body: unknown) => createEvidence(body),
    linkNoteEvidence: (noteId: string, ids: string[]) =>
      linkNoteEvidence(noteId, ids),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/' } }),
  useNavigate: () => vi.fn(),
  Link: ({
    children,
    to,
    className,
  }: {
    children: React.ReactNode
    to: string
    className?: string
  }) => (
    <a href={to} className={className}>
      {children}
    </a>
  ),
}))

function renderSurface(props: Partial<Parameters<typeof SelectionSurface>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const result = render(
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>
        <SelectionSurface
          contentRef={{ current: null }}
          materialId="7"
          materialTitle="Notes"
          courseId="3"
          extractionVersion={2}
          markdown="alpha beta gamma"
          scopeNodeId="8"
          canEdit={false}
          onStartEditing={vi.fn()}
          {...props}
        >
          <p data-testid="line">alpha beta gamma</p>
        </SelectionSurface>
      </StudyChatProvider>
    </QueryClientProvider>,
  )
  return { ...result, client }
}

function selectLine() {
  const target = screen.getByTestId('line')
  const range = document.createRange()
  range.selectNodeContents(target)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
  fireEvent.mouseUp(target.closest('[data-selection-surface]')!)
}

describe('SelectionSurface selection actions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listCourses.mockResolvedValue([])
    listChatSessions.mockResolvedValue([])
    courseTree.mockResolvedValue([{ id: 'r', title: 'Course', children: [] }])
    createEvidence.mockResolvedValue({
      id: 'ev-1',
      safe_label: 'Notes',
      retention: 'excerpt',
      quote: 'alpha beta gamma',
    })
    linkNoteEvidence.mockResolvedValue({
      note_id: '42',
      created: 1,
      links: [{ evidence_id: 'ev-1', handle: 'e0', ordinal: 0 }],
    })
    useSelectionStore.getState().clearActive()
    useChatStore.setState({
      open: false,
      session: null,
      pendingSend: null,
      pendingTurns: {},
      viewerAsks: {},
      selectionAsks: {},
      width: 384,
    })
  })

  test('toolbar primary Ask is a length-only label and overflow exposes the action registry', async () => {
    renderSurface()
    selectLine()
    const toolbar = await screen.findByRole('toolbar', {
      name: 'Selection actions — 16 selected',
    })
    expect(toolbar).toBeInTheDocument()
    expect(toolbar.getAttribute('aria-label')).not.toContain('alpha beta gamma')
    expect(screen.getByRole('button', { name: 'Ask about this' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'More selection actions' }))
    const menu = await screen.findByRole('menu', { name: 'Selection actions' })
    expect(menu).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Explain/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Quiz me/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Find theory/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Quote into note/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Make card/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Copy reference/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Open in editor/ })).toBeInTheDocument()
  })

  test('Menu key opens the context menu when selected and the keyboard dialog when not', async () => {
    renderSurface()
    const surface = screen.getByRole('region', { name: 'Extracted material text' })
    expect(surface).toHaveAttribute('tabindex', '0')
    expect(surface).toHaveAttribute('data-selection-surface')
    surface.focus()
    fireEvent.keyDown(surface, { key: 'ContextMenu' })
    expect(
      await screen.findByRole('dialog', { name: 'Select with keyboard' }),
    ).toBeInTheDocument()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Select with keyboard' })).not.toBeInTheDocument(),
    )
    expect(document.activeElement).toBe(surface)

    selectLine()
    await screen.findByRole('toolbar')
    surface.focus()
    fireEvent.keyDown(surface, { key: 'F10', shiftKey: true })
    expect(await screen.findByRole('menu', { name: 'Selection actions' })).toBeInTheDocument()
  })

  test('keyboard-only flow selects an exact substring, opens the menu and the composer', async () => {
    renderSurface()
    const surface = screen.getByRole('region', { name: 'Extracted material text' })
    surface.focus()
    fireEvent.keyDown(surface, { key: 'ContextMenu' })
    const dialog = await screen.findByRole('dialog', { name: 'Select with keyboard' })
    expect(dialog).toBeInTheDocument()
    const textarea = screen.getByLabelText('Extraction text (read-only)') as HTMLTextAreaElement
    textarea.setSelectionRange(6, 10)
    fireEvent.select(textarea)
    fireEvent.click(screen.getByRole('button', { name: 'Use selected text' }))
    expect(await screen.findByRole('menu', { name: 'Selection actions' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: /Ask about this/ }))
    const composer = await screen.findByRole('dialog', {
      name: 'Ask about this selection',
    })
    expect(composer).toBeInTheDocument()
    expect(screen.getAllByText('beta').length).toBeGreaterThan(0)
  })

  test('toolbar roving focus uses arrows and Escape restores selection and focus', async () => {
    renderSurface()
    selectLine()
    const ask = await screen.findByRole('button', { name: 'Ask about this' })
    const more = screen.getByRole('button', { name: 'More selection actions' })
    ask.focus()
    fireEvent.keyDown(ask, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(more)
    fireEvent.keyDown(more, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(ask)
    fireEvent.keyDown(ask, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('toolbar')).not.toBeInTheDocument())
    expect(window.getSelection()?.toString()).toBe('alpha beta gamma')
  })

  test('copy reference copies the honest title + extraction version, never selection text', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    renderSurface()
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    fireEvent.click(await screen.findByRole('menuitem', { name: /Copy reference/ }))
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith('Notes (extraction v2)'),
    )
    expect(writeText.mock.calls[0][0]).not.toContain('alpha beta gamma')
    expect(await screen.findByText('Reference copied')).toBeInTheDocument()
  })

  test('open editor is disabled with a reason when the surface has no editable text', async () => {
    renderSurface({ canEdit: false })
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    const editor = await screen.findByRole('menuitem', { name: /Open in editor/ })
    expect(editor).toHaveAttribute('aria-disabled', 'true')
    expect(editor).toHaveTextContent('This material has no editable text')
  })

  test('open editor invokes the existing edit mode when editable', async () => {
    const onStartEditing = vi.fn()
    renderSurface({ canEdit: true, onStartEditing })
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    fireEvent.click(await screen.findByRole('menuitem', { name: /Open in editor/ }))
    expect(onStartEditing).toHaveBeenCalledTimes(1)
  })

  test('oversized selections disable inference/manual actions but keep Copy reference', async () => {
    renderSurface()
    const line = screen.getByTestId('line')
    line.textContent = 'x'.repeat(66000)
    const range = document.createRange()
    range.selectNodeContents(line)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    fireEvent.mouseUp(line.closest('[data-selection-surface]')!)
    expect(
      await screen.findByRole('button', { name: 'Ask about this' }),
    ).toBeDisabled()
    expect(
      screen.getByText('Selection is too large for saved evidence actions'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'More selection actions' }))
    const quote = await screen.findByRole('menuitem', { name: /Quote into note/ })
    expect(quote).toHaveAttribute('aria-disabled', 'true')
    const copy = screen.getByRole('menuitem', { name: /Copy reference/ })
    expect(copy).toHaveAttribute('aria-disabled', 'false')
  })

  test('right-click with a selection opens the context menu at the selection', async () => {
    renderSurface()
    selectLine()
    await screen.findByRole('toolbar')
    const surface = screen.getByRole('region', { name: 'Extracted material text' })
    fireEvent.contextMenu(surface)
    expect(await screen.findByRole('menu', { name: 'Selection actions' })).toBeInTheDocument()
  })

  test('copy reference announces failure when clipboard is unavailable or rejects', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: undefined,
    })
    renderSurface()
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    fireEvent.click(await screen.findByRole('menuitem', { name: /Copy reference/ }))
    expect(await screen.findByText('Could not copy reference')).toBeInTheDocument()
    expect(screen.queryByText('Reference copied')).not.toBeInTheDocument()
  })

  test('quote action is disabled with a reason while the split-pane note is pending', async () => {
    renderSurface({
      quotePending: true,
      quotePendingReasonKey: 'study.notePendingQuoteReason',
      noteId: null,
      onQuoteSelection: vi.fn(() => true),
    })
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    const quote = await screen.findByRole('menuitem', { name: /Quote into note/ })
    expect(quote).toHaveAttribute('aria-disabled', 'true')
    expect(quote).toHaveTextContent(
      'The note is still being created — quoting will be available in a moment.',
    )
  })

  test('overflow menu arrow keys do not bubble into the toolbar', async () => {
    renderSurface()
    selectLine()
    const more = await screen.findByRole('button', { name: 'More selection actions' })
    fireEvent.click(more)
    const menu = await screen.findByRole('menu', { name: 'Selection actions' })
    const first = within(menu).getAllByRole('menuitem')[0]
    first.focus()
    fireEvent.keyDown(first, { key: 'ArrowRight' })
    expect(screen.getByRole('menu', { name: 'Selection actions' })).toBeInTheDocument()
    expect(document.activeElement).toBe(first)
  })

  test('cancelling the quote dialog does not announce success', async () => {
    createEvidence.mockRejectedValue(
      new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
    )
    renderSurface({ noteId: '42', onQuoteSelection: vi.fn(() => true) })
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    fireEvent.click(await screen.findByRole('menuitem', { name: /Quote into note/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Quote into note' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText(/You can still insert the quote without saved source evidence/),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByText('Quote added')).not.toBeInTheDocument()
  })

  test('closing the quote dialog announces success only after insertion succeeded', async () => {
    const onQuoteSelection = vi.fn().mockResolvedValue(true)
    renderSurface({ noteId: '42', onQuoteSelection })
    selectLine()
    fireEvent.click(
      await screen.findByRole('button', { name: 'More selection actions' }),
    )
    fireEvent.click(await screen.findByRole('menuitem', { name: /Quote into note/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Quote into note' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Insert quote' }))
    expect(
      await screen.findByText('Quote inserted and source saved.'),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(await screen.findByText('Quote added')).toBeInTheDocument()
  })

  test('quote and selection handlers accept only boolean or Promise<boolean>', async () => {
    type QuoteHandler =
      | ((text: string) => boolean | Promise<boolean>)
      | undefined
    expectTypeOf<
      Parameters<typeof SelectionSurface>[0]['onQuoteSelection']
    >().toEqualTypeOf<QuoteHandler>()
    expectTypeOf<
      Parameters<typeof ExtractionView>[0]['onQuoteSelection']
    >().toEqualTypeOf<QuoteHandler>()
    expectTypeOf<
      Parameters<typeof MaterialDetailBody>[0]['onQuoteSelection']
    >().toEqualTypeOf<QuoteHandler>()
    expectTypeOf<
      Parameters<typeof QuoteIntoNoteDialog>[0]['onInsertQuote']
    >().toEqualTypeOf<QuoteHandler>()
    const accepted = (handler: (text: string) => boolean | Promise<boolean>) =>
      handler
    expect(accepted(() => true)('quote')).toBe(true)
    expect(await accepted(() => Promise.resolve(true))('quote')).toBe(true)
    // @ts-expect-error void-returning quote handlers are rejected
    accepted(() => undefined)
  })

  test('unmount clears the last captured selection from the shared store', async () => {
    const { unmount } = renderSurface()
    selectLine()
    await waitFor(() => expect(useSelectionStore.getState().active?.text).toBe('alpha beta gamma'))
    act(() => {
      unmount()
    })
    expect(useSelectionStore.getState().active).toBeNull()
  })
})
