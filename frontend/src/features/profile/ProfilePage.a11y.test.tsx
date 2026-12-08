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

describe('ProfilePage accessibility', () => {
  beforeEach(() => {
    getMyProfile.mockReset()
    getMyProfile.mockResolvedValue(PROFILE)
  })

  test('the loaded profile has no axe violations', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    const { container } = render(
      <QueryClientProvider client={client}>
        <ProfilePage />
      </QueryClientProvider>,
    )
    await screen.findByLabelText('Display name')
    const results = await axe(container)
    // vitest-axe 0.1.0 augments the legacy `Vi` namespace, not Vitest 4's
    // assertion type; run the matcher through a narrow local cast instead.
    const assertion = expect(results) as unknown as {
      toHaveNoViolations: () => void
    }
    assertion.toHaveNoViolations()
  })
})
