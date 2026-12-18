import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { StudyChatProvider } from '@/features/chat/useStudyChat'
import { useSelectionStore } from '@/features/library/selectionActions'
import type { SourceSummaryOut } from '@/lib/api'
import { NotebookSourceView } from './NotebookSourceView'

expect.extend(matchers)

const getSourceSlice = vi.fn()
const apiFetch = vi.fn()
const listCourses = vi.fn()
const listChatSessions = vi.fn()
const courseTree = vi.fn()
const createChatSession = vi.fn()
const previewEvidence = vi.fn()
const sendChatMessage = vi.fn()
const createEvidence = vi.fn()
const createFlashcard = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getSourceSlice: (...args: unknown[]) => getSourceSlice(...(args as [])),
    apiFetch: (...args: unknown[]) => apiFetch(...(args as [])),
    listCourses: (...args: unknown[]) => listCourses(...args),
    listChatSessions: (...args: unknown[]) => listChatSessions(...args),
    courseTree: (...args: unknown[]) => courseTree(...args),
    createChatSession: (...args: unknown[]) => createChatSession(...args),
    previewEvidence: (...args: unknown[]) => previewEvidence(...args),
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...args),
    createEvidence: (...args: unknown[]) => createEvidence(...args),
    createFlashcard: (...args: unknown[]) => createFlashcard(...args),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@tanstack/react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-router')>()
  return {
    ...actual,
    useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
      select({ location: { pathname: '/' } }),
    useNavigate: () => vi.fn(),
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

function unit(
  ordinal: number,
  kind: 'notebook_code' | 'notebook_markdown' | 'notebook_raw',
  bytes: number,
  lineCount = 1,
) {
  return {
    unit_key: `cell-${String(ordinal).padStart(4, '0')}`,
    ordinal,
    kind,
    unit_kind: kind,
    bytes,
    line_count: lineCount,
  }
}

function notebookSummary(
  units: ReturnType<typeof unit>[],
  overrides: Partial<SourceSummaryOut> = {},
): SourceSummaryOut {
  return {
    material_id: 'm1',
    revision_id: 'rev-1',
    revision_key: 'sha-1',
    format_id: 'notebook',
    projector_version: '1',
    projection_status: 'ready',
    refusal_code: null,
    truncated: false,
    capabilities: {
      read_only: true,
      selection: true,
      outputs_hidden: true,
      symbols: false,
    },
    units,
    next_cursor: null,
    ...overrides,
  }
}

function utf8Length(text: string): number {
  return new TextEncoder().encode(text).length
}

function mockSlices(
  texts: Record<string, string>,
  extras: Record<string, Record<string, unknown>> = {},
) {
  const encoder = new TextEncoder()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  getSourceSlice.mockImplementation(
    async (
      _materialId: string,
      unitKey: string,
      params: { start?: number; count?: number } = {},
    ) => {
      const text = texts[unitKey] ?? ''
      const encoded = encoder.encode(text)
      const start = params.start ?? 0
      const count = params.count ?? 65536
      const end = Math.min(encoded.length, start + count)
      return {
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: unitKey,
        start_byte: start,
        end_byte: end,
        unit_byte_length: encoded.length,
        eof: end >= encoded.length,
        text: decoder.decode(encoded.slice(start, end)),
        locator: null,
        ...(extras[unitKey] ?? {}),
      }
    },
  )
}

function renderNotebook(
  summary: SourceSummaryOut,
  options: { container?: HTMLElement } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  const view = render(
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>
        <NotebookSourceView
          materialId="m1"
          materialTitle="notes.ipynb"
          courseId="3"
          summary={summary}
        />
      </StudyChatProvider>
    </QueryClientProvider>,
    options.container ? { container: options.container } : undefined,
  )
  return { ...view, client }
}

function previewOut(overrides: Record<string, unknown> = {}) {
  return {
    approval_token: 'tok-1',
    expires_at: '2026-12-18T00:00:00Z',
    intent: 'ask',
    mode: 'fresh',
    chat_session_id: 's-1',
    course_id: '3',
    node_id: null,
    question: '',
    retention: 'excerpt',
    evidence: {
      source: 'source_selection',
      safe_label: 'notes.ipynb#cell-0000',
      retention: 'excerpt',
      quote: 'beta',
      quote_bytes: 4,
      revision_key: 'sha-1',
      source_digest: 'digest',
      locator: {
        coordinate_space: 'source',
        format_id: 'notebook',
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: 'cell-0000',
        start_byte: 6,
        end_byte: 10,
        line_start: 1,
        line_end: 1,
        column_start: 6,
        column_end: 10,
      },
    },
    budget: {
      max_text_bytes: 65536,
      prompt_item_max_bytes: 4096,
      prompt_aggregate_max_bytes: 32768,
      prompt_allocated_bytes: 120,
      prompt_omitted: false,
      prompt_omitted_count: 0,
      truncated_selection: false,
      selection_prompt_bytes: 60,
    },
    provider: { available: true, label: 'Local AI', provider_key: 'local' },
    history: {
      mode: 'fresh',
      inherited_turns: 0,
      inherited_evidence_count: 0,
      disclosure_code: 'fresh',
    },
    theory: null,
    ...overrides,
  }
}

describe('NotebookSourceView', () => {
  beforeEach(() => {
    getSourceSlice.mockReset()
    apiFetch.mockReset()
    listCourses.mockReset()
    listChatSessions.mockReset()
    courseTree.mockReset()
    createChatSession.mockReset()
    previewEvidence.mockReset()
    sendChatMessage.mockReset()
    createEvidence.mockReset()
    createFlashcard.mockReset()
    useSelectionStore.getState().clearActive()
    window.getSelection()?.removeAllRanges()
    listCourses.mockResolvedValue([{ id: '3', title: 'Calculus' }])
    listChatSessions.mockResolvedValue([])
    courseTree.mockResolvedValue([
      { id: 'root', title: 'Calculus', is_root: true, children: [] },
    ])
    createChatSession.mockResolvedValue({
      id: 's-1',
      public_id: 'uuid-1',
      course_id: '3',
      node_id: null,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(previewOut())
    sendChatMessage.mockResolvedValue({
      user_message: { id: 'u1', role: 'user', markdown: '', citations: [] },
      job_id: 'j1',
    })
  })

  test('renders plain cell source, ordinal keys, type labels, exact outputs-hidden copy and empty-cell state', async () => {
    const code = 'print("alpha")\r\nvalue = "😀"\r\n'
    const markdown = '## Synthetic heading\nBody text'
    const summary = notebookSummary([
      unit(0, 'notebook_code', utf8Length(code), 3),
      unit(2, 'notebook_markdown', utf8Length(markdown), 2),
      unit(1, 'notebook_code', 0, 1),
    ])
    mockSlices({ 'cell-0000': code, 'cell-0002': markdown })
    renderNotebook(summary)

    expect(screen.getByTestId('outputs-hidden-disclosure')).toHaveTextContent(
      'Outputs are hidden for privacy. Output selection is not available in this preview.',
    )
    expect(screen.getByTestId('notebook-live-region')).toHaveTextContent(
      'Outputs are hidden for privacy. Output selection is not available in this preview.',
    )
    expect(await screen.findByTestId('code-source-view')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getAllByTestId('code-source-view')).toHaveLength(2),
    )
    expect(screen.getByText('cell-0000 · Code')).toBeInTheDocument()
    expect(screen.getByText('cell-0001 · Code')).toBeInTheDocument()
    expect(screen.getByText('cell-0002 · Markdown')).toBeInTheDocument()
    expect(screen.getByTestId('notebook-cell-type-cell-0000')).toHaveTextContent('Code')
    expect(screen.getByTestId('notebook-cell-type-cell-0002')).toHaveTextContent('Markdown')
    expect(
      screen.getByTestId('notebook-cell-empty-cell-0001'),
    ).toHaveTextContent('This cell is empty and cannot be selected.')
    expect(
      screen.getByTestId('notebook-cell-cell-0001').querySelector(
        '[data-selection-surface]',
      ),
    ).toBeNull()
    expect(getSourceSlice.mock.calls.map((call) => call[1])).not.toContain(
      'cell-0001',
    )
    const codeText = screen
      .getByTestId('notebook-cell-cell-0000')
      .querySelector('[data-source-text]')
    expect(codeText?.textContent).toBe(code)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  test('keeps hostile source text and forbidden payload fields out of the DOM, attributes and ARIA', async () => {
    const hostile =
      '<script>window.__x=1</script><img src="https://attacker.example/x.png" onerror="alert(1)"><svg onload=alert(1)></svg><iframe src="javascript:alert(1)"></iframe>'
    const forbidden = {
      outputs: [{ output_type: 'stream', text: 'SYNTHETIC_OUTPUT_MARKER' }],
      attachments: { 'a.txt': 'SYNTHETIC_ATTACHMENT_MARKER' },
      metadata: { path: '/tmp/SYNTHETIC_PATH_MARKER' },
      execution_count: 987654321,
      preserved_id: 'SYNTHETIC_PRESERVED_ID',
    }
    const summaryWithForbidden = notebookSummary([
      {
        ...unit(0, 'notebook_raw', utf8Length(hostile), 1),
        ...forbidden,
      } as ReturnType<typeof unit>,
    ])
    mockSlices({ 'cell-0000': hostile }, { 'cell-0000': forbidden })
    const { container } = renderNotebook(summaryWithForbidden)
    const cell = await screen.findByTestId('notebook-cell-cell-0000')
    await waitFor(() =>
      expect(cell.querySelector('[data-source-text]')?.textContent).toBe(hostile),
    )
    expect(cell.querySelector('script,img,svg,iframe,object')).toBeNull()
    for (const marker of [
      'SYNTHETIC_OUTPUT_MARKER',
      'SYNTHETIC_ATTACHMENT_MARKER',
      'SYNTHETIC_PATH_MARKER',
      'SYNTHETIC_PRESERVED_ID',
      '987654321',
    ]) {
      expect(container.textContent).not.toContain(marker)
      expect(container.innerHTML).not.toContain(marker)
    }
    expect(screen.getByTestId('notebook-live-region').textContent).not.toContain(
      'SYNTHETIC_OUTPUT_MARKER',
    )
    expect(apiFetch).not.toHaveBeenCalled()
  })

  test('mounts the outputs-hidden live region empty and announces it after mount', async () => {
    const container = document.createElement('div')
    document.body.appendChild(container)
    const mutations: MutationRecord[] = []
    const observer = new MutationObserver((records) => {
      mutations.push(...records)
    })
    observer.observe(container, {
      childList: true,
      subtree: true,
      characterData: true,
    })
    const text = 'alpha'
    const summary = notebookSummary([
      unit(0, 'notebook_code', utf8Length(text), 1),
    ])
    mockSlices({ 'cell-0000': text })
    const view = renderNotebook(summary, { container })
    await waitFor(() =>
      expect(screen.getByTestId('notebook-live-region')).toHaveTextContent(
        'Outputs are hidden for privacy. Output selection is not available in this preview.',
      ),
    )
    observer.disconnect()
    const arrivedByUpdate = mutations.some((record) =>
      Array.from(record.addedNodes).some(
        (node) =>
          node.nodeType === Node.TEXT_NODE &&
          node.textContent?.includes(
            'Outputs are hidden for privacy. Output selection is not available in this preview.',
          ),
      ),
    )
    expect(arrivedByUpdate).toBe(true)
    view.unmount()
    container.remove()
  })

  test('keeps selections to one cell, rejects cross-cell selections with a localized notice and uses the cell unit key in preview and send payloads', async () => {
    const text = 'alpha beta\ngamma'
    const summary = notebookSummary([
      unit(0, 'notebook_code', utf8Length(text), 2),
      unit(1, 'notebook_code', utf8Length('delta'), 1),
    ])
    mockSlices({ 'cell-0000': text, 'cell-0001': 'delta' })
    renderNotebook(summary)
    await waitFor(() =>
      expect(screen.getAllByTestId('code-source-view')).toHaveLength(2),
    )

    const cell0 = screen.getByTestId('notebook-cell-cell-0000')
    const cell1 = screen.getByTestId('notebook-cell-cell-0001')
    const text0 = cell0.querySelector('[data-source-text]')?.firstChild as Text
    const text1 = cell1.querySelector('[data-source-text]')?.firstChild as Text
    const range = document.createRange()
    range.setStart(text0, 0)
    range.setEnd(text1, 3)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    act(() => {
      document.dispatchEvent(new Event('selectionchange'))
    })
    expect(
      await screen.findByTestId('notebook-cross-cell-notice'),
    ).toHaveTextContent(
      'Select text within a single notebook cell. Cross-cell selections cannot be saved.',
    )
    expect(screen.queryByRole('toolbar')).not.toBeInTheDocument()
    selection?.removeAllRanges()
    act(() => {
      document.dispatchEvent(new Event('selectionchange'))
    })
    await waitFor(() =>
      expect(screen.queryByTestId('notebook-cross-cell-notice')).not.toBeInTheDocument(),
    )

    fireEvent.click(
      screen.getByRole('button', {
        name: 'Select cell cell-0000 with keyboard',
      }),
    )
    const dialog = await screen.findByRole('dialog', {
      name: 'Select source with keyboard',
    })
    expect(dialog).toHaveAccessibleDescription(
      /Notebook · cell-0000 · 2 lines · Read-only/,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Unique substring' }))
    fireEvent.change(screen.getByLabelText('Text to select'), {
      target: { value: 'beta' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Use selection' }))
    expect(
      await screen.findByRole('menu', { name: 'Selection actions' }),
    ).toBeInTheDocument()
    expect(screen.getByTestId('notebook-live-region')).toHaveTextContent(
      'Selected cell cell-0000 · 4 bytes · Read-only',
    )
    expect(
      useSelectionStore.getState().active?.source.source,
    ).toMatchObject({
      materialId: 'm1',
      revisionId: 'rev-1',
      revisionKey: 'sha-1',
      unitKey: 'cell-0000',
      startByte: 6,
      endByte: 10,
    })

    fireEvent.click(screen.getByRole('menuitem', { name: /Ask about this/ }))
    const composer = await screen.findByRole('dialog', {
      name: 'Ask about this selection',
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Preview' }),
    )
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    const previewInput = previewEvidence.mock.calls[0]?.[0] as {
      input: Record<string, unknown>
    }
    expect(previewInput.input).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'rev-1',
      unit_key: 'cell-0000',
      start_byte: 6,
      end_byte: 10,
    })
    expect(previewInput.input).not.toHaveProperty('text')
    expect(previewInput.input).not.toHaveProperty('label')
    expect(await screen.findByTestId('source-preview-evidence')).toHaveTextContent(
      'notes.ipynb#cell-0000',
    )
    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    const sendOptions = sendChatMessage.mock.calls[0]?.[3] as {
      input: Record<string, unknown>
    }
    expect(sendOptions.input).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'rev-1',
      unit_key: 'cell-0000',
      start_byte: 6,
      end_byte: 10,
    })
    await expect(composer).toBeTruthy()
  })

  test('bounds concurrent cell slice fetches while loading a many-cell notebook', async () => {
    const cellCount = 8
    const texts: Record<string, string> = {}
    const units = Array.from({ length: cellCount }, (_, index) => {
      const text = `cell body ${index}`
      texts[`cell-${String(index).padStart(4, '0')}`] = text
      return unit(index, 'notebook_code', utf8Length(text), 1)
    })
    const pending = new Map<string, () => void>()
    let resolved = 0
    let maxConcurrentUnresolved = 0
    getSourceSlice.mockImplementation(
      (_materialId: string, unitKey: string) => {
        const text = texts[unitKey] ?? ''
        const bytes = utf8Length(text)
        maxConcurrentUnresolved = Math.max(
          maxConcurrentUnresolved,
          getSourceSlice.mock.calls.length - resolved,
        )
        return new Promise((resolveSlice) => {
          pending.set(unitKey, () => {
            resolved += 1
            resolveSlice({
              revision_id: 'rev-1',
              revision_key: 'sha-1',
              unit_key: unitKey,
              start_byte: 0,
              end_byte: bytes,
              unit_byte_length: bytes,
              eof: true,
              text,
              locator: null,
            })
          })
        })
      },
    )
    renderNotebook(notebookSummary(units))
    await waitFor(() => expect(getSourceSlice).toHaveBeenCalledTimes(4))
    expect(getSourceSlice.mock.calls.length - resolved).toBe(4)
    for (const key of Object.keys(texts)) {
      await waitFor(() => expect(pending.has(key)).toBe(true))
      const finish = pending.get(key)
      pending.delete(key)
      await act(async () => {
        finish?.()
      })
    }
    await waitFor(() =>
      expect(screen.getAllByTestId('code-source-view')).toHaveLength(cellCount),
    )
    expect(getSourceSlice).toHaveBeenCalledTimes(cellCount)
    expect(maxConcurrentUnresolved).toBeLessThanOrEqual(4)
    expect(getSourceSlice.mock.calls.length).toBe(cellCount)
  })

  test('retry stays within the four-slice concurrency cap while other cells are in flight', async () => {
    const cellCount = 5
    const texts: Record<string, string> = {}
    const units = Array.from({ length: cellCount }, (_, index) => {
      const text = `retry body ${index}`
      texts[`cell-${String(index).padStart(4, '0')}`] = text
      return unit(index, 'notebook_code', utf8Length(text), 1)
    })
    const pendingResolvers = new Map<string, Array<() => void>>()
    let inFlight = 0
    let maxInFlight = 0
    let failedOnce = false
    getSourceSlice.mockImplementation(
      (_materialId: string, unitKey: string) => {
        const text = texts[unitKey] ?? ''
        const bytes = utf8Length(text)
        if (unitKey === 'cell-0003' && !failedOnce) {
          failedOnce = true
          return Promise.reject(new Error('synthetic slice failure'))
        }
        inFlight += 1
        maxInFlight = Math.max(maxInFlight, inFlight)
        return new Promise((resolveSlice) => {
          const list = pendingResolvers.get(unitKey) ?? []
          list.push(() => {
            inFlight -= 1
            resolveSlice({
              revision_id: 'rev-1',
              revision_key: 'sha-1',
              unit_key: unitKey,
              start_byte: 0,
              end_byte: bytes,
              unit_byte_length: bytes,
              eof: true,
              text,
              locator: null,
            })
          })
          pendingResolvers.set(unitKey, list)
        })
      },
    )
    renderNotebook(notebookSummary(units))
    const failedCell = await screen.findByTestId(
      'notebook-cell-error-cell-0003',
    )
    expect(failedCell).toHaveTextContent(
      'The source could not be loaded. Check your connection and try again.',
    )
    await waitFor(() => expect(getSourceSlice).toHaveBeenCalledTimes(5))
    expect(inFlight).toBe(4)
    expect(maxInFlight).toBe(4)

    fireEvent.click(
      failedCell.querySelector('button') as HTMLButtonElement,
    )
    await act(async () => {
      await Promise.resolve()
    })
    expect(getSourceSlice).toHaveBeenCalledTimes(5)
    expect(inFlight).toBe(4)
    expect(maxInFlight).toBe(4)

    const totalToResolve = cellCount
    for (let resolvedCount = 0; resolvedCount < totalToResolve; resolvedCount += 1) {
      await waitFor(() => {
        expect(
          Array.from(pendingResolvers.values()).some(
            (resolvers) => resolvers.length > 0,
          ),
        ).toBe(true)
      })
      const entry = Array.from(pendingResolvers.entries()).find(
        ([, resolvers]) => resolvers.length > 0,
      )
      const resolver = entry?.[1].shift()
      await act(async () => {
        resolver?.()
      })
    }
    await waitFor(() =>
      expect(screen.getAllByTestId('code-source-view')).toHaveLength(cellCount),
    )
    expect(failedOnce).toBe(true)
    expect(maxInFlight).toBe(4)
    expect(getSourceSlice).toHaveBeenCalledTimes(6)
  })

  test('shows the localized empty-notebook state without slice requests', async () => {
    renderNotebook(notebookSummary([]))
    expect(await screen.findByTestId('notebook-empty')).toHaveTextContent(
      'This notebook has no cells to show.',
    )
    expect(screen.getByTestId('outputs-hidden-disclosure')).toBeInTheDocument()
    expect(getSourceSlice).not.toHaveBeenCalled()
  })

  test('surfaces a cell slice error with retry and no active content', async () => {
    const summary = notebookSummary([
      unit(0, 'notebook_code', utf8Length('alpha'), 1),
    ])
    getSourceSlice.mockRejectedValueOnce(new Error('network down'))
    renderNotebook(summary)
    const error = await screen.findByTestId('notebook-cell-error-cell-0000')
    expect(error).toHaveTextContent(
      'The source could not be loaded. Check your connection and try again.',
    )
    mockSlices({ 'cell-0000': 'alpha' })
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('code-source-view')).toBeInTheDocument()
  })

  test('has no axe violations', async () => {
    const text = 'alpha\nbeta'
    const summary = notebookSummary([
      unit(0, 'notebook_code', utf8Length(text), 2),
      unit(1, 'notebook_markdown', 0, 1),
    ])
    mockSlices({ 'cell-0000': text })
    const { container } = renderNotebook(summary)
    await waitFor(() =>
      expect(screen.getAllByTestId('code-source-view')).toHaveLength(1),
    )
    const results = await axe(container)
    const assertion = expect(results) as unknown as {
      toHaveNoViolations: () => void
    }
    assertion.toHaveNoViolations()
  })
})
