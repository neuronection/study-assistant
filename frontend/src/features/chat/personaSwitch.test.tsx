import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { StudyChatPanel } from './StudyChatPanel'
import { StudyChatProvider } from './useStudyChat'
import { markProfileSettled } from '@/lib/api'
import type { Persona } from '@/lib/api'

expect.extend(matchers)

const listChatSessions = vi.fn()
const createChatSession = vi.fn()
const listChatMessages = vi.fn()
const sendChatMessage = vi.fn()
const patchChatMessageState = vi.fn()
const listAiTools = vi.fn()
const getChatContext = vi.fn()
const listMaterials = vi.fn()
const listNotes = vi.fn()
const listQuizzes = vi.fn()
const listExercises = vi.fn()
const listCourses = vi.fn()
const uploadMaterial = vi.fn()
const listFolders = vi.fn()
const createFolder = vi.fn()
const renameChatSession = vi.fn()
const deleteChatSession = vi.fn()
const editChatMessage = vi.fn()
const regenerateChatMessage = vi.fn()
const selectChatVariant = vi.fn()
const stopChatTurn = vi.fn()
const getProfilePreferences = vi.fn()
const listTasks = vi.fn()
const getPersonaBootstrap = vi.fn()
const getPersonaDefault = vi.fn()
const switchSessionPersona = vi.fn()
const setPersonaDefault = vi.fn()
const duplicatePersona = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listChatSessions: () => listChatSessions(),
    createChatSession: (...args: unknown[]) => createChatSession(...(args as [])),
    listChatMessages: (...args: unknown[]) => listChatMessages(...(args as [string])),
    sendChatMessage: (...args: unknown[]) =>
      sendChatMessage(...(args as [string, string, unknown[] | undefined])),
    patchChatMessageState: (...args: unknown[]) =>
      patchChatMessageState(...(args as [string, unknown[]])),
    listAiTools: () => listAiTools(),
    getChatContext: (...args: unknown[]) => getChatContext(...(args as [string])),
    listMaterials: (...args: unknown[]) => listMaterials(...(args as [])),
    listNotes: (...args: unknown[]) => listNotes(...(args as [])),
    listQuizzes: (...args: unknown[]) => listQuizzes(...(args as [])),
    listExercises: (...args: unknown[]) => listExercises(...(args as [])),
    listCourses: () => listCourses(),
    uploadMaterial: (...args: unknown[]) => uploadMaterial(...(args as [])),
    listFolders: (...args: unknown[]) => listFolders(...(args as [])),
    createFolder: (...args: unknown[]) => createFolder(...(args as [])),
    renameChatSession: (...args: unknown[]) =>
      renameChatSession(...(args as [string, string])),
    deleteChatSession: (id: string) => deleteChatSession(id),
    editChatMessage: (...args: unknown[]) =>
      editChatMessage(...(args as [string, string])),
    regenerateChatMessage: (...args: unknown[]) =>
      regenerateChatMessage(...(args as [string])),
    selectChatVariant: (...args: unknown[]) =>
      selectChatVariant(...(args as [string])),
    stopChatTurn: (...args: unknown[]) => stopChatTurn(...(args as [string])),
    getProfilePreferences: () => getProfilePreferences(),
    listTasks: () => listTasks(),
    getPersonaBootstrap: (...args: unknown[]) =>
      getPersonaBootstrap(...(args as [string | null | undefined])),
    getPersonaDefault: () => getPersonaDefault(),
    switchSessionPersona: (...args: unknown[]) =>
      switchSessionPersona(...(args as [string, string, string | null | undefined])),
    setPersonaDefault: (...args: unknown[]) => setPersonaDefault(...(args as [string])),
    duplicatePersona: (...args: unknown[]) => duplicatePersona(...(args as [string])),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({
    subscribe: vi.fn(() => () => undefined),
  }),
}))

const NOW = '2026-12-11T00:00:00Z'

