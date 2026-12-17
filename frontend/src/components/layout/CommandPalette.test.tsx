import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { CommandPalette, useCommandPaletteOpen } from './CommandPalette'
import { useSelectionStore } from '@/features/library/selectionActions'
import { useCaptureStore } from '@/lib/capture-store'
import { useImportUrlStore } from '@/lib/import-url-store'
import { useInterfacePrefsStore } from '@/lib/interface-prefs'
import { useWorkspaceStore } from '@/lib/workspace-store'

const listCourses = vi.fn()
const listNotes = vi.fn()
const listQuizzes = vi.fn()
const listExercises = vi.fn()
const createNote = vi.fn()
const courseTree = vi.fn()
const generateQuiz = vi.fn()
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
    createNote: (body: unknown) => createNote(body),
    courseTree: (id: string) => courseTree(id),
    generateQuiz: (body: unknown) => generateQuiz(body),
    search: (query: string) => search(query),
  }
})

vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
      select({ location: { href: '/', search: {} } }),
  useNavigate: () => navigate,
}))

function renderPalette(open = true, onClose: () => void = () => undefined) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <CommandPalette open={open} onClose={onClose} />
    </QueryClientProvider>
  )
}

function PaletteHarness() {
  const palette = useCommandPaletteOpen()
  return <CommandPalette open={palette.open} onClose={palette.close} />
}

function renderHarness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <PaletteHarness />
    </QueryClientProvider>
  )
}

function ControlledPalette({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open palette
      </button>
      <CommandPalette
        open={open}
        onClose={() => {
          onClose()
          setOpen(false)
        }}
      />
    </>
  )
}

function renderControlled(onClose: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ControlledPalette onClose={onClose} />
    </QueryClientProvider>
  )
}

