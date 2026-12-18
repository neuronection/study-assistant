import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { MaterialDetailPage } from './MaterialDetailPage'

const getMaterial = vi.fn()
const listCourses = vi.fn()
const navigate = vi.fn()
let searchState: { tab?: string; from?: string } = {}

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getMaterial: (id: string) => getMaterial(id),
    listCourses: () => listCourses(),
  }
})

vi.mock('@tanstack/react-router', () => ({
  useParams: () => ({ materialId: '5' }),
  useSearch: () => searchState,
  useNavigate: () => navigate,
  Link: ({ children }: { children: React.ReactNode }) => <a href="#">{children}</a>,
}))

vi.mock('./LibraryBreadcrumbs', () => ({
  LibraryBreadcrumbs: () => <nav data-testid="breadcrumbs" />,
}))

vi.mock('@/lib/origin', () => ({
  useOriginBack: () => vi.fn(),
}))

vi.mock('./MaterialDetailBody', () => ({
  DETAIL_TABS: ['source', 'extraction', 'original', 'side-by-side', 'formatted', 'raw', 'description'],
  MaterialDetailBody: ({ activeTab }: { activeTab: string }) => (
    <div data-testid="detail-body" data-active-tab={activeTab} />
  ),
}))

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MaterialDetailPage />
    </QueryClientProvider>,
  )
}

describe('MaterialDetailPage tab routing', () => {
  beforeEach(() => {
    getMaterial.mockReset()
    listCourses.mockReset()
    navigate.mockReset()
    searchState = {}
    listCourses.mockResolvedValue([{ id: '2', title: 'Calculus' }])
  })

  test.each([
    ['code', 'text/x-python'],
    ['notebook', 'application/json'],
  ])('%s opens on the source tab even when extraction is requested', async (kind, mime) => {
    searchState = { tab: 'extraction' }
    getMaterial.mockResolvedValue({
      material: {
        id: '5',
        course_id: '2',
        title: 'main.py',
        kind,
        mime,
        status: 'ready',
      },
      extraction: {
        id: '1',
        material_id: '5',
        version: 1,
        extractor: 'source',
        markdown: 'body',
        blocks: [],
      },
      index_card: null,
      drawings: [],
    })
    renderPage()
    const body = await screen.findByTestId('detail-body')
    await waitFor(() =>
      expect(body).toHaveAttribute('data-active-tab', 'source'),
    )
  })

  test('non-source materials keep the requested extraction default', async () => {
    getMaterial.mockResolvedValue({
      material: {
        id: '5',
        course_id: '2',
        title: 'Worksheet',
        kind: 'pdf',
        mime: 'application/pdf',
        status: 'ready',
      },
      extraction: null,
      index_card: null,
      drawings: [],
    })
    renderPage()
    const body = await screen.findByTestId('detail-body')
    expect(body).toHaveAttribute('data-active-tab', 'extraction')
  })
})