function version(responseLanguage = 'auto') {
  return {
    id: `v-${responseLanguage}`,
    version: 1,
    default_locale: 'en',
    prompt_template: '',
    template_engine: 'restricted',
    variables_schema: {},
    response_language: responseLanguage,
    language_notes: '',
    generation_config: {},
    content_hash: 'hash',
    published_at: null,
    created_at: NOW,
    is_current: true,
  }
}

function makePersona(overrides: Partial<Persona> & { id: string; name: string }): Persona {
  const { id, name, ...rest } = overrides
  return {
    id,
    key: id,
    name,
    description: '',
    icon: 'sparkles',
    accent: 'neutral',
    scope: 'system',
    status: 'published',
    copyable: true,
    forked_from_id: null,
    created_at: NOW,
    updated_at: NOW,
    current_version: version(),
    latest_version: null,
    ...rest,
  }
}

const TUTOR = makePersona({ id: 'p-tutor', name: 'Study tutor', key: 'study-tutor' })
const COACH = makePersona({
  id: 'p-coach',
  key: 'study-exam-coach',
  name: 'Exam coach',
  description: 'Hints over answers',
  current_version: version('el'),
})

const SESSION = {
  id: '4',
  public_id: 'uuid-4',
  course_id: null,
  node_id: null,
  title: 'New chat',
  use_embeddings: null,
  quizme: false,
  persona_id: TUTOR.id,
  persona_locale: null,
  created_at: NOW,
}

const USER_MESSAGE = {
  id: '1',
  role: 'user',
  markdown: 'what is the rule?',
  blocks: [],
  citations: [],
  mentions: [],
  reads: [],
  tool_calls: [],
  proposals: [],
  grounded: null,
  trace: null,
  warnings: [],
  parent_id: null,
  state: null,
  variant_index: 1,
  variant_count: 1,
  sibling_ids: [],
}

const ASSISTANT_MESSAGE = {
  ...USER_MESSAGE,
  id: '2',
  role: 'assistant',
  markdown: 'The rule is simple.',
  trace: { persona: { id: TUTOR.id, version_id: 'v-auto' } },
}

function bootstrap(overrides: Record<string, unknown> = {}) {
  return {
    enabled: true,
    personas: [TUTOR, COACH],
    default: TUTOR,
    pinned: TUTOR,
    tool_catalog: [],
    unavailable_tools: [],
    ...overrides,
  }
}

function personaDefault(overrides: Record<string, unknown> = {}) {
  return { scope: 'system', persona_id: TUTOR.id, locked: false, ...overrides }
}

function setupApi() {
  listChatSessions.mockResolvedValue([SESSION])
  listChatMessages.mockResolvedValue([USER_MESSAGE, ASSISTANT_MESSAGE])
  createChatSession.mockResolvedValue({
    ...SESSION,
    id: '99',
    public_id: 'uuid-99',
    persona_id: null,
  })
  sendChatMessage.mockResolvedValue({ user_message: USER_MESSAGE, job_id: 'job-1' })
  patchChatMessageState.mockResolvedValue({ state: {} })
  listAiTools.mockResolvedValue([])
  getChatContext.mockResolvedValue({
    session_id: '4',
    course_id: null,
    node: null,
    registry: [],
    latest_notes: [],
  })
  listMaterials.mockResolvedValue([])
  listNotes.mockResolvedValue([])
  listQuizzes.mockResolvedValue([])
  listExercises.mockResolvedValue([])
  listCourses.mockResolvedValue([])
  uploadMaterial.mockResolvedValue({ material: { id: 'm', title: 'm' } })
  listFolders.mockResolvedValue([])
  createFolder.mockResolvedValue({ id: 'f', name: 'f' })
  renameChatSession.mockResolvedValue(SESSION)
  deleteChatSession.mockResolvedValue({ deleted_item_id: '4' })
  editChatMessage.mockResolvedValue({ user_message: USER_MESSAGE, job_id: 'job-2' })
  regenerateChatMessage.mockResolvedValue({ user_message: USER_MESSAGE, job_id: 'job-3' })
  selectChatVariant.mockResolvedValue([])
  stopChatTurn.mockResolvedValue({ stopped: true })
  getProfilePreferences.mockResolvedValue({ use_embeddings: true })
  listTasks.mockResolvedValue([])
  getPersonaBootstrap.mockResolvedValue(bootstrap())
  getPersonaDefault.mockResolvedValue(personaDefault())
  switchSessionPersona.mockResolvedValue({
    session_id: '4',
    persona_id: COACH.id,
    locale: null,
  })
  setPersonaDefault.mockResolvedValue(personaDefault({ persona_id: COACH.id }))
  duplicatePersona.mockResolvedValue({ ...COACH, id: 'p-copy', name: 'Exam coach copy' })
}