describe('CommandPalette', () => {
  beforeEach(() => {
    useSelectionStore.getState().clearActive()
    listCourses.mockReset()
    listNotes.mockReset()
    listNotes.mockResolvedValue({ items: [], next_cursor: null })
    listQuizzes.mockReset()
    listQuizzes.mockResolvedValue([])
    listExercises.mockReset()
    listExercises.mockResolvedValue([])
    createNote.mockReset()
    courseTree.mockReset()
    generateQuiz.mockReset()
    search.mockReset()
    search.mockResolvedValue({ query: '', hits: [] })
    navigate.mockClear()
    useWorkspaceStore.getState().setCourse(null)
    useImportUrlStore.setState({ open: false })
    useCaptureStore.setState({ open: false, snapOpen: false })
    window.localStorage.removeItem('sa-recent-nodes.default')
    window.localStorage.removeItem('sa-interface-prefs')
    window.localStorage.removeItem('sa-interface-prefs')
    useInterfacePrefsStore.setState({
      prefs: {
        homeContinue: true,
        paletteRecent: true,
        courseJumpBackIn: true,
        courseCardMeta: true,
        autoSpeak: false,
      },
    })
  })

  test('hidden when closed', () => {
    listCourses.mockResolvedValue([])
    renderPalette(false)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  test('lists quick actions and navigation, filtered fuzzily', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    expect(await screen.findByText('New note')).toBeInTheDocument()
    expect(screen.getByText('Library')).toBeInTheDocument()
    expect(screen.queryByText('Flashcards')).not.toBeInTheDocument()
    expect(screen.queryByText('Notes')).not.toBeInTheDocument()
    expect(screen.queryByText('Quiz')).not.toBeInTheDocument()
    expect(screen.queryByText('Exercises')).not.toBeInTheDocument()

    const input = screen.getByRole('combobox', { name: /type a command/i })
    fireEvent.change(input, { target: { value: 'libr' } })
    expect(screen.getByText('Library')).toBeInTheDocument()
    expect(screen.queryByText('Scores')).not.toBeInTheDocument()
  })

  test('keyboard navigation selects and runs an action', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    await screen.findByText('New note')
    const input = screen.getByRole('combobox', { name: /type a command/i })
    expect(screen.getByText('Quick capture')).toBeInTheDocument()
    expect(screen.getByText('Snap a region into note')).toBeInTheDocument()
    expect(screen.getByText('Import from URL')).toBeInTheDocument()
    for (let index = 0; index < 7; index += 1) {
      fireEvent.keyDown(input, { key: 'ArrowDown' })
    }
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/courses' }))
  })

  test('snap-region action opens the snap capture flow (plan 67 C)', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    fireEvent.click(await screen.findByText('Snap a region into note'))
    await waitFor(() => expect(useCaptureStore.getState().snapOpen).toBe(true))
    useCaptureStore.getState().closeSnap()
  })

  test('new note action creates a note in the resolved course and navigates', async () => {
    useWorkspaceStore.getState().setCourse(null)
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    createNote.mockResolvedValue({ id: '12', body: [], drawings: [], tags: [] })
    const onClose = vi.fn()
    renderPalette(true, onClose)
    await screen.findByText('Go to Calculus I')
    fireEvent.click(screen.getByText('New note'))
    await waitFor(() =>
      expect(createNote).toHaveBeenCalledWith(expect.objectContaining({ course_id: '3' }))
    )
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/note/$noteId',
        params: { noteId: '12' },
      })
    )
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })

  test('note search lists matching notes and opens the standalone editor', async () => {
    listCourses.mockResolvedValue([])
    listNotes.mockResolvedValue({
      items: [
        {
          id: '21',
          title: 'Chain rule note',
          course_id: '3',
          node_id: null,
          owner_type: 'standalone',
          owner_id: null,
          tags: [],
          pinned: false,
          updated_at: '2026-08-19T00:00:00Z',
        },
        {
          id: '22',
          title: 'U-substitution walkthrough',
          course_id: '3',
          node_id: null,
          owner_type: 'standalone',
          owner_id: null,
          tags: [],
          pinned: false,
          updated_at: '2026-08-19T00:00:00Z',
        },
      ],
      next_cursor: null,
    })
    renderPalette()
    const input = screen.getByRole('combobox', { name: /type a command/i })
    fireEvent.change(input, { target: { value: 'chain' } })
    fireEvent.click(await screen.findByText('note: Chain rule note'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/note/$noteId',
        params: { noteId: '21' },
      })
    )
    expect(screen.queryByText('note: U-substitution walkthrough')).not.toBeInTheDocument()
  })

  test('new note action without a resolvable course keeps the palette open with a live notice', async () => {
    useWorkspaceStore.getState().setCourse(null)
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
      {
        id: '4',
        title: 'Linear Algebra',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    const onClose = vi.fn()
    renderPalette(true, onClose)
    await screen.findByText('Go to Calculus I')
    fireEvent.click(screen.getByText('New note'))
    expect(
      await screen.findByRole('option', { name: /Open a course first/i }),
    ).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/Open a course first/i)
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
    expect(createNote).not.toHaveBeenCalled()

    fireEvent.change(screen.getByRole('combobox', { name: /type a command/i }), {
      target: { value: 'zzzz-no-match' },
    })
    expect(screen.getByRole('status')).toHaveTextContent(/No matching commands/i)
    expect(screen.getByRole('status')).toHaveTextContent(/Open a course first/i)
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
  })

  test('courses appear as actions that switch the workspace', async () => {
    useWorkspaceStore.getState().setCourse(null)
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    renderPalette()
    fireEvent.click(await screen.findByText('Go to Calculus I'))
    await waitFor(() => expect(useWorkspaceStore.getState().courseId).toBe('3'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/courses/$courseId',
        params: { courseId: '3' },
      })
    )
    useWorkspaceStore.getState().setCourse(null)
  })

  test('quiz and exercise search sections navigate to the runner and player', async () => {
    listCourses.mockResolvedValue([])
    listQuizzes.mockResolvedValue([
      {
        id: '50',
        title: 'Derivatives quiz',
        type: 'quiz',
        course_id: '3',
        node_id: null,
        question_count: 8,
      },
      {
        id: '51',
        title: 'Limits quiz',
        type: 'quiz',
        course_id: '3',
        node_id: null,
        question_count: 6,
      },
    ])
    listExercises.mockResolvedValue([
      {
        id: '60',
        title: 'Chain rule drill',
        course_id: '3',
        node_id: null,
        difficulty: 2,
        step_count: 3,
      },
    ])
    renderPalette()
    const input = screen.getByRole('combobox', { name: /type a command/i })
    fireEvent.change(input, { target: { value: 'der' } })
    fireEvent.click(await screen.findByText('quiz: Derivatives quiz'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/quiz/$activityId',
        params: { activityId: '50' },
        search: { from: '/' },
      })
    )

    fireEvent.change(input, { target: { value: 'chain' } })
    fireEvent.click(await screen.findByText('exercise: Chain rule drill'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/exercises/$exerciseId',
        params: { exerciseId: '60' },
        search: { from: '/' },
      })
    )
  })

  test('open chat action navigates to the chat page', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    fireEvent.click(await screen.findByText('Open tutor chat'))
    expect(navigate).toHaveBeenCalledWith({ to: '/chat' })
  })

  test('open node and quiz actions work for the active course', async () => {
    useWorkspaceStore.getState().setCourse('3')
    listCourses.mockResolvedValue([])
    courseTree.mockResolvedValue([
      {
        id: '1',
        title: 'Calculus I',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: [
          {
            id: '5',
            title: 'Derivatives',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 1,
            is_root: false,
            children: [
              {
                id: '11',
                title: 'Chain rule',
                summary: null,
                objectives: [],
                order_idx: 0,
                depth: 2,
                is_root: false,
                children: [],
                materials: [],
              },
            ],
            materials: [],
          },
        ],
        materials: [],
      },
    ])
    generateQuiz.mockResolvedValue({ id: '44', title: 'Derivatives quiz', question_count: 8 })
    renderPalette()
    fireEvent.click(await screen.findByText('Quiz me on Derivatives'))
    await waitFor(() =>
      expect(generateQuiz).toHaveBeenCalledWith({ course_id: '3', node_id: '5', count: 8 })
    )
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/quiz/$activityId',
        params: { activityId: '44' },
        search: { from: '/' },
      })
    )
    fireEvent.click(screen.getByText('Open Chain rule'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/courses/$courseId/n/$nodeId',
        params: { courseId: '3', nodeId: '11' },
      })
    )
    useWorkspaceStore.getState().setCourse(null)
  })

  test('open node actions reach depth-3 sections of other courses with breadcrumb hints', async () => {
    useWorkspaceStore.getState().setCourse(null)
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
      {
        id: '4',
        title: 'Linear Algebra',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    courseTree.mockImplementation((id: string) => {
      if (id === '4') {
        return Promise.resolve([
          {
            id: '2',
            title: 'Linear Algebra',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 0,
            is_root: true,
            children: [
              {
                id: '7',
                title: 'Matrices',
                summary: null,
                objectives: [],
                order_idx: 0,
                depth: 1,
                is_root: false,
                children: [
                  {
                    id: '9',
                    title: 'Determinants',
                    summary: null,
                    objectives: [],
                    order_idx: 0,
                    depth: 2,
                    is_root: false,
                    children: [
                      {
                        id: '18',
                        title: 'Laplace expansion',
                        summary: null,
                        objectives: [],
                        order_idx: 0,
                        depth: 3,
                        is_root: false,
                        children: [],
                        materials: [],
                      },
                    ],
                    materials: [],
                  },
                ],
                materials: [],
              },
            ],
            materials: [],
          },
        ])
      }
      return Promise.resolve([
        {
          id: '1',
          title: 'Calculus I',
          summary: null,
          objectives: [],
          order_idx: 0,
          depth: 0,
          is_root: true,
          children: [],
          materials: [],
        },
      ])
    })
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /type a command/i }), {
      target: { value: 'laplace' },
    })
    const option = await screen.findByText('Open Laplace expansion')
    expect(screen.getByText('Linear Algebra › Matrices › Determinants')).toBeInTheDocument()
    fireEvent.click(option)
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/courses/$courseId/n/$nodeId',
        params: { courseId: '4', nodeId: '18' },
      })
    )
  })

  test('quiz-me actions stay capped at depth 2 while open nodes reach deeper', async () => {
    useWorkspaceStore.getState().setCourse('4')
    listCourses.mockResolvedValue([])
    courseTree.mockResolvedValue([
      {
        id: '2',
        title: 'Linear Algebra',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: [
          {
            id: '7',
            title: 'Matrices',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 1,
            is_root: false,
            children: [
              {
                id: '9',
                title: 'Determinants',
                summary: null,
                objectives: [],
                order_idx: 0,
                depth: 2,
                is_root: false,
                children: [
                  {
                    id: '18',
                    title: 'Laplace expansion',
                    summary: null,
                    objectives: [],
                    order_idx: 0,
                    depth: 3,
                    is_root: false,
                    children: [],
                    materials: [],
                  },
                ],
                materials: [],
              },
            ],
            materials: [],
          },
        ],
        materials: [],
      },
    ])
    renderPalette()
    expect(await screen.findByText('Quiz me on Matrices')).toBeInTheDocument()
    expect(screen.getByText('Quiz me on Determinants')).toBeInTheDocument()
    expect(screen.getByText('Open Laplace expansion')).toBeInTheDocument()
    expect(screen.queryByText('Quiz me on Laplace expansion')).not.toBeInTheDocument()
    useWorkspaceStore.getState().setCourse(null)
  })

  test('typing a parent chapter name surfaces child node actions via breadcrumb matching', async () => {
    useWorkspaceStore.getState().setCourse(null)
    listCourses.mockResolvedValue([
      {
        id: '4',
        title: 'Linear Algebra',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    courseTree.mockResolvedValue([
      {
        id: '2',
        title: 'Linear Algebra',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: [
          {
            id: '9',
            title: 'Determinants',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 1,
            is_root: false,
            children: [
              {
                id: '21',
                title: 'Cofactor identities',
                summary: null,
                objectives: [],
                order_idx: 0,
                depth: 2,
                is_root: false,
                children: [],
                materials: [],
              },
            ],
            materials: [],
          },
        ],
        materials: [],
      },
    ])
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /type a command/i }), {
      target: { value: 'determ' },
    })
    expect(await screen.findByText('Open Cofactor identities')).toBeInTheDocument()
  })

  test('recent section is hidden when the palette-recent interface pref is off', async () => {
    useInterfacePrefsStore.setState({
      prefs: {
        homeContinue: true,
        paletteRecent: false,
        courseJumpBackIn: true,
        courseCardMeta: true,
        autoSpeak: false,
      },
    })
    window.localStorage.setItem(
      'sa-recent-nodes.default',
      JSON.stringify([{ courseId: '3', nodeId: '5', at: Date.now() - 30000 }])
    )
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    courseTree.mockResolvedValue([
      {
        id: '1',
        title: 'Calculus I',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: [
          {
            id: '5',
            title: 'Derivatives',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 1,
            is_root: false,
            children: [],
            materials: [],
          },
        ],
        materials: [],
      },
    ])
    renderPalette()
    await screen.findByText('Quick capture')
    await waitFor(() => expect(courseTree).toHaveBeenCalled())
    expect(screen.queryByText('Derivatives')).not.toBeInTheDocument()
    window.localStorage.removeItem('sa-recent-nodes.default')
  })

  test('open node actions are capped at 40 entries', async () => {
    useWorkspaceStore.getState().setCourse('3')
    listCourses.mockResolvedValue([])
    courseTree.mockResolvedValue([
      {
        id: '1',
        title: 'Calculus I',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: Array.from({ length: 45 }, (_, index) => ({
          id: String(100 + index),
          title: `Section ${index + 1}`,
          summary: null,
          objectives: [],
          order_idx: index,
          depth: 1,
          is_root: false,
          children: [],
          materials: [],
        })),
        materials: [],
      },
    ])
    renderPalette()
    await screen.findByText('Open Section 1')
    await waitFor(() =>
      expect(screen.getAllByText(/^Open Section /)).toHaveLength(40)
    )
    useWorkspaceStore.getState().setCourse(null)
  })

  test('recent nodes are pinned as the first actions at empty query', async () => {
    window.localStorage.removeItem('sa-recent-nodes.default')
    window.localStorage.setItem(
      'sa-recent-nodes.default',
      JSON.stringify([{ courseId: '3', nodeId: '5', at: Date.now() - 30000 }])
    )
    listCourses.mockResolvedValue([
      {
        id: '3',
        title: 'Calculus I',
        subject: null,
        level: null,
        description: null,
        color: null,
        archived_at: null,
        material_count: 0,
      },
    ])
    courseTree.mockResolvedValue([
      {
        id: '1',
        title: 'Calculus I',
        summary: null,
        objectives: [],
        order_idx: 0,
        depth: 0,
        is_root: true,
        children: [
          {
            id: '5',
            title: 'Derivatives',
            summary: null,
            objectives: [],
            order_idx: 0,
            depth: 1,
            is_root: false,
            children: [],
            materials: [],
          },
        ],
        materials: [],
      },
    ])
    const view = renderPalette()
    expect(await view.findByText('Derivatives')).toBeInTheDocument()
    const options = view.getAllByRole('option')
    expect(options[0]).toHaveTextContent('Derivatives')
    expect(options[0]).toHaveTextContent('Calculus I')
    window.localStorage.removeItem('sa-recent-nodes.default')
    view.unmount()
  })

  test('selecting an action closes the palette', async () => {
    listCourses.mockResolvedValue([])
    const onClose = vi.fn()
    renderPalette(true, onClose)
    fireEvent.click(await screen.findByText('Library'))
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })

  test('import opens the URL import flow', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    fireEvent.click(await screen.findByText('Import from URL'))
    await waitFor(() => expect(useImportUrlStore.getState().open).toBe(true))
  })

  test('quick capture opens the capture flow', async () => {
    listCourses.mockResolvedValue([])
    renderPalette()
    fireEvent.click(await screen.findByText('Quick capture'))
    await waitFor(() => expect(useCaptureStore.getState().open).toBe(true))
  })

  test('Escape closes the palette and restores focus to the trigger', async () => {
    listCourses.mockResolvedValue([])
    const onClose = vi.fn()
    renderControlled(onClose)
    const trigger = screen.getByRole('button', { name: 'Open palette' })
    trigger.focus()
    await userEvent.click(trigger)
    expect(
      await screen.findByRole('dialog', { name: 'Command palette' }),
    ).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  test('backdrop click closes the palette', async () => {
    listCourses.mockResolvedValue([])
    const onClose = vi.fn()
    renderPalette(true, onClose)
    await userEvent.click(document.querySelector('[data-as="modal-overlay"]')!)
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })

  test('Ctrl+K toggles the global palette', async () => {
    listCourses.mockResolvedValue([])
    renderHarness()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(await screen.findByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument(),
    )
  })

  test('content search reports progress while the async query is pending', async () => {
    listCourses.mockResolvedValue([])
    let resolveSearch: (value: { query: string; hits: never[] }) => void = () => undefined
    search.mockReturnValue(
      new Promise((resolve) => {
        resolveSearch = resolve
      }),
    )
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '?limits' },
    })
    expect(await screen.findByText('Searching all course content…')).toBeInTheDocument()
    resolveSearch({ query: 'limits', hits: [] })
    await waitFor(() =>
      expect(screen.queryByText('Searching all course content…')).not.toBeInTheDocument(),
    )
  })
})

