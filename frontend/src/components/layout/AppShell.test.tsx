import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import i18next from 'i18next'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { AppShell } from './AppShell'
import { clearDemoModeCache } from './DemoBanner'
import { getActiveProfile } from '@/lib/api'
import {
  makeActiveSelection,
  useSelectionStore,
} from '@/features/library/selectionActions'
import { useChatStore } from '@/lib/chat-store'
import { storageKeys } from '@/lib/constants'
import { useDockStore } from '@/lib/dock-store'
import { useWorkspaceStore } from '@/lib/workspace-store'

const chatPanelState = vi.hoisted(() => ({
  props: null as Record<string, unknown> | null,
  sessionProps: null as Record<string, unknown> | null,
}))

const routerHolder = vi.hoisted(() => ({
  pathname: '/',
  search: {} as Record<string, unknown>,
  params: {} as Record<string, unknown>,
}))

const listCourses = vi.fn()
const listProfiles = vi.fn()
const getMyProfileFn = vi.fn()
const createProfileFn = vi.fn()
const getInstanceConfigFn = vi.fn()
const navigate = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => listCourses(),
    listProfiles: () => listProfiles(),
    getMyProfile: () => getMyProfileFn(),
    createProfile: (name: string) => createProfileFn(name),
    getInstanceConfig: () => getInstanceConfigFn(),
    getUpdateCheck: () =>
      Promise.resolve({
        current_version: '0.12.1',
        latest_version: '0.12.1',
        update_available: false,
        release_url: 'https://example.invalid',
        checked_at: null,
        error: null,
      }),
  }
})

vi.mock('@tanstack/react-router', () => ({
  Outlet: () => <div>outlet-content</div>,
  Link: ({
    children,
    to,
    params,
    search,
  }: {
    children: React.ReactNode
    to: string
    params?: Record<string, string>
    search?: { tab?: string }
  }) => {
    let href = to
    for (const [key, value] of Object.entries(params ?? {})) {
      href = href.replace(`$${key}`, value)
    }
    if (search?.tab) {
      href += `?tab=${search.tab}`
    }
    return <a href={href}>{children}</a>
  },
  useLocation: (options?: { select?: (location: { pathname: string }) => unknown }) =>
    options?.select
      ? options.select({ pathname: routerHolder.pathname })
      : { pathname: routerHolder.pathname },
  useNavigate: () => navigate,
  useParams: () => routerHolder.params,
  useSearch: () => routerHolder.search,
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/' } }),
}))

vi.mock('./CommandPalette', () => ({
  CommandPalette: () => null,
}))

vi.mock('./useCommandPaletteOpen', () => ({
  useCommandPaletteOpen: () => ({ open: false, close: vi.fn(), openPalette: vi.fn() }),
}))

vi.mock('@/features/chat/StudyChatPanel', () => ({
  StudyChatPanel: (props: Record<string, unknown>) => {
    chatPanelState.props = props
    return null
  },
}))

vi.mock('@/features/chat/useStudyChat', () => ({
  PROFILE_CHANGED_EVENT: 'sa:profile-changed',
  StudyChatProvider: ({
    sessionId,
    children,
  }: {
    sessionId: string | null
    children: React.ReactNode
  }) => {
    chatPanelState.sessionProps = { sessionId }
    return children
  },
  useStudyChatContext: () => ({
    pendingSelectionSends: [],
    selectionNotices: [],
    dismissSelectionNotice: vi.fn(),
    retrySelectionSend: vi.fn(),
    abandonSelectionSend: vi.fn(),
  }),
}))

const COURSES = [
  {
    id: '1',
    title: 'Calculus I',
    subject: null,
    level: null,
    description: null,
    color: '#3366cc',
    archived_at: null,
    material_count: 2,
  },
  {
    id: '2',
    title: 'Linear Algebra',
    subject: null,
    level: null,
    description: null,
    color: '#cc3366',
    archived_at: null,
    material_count: 1,
  },
]

function renderShell() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AppShell />
    </QueryClientProvider>
  )
}