function renderPanel({
  sessionId = '4',
  variant = 'page',
  layoutWidth,
}: {
  sessionId?: string | null
  variant?: 'page' | 'sidebar'
  layoutWidth?: number
} = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const rootRoute = createRootRoute()
  const routes = [
    createRoute({
      getParentRoute: () => rootRoute,
      path: '/',
      component: () => (
        <QueryClientProvider client={client}>
          <StudyChatProvider sessionId={sessionId}>
            <StudyChatPanel
              onSessionCreated={() => undefined}
              onClose={() => undefined}
              variant={variant}
              layoutWidth={layoutWidth}
            />
          </StudyChatProvider>
        </QueryClientProvider>
      ),
    }),
    createRoute({
      getParentRoute: () => rootRoute,
      path: '/settings',
      component: () => null,
    }),
  ]
  const router = createRouter({
    routeTree: rootRoute.addChildren(routes),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  return { client, ...render(<RouterProvider router={router} />) }
}

async function openPicker() {
  const trigger = await screen.findByRole('button', { name: /Persona:/i })
  fireEvent.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: 'Choose a persona' })
  return { trigger, dialog }
}

async function selectPersona(name: string) {
  const { dialog } = await openPicker()
  fireEvent.click(within(dialog).getByRole('button', { name }))
}

function composer(): HTMLTextAreaElement {
  return screen.getByPlaceholderText('Ask about your material…') as HTMLTextAreaElement
}

