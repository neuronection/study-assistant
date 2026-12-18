import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { EvidenceChips } from '@/features/chat/selection/EvidenceInspector'
import { ApiError, type EvidenceLinkOut } from '@/lib/api'

const getSourceSummary = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getSourceSummary: (...args: unknown[]) => getSourceSummary(...args),
  }
})

function link(evidence: Partial<EvidenceLinkOut['evidence']>): EvidenceLinkOut {
  return {
    handle: 'p1',
    ordinal: 0,
    evidence: {
      id: 'ev-1',
      evidence_kind: 'material',
      format_id: 'code',
      safe_label: 'main.py:2',
      retention: 'excerpt',
      quote: 'beta',
      quote_truncated: false,
      quote_bytes: 4,
      locator_schema_version: 2,
      locator: {
        coordinate_space: 'source',
        format_id: 'code',
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
        line_start: 2,
        line_end: 3,
        column_start: 0,
        column_end: 4,
      },
      verification_state: 'exact',
      created_via: 'study_ui',
      material_id: 'm1',
      revision_id: 'rev-1',
      created_at: '2026-12-18T00:00:00Z',
      ...evidence,
    },
  }
}

function renderChips(links: EvidenceLinkOut[]) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <EvidenceChips links={links} />
    </QueryClientProvider>,
  )
}

describe('source locator chips', () => {
  beforeEach(() => {
    getSourceSummary.mockReset()
  })

  test('formats v2 locators and marks a current revision', async () => {
    getSourceSummary.mockResolvedValue({
      material_id: 'm1',
      revision_id: 'rev-1',
      revision_key: 'sha-1',
    })
    renderChips([link({})])
    const chip = screen.getByRole('button', { name: /Evidence p1/ })
    expect(chip).toHaveAttribute('aria-label', 'Evidence p1: main.py:2')
    expect(getSourceSummary).toHaveBeenCalledWith('m1')
    expect(screen.queryByText('Source changed')).not.toBeInTheDocument()
  })

  test('derives stale and missing chip states from summary and hidden 404', async () => {
    getSourceSummary.mockResolvedValueOnce({
      material_id: 'm1',
      revision_id: 'rev-2',
      revision_key: 'sha-2',
    })
    const staleView = renderChips([link({})])
    expect(await screen.findByText('Source changed')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /Evidence p1: main.py:2 — Source changed/ }),
    ).toBeInTheDocument()
    staleView.unmount()

    getSourceSummary.mockRejectedValueOnce(
      new ApiError('missing', 404, null, { code: 'source_not_found' }),
    )
    renderChips([link({})])
    expect(await screen.findByText('Source missing')).toBeInTheDocument()
  })

  test('labels v1 legacy chips unresolved without auto-relinking or summary fetches', () => {
    renderChips([
      link({
        locator_schema_version: 1,
        locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
      }),
    ])
    expect(screen.getByText('Legacy locator (unresolved)')).toBeInTheDocument()
    expect(getSourceSummary).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /relink/i })).not.toBeInTheDocument()
  })
})
