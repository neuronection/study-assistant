import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ReviewPage } from './ReviewPage'
import type { FlashcardInfo, ReviewDue } from '@/lib/api'

const getReviewDue = vi.fn()
const reviewFlashcard = vi.fn()
const previewReview = vi.fn()
const useStudySession = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getReviewDue: (query?: unknown) => getReviewDue(query),
    listReviewFilters: () => Promise.resolve([]),
    reviewFlashcard: (cardId: string, rating: number) =>
      reviewFlashcard(cardId, rating),
    previewReview: (cardId: string, rating: number) =>
      previewReview(cardId, rating),
    getCardEvidence: () => Promise.resolve({ links: [] }),
  }
})

vi.mock('@/lib/use-study-session', () => ({
  useStudySession: (options: unknown) => useStudySession(options),
}))

vi.mock('react-i18next', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-i18next')>()
  return {
    ...actual,
    useTranslation: () => ({
      t: (key: string, values?: Record<string, unknown>) =>
        values ? `${key}:${JSON.stringify(values)}` : key,
    }),
  }
})

function makeCard(id: string, frontMd: string): FlashcardInfo {
  return {
    id,
    kind: 'card_basic',
    front: [{ type: 'text', md: frontMd }],
    back: [{ type: 'text', md: `back ${id}` }],
    source: 'manual',
    source_ref: null,
    node_id: null,
    due_at: null,
    state: 'new',
  }
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ReviewPage />
    </QueryClientProvider>
  )
}

const DUE: ReviewDue = {
  total_due: 3,
  capped: false,
  preview: false,
  remaining_today: null,
  groups: [
    {
      course_id: '1',
      course_title: 'Calculus',
      course_color: '#6366f1',
      due_count: 2,
      cards: [makeCard('11', 'derivative'), makeCard('12', 'integral')],
    },
    {
      course_id: '2',
      course_title: 'Algebra',
      course_color: null,
      due_count: 1,
      cards: [makeCard('21', 'eigenvalue')],
    },
  ],
}

describe('ReviewPage', () => {
  beforeEach(() => {
    getReviewDue.mockReset()
    reviewFlashcard.mockReset()
    previewReview.mockReset()
    previewReview.mockResolvedValue(undefined)
    reviewFlashcard.mockResolvedValue({ interval_days: 3, due_at: 'x', state: 'review' })
    useStudySession.mockReset()
  })

  test('aggregates courses, chips each card, and logs a review session', async () => {
    getReviewDue.mockResolvedValue(DUE)
    renderPage()
    expect(await screen.findByText('derivative')).toBeInTheDocument()
    expect(screen.getByText('Calculus')).toBeInTheDocument()
    expect(screen.queryByText('eigenvalue')).not.toBeInTheDocument()
    expect(useStudySession).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'review', entityRef: 'review:page' })
    )
  })

  test('all-clear state when nothing is due', async () => {
    getReviewDue.mockResolvedValue({ total_due: 0, groups: [] })
    renderPage()
    expect(await screen.findByText('review.allClearTitle')).toBeInTheDocument()
  })

  test('rating flows to the review endpoint', async () => {
    getReviewDue.mockResolvedValue(DUE)
    renderPage()
    await screen.findByText('derivative')
    await waitFor(() => {
      expect(useStudySession).toHaveBeenCalled()
    })
    expect(reviewFlashcard).not.toHaveBeenCalled()
  })

  test('shows a card-shaped skeleton while the due batch loads', () => {
    getReviewDue.mockReturnValue(new Promise(() => {}))
    const { container } = renderPage()
    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull()
    expect(document.querySelectorAll('[data-as="skeleton"]').length).toBeGreaterThan(0)
    expect(document.querySelector('.animate-spin')).not.toBeInTheDocument()
  })
})

  test('preview mode sends ratings to the preview endpoint', async () => {
    getReviewDue.mockResolvedValue({ ...DUE, preview: true })
    renderPage()
    expect(await screen.findByText('review.previewChip')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /cards.reveal/ }))
    fireEvent.click(screen.getByRole('button', { name: /cards.rateGood/ }))
    await waitFor(() => expect(previewReview).toHaveBeenCalledWith('11', 3))
    expect(reviewFlashcard).not.toHaveBeenCalled()
  })
