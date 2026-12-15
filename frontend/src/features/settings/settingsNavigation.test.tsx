import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { SettingsPage } from './SettingsPage'
import { SettingsReturnContext } from './settingsReturn'

expect.extend(matchers)

const getCurrentUser = vi.fn().mockReturnValue({
  id: 'u-admin',
  email: 'ada@example.com',
  full_name: 'Ada Lovelace',
  is_admin: false,
  is_active: true,
})

vi.mock('@/lib/auth-session', () => ({
  getCurrentUser: () => getCurrentUser(),
  setCurrentUser: vi.fn(),
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listMySessions: () => Promise.resolve([]),
    listAdminUsers: () => Promise.resolve([]),
    listPersonas: () => Promise.resolve([]),
    getPersonaDefault: () =>
      Promise.resolve({ scope: 'none', persona_id: null, locked: false }),
  }
})

async function renderSettingsRoute(initial: string, previousHref: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rootRoute = createRootRoute({ component: () => <Outlet /> })
  const settingsRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings',
    validateSearch: (search: Record<string, unknown>) => ({
      tab: typeof search.tab === 'string' ? search.tab : undefined,
      section: typeof search.section === 'string' ? search.section : undefined,
      persona: typeof search.persona === 'string' ? search.persona : undefined,
    }),
    component: () => <SettingsPage />,
  })
  const courseRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/courses/$courseId',
    validateSearch: (search: Record<string, unknown>) => ({
      tab: typeof search.tab === 'string' ? search.tab : undefined,
      material: typeof search.material === 'string' ? search.material : undefined,
    }),
    component: () => <p>course-route</p>,
  })
  const homeRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => <p>home-route</p>,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([settingsRoute, courseRoute, homeRoute]),
    history: createMemoryHistory({ initialEntries: [initial] }),
  })
  const result = render(
    <QueryClientProvider client={client}>
      <SettingsReturnContext.Provider value={{ previousHref }}>
        <RouterProvider router={router} />
      </SettingsReturnContext.Provider>
    </QueryClientProvider>,
  )
  await screen.findByRole('navigation', { name: 'Settings sections' })
  return { ...result, router }
}

describe('focused settings navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getCurrentUser.mockReturnValue({
      id: 'u-admin',
      email: 'ada@example.com',
      full_name: 'Ada Lovelace',
      is_admin: false,
      is_active: true,
    })
  })

  test('renders one settings nav, moves focus in, and Back returns the previous route + query', async () => {
    const { router } = await renderSettingsRoute(
      '/settings?tab=general',
      '/courses/12?tab=notes&material=7',
    )
    expect(screen.getAllByRole('navigation')).toHaveLength(1)
    const back = screen.getByRole('button', { name: 'Back to app' })
    expect(back).toHaveFocus()
    fireEvent.click(back)
    await waitFor(() => expect(router.state.location.pathname).toBe('/courses/12'))
    expect(router.state.location.search).toMatchObject({ tab: 'notes', material: '7' })
  })

  test('Back falls back to home without a previous non-settings route', async () => {
    const { router } = await renderSettingsRoute('/settings', null)
    fireEvent.click(screen.getByRole('button', { name: 'Back to app' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  })

  test('leaving settings restores focus to the triggering control when it remains mounted', async () => {
    const trigger = document.createElement('button')
    trigger.textContent = 'open settings'
    document.body.appendChild(trigger)
    trigger.focus()
    const { unmount } = await renderSettingsRoute('/settings', null)
    expect(screen.getByRole('button', { name: 'Back to app' })).toHaveFocus()
    unmount()
    expect(trigger).toHaveFocus()
    trigger.remove()
  })

  test('keeps legacy tab redirects and role filtering intact', async () => {
    await renderSettingsRoute('/settings?tab=search', null)
    expect(await screen.findByText(/semantic search/i)).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Search & OCR' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.queryByRole('button', { name: /^users/i })).not.toBeInTheDocument()
  })

  test('the focused settings shell has no axe violations', async () => {
    const { container } = await renderSettingsRoute('/settings?tab=general', '/')
    const results = await axe(container)
    const assertion = expect(results) as unknown as { toHaveNoViolations: () => void }
    assertion.toHaveNoViolations()
  })

  test('narrow viewport keeps one compact settings nav and a reachable Back to app', async () => {
    const originalMatchMedia = window.matchMedia
    const originalInnerWidth = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 320 })
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('max-width'),
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia
    try {
      await renderSettingsRoute('/settings?tab=tools&section=personas', null)
      expect(screen.getAllByRole('navigation')).toHaveLength(1)
      expect(screen.getByRole('button', { name: 'Back to app' })).toBeInTheDocument()
      expect(screen.getByRole('navigation')).toBeInTheDocument()
    } finally {
      window.matchMedia = originalMatchMedia
      Object.defineProperty(window, 'innerWidth', {
        configurable: true,
        value: originalInnerWidth,
      })
    }
  })
})
