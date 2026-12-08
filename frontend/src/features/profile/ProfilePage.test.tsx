import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ApiError, type UserProfile } from '@/lib/api'

import { ProfilePage } from './ProfilePage'

const getMyProfile = vi.fn()
const patchMyProfile = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getMyProfile: () => getMyProfile(),
    patchMyProfile: (patch: unknown) =>
      patchMyProfile(patch as Record<string, unknown>),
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

const TWO_LINKS: UserProfile = {
  ...PROFILE,
  links: [
    { kind: 'github', url: 'https://github.com/alex', label: 'GitHub' },
    { kind: 'website', url: 'https://alex.dev', label: 'Website' },
  ],
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ProfilePage />
    </QueryClientProvider>,
  )
}

describe('ProfilePage', () => {
  beforeEach(() => {
    getMyProfile.mockReset()
    patchMyProfile.mockReset()
    getMyProfile.mockResolvedValue(PROFILE)
    patchMyProfile.mockResolvedValue(PROFILE)
  })

  test('loads identity, about, timezone and links from the envelope', async () => {
    renderPage()
    expect(await screen.findByLabelText('Display name')).toHaveValue('Alex Doe')
    expect(screen.getAllByText('alex@example.com').length).toBeGreaterThan(0)
    expect(screen.getByLabelText('Bio')).toHaveValue(
      'Second-year computer science student.',
    )
    expect(screen.getByRole('combobox', { name: 'Timezone' })).toHaveTextContent(
      'Europe/Athens',
    )
    expect(screen.getByLabelText(/URL 1/)).toHaveValue('https://github.com/alex')
    expect(screen.getByLabelText(/Label 1/)).toHaveValue('GitHub')
  })

  test('edits and saves the writable fields', async () => {
    renderPage()
    const displayName = await screen.findByLabelText('Display name')
    fireEvent.change(displayName, { target: { value: 'Alex' } })
    fireEvent.change(screen.getByLabelText('Bio'), {
      target: { value: 'A new bio.' },
    })
    fireEvent.change(screen.getByLabelText(/URL 1/), {
      target: { value: 'https://github.com/alex-doe' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(patchMyProfile).toHaveBeenCalledWith({
        displayName: 'Alex',
        bio: 'A new bio.',
        timezone: 'Europe/Athens',
        links: [
          {
            kind: 'github',
            url: 'https://github.com/alex-doe',
            label: 'GitHub',
          },
        ],
      }),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('Profile saved')
  })

  test('validates link URLs and does not submit', async () => {
    renderPage()
    const url = await screen.findByLabelText(/URL 1/)
    fireEvent.change(url, { target: { value: 'ftp://example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    expect(
      await screen.findByText('Enter an absolute http(s) URL.'),
    ).toBeInTheDocument()
    expect(patchMyProfile).not.toHaveBeenCalled()
    expect(
      screen.getByText('Fix the highlighted fields before saving.'),
    ).toBeInTheDocument()
  })

  test('shows the empty links state', async () => {
    getMyProfile.mockResolvedValue({ ...PROFILE, links: [], bio: '', timezone: null })
    renderPage()
    expect(await screen.findByText('No links yet')).toBeInTheDocument()
  })

  test('adds and removes links', async () => {
    renderPage()
    await screen.findByLabelText('Display name')
    fireEvent.click(screen.getByRole('button', { name: 'Add link' }))
    expect(await screen.findByLabelText(/URL 2/)).toHaveValue('')

    fireEvent.click(screen.getByRole('button', { name: 'Remove link 2' }))
    await waitFor(() => expect(screen.queryByLabelText(/URL 2/)).not.toBeInTheDocument())
    expect(screen.getByLabelText(/URL 1/)).toHaveValue('https://github.com/alex')
  })

  test('moves links up and down with the focus following the row', async () => {
    getMyProfile.mockResolvedValue(TWO_LINKS)
    renderPage()
    await screen.findByLabelText(/URL 1/)

    expect(screen.getByRole('button', { name: 'Move link 1 up' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move link 2 down' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Move link 2 up' }))
    await waitFor(() =>
      expect(screen.getByLabelText(/URL 1/)).toHaveValue('https://alex.dev'),
    )
    expect(screen.getByLabelText(/URL 2/)).toHaveValue('https://github.com/alex')
    await waitFor(() => expect(screen.getByLabelText(/URL 1/)).toHaveFocus())

    fireEvent.click(screen.getByRole('button', { name: 'Move link 1 down' }))
    await waitFor(() =>
      expect(screen.getByLabelText(/URL 1/)).toHaveValue('https://github.com/alex'),
    )
    expect(screen.getByLabelText(/URL 2/)).toHaveValue('https://alex.dev')
    await waitFor(() => expect(screen.getByLabelText(/URL 2/)).toHaveFocus())
  })

  test('persists the reordered list on save', async () => {
    getMyProfile.mockResolvedValue(TWO_LINKS)
    renderPage()
    await screen.findByLabelText(/URL 1/)
    fireEvent.click(screen.getByRole('button', { name: 'Move link 2 up' }))
    await waitFor(() =>
      expect(screen.getByLabelText(/URL 1/)).toHaveValue('https://alex.dev'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patchMyProfile).toHaveBeenCalled())
    const body = patchMyProfile.mock.calls[0][0] as {
      links: Array<{ kind: string; url: string; label: string }>
    }
    expect(body.links).toEqual([
      { kind: 'website', url: 'https://alex.dev', label: 'Website' },
      { kind: 'github', url: 'https://github.com/alex', label: 'GitHub' },
    ])
    expect(await screen.findByRole('status')).toHaveTextContent('Profile saved')
  })

  test('caps links at eight', async () => {
    getMyProfile.mockResolvedValue({
      ...PROFILE,
      links: Array.from({ length: 8 }, (_, index) => ({
        kind: 'other' as const,
        url: `https://example.com/${index}`,
        label: `Link ${index}`,
      })),
    })
    renderPage()
    expect(
      await screen.findByRole('button', { name: 'Add link' }),
    ).toBeDisabled()
    expect(screen.getByText('You can add up to 8 links.')).toBeInTheDocument()
  })

  test('loads the profile again through the retry state', async () => {
    getMyProfile
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(PROFILE)
    renderPage()
    expect(await screen.findByText('Could not load your profile.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByLabelText('Display name')).toHaveValue('Alex Doe')
  })

  test('shows the 401 session state', async () => {
    getMyProfile.mockRejectedValue(new ApiError('Not authenticated', 401))
    renderPage()
    expect(
      await screen.findByText(
        'Your session has expired. Sign in again to edit your profile.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  test('does not expose a language control', async () => {
    renderPage()
    await screen.findByLabelText('Display name')
    expect(screen.queryByText('Language')).not.toBeInTheDocument()
  })
})
