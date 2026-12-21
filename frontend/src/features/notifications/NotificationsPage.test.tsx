import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { NotificationBell } from '@/components/layout/NotificationBell'
import type { Notifications } from '@/lib/api'
import { storageKeys } from '@/lib/constants'

import { NotificationsPage } from './NotificationsPage'

const getNotifications = vi.fn()
const navigateSpy = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getNotifications: () => getNotifications(),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: () => () => undefined }),
}))

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigateSpy,
  Link: ({ children }: { children: React.ReactNode }) => <a href="#">{children}</a>,
}))

const AGGREGATE: Notifications = {
  due_cards: 3,
  due_reviews: [
    { card_id: '1', kind: 'card_basic', course_id: '1', course_title: 'Calculus' },
  ],
  plan_today: [
    {
      item_id: '7',
      title: 'overdue task',
      kind: 'study',
      course_id: '1',
      course_title: 'Calculus',
      due_date: '2026-09-14',
      overdue: true,
    },
  ],
  plan_overdue_count: 1,
  exams: [
    {
      course_id: '1',
      course_title: 'Calculus',
      exam_date: '2026-09-20',
      days_left: 5,
    },
  ],
  pending_proposals: 0,
  pending_staged_selections: 0,
  staged_imports: [],
  alerts: [],
  generated_at: '2026-09-15T00:00:00Z',
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <NotificationsPage />
    </QueryClientProvider>,
  )
}

function renderBellAndPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <NotificationBell />
      <NotificationsPage />
    </QueryClientProvider>,
  )
}

describe('NotificationsPage', () => {
  beforeEach(() => {
    getNotifications.mockReset()
    navigateSpy.mockReset()
    getNotifications.mockResolvedValue(AGGREGATE)
    window.localStorage.clear()
  })

  test('renders the computed aggregate sections', async () => {
    renderPage()
    expect(await screen.findByText('Due now')).toBeInTheDocument()
    expect(screen.getByText('3 cards due')).toBeInTheDocument()
    expect(screen.getByText(/overdue task/)).toBeInTheDocument()
    expect(screen.getByText('· 5d')).toBeInTheDocument()
  })

  test('opening the page never writes the seen marker', async () => {
    renderPage()
    await screen.findByText('Due now')
    expect(window.localStorage.getItem(storageKeys.notificationsSeen)).toBeNull()
  })

  test('shows a loading state before the aggregate arrives', async () => {
    let resolve: (value: Notifications) => void = () => undefined
    getNotifications.mockReturnValue(
      new Promise<Notifications>((next) => {
        resolve = next
      }),
    )
    renderPage()
    expect(screen.getByText('Loading notifications…')).toBeInTheDocument()
    resolve(AGGREGATE)
    expect(await screen.findByText('Due now')).toBeInTheDocument()
  })

  test('shows an error with retry', async () => {
    getNotifications
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(AGGREGATE)
    renderPage()
    expect(await screen.findByText('boom')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Due now')).toBeInTheDocument()
  })

  test('only the bell marks seen; the page leaves the marker alone', async () => {
    renderBellAndPage()
    await screen.findByText('Due now')
    expect(window.localStorage.getItem(storageKeys.notificationsSeen)).toBeNull()

    const trigger = screen.getByRole('button', { name: /notifications/i })
    fireEvent.click(trigger)
    await screen.findAllByText('Due now')
    fireEvent.click(trigger)
    await waitFor(() => {
      expect(window.localStorage.getItem(storageKeys.notificationsSeen)).toBe('4')
    })
  })

  test('shows pending staged selections count and links to /selections', async () => {
    getNotifications.mockResolvedValue({
      ...AGGREGATE,
      pending_staged_selections: 1,
    })
    renderPage()
    expect(await screen.findByText('1 staged selection to claim')).toBeInTheDocument()
    const link = screen.getByTestId('notifications-staged-selections-link')
    expect(link).toHaveTextContent('Review staged selections')
    expect(link.className).toContain('min-h-11')
    fireEvent.click(link)
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/selections' })
  })

  test('shows pending proposal count and links to both chat and client proposals', async () => {
    getNotifications.mockResolvedValue({ ...AGGREGATE, pending_proposals: 2 })
    renderPage()
    expect(await screen.findByText('2 proposals to review')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tutor suggestions' })).toBeInTheDocument()
    const button = screen.getByTestId('notifications-client-proposals-link')
    expect(button).toHaveTextContent('Client proposals')
    expect(button.className).toContain('min-h-11')
    fireEvent.click(button)
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/proposals' })
    fireEvent.click(screen.getByRole('button', { name: 'Tutor suggestions' }))
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/chat' })
  })
})
