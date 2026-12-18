import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { StudyChatProvider } from '@/features/chat/useStudyChat'
import { ApiError } from '@/lib/api'
import { SourceView } from './SourceView'

const getSourceSummary = vi.fn()
const getSourceSlice = vi.fn()
const apiFetch = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getSourceSummary: (...args: unknown[]) =>
      getSourceSummary(...(args as [])),
    getSourceSlice: (...args: unknown[]) => getSourceSlice(...(args as [])),
    apiFetch: (...args: unknown[]) => apiFetch(...(args as [])),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@tanstack/react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-router')>()
  return {
    ...actual,
    Link: ({
      children,
      to,
      className,
    }: {
      children: React.ReactNode
      to: string
      className?: string
    }) => (
      <a href={to} className={className}>
        {children}
      </a>
    ),
  }
})

function summary(overrides: Record<string, unknown> = {}) {
  return {
    material_id: 'm1',
    revision_id: 'rev-1',
    revision_key: 'sha-1',
    format_id: 'code',
    projector_version: '1',
    projection_status: 'ready',
    refusal_code: null,
    truncated: false,
    capabilities: {
      read_only: true,
      selection: true,
      outputs_hidden: false,
      symbols: false,
    },
    units: [
      { unit_key: 'code', ordinal: 0, kind: 'code', bytes: 10, line_count: 2 },
    ],
    next_cursor: null,
    ...overrides,
  }
}

function renderSource() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>
        <SourceView
          materialId="m1"
          materialTitle="main.py"
          courseId="3"
        />
      </StudyChatProvider>
    </QueryClientProvider>,
  )
}