describe('AppShell rail', () => {
  beforeEach(async () => {
    localStorage.removeItem(storageKeys.locale)
    document.documentElement.lang = 'en'
    await i18next.changeLanguage('en')
    listCourses.mockReset()
    listProfiles.mockReset()
    getMyProfileFn.mockReset()
    getMyProfileFn.mockResolvedValue({
      schemaVersion: 1,
      userId: 'u-ada',
      displayName: 'Ada Lovelace',
      fullName: 'Ada Lovelace',
      email: 'ada@example.com',
      avatarUrl: null,
      bio: '',
      timezone: null,
      links: [],
      details: { schemaVersion: 1, product: 'study' },
      updatedAt: '2026-01-01T00:00:00Z',
    })
    createProfileFn.mockReset()
    getInstanceConfigFn.mockReset()
    listCourses.mockResolvedValue(COURSES)
    listProfiles.mockResolvedValue([{ id: 'p-default', name: 'Default', color: null, is_default: true }])
    // desktop-like default: a null selection keeps the server-side
    // last-used fallback (adoption only fires in authenticated mode)
    getInstanceConfigFn.mockResolvedValue({
      demo_mode: false,
      auth_mode: 'open',
      registration_enabled: true,
    })
    localStorage.removeItem('sa-profile-id')
    clearDemoModeCache()
    navigate.mockReset()
    useWorkspaceStore.getState().setCourse(null)
    useChatStore.setState({ open: false, session: null })
    useDockStore.setState({ fileWidth: 480 })
    routerHolder.pathname = '/'
    routerHolder.search = {}
    routerHolder.params = {}
    chatPanelState.props = null
    chatPanelState.sessionProps = null
  })

  test('settings routes unmount the primary nav/mobile drawer and keep logo + account menu', async () => {
    routerHolder.pathname = '/settings'
    const { container } = renderShell()
    expect(await screen.findByRole('button', { name: 'Account menu' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Study Assistant/i })).toHaveAttribute(
      'href',
      '/',
    )
    expect(screen.queryByRole('navigation', { name: 'Main navigation' })).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument()
    expect(container.querySelector('aside')).toBeNull()
  })

  test('renders primary navigation without removed flat pages', async () => {
    renderShell()
    const nav = await screen.findByRole('navigation', { name: 'Main navigation' })
    expect(nav).toBeInTheDocument()
    expect(screen.queryByText('Dev')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Flashcards' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Quiz' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Exercises' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Notes' })).not.toBeInTheDocument()
    // primary nav entries are controlled buttons (SidebarNav) — the router
    // stays app-side; Settings lives in the account menu (UserMenu), About
    // in the footer project block
    expect(within(nav).getByRole('button', { name: 'Scores' })).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'Tutor' })).toBeInTheDocument()
    expect(within(nav).queryByRole('button', { name: 'Settings' })).not.toBeInTheDocument()
  })

  test('sidebar footer shows the family switcher, About pill and app version', async () => {
    renderShell()
    expect(
      await screen.findByRole('button', { name: 'Explore projects' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'About' })).toBeInTheDocument()
    expect(screen.getByText(/^v\d+\.\d+\.\d+/)).toBeInTheDocument()
  })

  test('short viewports: footer keeps the switcher and pills in a compact row', async () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-height'),
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
      })),
    )
    try {
      renderShell()
      expect(await screen.findByRole('navigation', { name: 'Main navigation' })).toBeInTheDocument()
      // the switcher, the pills and the version all stay — only the pills slim down
      expect(screen.getByRole('button', { name: 'Explore projects' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Fund' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'About' })).toBeInTheDocument()
      expect(screen.getByText(/^v\d+\.\d+\.\d+/)).toBeInTheDocument()
      // the branding line links to the site
      expect(screen.getByLabelText('Part of Neuronection')).toBeInTheDocument()
      // the account menu (carrying the profile switcher slot) stays too
      expect(screen.getByRole('button', { name: 'Account menu' })).toBeInTheDocument()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  test('narrow non-settings viewports expose a mobile header with the account menu', async () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query === '(max-width: 767px)',
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
      })),
    )
    try {
      renderShell()
      const header = await screen.findByTestId('mobile-account-header')
      expect(within(header).getByRole('link', { name: /Study Assistant/i })).toHaveAttribute(
        'href',
        '/',
      )
      const trigger = within(header).getByRole('button', { name: 'Account menu' })
      await userEvent.click(trigger)
      expect(await screen.findByRole('menuitem', { name: 'Profile' })).toBeInTheDocument()
      expect(screen.getByRole('menuitem', { name: 'Settings' })).toBeInTheDocument()
      expect(screen.getByRole('menuitem', { name: 'Notifications' })).toBeInTheDocument()
      expect(screen.getByRole('menuitem', { name: 'Sign out' })).toBeInTheDocument()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  test('course switcher lists courses and picking one activates the course and navigates', async () => {
    renderShell()
    const switcher = await screen.findByRole('button', { name: 'Current course' })
    expect(within(switcher).getByText('Select a course')).toBeInTheDocument()
    fireEvent.click(switcher)
    const listbox = await screen.findByRole('listbox', { name: 'Current course' })
    expect(within(listbox).getByRole('option', { name: /calculus i/i })).toBeInTheDocument()
    expect(within(listbox).getByRole('option', { name: /linear algebra/i })).toBeInTheDocument()

    fireEvent.click(within(listbox).getByRole('option', { name: /linear algebra/i }))
    await waitFor(() => expect(useWorkspaceStore.getState().courseId).toBe('2'))
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/courses/$courseId',
        params: { courseId: '2' },
      })
    )
  })

  test('switcher keeps an explicit all-courses row', async () => {
    useWorkspaceStore.getState().setCourse('1')
    renderShell()
    fireEvent.click(await screen.findByRole('button', { name: 'Current course' }))
    const listbox = await screen.findByRole('listbox', { name: 'Current course' })
    fireEvent.click(within(listbox).getByRole('option', { name: /all courses/i }))
    await waitFor(() => expect(useWorkspaceStore.getState().courseId).toBe(null))
  })

  test('profile switcher opens a panel to switch and create profiles', async () => {
    createProfileFn.mockResolvedValue({ id: 'p-new', name: 'New', color: null, is_default: false })
    renderShell()
    // the profile switcher lives in the account menu's switcher slot — one
    // identity button in the footer, no separate profile row
    await userEvent.click(await screen.findByRole('button', { name: 'Account menu' }))
    fireEvent.click(
      await screen.findByRole('button', { name: 'Manage study profiles' }),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Manage study profiles' })
    // the Default row: its name plus the "Default" badge, and it is the current one
    expect(within(dialog).getAllByText('Default')).toHaveLength(2)
    expect(within(dialog).getByText('Current')).toBeInTheDocument()

    fireEvent.change(within(dialog).getByPlaceholderText('Study profile name…'), {
      target: { value: 'New' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(createProfileFn).toHaveBeenCalledWith('New'))
  })

  test('web mode adopts the Default profile when no selection is stored', async () => {
    getInstanceConfigFn.mockResolvedValue({
      demo_mode: false,
      auth_mode: 'authenticated',
      registration_enabled: true,
    })
    listProfiles.mockResolvedValue([
      { id: 'p-second', name: 'Second', color: null, is_default: false },
      { id: 'p-default', name: 'Default', color: null, is_default: true },
    ])
    renderShell()
    // server mode has no silent default (§15) — the null selection must
    // adopt the is_default row so boot queries carry X-Profile-Id
    await waitFor(() => expect(getActiveProfile()).toBe('p-default'))
    expect(localStorage.getItem('sa-profile-id')).toBe('p-default')
  })

  test('a stale stored selection is repaired to the Default profile', async () => {
    // auth_mode open (desktop) — repair is mode-independent, adoption is not
    listProfiles.mockResolvedValue([{ id: 'p-default', name: 'Default', color: null, is_default: true }])
    localStorage.setItem('sa-profile-id', 'p-deleted')
    renderShell()
    await waitFor(() => expect(getActiveProfile()).toBe('p-default'))
    expect(localStorage.getItem('sa-profile-id')).toBe('p-default')
  })

  test('active course shows quick destinations for workspace, materials, notes and practice', async () => {
    useWorkspaceStore.getState().setCourse('1')
    renderShell()
    const grid = await screen.findByRole('group', { name: 'Course shortcuts' })
    expect(within(grid).getByRole('link', { name: 'Workspace' })).toHaveAttribute(
      'href',
      '/courses/1'
    )
    expect(within(grid).getByRole('link', { name: 'Materials' })).toHaveAttribute(
      'href',
      '/courses/1?tab=materials'
    )
    expect(within(grid).getByRole('link', { name: 'Notes' })).toHaveAttribute(
      'href',
      '/courses/1?tab=notes'
    )
    expect(within(grid).getByRole('link', { name: 'Practice' })).toHaveAttribute(
      'href',
      '/courses/1?tab=practice'
    )
  })

  test('primary navigation routes Courses through onNavigate', async () => {
    renderShell()
    const nav = await screen.findByRole('navigation', { name: 'Main navigation' })
    await fireEvent.click(within(nav).getByRole('button', { name: 'Courses' }))
    expect(navigate).toHaveBeenCalledWith({ to: '/courses' })
  })

  test('switcher popover always links to the Courses page', async () => {
    useWorkspaceStore.getState().setCourse('1')
    renderShell()
    fireEvent.click(await screen.findByRole('button', { name: 'Current course' }))
    const dialog = await screen.findByRole('dialog', { name: 'Current course' })
    expect(within(dialog).getByRole('link', { name: 'Courses' })).toHaveAttribute(
      'href',
      '/courses'
    )
  })

  test('shows a create-course CTA when no courses exist', async () => {
    listCourses.mockResolvedValue([])
    renderShell()
    const cta = await screen.findByRole('link', { name: /create course/i })
    expect(cta).toHaveAttribute('href', '/courses')
    expect(screen.queryByRole('button', { name: 'Current course' })).not.toBeInTheDocument()
  })

  test('the single global StudyChatProvider wraps the shell even when chat is closed', async () => {
    renderShell()
    await screen.findByRole('navigation', { name: 'Main navigation' })
    expect(chatPanelState.sessionProps).not.toBeNull()
    expect(chatPanelState.props).toBeNull()
  })

  test('route entry clears the last captured selection surface', async () => {
    useSelectionStore.getState().setActive(
      makeActiveSelection('secret selection', {
        materialId: '7',
        title: 'Notes',
        courseId: '3',
        nodeId: null,
      }),
    )
    renderShell()
    await waitFor(() => expect(useSelectionStore.getState().active).toBeNull())
  })

  test('sidebar chat stays open and adopts a session created on first send', async () => {
    renderShell()
    fireEvent.click(await screen.findByTitle('Open chat'))
    await waitFor(() => expect(chatPanelState.sessionProps).not.toBeNull())
    expect(chatPanelState.sessionProps?.sessionId).toBeNull()
    await waitFor(() => expect(chatPanelState.props).not.toBeNull())

    const onSessionCreated = chatPanelState.props?.onSessionCreated as (
      session: unknown,
    ) => void
    onSessionCreated({
      id: '7',
      public_id: 'uuid-7',
      course_id: null,
      node_id: null,
      title: 'New chat',
      created_at: new Date().toISOString(),
    })

    await waitFor(() => expect(chatPanelState.sessionProps?.sessionId).toBe('7'))
    expect(navigate).not.toHaveBeenCalled()
  })

  test('sidebar history select and new-chat stay in the sidepanel', async () => {
    renderShell()
    fireEvent.click(await screen.findByTitle('Open chat'))

    const onSelectSession = chatPanelState.props?.onSelectSession as (
      session: unknown,
    ) => void
    onSelectSession({
      id: '9',
      public_id: 'uuid-9',
      course_id: null,
      node_id: null,
      title: 'New chat',
      created_at: new Date().toISOString(),
    })
    await waitFor(() => expect(chatPanelState.sessionProps?.sessionId).toBe('9'))
    expect(navigate).not.toHaveBeenCalled()

    const onNewChat = chatPanelState.props?.onNewChat as () => void
    onNewChat()
    await waitFor(() => expect(chatPanelState.sessionProps?.sessionId).toBeNull())
    expect(navigate).not.toHaveBeenCalled()
  })

  test('node-ask pins the sidepanel to the store session and expand goes full page', async () => {
    act(() => useChatStore.getState().openSession({ id: '5', publicId: 'uuid-5' }))
    renderShell()
    expect(await screen.findByTitle('Close chat')).toBeInTheDocument()
    expect(chatPanelState.sessionProps?.sessionId).toBe('5')

    const onExpand = chatPanelState.props?.onExpand as () => void
    onExpand()
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith({
        to: '/chat/$chatId',
        params: { chatId: 'uuid-5' },
      })
    )
    await waitFor(() => expect(useChatStore.getState().open).toBe(false))
  })

  test('pressing ? toggles the shortcuts overlay and Escape closes it', async () => {
    renderShell()
    fireEvent.keyDown(window, { key: '?' })
    expect(await screen.findByText('Keyboard shortcuts')).toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.queryByText('Keyboard shortcuts')).not.toBeInTheDocument()
    )
  })

  test('? inside an input does not open the shortcuts overlay', () => {
    renderShell()
    const input = document.createElement('input')
    document.body.appendChild(input)
    fireEvent.keyDown(input, { key: '?' })
    expect(screen.queryByText('Keyboard shortcuts')).not.toBeInTheDocument()
    input.remove()
  })

  test('a docked file defers the chat rail when both cannot fit', async () => {
    routerHolder.search = { material: 7 }
    useChatStore.setState({ open: true, session: null })
    Object.defineProperty(window, 'innerWidth', { value: 1024, configurable: true })
    renderShell()
    await screen.findByRole('navigation', { name: 'Main navigation' })
    expect(chatPanelState.props).toBeNull()
  })

  test('a docked file and the chat rail render side by side when they fit', async () => {
    routerHolder.search = { material: 7 }
    useChatStore.setState({ open: true, session: null })
    Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true })
    renderShell()
    await screen.findByRole('navigation', { name: 'Main navigation' })
    await waitFor(() => expect(chatPanelState.props).not.toBeNull())
    expect(chatPanelState.props!.layoutWidth).toBe(384)
  })

  test('the chat rail button closes a docked file first when chat cannot fit', async () => {
    routerHolder.search = { material: 7 }
    Object.defineProperty(window, 'innerWidth', { value: 1024, configurable: true })
    renderShell()
    fireEvent.click(await screen.findByRole('button', { name: 'Open chat' }))
    await waitFor(() => expect(useChatStore.getState().open).toBe(true))
    expect(navigate).toHaveBeenCalledTimes(1)
    const call = navigate.mock.calls[0][0] as {
      to: string
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(call.to).toBe('/courses/$courseId')
    expect(call.search({ tab: 'materials', material: 7 })).toEqual({ tab: 'materials' })
  })

  test('the sidebar no longer renders a standalone language picker', async () => {
    renderShell()
    await screen.findByRole('navigation', { name: 'Main navigation' })
    // The account menu carries the one quick switch; a second Combobox in
    // the same chrome would be the removed footer LanguagePicker.
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Account menu' })).toBeInTheDocument()
  })

  test('picking a language in the account menu applies and persists the locale', async () => {
    const user = userEvent.setup()
    renderShell()

    await user.click(await screen.findByRole('button', { name: 'Account menu' }))
    const languageTrigger = await screen.findByRole('menuitem', { name: /Language/ })
    await user.hover(languageTrigger)
    const german = await screen.findByRole('menuitemcheckbox', { name: /Deutsch/ })
    fireEvent.click(german)

    await waitFor(() => expect(i18next.resolvedLanguage).toBe('de'))
    expect(localStorage.getItem(storageKeys.locale)).toBe('de')
    expect(document.documentElement.lang).toBe('de')
  })
})
