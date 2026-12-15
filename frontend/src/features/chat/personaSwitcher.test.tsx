import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { StudyChatPanel } from './StudyChatPanel'
import { StudyChatProvider } from './useStudyChat'
import { ApiError, markProfileSettled } from '@/lib/api'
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
const PERSONAL = makePersona({
  id: 'p-mine',
  key: 'p-mine',
  name: 'My CV editor',
  description: 'Tightens prose',
  scope: 'user',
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

const ASSISTANT_MESSAGE = {
  id: '2',
  role: 'assistant',
  markdown: 'The rule is simple.',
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

function bootstrap(overrides: Record<string, unknown> = {}) {
  return {
    enabled: true,
    personas: [TUTOR, COACH, PERSONAL],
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
  listChatMessages.mockResolvedValue([ASSISTANT_MESSAGE])
  sendChatMessage.mockResolvedValue({ user_message: ASSISTANT_MESSAGE, job_id: 'job-1' })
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
  listFolders.mockResolvedValue([])
  createFolder.mockResolvedValue({ id: 'f', name: 'f' })
  renameChatSession.mockResolvedValue(SESSION)
  deleteChatSession.mockResolvedValue({ deleted_item_id: '4' })
  editChatMessage.mockResolvedValue({ user_message: ASSISTANT_MESSAGE, job_id: 'job-2' })
  regenerateChatMessage.mockResolvedValue({
    user_message: ASSISTANT_MESSAGE,
    job_id: 'job-3',
  })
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
  layoutWidth,
  variant = 'page',
}: {
  layoutWidth?: number
  variant?: 'page' | 'sidebar'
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
          <StudyChatProvider sessionId="4">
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
  const trigger = await screen.findByRole('button', { name: /Persona:|Choose a persona/i })
  fireEvent.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: 'Choose a persona' })
  return { trigger, dialog }
}

describe('persona switcher', () => {
  beforeEach(() => {
    markProfileSettled()
    vi.clearAllMocks()
    setupApi()
  })

  // The offline scene flips TanStack Query's global onlineManager; restore it
  // so later tests' queries are not paused.
  afterEach(() => {
    act(() => {
      window.dispatchEvent(new Event('online'))
    })
  })

  test('A3 search matches name, description and reply language, and Clear restores', async () => {
    renderPanel()
    const { dialog } = await openPicker()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Search personas' }))
    const search = within(dialog).getByRole('textbox', { name: 'Search personas' })

    fireEvent.change(search, { target: { value: 'hints' } })
    expect(
      within(dialog).getByRole('button', { name: 'Exam coach — Instance' }),
    ).toBeInTheDocument()
    expect(
      within(dialog).queryByRole('button', { name: 'My CV editor — Yours' }),
    ).not.toBeInTheDocument()

    fireEvent.change(search, { target: { value: 'Ελληνικά' } })
    expect(
      within(dialog).getByRole('button', { name: 'Exam coach — Instance' }),
    ).toBeInTheDocument()

    fireEvent.change(search, { target: { value: 'zzz' } })
    expect(within(dialog).getByText('No personas match “zzz”')).toBeInTheDocument()
    fireEvent.click(within(dialog).getAllByRole('button', { name: 'Clear' })[0])
    expect(
      within(dialog).getByRole('button', { name: 'Study tutor — Instance' }),
    ).toBeInTheDocument()
  })

  test('A2 making a persona the default moves the Default badge', async () => {
    getPersonaBootstrap
      .mockResolvedValueOnce(bootstrap())
      .mockResolvedValue(bootstrap({ default: COACH }))
    getPersonaDefault.mockResolvedValue(personaDefault({ scope: 'user', persona_id: COACH.id }))

    renderPanel()
    const { dialog } = await openPicker()
    const coachRow = within(dialog).getByRole('button', {
      name: 'Exam coach — Instance',
    })
    expect(within(coachRow).queryByText('Default')).not.toBeInTheDocument()

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Make Exam coach the default' }),
    )
    await waitFor(() => expect(setPersonaDefault).toHaveBeenCalledWith(COACH.id))
    await waitFor(() =>
      expect(
        within(
          within(dialog).getByRole('button', { name: 'Exam coach — Instance' }),
        ).getByText('Default'),
      ).toBeInTheDocument(),
    )
  })

  test('A16/A31 offline disables the trigger with a reconnect reason', async () => {
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /Persona: Study tutor/i })

    act(() => {
      window.dispatchEvent(new Event('offline'))
    })

    await waitFor(() => expect(trigger).toBeDisabled())
    expect(trigger).toHaveAttribute('title', 'Reconnect to change persona')
    fireEvent.click(trigger)
    expect(
      screen.queryByRole('dialog', { name: 'Choose a persona' }),
    ).not.toBeInTheDocument()
  })

  test('A17 a forbidden select explains and offers the default, chat stays usable', async () => {
    switchSessionPersona.mockRejectedValue(
      new ApiError('not found', 404, {
        code: 'persona_not_found',
        message: 'persona not found',
      }),
    )
    renderPanel()
    const { dialog } = await openPicker()
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Exam coach — Instance' }),
    )

    const strip = await screen.findByTestId('persona-status')
    expect(strip).toHaveTextContent("You don't have access to that persona.")
    fireEvent.click(within(strip).getByRole('button', { name: 'Switch to default' }))
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenLastCalledWith('4', TUTOR.id),
    )
    const composer = screen.getByPlaceholderText(
      'Ask about your material…',
    ) as HTMLTextAreaElement
    expect(composer.disabled).toBe(false)
  })

  test('A19 keyboard path selects a row and /persona opens the picker', async () => {
    const user = userEvent.setup()
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /Persona: Study tutor/i })
    await user.click(trigger)
    const searchToggle = await screen.findByRole('button', { name: 'Search personas' })
    expect(searchToggle).toHaveFocus()
    await user.click(searchToggle)
    const search = await screen.findByRole('textbox', { name: 'Search personas' })
    expect(search).toHaveFocus()

    await user.type(search, 'exam')
    await user.keyboard('{ArrowDown}')
    const row = screen.getByRole('button', { name: 'Exam coach — Instance' })
    expect(row).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() =>
      expect(switchSessionPersona).toHaveBeenCalledWith('4', COACH.id),
    )
    await waitFor(() => expect(trigger).toHaveFocus())

    const input = screen.getByPlaceholderText(
      'Ask about your material…',
    ) as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: '/persona' } })
    fireEvent.submit(input.closest('form')!)
    expect(
      await screen.findByRole('dialog', { name: 'Choose a persona' }),
    ).toBeInTheDocument()
  })

  test('A21 a 320 px rail keeps a readable trigger and a bounded dialog', async () => {
    const { container } = renderPanel({ variant: 'sidebar', layoutWidth: 320 })
    const trigger = await screen.findByRole('button', { name: /Persona: Study tutor/i })
    expect(trigger).toHaveTextContent('Study tutor')

    const aside = container.querySelector('aside')
    expect((aside as HTMLElement).style.width).toBe('320px')

    const { dialog } = await openPicker()
    expect(dialog.className).toMatch(/w-\[min\(22\.5rem/)
  })

  test('a bootstrap error shows the inline alert and retries', async () => {
    getPersonaBootstrap.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(bootstrap())
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /Choose a persona/i })
    fireEvent.click(trigger)
    const dialog = await screen.findByRole('dialog', { name: 'Choose a persona' })
    expect(within(dialog).getByText("Couldn't load personas.")).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Retry' }))
    await waitFor(() =>
      expect(
        within(dialog).getByRole('button', { name: 'Study tutor — Instance' }),
      ).toBeInTheDocument(),
    )
  })

  test('avatars and tags render in the picker and tag filters narrow the list', async () => {
    const tag = { label: 'Research', icon: '🔎' }
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({
        personas: [
          { ...TUTOR, avatar: { data_url: 'data:image/png;base64,AAAA' }, tags: [tag] },
          { ...COACH, tags: [{ label: 'Care' }] },
        ],
      }),
    )
    renderPanel()
    const { dialog } = await openPicker()
    expect(within(dialog).getAllByText('Research').length).toBeGreaterThan(0)
    const filter = within(dialog).getByRole('group', { name: 'Filter by tags' })
    fireEvent.click(within(filter).getByRole('button', { name: 'Research' }))
    expect(
      within(dialog).queryByRole('button', { name: 'Exam coach — Instance' }),
    ).not.toBeInTheDocument()
    expect(
      within(dialog).getByRole('button', { name: 'Study tutor — Instance' }),
    ).toBeInTheDocument()
  })

  test('an empty list still opens with a named empty state', async () => {
    listChatSessions.mockResolvedValue([{ ...SESSION, persona_id: null }])
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({ personas: [], default: null, pinned: null }),
    )
    getPersonaDefault.mockResolvedValue({ scope: 'none', persona_id: null, locked: false })
    renderPanel()
    const { dialog } = await openPicker()
    expect(within(dialog).getByText('No personas available')).toBeInTheDocument()
  })

  test('picker renders asset thumbnails lazily and rejects remote URLs', async () => {
    const avatarId = 'a'.repeat(64)
    const tagId = 'b'.repeat(64)
    const avatarThumb = `/api/v1/personas/media/${avatarId}/thumb`
    const tagThumb = `/api/v1/personas/media/${tagId}/thumb`
    const assetPersona = {
      ...TUTOR,
      name: 'Asset persona',
      avatar: { asset_id: avatarId, url: avatarThumb },
      tags: [{ label: 'Asset tag', asset_id: tagId, url: tagThumb }],
    }
    const remotePersona = {
      ...COACH,
      id: 'p-remote',
      key: 'p-remote',
      name: 'Remote coach',
      avatar: { data_url: 'https://evil.example/avatar.png' },
      tags: [{ label: 'Remote tag', image_url: 'https://evil.example/tag.png' }],
    }
    getPersonaBootstrap.mockResolvedValue(
      bootstrap({
        personas: [assetPersona, remotePersona],
        default: assetPersona,
        pinned: assetPersona,
      }),
    )
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /Persona: Asset persona/i })
    expect(trigger.querySelector(`img[src="${avatarThumb}"]`)).toBeInTheDocument()
    const { dialog } = await openPicker()
    const avatarImg = dialog.querySelector(`img[src="${avatarThumb}"]`)
    const tagImg = dialog.querySelector(`img[src="${tagThumb}"]`)
    expect(avatarImg).toBeInTheDocument()
    expect(avatarImg).toHaveAttribute('loading', 'lazy')
    expect(tagImg).toBeInTheDocument()
    expect(tagImg).toHaveAttribute('loading', 'lazy')
    expect(dialog.querySelector('img[src^="https://"]')).not.toBeInTheDocument()
    expect(dialog).toHaveTextContent('Remote tag')

    fireEvent.error(avatarImg as Element)
    expect(dialog.querySelector(`img[src="${avatarThumb}"]`)).not.toBeInTheDocument()
  })

  test('the open persona picker has no axe violations', async () => {
    const { container } = renderPanel()
    await openPicker()
    const results = await axe(container)
    const assertion = expect(results) as unknown as { toHaveNoViolations: () => void }
    assertion.toHaveNoViolations()
  })
})
