import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { AppShell } from './AppShell'

const routerHolder = vi.hoisted(() => ({
  pathname: '/settings',
  search: { tab: 'general' },
  params: {},
}))

vi.mock('@tanstack/react-router', () => ({
  Outlet: () => null,
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
  useLocation: (options?: { select?: (location: { pathname: string }) => unknown }) =>
    options?.select
      ? options.select({ pathname: routerHolder.pathname })
      : { pathname: routerHolder.pathname },
  useNavigate: () => vi.fn(),
  useParams: () => routerHolder.params,
  useSearch: () => routerHolder.search,
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: routerHolder.pathname } }),
}))

vi.mock('./RouteFade', async () => {
  const { SettingsPage } = await import('@/features/settings/SettingsPage')
  return { RouteFade: () => <SettingsPage /> }
})

vi.mock('./CommandPalette', () => ({
  CommandPalette: () => null,
  useCommandPaletteOpen: () => ({ open: false, close: vi.fn(), openPalette: vi.fn() }),
}))

vi.mock('@/features/chat/StudyChatPanel', () => ({ StudyChatPanel: () => null }))
vi.mock('@/features/chat/useStudyChat', () => ({
  StudyChatProvider: ({ children }: { children: React.ReactNode }) => children,
}))
vi.mock('@/features/onboarding/OnboardingWizard', () => ({ OnboardingWizard: () => null }))
vi.mock('@/features/settings/GeneralTab', () => ({
  GeneralTab: () => <div>general-settings-content</div>,
}))
vi.mock('@/features/review/useDueCount', () => ({ useDueCount: () => 0 }))
vi.mock('@/features/chat/usePendingProposalCount', () => ({
  usePendingProposalCount: () => 0,
}))

vi.mock('@/lib/auth-session', () => ({
  getCurrentUser: () => ({
    id: 'u-ada',
    email: 'ada@example.com',
    full_name: 'Ada Lovelace',
    is_admin: false,
    is_active: true,
  }),
  logoutSession: vi.fn(),
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => Promise.resolve([]),
    listProfiles: () =>
      Promise.resolve([{ id: 'p-default', name: 'Default', color: null, is_default: true }]),
    getMyProfile: () => Promise.resolve(null),
    getScratchpad: () => Promise.resolve({ content_count: 0, course: { id: '1', title: 'c' } }),
    getInstanceConfig: () =>
      Promise.resolve({ demo_mode: false, auth_mode: 'open', registration_enabled: true }),
    getUpdateCheck: () =>
      Promise.resolve({
        current_version: '0.12.1',
        latest_version: '0.12.1',
        update_available: false,
        release_url: '',
        checked_at: null,
        error: null,
      }),
    listMySessions: () => Promise.resolve([]),
    listAdminUsers: () => Promise.resolve([]),
  }
})

describe('AppShell + SettingsPage combined shell', () => {
  beforeEach(() => {
    routerHolder.pathname = '/settings'
    routerHolder.search = { tab: 'general' }
  })

  test('renders exactly one navigation menu (settings only, no app sidebar)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <AppShell />
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('navigation', { name: 'Settings sections' })).toBeInTheDocument()
    expect(screen.getAllByRole('navigation')).toHaveLength(1)
    expect(
      screen.queryByRole('navigation', { name: 'Main navigation' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('navigation', { name: 'Mobile navigation' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to app' })).toBeInTheDocument()
    expect(await screen.findByText('general-settings-content')).toBeInTheDocument()
  })
})
