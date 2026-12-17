import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { CommandPalette } from './CommandPalette'
import {
  makeActiveSelection,
  registerSelectionActionHandler,
  useSelectionStore,
} from '@/features/library/selectionActions'

const listCourses = vi.fn()
const listNotes = vi.fn()
const listQuizzes = vi.fn()
const listExercises = vi.fn()
const courseTree = vi.fn()
const search = vi.fn()
const navigate = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => listCourses(),
    listNotes: (...args: unknown[]) => listNotes(...(args as [])),
    listQuizzes: () => listQuizzes(),
    listExercises: () => listExercises(),
    courseTree: (id: string) => courseTree(id),
    search: (query: string) => search(query),
  }
})

vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { href: '/', search: {} } }),
  useNavigate: () => navigate,
}))

describe('CommandPalette selection commands', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    listCourses.mockResolvedValue([])
    listNotes.mockResolvedValue({ items: [], next_cursor: null })
    listQuizzes.mockResolvedValue([])
    listExercises.mockResolvedValue([])
    courseTree.mockResolvedValue([])
    search.mockResolvedValue({ query: '', hits: [] })
    useSelectionStore.getState().clearActive()
  })

  test('no selection shows no selection group', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <CommandPalette open onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    await screen.findByText('New note')
    expect(screen.queryByText('Selection')).not.toBeInTheDocument()
    expect(screen.queryByText('Ask about this')).not.toBeInTheDocument()
  })

  test('active selection adds registry commands with disabled reasons and invokes the handler', async () => {
    const handler = vi.fn()
    const unregister = registerSelectionActionHandler(handler)
    useSelectionStore.getState().setActive(
      makeActiveSelection('alpha beta', {
        materialId: '7',
        title: 'Notes',
        courseId: '3',
        nodeId: null,
        canEdit: false,
        canHighlight: true,
      }),
    )
    const onClose = vi.fn()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <CommandPalette open onClose={onClose} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Selection')).toBeInTheDocument()
    expect(screen.getByText('Ask about this')).toBeInTheDocument()
    expect(screen.getByText('Find theory')).toBeInTheDocument()
    expect(screen.getByText('Open in editor')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Ask about this'))
    expect(handler).toHaveBeenCalledWith('ask', expect.objectContaining({ text: 'alpha beta' }))
    expect(onClose).toHaveBeenCalled()
    unregister()
    useSelectionStore.getState().clearActive()
  })

  test('selection commands filter by query and dispatch to the matching surface material handler', async () => {
    const handler7 = vi.fn()
    const handler8 = vi.fn()
    const unregister7 = registerSelectionActionHandler(handler7, '7')
    const unregister8 = registerSelectionActionHandler(handler8, '8')
    useSelectionStore.getState().setActive(
      makeActiveSelection('gamma delta', {
        materialId: '8',
        title: 'Second material',
        courseId: '3',
        nodeId: null,
        canEdit: true,
        canHighlight: true,
      }),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <CommandPalette open onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Selection')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('combobox', { name: /type a command/i }), {
      target: { value: 'zzzz-no-match' },
    })
    expect(screen.queryByText('Selection')).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('combobox', { name: /type a command/i }), {
      target: { value: '' },
    })
    expect(await screen.findByText('Selection')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Ask about this'))
    expect(handler8).toHaveBeenCalledWith(
      'ask',
      expect.objectContaining({ text: 'gamma delta' }),
    )
    expect(handler7).not.toHaveBeenCalled()
    unregister7()
    unregister8()
    useSelectionStore.getState().clearActive()
  })

  test('oversized selection commands are disabled with a localized reason', async () => {
    const unregister = registerSelectionActionHandler(vi.fn())
    useSelectionStore.getState().setActive(
      makeActiveSelection('x'.repeat(66000), {
        materialId: '7',
        title: 'Notes',
        courseId: '3',
        nodeId: null,
        canEdit: true,
        canHighlight: true,
      }),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <CommandPalette open onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    await screen.findByText('Find theory')
    const disabled = screen
      .getAllByRole('option')
      .find((option) => option.textContent?.includes('Find theory'))
    expect(disabled).toHaveAttribute('aria-disabled', 'true')
    expect(disabled?.textContent).toContain(
      'Selection is too large for saved evidence actions',
    )
    unregister()
    useSelectionStore.getState().clearActive()
  })
})
