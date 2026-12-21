import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { actionableTotal, NotificationBell } from './NotificationBell'
import type { Notifications } from '@/lib/api'
import { storageKeys } from '@/lib/constants'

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

function renderBell() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <NotificationBell />
    </QueryClientProvider>
  )
  return { client, view }
}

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

describe('NotificationBell', () => {
  beforeEach(() => {
    getNotifications.mockReset()
    getNotifications.mockResolvedValue(AGGREGATE)
    try {
      window.localStorage.clear()
    } catch {
      return
    }
  })

  test('renders grouped sections from the aggregate', async () => {
    renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    fireEvent.click(trigger)
    expect(await screen.findByText('Due now')).toBeInTheDocument()
    expect(screen.getByText('3 cards due')).toBeInTheDocument()
    expect(screen.getByText(/overdue task/)).toBeInTheDocument()
    expect(screen.getByText('· 5d')).toBeInTheDocument()
  })

  test('marking seen writes the actionable total on close', async () => {
    renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    await waitFor(() => expect(trigger.getAttribute('data-state')).toBe('closed'))
    expect(screen.getByText('4')).toBeInTheDocument()

    fireEvent.click(trigger)
    await screen.findByText('Due now')
    fireEvent.click(trigger)
    await waitFor(() => {
      expect(window.localStorage.getItem(storageKeys.notificationsSeen)).toBe('4')
    })
    await waitFor(() => {
      expect(screen.queryByText('4')).not.toBeInTheDocument()
    })
  })

  test('seen marker suppresses the dot until new items arrive', async () => {
    window.localStorage.setItem(storageKeys.notificationsSeen, '4')
    const { client } = renderBell()
    await waitFor(() => expect(getNotifications).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByText('4')).not.toBeInTheDocument())

    getNotifications.mockResolvedValue({ ...AGGREGATE, due_cards: 5 })
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['notifications'] })
    })
    expect(await screen.findByText('6')).toBeInTheDocument()
  })

  test('actionableTotal is null while loading, counts rows when loaded', () => {
    expect(actionableTotal(undefined)).toBeNull()
    expect(actionableTotal(AGGREGATE)).toBe(4)
  })
})

describe('NotificationBell staged imports (plan 87 D)', () => {
  test('lists watched-inbox files without opening the quiz page', async () => {
    getNotifications.mockResolvedValue({
      ...AGGREGATE,
      staged_imports: [
        {
          filename: 'chapter-4.caq.json',
          kind: 'caq',
          title: 'Chapter 4',
          ok: true,
          question_count: 6,
        },
        {
          filename: 'broken.json',
          kind: 'caq',
          title: '',
          ok: false,
          question_count: 0,
        },
      ],
    })
    renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    expect(await screen.findByText('6')).toBeInTheDocument()
    fireEvent.click(trigger)
    expect(await screen.findByText('Staged imports')).toBeInTheDocument()
    expect(screen.getByText('chapter-4.caq.json')).toBeInTheDocument()
    expect(screen.getByText('6 questions')).toBeInTheDocument()
    expect(screen.getByText('broken.json')).toBeInTheDocument()
    expect(screen.getByText('Needs fixes')).toBeInTheDocument()
  })

  test('actionableTotal counts staged imports', () => {
    expect(
      actionableTotal({
        ...AGGREGATE,
        staged_imports: [
          {
            filename: 'one.caq.json',
            kind: 'caq',
            title: '',
            ok: true,
            question_count: 1,
          },
        ],
      })
    ).toBe(5)
  })
})

describe('NotificationBell staged selections (plan 243 H1B)', () => {
  test('lists pending staged selections and links to /selections', async () => {
    navigateSpy.mockReset()
    getNotifications.mockResolvedValue({
      ...AGGREGATE,
      pending_staged_selections: 2,
    })
    expect(actionableTotal({ ...AGGREGATE, pending_staged_selections: 2 })).toBe(6)
    const { view } = renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    fireEvent.click(trigger)
    expect(await screen.findByText(/2 staged selections to claim/)).toBeInTheDocument()
    const link = view.getByTestId('notification-bell-staged-selections-link')
    expect(link).toHaveTextContent('Review staged selections')
    expect(link.className).toContain('min-h-11')
    fireEvent.click(link)
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/selections' })
  })
})

describe('NotificationBell pending proposals (plan 78-E)', () => {
  test('lists pending proposals and links to chat and client proposals', async () => {
    navigateSpy.mockReset()
    getNotifications.mockResolvedValue({
      ...AGGREGATE,
      pending_proposals: 2,
    })
    const { view } = renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    fireEvent.click(trigger)
    expect(await screen.findByText(/2 proposals to review/)).toBeInTheDocument()
    expect(view.getByText(/waiting for you/i)).toBeInTheDocument()
    expect(view.getByRole('button', { name: 'Tutor suggestions' })).toHaveTextContent(
      'Tutor suggestions',
    )
    const proposalsButton = view.getByTestId(
      'notification-bell-client-proposals-link',
    )
    expect(proposalsButton).toHaveTextContent('Client proposals')
    expect(proposalsButton.className).toContain('min-h-11')
    fireEvent.click(proposalsButton)
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/proposals' })
    fireEvent.click(view.getByRole('button', { name: 'Tutor suggestions' }))
    expect(navigateSpy).toHaveBeenCalledWith({ to: '/chat' })
  })
})

describe('NotificationBell retrieval alerts (plan 51 Q3c3a)', () => {
  test('shows active admin alerts and counts them in the actionable total', async () => {
    const withAlert: Notifications = {
      ...AGGREGATE,
      due_cards: 0,
      due_reviews: [],
      plan_today: [],
      plan_overdue_count: 0,
      exams: [],
      alerts: [
        {
          id: 'n-1',
          kind: 'retrieval.quality_gate',
          severity: 'warning',
          title: 'Retrieval quality below floor',
          body: 'The golden-query compare missed the floor.',
          link: '/settings?tab=tools&section=indexing',
          created_at: '2026-11-04T00:00:00Z',
        },
      ],
    }
    getNotifications.mockResolvedValue(withAlert)
    expect(actionableTotal(withAlert)).toBe(1)
    renderBell()
    const trigger = await screen.findByRole('button', { name: /notifications/i })
    fireEvent.click(trigger)
    expect(await screen.findByText('Alerts')).toBeInTheDocument()
    expect(
      screen.getByText('Retrieval quality below floor')
    ).toBeInTheDocument()
  })
})
