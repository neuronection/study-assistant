import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useRef } from 'react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { StudyChatProvider } from '@/features/chat/useStudyChat'
import { ApiError } from '@/lib/api'
import { buildSourceMapping } from '@/lib/sourceOffsets'
import { CodeSourceView } from './CodeSourceView'
import { SourceSelectionSurface } from './SourceSelectionSurface'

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

vi.mock('@tanstack/react-router', () => ({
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
}))

function Harness({
  text,
  revisionId = 'rev-1',
  revisionKey = 'sha-1',
  onReloadSource,
}: {
  text: string
  revisionId?: string
  revisionKey?: string
  onReloadSource?: () => void
}) {
  const textRef = useRef<HTMLElement | null>(null)
  const mapping = buildSourceMapping(text)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return (
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>
        <SourceSelectionSurface
          materialId="m1"
          materialTitle="main.py"
          courseId="3"
          revisionId={revisionId}
          revisionKey={revisionKey}
          unitKey="code"
          mapping={mapping}
          formatLabel="Code"
          textRef={textRef}
          onReloadSource={onReloadSource}
        >
          <CodeSourceView text={text} textRef={textRef} />
        </SourceSelectionSurface>
      </StudyChatProvider>
    </QueryClientProvider>
  )
}

function selectOffsets(start: number, end: number) {
  const code = document.querySelector('[data-source-text]') as HTMLElement
  const node = code.firstChild as Text
  const range = document.createRange()
  range.setStart(node, start)
  range.setEnd(node, end)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
  fireEvent.mouseUp(code.closest('[data-selection-surface]')!)
  return code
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
      safe_label: 'main.py:1',
      retention: 'excerpt',
      quote: 'beta',
      quote_bytes: 4,
      revision_key: 'sha-1',
      source_digest: 'digest',
      locator: {
        coordinate_space: 'source',
        format_id: 'code',
        revision_id: 'rev-1',
        revision_key: 'sha-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
        line_start: 1,
        line_end: 2,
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

describe('SourceSelectionSurface', () => {
  beforeEach(() => {
    vi.resetAllMocks()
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

  test('source preview and send payloads contain only source_selection fields and show server quote', async () => {
    render(<Harness text={'alpha beta'} />)
    selectOffsets(6, 10)
    const toolbar = await screen.findByRole('toolbar')
    expect(toolbar).toHaveAccessibleName(/4 selected/)
    fireEvent.click(screen.getByRole('button', { name: 'Ask about this' }))
    const composer = await screen.findByRole('dialog', {
      name: 'Ask about this selection',
    })
    expect(composer).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    const previewBody = previewEvidence.mock.calls[0]?.[0] as {
      input: Record<string, unknown>
    }
    expect(previewBody.input).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'rev-1',
      unit_key: 'code',
      start_byte: 6,
      end_byte: 10,
    })
    expect(previewBody.input).not.toHaveProperty('text')
    expect(previewBody.input).not.toHaveProperty('label')

    expect(await screen.findByTestId('source-preview-evidence')).toHaveTextContent(
      'Server-resolved excerpt',
    )
    expect(screen.getByTestId('source-preview-evidence')).toHaveTextContent(
      'main.py:1',
    )
    expect(screen.getByTestId('source-preview-evidence')).toHaveTextContent(
      'main.py:1@sha-1',
    )
    expect(screen.getByTestId('source-preview-evidence')).toHaveTextContent(
      'beta',
    )

    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    const options = sendChatMessage.mock.calls[0]?.[3] as {
      input: Record<string, unknown>
    }
    expect(options.input).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'rev-1',
      unit_key: 'code',
      start_byte: 6,
      end_byte: 10,
    })
    expect(options.input).not.toHaveProperty('text')
    expect(options.input).not.toHaveProperty('label')
  })

  test('keyboard dialog selects a line range and opens the source action menu with a summary', async () => {
    render(<Harness text={'alpha\nbeta'} />)
    const region = screen.getByRole('region', { name: 'Read-only source view' })
    fireEvent.click(screen.getByRole('button', { name: 'Select with keyboard' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Select source with keyboard',
    })
    expect(dialog).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Start line'), {
      target: { value: '1' },
    })
    fireEvent.change(screen.getByLabelText('End line'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Use selection' }))
    const menu = await screen.findByRole('menu', { name: 'Selection actions' })
    expect(menu).toBeInTheDocument()
    expect(region).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(
      'Selected lines 1 to 1 · 5 bytes · Read-only',
    )
    fireEvent.click(screen.getByRole('menuitem', { name: /Ask about this/ }))
    expect(
      await screen.findByRole('dialog', { name: 'Ask about this selection' }),
    ).toBeInTheDocument()
  })

  test('surfaces mid-CRLF selections as a localized invalid range and offers no actions', async () => {
    render(<Harness text={'ab\r\ncd'} />)
    selectOffsets(3, 6)
    expect(
      await screen.findByText(
        'That selection splits a line break and cannot be saved. Select whole characters.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('toolbar')).not.toBeInTheDocument()
  })

  test('oversized source selections reuse the 65,536-byte cap and never open the composer', async () => {
    render(<Harness text={'x'.repeat(66000)} />)
    const code = document.querySelector('[data-source-text]') as HTMLElement
    const range = document.createRange()
    range.selectNodeContents(code)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    fireEvent.mouseUp(code.closest('[data-selection-surface]')!)
    const ask = await screen.findByRole('button', { name: 'Ask about this' })
    expect(ask).toBeDisabled()
    expect(
      screen.getByText('Selection is too large for saved evidence actions'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  test('malicious source text renders as text nodes only in the selection DOM', () => {
    const malicious =
      '<script>alert(1)</script><img src="https://attacker.example/x.png" onerror="alert(1)"><svg onload=alert(1)></svg><iframe src="javascript:alert(1)"></iframe> javascript:alert(1)'
    render(<Harness text={malicious} />)
    const code = document.querySelector('[data-source-text]') as HTMLElement
    expect(code.textContent).toBe(malicious)
    for (const node of Array.from(code.childNodes)) {
      expect(node.nodeType).toBe(Node.TEXT_NODE)
    }
    expect(document.querySelector('script,img,iframe,svg')).toBeNull()
    expect(listCourses).not.toHaveBeenCalled()
    expect(previewEvidence).not.toHaveBeenCalled()
  })

  test('shows Source changed with reload action when preview returns stale revision', async () => {
    previewEvidence.mockRejectedValueOnce(
      new ApiError('stale', 409, null, { code: 'source_revision_stale' }),
    )
    const onReloadSource = vi.fn()
    render(<Harness text={'alpha beta'} onReloadSource={onReloadSource} />)
    selectOffsets(6, 10)
    await screen.findByRole('toolbar')
    fireEvent.click(screen.getByRole('button', { name: 'Ask about this' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('Source changed')).toBeInTheDocument()
    expect(
      screen.getByText(
        'The source changed since this selection. Reload the current source and select again.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reload current source' }))
    expect(onReloadSource).toHaveBeenCalledTimes(1)
  })
})
