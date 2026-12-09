import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import type { UserProfile } from '@/lib/api'

import { ProfilePage } from './ProfilePage'

expect.extend(matchers)

const getMyProfile = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getMyProfile: () => getMyProfile(),
  }
})

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
}))

const PROFILE: UserProfile = {
  schemaVersion: 1,
  userId: 'u-1',
  displayName: 'Alex Doe',
  fullName: 'Alex Doe',
  email: 'alex@example.com',
  avatarUrl: null,
  bio: 'Second-year computer science student.',
  timezone: 'Europe/Athens',
  links: [{ kind: 'github', url: 'https://github.com/alex', label: 'GitHub' }],
  details: { schemaVersion: 1, product: 'study' },
  updatedAt: '2026-12-08T12:00:00Z',
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ProfilePage />
    </QueryClientProvider>,
  )
}

async function expectNoViolations(container: HTMLElement) {
  const results = await axe(container)
  // vitest-axe 0.1.0 augments the older `Vi` namespace, not Vitest 4's
  // assertion type; run the matcher through a narrow local cast instead.
  const assertion = expect(results) as unknown as {
    toHaveNoViolations: () => void
  }
  assertion.toHaveNoViolations()
}

describe('ProfilePage accessibility', () => {
  beforeEach(() => {
    getMyProfile.mockReset()
    getMyProfile.mockResolvedValue(PROFILE)
  })

  test('the loaded profile with an empty avatar has no axe violations', async () => {
    const { container } = renderPage()
    await screen.findByLabelText('Display name')
    await expectNoViolations(container)
  })

  test('the loaded profile with an avatar and empty full name has no axe violations', async () => {
    getMyProfile.mockResolvedValue({
      ...PROFILE,
      fullName: '',
      avatarUrl: '/api/v1/me/profile/avatar?v=abcd1234',
    })
    const { container } = renderPage()
    await screen.findByLabelText('Display name')
    expect(
      screen.getByRole('button', { name: 'Replace photo' }),
    ).toBeInTheDocument()
    await expectNoViolations(container)
  })
})