describe('persona switch semantics', () => {
  beforeEach(() => {
    markProfileSettled()
    vi.clearAllMocks()
    setupApi()
  })

  test('A9/A27 switch mid-thread keeps transcript and draft, then flips after send', async () => {
    renderPanel()
    expect(await screen.findByText('The rule is simple.')).toBeInTheDocument()
    const input = composer()
    fireEvent.change(input, { target: { value: 'draft question' } })

    await selectPersona('Exam coach — Instance')
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenCalledWith('4', COACH.id),
    )

    // D1: the trigger shows the PENDING persona + Pending badge; no duplicate
    // pending strip is rendered (the trigger names the pending state itself).
    expect(
      screen.getByRole('button', {
        name: /Persona: Exam coach\. Change persona — Pending, applies from your next message/,
      }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('persona-status')).not.toBeInTheDocument()
    // History and draft are untouched.
    expect(screen.getByText('The rule is simple.')).toBeInTheDocument()
    expect(input.value).toBe('draft question')

    fireEvent.submit(input.closest('form')!)
    await waitFor(() =>
      expect(sendChatMessage).toHaveBeenCalledWith('4', 'draft question', []),
    )
    await waitFor(() =>
      expect(
        screen.getByRole('button', {
          name: /Persona: Exam coach\. Change persona$/,
        }),
      ).toBeInTheDocument(),
    )
    expect(screen.queryByTestId('persona-status')).not.toBeInTheDocument()
    // The earlier turn keeps its persona chip; the new turn uses the new one.
    expect(screen.getByTestId('persona-turn-chip')).toHaveTextContent('Study tutor')
  })

  test('the pending identity needs no redundant strip or undo control', async () => {
    renderPanel()
    await screen.findByText('The rule is simple.')
    await selectPersona('Exam coach — Instance')
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenCalledWith('4', COACH.id),
    )
    expect(screen.queryByTestId('persona-status')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Undo' }),
    ).not.toBeInTheDocument()
  })

  test('A10 switching while a reply streams shows queued pending identity without a strip', async () => {
    renderPanel()
    const input = (await screen.findByPlaceholderText(
      'Ask about your material…',
    )) as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: 'first question' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() =>
      expect(sendChatMessage).toHaveBeenCalledWith('4', 'first question', []),
    )

    await selectPersona('Exam coach — Instance')
    expect(switchSessionPersona).not.toHaveBeenCalled()
    expect(
      screen.getByRole('button', {
        name: /Persona: Exam coach\. Change persona — Pending, applies from your next message/,
      }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('persona-status')).not.toBeInTheDocument()
  })

  test('A11 a pending approval blocks the switch, then it works after resolve', async () => {
    listChatMessages.mockResolvedValue([
      USER_MESSAGE,
      {
        ...ASSISTANT_MESSAGE,
        proposals: [
          {
            id: 'proposal-1',
            action: 'create_flashcards',
            payload: {},
            status: 'proposed',
            result: null,
            message_id: '2',
            session_id: '4',
          },
        ],
      },
    ])
    const { client } = renderPanel()
    await screen.findByText('The rule is simple.')

    await selectPersona('Exam coach — Instance')
    expect(switchSessionPersona).not.toHaveBeenCalled()
    expect(screen.getByTestId('persona-status')).toHaveTextContent(
      'Resolve pending approvals before switching persona.',
    )

    listChatMessages.mockResolvedValue([USER_MESSAGE, ASSISTANT_MESSAGE])
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['chat-messages', '4'] })
    })
    await waitFor(() =>
      expect(
        screen.queryByText('Resolve pending approvals before switching persona.'),
      ).not.toBeInTheDocument(),
    )

    await selectPersona('Exam coach — Instance')
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenCalledWith('4', COACH.id),
    )
  })

  test('A1 selecting on a new chat pins the created session before the first send', async () => {
    listChatSessions.mockResolvedValue([])
    listChatMessages.mockResolvedValue([])
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({ pinned: null, personas: [TUTOR, COACH] }),
    )
    renderPanel({ sessionId: null })

    await selectPersona('Exam coach — Instance')
    expect(
      screen.getByRole('button', {
        name: /Persona: Exam coach\. Change persona — Pending, applies from your next message/,
      }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('persona-status')).not.toBeInTheDocument()

    const input = composer()
    fireEvent.change(input, { target: { value: 'hello tutor' } })
    fireEvent.submit(input.closest('form')!)

    await waitFor(() => expect(createChatSession).toHaveBeenCalled())
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenCalledWith('99', COACH.id),
    )
    await waitFor(() =>
      expect(sendChatMessage).toHaveBeenCalledWith('99', 'hello tutor', []),
    )
    expect(switchSessionPersona.mock.invocationCallOrder[0]).toBeLessThan(
      sendChatMessage.mock.invocationCallOrder[0],
    )
  })

  test('a deleted pinned persona blocks send until another persona is chosen', async () => {
    listChatSessions.mockResolvedValue([{ ...SESSION, persona_id: 'gone' }])
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({ pinned: null, personas: [TUTOR] }),
    )
    renderPanel()
    await screen.findByText('The rule is simple.')

    expect(
      screen.getByRole('button', { name: /Persona: Deleted persona/i }),
    ).toBeInTheDocument()
    expect(screen.getByTestId('persona-status')).toHaveTextContent(
      'Choose another persona to continue.',
    )

    const input = composer()
    fireEvent.change(input, { target: { value: 'still there?' } })
    fireEvent.submit(input.closest('form')!)
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('the actionable persona status strip has no axe violations', async () => {
    listChatSessions.mockResolvedValue([{ ...SESSION, persona_id: 'gone' }])
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({ pinned: null, personas: [TUTOR] }),
    )
    const { container } = renderPanel()
    await screen.findByText('The rule is simple.')
    expect(screen.getByTestId('persona-status')).toBeInTheDocument()
    const results = await axe(container)
    const assertion = expect(results) as unknown as { toHaveNoViolations: () => void }
    assertion.toHaveNoViolations()
  })
})
