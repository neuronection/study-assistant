import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { MaterialDetailDrawer } from './MaterialDetailDrawer'

const getMaterial = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getMaterial: (id: string) => getMaterial(id),
  }
})

vi.mock('@/components/layout/FocusShell', () => ({
  FocusShell: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="focus-shell">{children}</div>
  ),
  useFocusContext: () => null,
}))

vi.mock('@/lib/use-study-session', () => ({
  useStudySession: () => undefined,
}))

vi.mock('./MaterialDetailBody', () => ({
  MaterialDetailBody: ({ activeTab }: { activeTab: string }) => (
    <div data-testid="drawer-body" data-active-tab={activeTab} />
  ),
}))

function renderDrawer() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MaterialDetailDrawer materialId="5" onClose={vi.fn()} />
    </QueryClientProvider>,
  )
}

describe('MaterialDetailDrawer tab routing', () => {
  beforeEach(() => {
    getMaterial.mockReset()
  })

  test.each([
    ['code', 'text/x-python'],
    ['notebook', 'application/json'],
  ])('%s material opens on the source tab with and without extraction', async (kind, mime) => {
    getMaterial.mockResolvedValue({
      material: {
        id: '5',
        course_id: '2',
        title: 'source',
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
      drawings: [],
    })
    const first = renderDrawer()
    const body = await screen.findByTestId('drawer-body')
    await waitFor(() =>
      expect(body).toHaveAttribute('data-active-tab', 'source'),
    )
    first.unmount()

    getMaterial.mockResolvedValue({
      material: {
        id: '5',
        course_id: '2',
        title: 'source',
        kind,
        mime,
        status: 'ready',
      },
      extraction: null,
      drawings: [],
    })
    renderDrawer()
    await waitFor(async () =>
      expect(await screen.findByTestId('drawer-body')).toHaveAttribute(
        'data-active-tab',
        'source',
      ),
    )
  })
})