describe('CommandPalette content search', () => {
  beforeEach(() => {
    listCourses.mockReset().mockResolvedValue([])
    listNotes.mockReset().mockResolvedValue({ items: [], next_cursor: null })
    listQuizzes.mockReset().mockResolvedValue([])
    listExercises.mockReset().mockResolvedValue([])
    createNote.mockReset()
    courseTree.mockReset()
    generateQuiz.mockReset()
    search.mockReset()
    navigate.mockClear()
    useWorkspaceStore.getState().setCourse(null)
    window.localStorage.removeItem('sa-recent-nodes.default')
  })

  test('? prefix switches to content mode and lists hits with snippets', async () => {
    search.mockResolvedValue({
      query: 'chain rule',
      hits: [
        {
          material_id: '9',
          title: 'Lecture 3',
          snippet: 'The chain rule states $(fg)\' = f\'g + fg\'$',
          score: 0.9,
        },
      ],
    })
    renderPalette()
    const input = screen.getByRole('combobox', { name: /search/i })
    fireEvent.change(input, { target: { value: '?chain rule' } })
    expect(await screen.findByText(/In "Lecture 3"/)).toBeInTheDocument()
    expect(search).toHaveBeenCalledWith('chain rule')
    expect(screen.queryByRole('button', { name: /new note/i })).not.toBeInTheDocument()
  })

  test('async content hits are not re-filtered by the palette query', async () => {
    search.mockResolvedValue({
      query: 'zzz',
      hits: [
        {
          material_id: '9',
          title: 'Lecture 3',
          snippet: 'unrelated snippet',
          score: 0.1,
        },
      ],
    })
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '?zzz' },
    })
    expect(await screen.findByText(/In "Lecture 3"/)).toBeInTheDocument()
    expect(search).toHaveBeenCalledWith('zzz')
  })

  test('content hits with node placements offer open-in-node deep links', async () => {
    search.mockResolvedValue({
      query: 'chain rule',
      hits: [
        {
          material_id: '9',
          title: 'Lecture 3',
          snippet: "The chain rule states $(fg)' = f'g + fg'$",
          score: 0.9,
          nodes: [{ course_id: '3', node_id: '7', node_title: 'Series' }],
        },
      ],
    })
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '?chain rule' },
    })
    const action = await screen.findByText('Open in Series')
    fireEvent.click(action)
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/courses/$courseId/n/$nodeId',
        params: { courseId: '3', nodeId: '7' },
        search: { material: '9' },
      })
    )
  })

  test('enter on a content hit navigates to the material page', async () => {
    search.mockResolvedValue({
      query: 'limits',
      hits: [
        { material_id: '12', title: 'Limits handout', snippet: 'epsilon-delta', score: 0.8 },
      ],
    })
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '?limits' },
    })
    const option = await screen.findByText(/In "Limits handout"/)
    fireEvent.click(option)
    expect(navigate).toHaveBeenCalledWith(
      expect.objectContaining({
        to: '/library/$materialId',
        params: { materialId: '12' },
      })
    )
  })

  test('content mode with no hits shows the empty state, plain mode shows the hint', async () => {
    search.mockResolvedValue({ query: 'zzz', hits: [] })
    renderPalette()
    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '?zzz' },
    })
    await waitFor(() => expect(search).toHaveBeenCalledWith('zzz'))
    expect(await screen.findByText(/No matching commands/i)).toBeInTheDocument()
    expect(screen.queryByText(/Type \? before your query/i)).not.toBeInTheDocument()

    fireEvent.change(screen.getByRole('combobox', { name: /search/i }), {
      target: { value: '' },
    })
    expect(screen.getByText(/Type \? before your query/i)).toBeInTheDocument()
  })
})