describe('SourceView', () => {
  beforeEach(() => {
    getSourceSummary.mockReset()
    getSourceSlice.mockReset()
    apiFetch.mockReset()
  })

  test('shows loading while summary is pending', () => {
    getSourceSummary.mockReturnValue(new Promise(() => undefined))
    renderSource()
    expect(screen.getByTestId('source-state-loading')).toHaveTextContent(
      'Loading source…',
    )
  })

  test('loads bounded slices, shows line numbers and an accessible region summary', async () => {
    getSourceSummary.mockResolvedValue(summary())
    getSourceSlice
      .mockResolvedValueOnce({
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: 'code',
        start_byte: 0,
        end_byte: 6,
        unit_byte_length: 10,
        eof: false,
        text: 'line1\n',
        locator: null,
      })
      .mockResolvedValueOnce({
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
        unit_byte_length: 10,
        eof: true,
        text: 'line2',
        locator: null,
      })
    renderSource()

    const region = await screen.findByRole('region', {
      name: 'Read-only source view',
    })
    expect(region).toHaveAttribute('aria-describedby')
    expect(region).toHaveAttribute('tabindex', '0')
    await waitFor(() =>
      expect(getSourceSlice).toHaveBeenCalledTimes(2),
    )
    expect(getSourceSlice.mock.calls[0]).toEqual([
      'm1',
      'code',
      { start: 0, count: 65536 },
      { signal: expect.any(AbortSignal) },
    ])
    expect(getSourceSlice.mock.calls[1]?.[2]).toEqual({
      start: 6,
      count: 65536,
    })
    expect(screen.getByTestId('code-source-gutter')).toHaveTextContent('1 2')
    expect(screen.getByTestId('code-source-gutter')).toHaveAttribute(
      'aria-hidden',
      'true',
    )
    expect(document.querySelector('[data-source-text]')?.textContent).toBe(
      'line1\nline2',
    )
  })

  test('shows a localized refusal state without requesting slices', async () => {
    getSourceSummary.mockResolvedValue(
      summary({
        projection_status: 'refused',
        refusal_code: 'file_too_large',
        units: [],
      }),
    )
    renderSource()
    expect(await screen.findByTestId('source-state-refused')).toHaveTextContent(
      'This source cannot be shown',
    )
    expect(screen.getByTestId('source-state-refused')).toHaveTextContent(
      'too large',
    )
    expect(getSourceSlice).not.toHaveBeenCalled()
  })

  test('shows large projected refusal and pending states', async () => {
    getSourceSummary.mockResolvedValueOnce(
      summary({
        projection_status: 'refused',
        refusal_code: 'projected_too_large',
        units: [],
      }),
    )
    const first = renderSource()
    expect(await screen.findByTestId('source-state-refused')).toHaveTextContent(
      'This source is too large to show.',
    )
    first.unmount()

    getSourceSummary.mockResolvedValueOnce(
      summary({ projection_status: 'pending', units: [] }),
    )
    renderSource()
    expect(await screen.findByTestId('source-state-pending')).toHaveTextContent(
      'Preparing the source projection…',
    )
  })

  test('handles disabled, hidden 404, offline and retry states', async () => {
    getSourceSummary.mockRejectedValueOnce(
      new ApiError('disabled', 503, null, { code: 'feature_disabled' }),
    )
    const disabled = renderSource()
    expect(await screen.findByTestId('source-state-disabled')).toHaveTextContent(
      'disabled on this server',
    )
    expect(getSourceSlice).not.toHaveBeenCalled()
    disabled.unmount()

    getSourceSummary.mockRejectedValueOnce(
      new ApiError('missing', 404, null, { code: 'material_not_found' }),
    )
    const missing = renderSource()
    expect(await screen.findByTestId('source-state-not-found')).toHaveTextContent(
      'This source is not available.',
    )
    missing.unmount()

    getSourceSummary.mockReset()
    getSourceSummary
      .mockRejectedValueOnce(new ApiError('offline', 0, null, { code: 'network_error' }))
      .mockResolvedValueOnce(summary())
    getSourceSlice.mockResolvedValue({
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: 10,
      unit_byte_length: 10,
      eof: true,
      text: 'line1\nline2',
      locator: null,
    })
    renderSource()
    const error = await screen.findByTestId('source-state-error')
    expect(error).toHaveTextContent('Check your connection')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByRole('region', { name: 'Read-only source view' }),
    ).toBeInTheDocument()
    expect(getSourceSummary).toHaveBeenCalledTimes(2)
  })

  test('notebook and unsupported formats stay honest without slice requests', async () => {
    getSourceSummary.mockResolvedValueOnce(
      summary({
        format_id: 'notebook',
        capabilities: {
          read_only: true,
          selection: true,
          outputs_hidden: true,
          symbols: false,
        },
        units: [],
      }),
    )
    const notebook = renderSource()
    expect(await screen.findByTestId('notebook-source-view')).toHaveTextContent(
      'Outputs are hidden for privacy. Output selection is not available in this preview.',
    )
    expect(screen.getByTestId('notebook-empty')).toHaveTextContent(
      'This notebook has no cells to show.',
    )
    notebook.unmount()

    getSourceSummary.mockResolvedValueOnce(summary({ format_id: 'unknown' }))
    renderSource()
    expect(
      await screen.findByTestId('source-state-unsupported'),
    ).toHaveTextContent('not supported in this viewer')
    expect(getSourceSlice).not.toHaveBeenCalled()
  })

  test('exhausted boundary retries surface a localized non-retryable invalid range error', async () => {
    getSourceSummary.mockResolvedValue(summary())
    getSourceSlice.mockRejectedValue(
      new ApiError('invalid range', 422, null, {
        code: 'invalid_source_range',
      }),
    )
    renderSource()
    const error = await screen.findByTestId('source-state-error')
    expect(error).toHaveTextContent(
      'That selection splits a line break and cannot be saved. Select whole characters.',
    )
    await waitFor(() => expect(getSourceSlice).toHaveBeenCalledTimes(5))
    expect(
      screen.queryByRole('button', { name: 'Retry' }),
    ).not.toBeInTheDocument()
  })

  test('slice revision mismatch shows an error state without retry', async () => {
    getSourceSummary.mockResolvedValue(summary())
    getSourceSlice.mockResolvedValue({
      revision_id: 'rev-2',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: 10,
      unit_byte_length: 10,
      eof: true,
      text: 'line1\nline2',
      locator: null,
    })
    renderSource()
    expect(await screen.findByTestId('source-state-error')).toHaveTextContent(
      'The source could not be loaded.',
    )
    expect(
      screen.queryByRole('button', { name: 'Retry' }),
    ).not.toBeInTheDocument()
  })

  test('malicious source text stays plain text in the viewer and selection DOM with only source slice requests', async () => {
    const malicious =
      '<script>alert(1)</script><img src="https://attacker.example/x.png" onerror="alert(1)"><svg onload=alert(1)></svg><iframe src="javascript:alert(1)"></iframe> javascript:alert(1)'
    const bytes = new TextEncoder().encode(malicious).length
    getSourceSummary.mockResolvedValue(
      summary({
        units: [
          {
            unit_key: 'code',
            ordinal: 0,
            kind: 'code',
            bytes,
            line_count: 1,
          },
        ],
      }),
    )
    getSourceSlice.mockResolvedValue({
      revision_id: 'rev-1',
      revision_key: 'sha-1',
      unit_key: 'code',
      start_byte: 0,
      end_byte: bytes,
      unit_byte_length: bytes,
      eof: true,
      text: malicious,
      locator: null,
    })
    renderSource()
    await screen.findByTestId('code-source-view')
    const code = document.querySelector('[data-source-text]') as HTMLElement
    expect(code.textContent).toBe(malicious)
    expect(document.querySelector('script,img,iframe,svg')).toBeNull()
    expect(apiFetch).not.toHaveBeenCalled()

    const range = document.createRange()
    range.selectNodeContents(code)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    fireEvent.mouseUp(code.closest('[data-selection-surface]')!)
    await screen.findByRole('toolbar')
    expect(document.querySelector('script,img,iframe')).toBeNull()
    expect(code.closest('[data-testid="code-source-view"]')?.querySelector('svg')).toBeNull()
    expect(code.textContent).toBe(malicious)
    expect(getSourceSummary).toHaveBeenCalledTimes(1)
    expect(getSourceSlice).toHaveBeenCalledTimes(1)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  test('OriginalView and MaterialDetailBody lazy-load SourceView', () => {
    const original = readFileSync(
      resolve(process.cwd(), 'src/features/library/OriginalView.tsx'),
      'utf8',
    )
    const body = readFileSync(
      resolve(process.cwd(), 'src/features/library/MaterialDetailBody.tsx'),
      'utf8',
    )
    for (const source of [original, body]) {
      expect(source).toContain("lazy(() =>\n  import('@/features/source/SourceView')")
      expect(source).toMatch(/import\('@\/features\/source\/SourceView'\)/)
      expect(source).not.toMatch(/^import .*features\/source\/SourceView/m)
    }
  })
})
