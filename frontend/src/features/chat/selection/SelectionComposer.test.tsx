import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { SelectionComposer } from './SelectionComposer'
import type { SelectionComposerSource } from './useSelectionComposer'
import {
  PROFILE_CHANGED_EVENT,
  SELECTION_RETRY_TTL_MS,
  StudyChatProvider,
  useStudyChatContext,
} from '@/features/chat/useStudyChat'
import { ApiError, listCourses } from '@/lib/api'
import { useChatStore } from '@/lib/chat-store'

const createChatSession = vi.fn()
const listChatSessions = vi.fn()
const courseTree = vi.fn()
const previewEvidence = vi.fn()
const sendChatMessage = vi.fn()
const createEvidence = vi.fn()
const createFlashcard = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () =>
      Promise.resolve([
        { id: '3', title: 'Calculus' },
        { id: '4', title: 'Algebra' },
      ]),
    listChatSessions: () => listChatSessions(),
    createChatSession: (...args: unknown[]) => createChatSession(...(args as [])),
    courseTree: (id: string) => courseTree(id),
    previewEvidence: (...args: unknown[]) => previewEvidence(...(args as [])),
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...(args as [])),
    createEvidence: (body: unknown) => createEvidence(body),
    createFlashcard: (body: unknown) => createFlashcard(body),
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
    search,
    className,
  }: {
    children: React.ReactNode
    to: string
    search?: Record<string, string>
    className?: string
  }) => {
    const query = search ? `?${new URLSearchParams(search).toString()}` : ''
    return (
      <a href={`${to}${query}`} className={className}>
        {children}
      </a>
    )
  },
}))

void listCourses

const SOURCE: SelectionComposerSource = {
  materialId: '7',
  title: 'Notes on limits',
  courseId: '3',
  nodeId: null,
  extractionVersion: 2,
}

function previewOut(overrides: Record<string, unknown> = {}) {
  return {
    approval_token: 'tok-secret',
    expires_at: '2026-12-17T12:00:00Z',
    intent: 'ask',
    mode: 'fresh',
    chat_session_id: 's-new',
    course_id: '3',
    node_id: null,
    question: '',
    retention: 'excerpt',
    evidence: {
      source: 'text',
      safe_label: 'Notes on limits',
      retention: 'excerpt',
      quote: 'alpha beta',
      quote_bytes: 10,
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

function theoryPreview(overrides: Record<string, unknown> = {}) {
  return previewOut({
    intent: 'theory',
    approval_token: 'tok-theory',
    theory: {
      retrieval_status: 'ok',
      degraded_reason: null,
      excluded_count: 0,
      omitted_due_to_budget: 0,
      passages: [
        {
          handle: 'p1',
          chunk_id: 'chunk-1',
          material_id: 'm1',
          title: 'Limits chapter',
          safe_label: 'Limits chapter',
          locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
          excerpt: 'A limit describes behavior near a point.',
          truncated: false,
          verification_state: 'exact',
          linked_nodes: [{ id: 'n1', title: 'Limits' }],
          linked_concepts: [],
        },
        {
          handle: 'p2',
          chunk_id: 'chunk-2',
          material_id: 'm1',
          title: 'Continuity chapter',
          safe_label: 'Continuity chapter',
          locator: { coordinate_space: 'chunk', chunk_id: 'chunk-2' },
          excerpt: 'Continuity means no jump at a point.',
          truncated: false,
          verification_state: 'exact',
          linked_nodes: [],
          linked_concepts: [],
        },
      ],
      ...(overrides.theory as Record<string, unknown> | undefined),
    },
  })
}

function ChatProbe() {
  const chat = useStudyChatContext()
  return (
    <div data-testid="chat-probe">
      records:{chat.pendingSelectionSends.length};notices:
      {chat.selectionNotices.length};session:{chat.sessionId ?? 'none'}
    </div>
  )
}

function renderComposer(
  overrides: Partial<Parameters<typeof SelectionComposer>[0]> = {},
  probe?: React.ReactNode,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onClose = vi.fn()
  const view = render(
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>
        <SelectionComposer
          open
          selectionText="alpha beta"
          source={SOURCE}
          initialIntent="ask"
          onClose={onClose}
          {...overrides}
        />
        {probe}
      </StudyChatProvider>
    </QueryClientProvider>,
  )
  return { ...view, client, onClose }
}

const tree = [
  {
    id: 'root',
    title: 'Calculus',
    is_root: true,
    children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
  },
]

describe('SelectionComposer', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: null,
      title: 'Selection chat',
    })
    listChatSessions.mockResolvedValue([])
    courseTree.mockResolvedValue(tree)
    previewEvidence.mockResolvedValue(previewOut())
    sendChatMessage.mockResolvedValue({
      user_message: { id: 'u1', role: 'user', markdown: '', citations: [] },
      job_id: 'job-1',
    })
    useChatStore.setState({
      open: false,
      session: null,
      pendingSend: null,
      pendingTurns: {},
      viewerAsks: {},
      selectionAsks: {},
      width: 384,
    })
    sessionStorage.clear()
    localStorage.clear()
  })

  test('previews a fresh lazy session, reuses it on re-preview, and sends with server safe_label + approved token', async () => {
    previewEvidence.mockResolvedValue(
      previewOut({
        question: 'why does it converge?',
        evidence: {
          ...previewOut().evidence,
          safe_label: 'Server Safe Label',
        },
      }),
    )
    const { onClose } = renderComposer()
    const dialog = screen.getByRole('dialog', { name: 'Ask about this selection' })
    expect(within(dialog).getByText('Selected excerpt')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: 'why does it converge?' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    const [body] = previewEvidence.mock.calls[0] as [Record<string, unknown>]
    expect(body).toMatchObject({
      chat_session_id: 's-new',
      mode: 'fresh',
      intent: 'ask',
      input: { kind: 'text', text: 'alpha beta', label: 'Notes on limits' },
      retention: 'excerpt',
      question: 'why does it converge?',
    })
    expect(createChatSession).toHaveBeenCalledWith('3', null, 'Selection chat')
    expect(createChatSession.mock.calls[0][2]).not.toContain('alpha beta')
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(createChatSession).toHaveBeenCalledTimes(1)

    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    const [sessionId, content, attachments, options] = sendChatMessage.mock
      .calls[0] as [string, string, unknown, Record<string, unknown>]
    expect(sessionId).toBe('s-new')
    expect(content).toBe('why does it converge?')
    expect(attachments).toBeUndefined()
    expect(options).toMatchObject({
      mode: 'fresh',
      intent: 'ask',
      input: { kind: 'text', text: 'alpha beta', label: 'Server Safe Label' },
      retention: 'excerpt',
      approval_token: 'tok-secret',
    })
    expect(String(options.client_operation_id)).toMatch(/^sel-/)
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(true))
  })

  test('bound edits clear the preview/approval and require a new preview; target change requires a new session', async () => {
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )

    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: 'changed' },
    })
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    const firstOp = (
      screen.getByRole('button', { name: 'Approve & send' }) as HTMLButtonElement
    ).disabled
    expect(firstOp).toBe(false)

    fireEvent.change(screen.getByLabelText('Target topic'), {
      target: { value: 'n1' },
    })
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    createChatSession.mockResolvedValueOnce({
      id: 's-node',
      public_id: 'uuid-node',
      course_id: '3',
      node_id: 'n1',
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValueOnce(
      previewOut({ chat_session_id: 's-node', node_id: 'n1' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(2))
    expect(createChatSession.mock.calls[1][1]).toBe('n1')
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(3))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
  })

  test('continue chat is disabled with explanation on course mismatch, enabled when target matches', async () => {
    useChatStore.setState({ session: { id: '4', publicId: 'uuid-4' } })
    listChatSessions.mockResolvedValue([
      {
        id: '4',
        public_id: 'uuid-4',
        course_id: 'other',
        node_id: null,
        title: 'Old chat',
      },
    ])
    const { unmount } = renderComposer()
    const continueButton = await screen.findByRole('button', {
      name: 'Continue chat',
    })
    await waitFor(() => expect(continueButton).toBeDisabled())
    expect(screen.getByText('The active chat is in another course.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open chat' })).toBeInTheDocument()
    unmount()

    listChatSessions.mockResolvedValue([
      {
        id: '4',
        public_id: 'uuid-4',
        course_id: '3',
        node_id: null,
        title: 'Matching chat',
      },
    ])
    renderComposer()
    const matchingContinue = await screen.findByRole('button', {
      name: 'Continue chat',
    })
    await waitFor(() => expect(matchingContinue).toBeEnabled())
    fireEvent.click(matchingContinue)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalled())
    expect(previewEvidence.mock.calls[0][0]).toMatchObject({
      chat_session_id: '4',
      mode: 'continue',
    })
    expect(createChatSession).not.toHaveBeenCalled()
  })

  test('Find theory shows passages, excludes/removes with fresh preview, restores, and handles empty/unavailable', async () => {
    previewEvidence
      .mockResolvedValueOnce(theoryPreview())
      .mockResolvedValueOnce(
        theoryPreview({
          approval_token: 'tok-theory-2',
          theory: {
            retrieval_status: 'ok',
            degraded_reason: null,
            excluded_count: 1,
            omitted_due_to_budget: 0,
            passages: [
              {
                handle: 'p1',
                chunk_id: 'chunk-2',
                material_id: 'm1',
                title: 'Continuity chapter',
                safe_label: 'Continuity chapter',
                locator: null,
                excerpt: 'Continuity means no jump at a point.',
                truncated: false,
                verification_state: 'exact',
                linked_nodes: [],
                linked_concepts: [],
              },
            ],
          },
        }),
      )
      .mockResolvedValueOnce(theoryPreview())
    renderComposer({ initialIntent: 'theory' })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('Using these 2 course passages'),
    ).toBeInTheDocument()
    expect(screen.getByText('Limits chapter')).toBeInTheDocument()
    expect(screen.getByText('A limit describes behavior near a point.')).toBeInTheDocument()
    expect(screen.getByText('No linked concept')).toBeInTheDocument()

    const removeButtons = screen.getAllByRole('button', {
      name: /Remove passage p\d/,
    })
    fireEvent.click(removeButtons[0])
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(previewEvidence.mock.calls[1][0]).toMatchObject({
      intent: 'theory',
      exclude_chunk_ids: ['chunk-1'],
    })
    expect(await screen.findByText('1 passage(s) excluded.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Restore removed passages' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(3))
    expect(previewEvidence.mock.calls[2][0]).not.toHaveProperty('exclude_chunk_ids')

    previewEvidence.mockResolvedValueOnce(
      theoryPreview({
        approval_token: null,
        theory: {
          retrieval_status: 'empty',
          degraded_reason: null,
          excluded_count: 0,
          omitted_due_to_budget: 0,
          passages: [],
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    expect(
      await screen.findByText('No course passages matched this selection.'),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Ask without theory' }),
    ).toBeInTheDocument()
  })

  test('theory displays omission/degraded/unavailable notices and never auto-retries', async () => {
    previewEvidence.mockResolvedValue(
      theoryPreview({
        approval_token: null,
        theory: {
          retrieval_status: 'unavailable',
          degraded_reason: 'keyword_index_unavailable',
          excluded_count: 0,
          omitted_due_to_budget: 2,
          passages: [],
        },
      }),
    )
    const onManualQuote = vi.fn()
    const onManualCard = vi.fn()
    renderComposer({ initialIntent: 'theory', onManualQuote, onManualCard })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('Course passage retrieval is unavailable right now.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'Keyword search is unavailable; results may be incomplete.',
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('2 passage(s) were omitted to fit the prompt budget.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(
      screen.getByRole('button', { name: 'Ask without theory' }),
    ).toBeInTheDocument()
    expect(onManualQuote).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Quote into note' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make card' })).toBeInTheDocument()
    expect(previewEvidence).toHaveBeenCalledTimes(1)
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('provider unavailable and feature disabled offer manual fallbacks without sending', async () => {
    previewEvidence.mockResolvedValueOnce(
      previewOut({
        approval_token: null,
        provider: { available: false, reason_code: 'provider_not_configured' },
      }),
    )
    const onManualQuote = vi.fn()
    const onManualCard = vi.fn()
    renderComposer({ onManualQuote, onManualCard })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('The AI provider is not available right now.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Quote into note' }))
    expect(onManualQuote).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Make card' }))
    expect(onManualCard).toHaveBeenCalled()
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('feature_disabled disables inference controls and offers manual paths', async () => {
    previewEvidence.mockRejectedValue(
      new ApiError('x', 503, null, {
        code: 'feature_disabled',
        requestId: 'req-55',
      }),
    )
    const onManualQuote = vi.fn()
    const onManualCard = vi.fn()
    renderComposer({ onManualQuote, onManualCard })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('This feature is disabled on this server.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Quote into note' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make card' })).toBeInTheDocument()
    expect(screen.getByLabelText('Question (optional)')).toBeDisabled()
  })

  test('429 preview error keeps inputs, shows retry hint and does not auto-retry', async () => {
    previewEvidence.mockRejectedValue(
      new ApiError('x', 429, null, {
        code: 'preview_rate_limited',
        retryAfterSeconds: 12,
      }),
    )
    renderComposer()
    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: 'kept question' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('Preview limit reached. Wait a moment and preview again.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Try again in 12 seconds.')).toBeInTheDocument()
    expect(screen.getByLabelText('Question (optional)')).toHaveValue('kept question')
    expect(previewEvidence).toHaveBeenCalledTimes(1)
  })

  test('ambiguous send offers Retry/Abandon and retries the exact payload and operation id', async () => {
    sendChatMessage
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce({
        user_message: { id: 'u1', role: 'user', markdown: '', citations: [] },
        job_id: 'job-1',
      })
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    expect(
      await screen.findByText(/Network error — the outcome is unknown/),
    ).toBeInTheDocument()
    expect(sendChatMessage).toHaveBeenCalledTimes(1)
    expect(
      screen.getByRole('link', { name: /Open chat and check transcript/ }),
    ).toBeInTheDocument()
    const firstOptions = sendChatMessage.mock.calls[0][3] as Record<string, unknown>

    fireEvent.click(screen.getByRole('button', { name: 'Retry send' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(2))
    const secondOptions = sendChatMessage.mock.calls[1][3] as Record<string, unknown>
    expect(secondOptions).toEqual(firstOptions)
    expect(secondOptions.approval_token).toBe('tok-secret')
  })

  test('429 send keeps the token with a retry-after hint', async () => {
    sendChatMessage.mockRejectedValue(
      new ApiError('x', 429, null, { retryAfterSeconds: 7 }),
    )
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    expect(
      await screen.findByText('Too many requests right now. Wait a moment and retry.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Try again in 7 seconds.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry send' })).toBeInTheDocument()
  })

  test('definitive error clears approval and requires a new explicit preview', async () => {
    sendChatMessage.mockRejectedValueOnce(
      new ApiError('x', 409, null, { code: 'approval_stale', requestId: 'req-9' }),
    )
    previewEvidence
      .mockResolvedValueOnce(previewOut())
      .mockResolvedValueOnce(previewOut({ approval_token: 'tok-2' }))
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    expect(
      await screen.findByText('Something changed since the preview. Preview again.'),
    ).toBeInTheDocument()
    expect(screen.getByText('req-9')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
  })

  test('editing while retryable abandons the existing retry record with a warning', async () => {
    sendChatMessage.mockRejectedValueOnce(new TypeError('offline'))
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await screen.findByRole('button', { name: 'Retry send' })
    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: 'edited' },
    })
    expect(
      await screen.findByText(/You changed the turn/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument()
  })

  test('late preview responses after abort or newer preview are ignored', async () => {
    const box: { resolve?: (value: unknown) => void } = {}
    const firstPromise = new Promise((resolve) => {
      box.resolve = resolve
    })
    previewEvidence
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce(previewOut({ approval_token: 'tok-late' }))
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: 'new question' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    box.resolve?.(previewOut({ approval_token: 'tok-stale' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled())
    expect(screen.queryByText(/not valid/)).not.toBeInTheDocument()
    expect(screen.getByText('Provider: Local AI')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve & send' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalled())
    expect(
      (sendChatMessage.mock.calls[0][3] as Record<string, unknown>).approval_token,
    ).toBe('tok-late')
  })

  test('root/unassigned previews before tree resolves and re-preview reuses session', async () => {
    const rootNodeId = 'root-uuid'
    let resolveTree: ((value: unknown) => void) | undefined
    const treePromise = new Promise((resolve) => {
      resolveTree = resolve
    })
    courseTree.mockReturnValue(treePromise)
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-new',
        course_id: '3',
        node_id: rootNodeId,
      }),
    )
    const { client } = renderComposer()
    const previewButton = await screen.findByRole('button', { name: 'Preview' })
    await waitFor(() => expect(previewButton).toBeEnabled())
    expect(client.getQueryState(['tree', '3'])?.status).toBe('pending')
    fireEvent.click(previewButton)
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(createChatSession).toHaveBeenCalledWith('3', null, 'Selection chat')
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    expect(
      screen.queryByText('Some input was not valid. Check the fields and try again.'),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(createChatSession).toHaveBeenCalledTimes(1)
    expect(previewEvidence.mock.calls[1][0]).toMatchObject({
      chat_session_id: 's-new',
      mode: 'fresh',
    })
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()

    act(() => {
      resolveTree?.([
        {
          id: rootNodeId,
          title: 'Calculus',
          is_root: true,
          children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
        },
      ])
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Approve & send' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    expect(sendChatMessage.mock.calls[0][0]).toBe('s-new')
  })

  test('root/unassigned fresh session echoes canonical root node_id and sends', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([
      {
        id: rootNodeId,
        title: 'Calculus',
        is_root: true,
        children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
      },
    ])
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-new',
        course_id: '3',
        node_id: rootNodeId,
      }),
    )
    const { client } = renderComposer()
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(createChatSession).toHaveBeenCalledWith('3', null, 'Selection chat')
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    expect(
      screen.queryByText('Some input was not valid. Check the fields and try again.'),
    ).not.toBeInTheDocument()
    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    expect(sendChatMessage.mock.calls[0][0]).toBe('s-new')
  })

  test('root/unassigned send stays disabled on an empty course tree', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([])
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-new',
        course_id: '3',
        node_id: rootNodeId,
      }),
    )
    const { client } = renderComposer()
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    expect(
      screen.queryByText('Some input was not valid. Check the fields and try again.'),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
  })

  test('explicit root node id normalizes to null and previews', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([
      {
        id: rootNodeId,
        title: 'Calculus',
        is_root: true,
        children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
      },
    ])
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-new',
        course_id: '3',
        node_id: rootNodeId,
      }),
    )
    const { client } = renderComposer({
      source: { ...SOURCE, nodeId: rootNodeId },
    })
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    await waitFor(() =>
      expect(screen.getByLabelText('Target topic')).toHaveValue(''),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(1))
    expect(createChatSession).toHaveBeenCalledWith('3', null, 'Selection chat')
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    expect(
      screen.queryByText('Some input was not valid. Check the fields and try again.'),
    ).not.toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
  })

  test('explicit root node id normalization during in-flight preview does not stick previewing', async () => {
    const rootNodeId = 'root-uuid'
    let resolveTree: ((value: unknown) => void) | undefined
    const treePromise = new Promise((resolve) => {
      resolveTree = resolve
    })
    courseTree.mockReturnValue(treePromise)
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    let resolvePreview: ((value: unknown) => void) | undefined
    previewEvidence.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolvePreview = resolve
        }),
    )
    renderComposer({ source: { ...SOURCE, nodeId: rootNodeId } })
    const dialog = screen.getByRole('dialog', { name: 'Ask about this selection' })
    const previewButton = screen.getByRole('button', { name: 'Preview' })
    await waitFor(() => expect(previewButton).toBeEnabled())
    fireEvent.click(previewButton)
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(createChatSession).toHaveBeenCalledWith(
      '3',
      rootNodeId,
      'Selection chat',
    )
    expect(dialog).toHaveAttribute('aria-busy', 'true')

    act(() => {
      resolveTree?.([
        {
          id: rootNodeId,
          title: 'Calculus',
          is_root: true,
          children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
        },
      ])
    })
    await waitFor(() =>
      expect(screen.getByLabelText('Target topic')).toHaveValue(''),
    )
    expect(dialog).toHaveAttribute('aria-busy', 'true')

    act(() => {
      resolvePreview?.(
        previewOut({
          chat_session_id: 's-new',
          course_id: '3',
          node_id: rootNodeId,
        }),
      )
    })
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    await waitFor(() => expect(dialog).toHaveAttribute('aria-busy', 'false'))
    expect(
      screen.queryByText('Some input was not valid. Check the fields and try again.'),
    ).not.toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
  })

  test('fresh session created with wrong child node id is rejected not cached or reused', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([
      {
        id: rootNodeId,
        title: 'Calculus',
        is_root: true,
        children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
      },
    ])
    createChatSession.mockResolvedValue({
      id: 's-wrong-child',
      public_id: 'uuid-wrong-child',
      course_id: '3',
      node_id: 'n1',
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-wrong-child',
        course_id: '3',
        node_id: 'n1',
      }),
    )
    const { client } = renderComposer()
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText(
        'Some input was not valid. Check the fields and try again.',
      ),
    ).toBeInTheDocument()
    expect(createChatSession).toHaveBeenCalledTimes(1)
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(2))
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
  })

  test('fresh session created with wrong course id is rejected not cached or reused', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([
      {
        id: rootNodeId,
        title: 'Calculus',
        is_root: true,
        children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
      },
    ])
    createChatSession.mockResolvedValue({
      id: 's-wrong-course',
      public_id: 'uuid-wrong-course',
      course_id: '4',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-wrong-course',
        course_id: '4',
        node_id: rootNodeId,
      }),
    )
    const { client } = renderComposer()
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText(
        'Some input was not valid. Check the fields and try again.',
      ),
    ).toBeInTheDocument()
    expect(createChatSession).toHaveBeenCalledTimes(1)
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(2))
    expect(previewEvidence).not.toHaveBeenCalled()
  })

  test('dismiss is disabled while sending', async () => {
    const box: { resolve?: (value: unknown) => void } = {}
    sendChatMessage.mockReturnValue(
      new Promise((resolve) => {
        box.resolve = resolve
      }),
    )
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await waitFor(() =>
      expect(screen.getByRole('dialog', { name: 'Ask about this selection' })).toHaveAttribute(
        'aria-busy',
        'true',
      ),
    )
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(screen.getByRole('dialog', { name: 'Ask about this selection' })).toBeInTheDocument()
    box.resolve?.({
      user_message: { id: 'u1', role: 'user', markdown: '', citations: [] },
      job_id: 'job-1',
    })
  })

  test('course change during deferred fresh-session creation ignores the stale session and preview', async () => {
    const createBox: { resolve?: (value: unknown) => void } = {}
    createChatSession.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          createBox.resolve = resolve
        }),
    )
    renderComposer()
    await screen.findByRole('option', { name: 'Algebra' })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(1))
    expect(createChatSession.mock.calls[0][0]).toBe('3')

    fireEvent.change(screen.getByLabelText('Target course'), {
      target: { value: '4' },
    })
    createBox.resolve?.({
      id: 's-stale',
      public_id: 'uuid-stale',
      course_id: '3',
      node_id: null,
      title: 'Selection chat',
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled(),
    )
    expect(previewEvidence).not.toHaveBeenCalled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()

    createChatSession.mockResolvedValueOnce({
      id: 's-course-4',
      public_id: 'uuid-4',
      course_id: '4',
      node_id: null,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValueOnce(
      previewOut({ chat_session_id: 's-course-4', course_id: '4', node_id: null }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(createChatSession).toHaveBeenCalledTimes(2)
    expect(createChatSession.mock.calls[1][0]).toBe('4')
    expect(previewEvidence.mock.calls[0][0]).toMatchObject({
      chat_session_id: 's-course-4',
      mode: 'fresh',
    })
  })

  test('node change during deferred preview ignores the stale response until explicit re-preview', async () => {
    const previewBox: { resolve?: (value: unknown) => void } = {}
    previewEvidence.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          previewBox.resolve = resolve
        }),
    )
    renderComposer()
    await screen.findByRole('option', { name: /Limits/ })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))

    fireEvent.change(screen.getByLabelText('Target topic'), {
      target: { value: 'n1' },
    })
    previewBox.resolve?.(previewOut({ approval_token: 'tok-stale' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled(),
    )
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()

    createChatSession.mockResolvedValueOnce({
      id: 's-node',
      public_id: 'uuid-node',
      course_id: '3',
      node_id: 'n1',
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValueOnce(
      previewOut({ chat_session_id: 's-node', node_id: 'n1' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(createChatSession).toHaveBeenCalledTimes(2)
    expect(createChatSession.mock.calls[1][1]).toBe('n1')
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
  })

  test('mode switch during deferred fresh-session creation ignores the stale session', async () => {
    const createBox: { resolve?: (value: unknown) => void } = {}
    createChatSession.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          createBox.resolve = resolve
        }),
    )
    useChatStore.setState({ session: { id: '4', publicId: 'uuid-4' } })
    listChatSessions.mockResolvedValue([
      {
        id: '4',
        public_id: 'uuid-4',
        course_id: '3',
        node_id: null,
        title: 'Matching chat',
      },
    ])
    renderComposer()
    const continueButton = await screen.findByRole('button', {
      name: 'Continue chat',
    })
    await waitFor(() => expect(continueButton).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(createChatSession).toHaveBeenCalledTimes(1))
    fireEvent.click(continueButton)
    createBox.resolve?.({
      id: 's-stale',
      public_id: 'uuid-stale',
      course_id: '3',
      node_id: null,
      title: 'Selection chat',
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled(),
    )
    expect(previewEvidence).not.toHaveBeenCalled()

    previewEvidence.mockResolvedValueOnce(
      previewOut({ chat_session_id: '4', mode: 'continue' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    expect(previewEvidence.mock.calls[0][0]).toMatchObject({
      chat_session_id: '4',
      mode: 'continue',
    })
    expect(createChatSession).toHaveBeenCalledTimes(1)
  })

  test('preview echo mismatches canonical session node id validation_error', async () => {
    const rootNodeId = 'root-uuid'
    courseTree.mockResolvedValue([
      {
        id: rootNodeId,
        title: 'Calculus',
        is_root: true,
        children: [{ id: 'n1', title: 'Limits', is_root: false, children: [] }],
      },
    ])
    createChatSession.mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: rootNodeId,
      title: 'Selection chat',
    })
    previewEvidence.mockResolvedValue(
      previewOut({
        chat_session_id: 's-new',
        course_id: '3',
        node_id: 'n1',
      }),
    )
    const { client } = renderComposer()
    await waitFor(() =>
      expect(client.getQueryState(['tree', '3'])?.status).toBe('success'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(
      await screen.findByText('Some input was not valid. Check the fields and try again.'),
    ).toBeInTheDocument()
    expect(createChatSession).toHaveBeenCalledTimes(1)
    expect(previewEvidence).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()
  })

  test('re-preview and passage removal while retryable abandon the provider record with a warning', async () => {
    sendChatMessage.mockRejectedValue(new TypeError('network down'))
    previewEvidence.mockResolvedValue(theoryPreview())
    renderComposer({ initialIntent: 'theory' }, <ChatProbe />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByText('Using these 2 course passages')
    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await screen.findByRole('button', { name: 'Retry send' })
    expect(screen.getByTestId('chat-probe').textContent).toContain('records:1')

    fireEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(await screen.findByText(/You changed the turn/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('chat-probe').textContent).toContain('records:0'),
    )
    expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument()
  })

  test('removing a passage while retryable abandons the provider record with a warning', async () => {
    sendChatMessage.mockRejectedValue(new TypeError('network down'))
    previewEvidence.mockResolvedValue(theoryPreview())
    renderComposer({ initialIntent: 'theory' }, <ChatProbe />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByText('Using these 2 course passages')
    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await screen.findByRole('button', { name: 'Retry send' })
    expect(screen.getByTestId('chat-probe').textContent).toContain('records:1')
    const removeButtons = screen.getAllByRole('button', {
      name: /Remove passage p\d/,
    })
    fireEvent.click(removeButtons[0])
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(2))
    expect(await screen.findByText(/You changed the turn/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('chat-probe').textContent).toContain('records:0'),
    )
  })

  test('close, backdrop and Escape while retryable warn and keep the record; Abandon clears it', async () => {
    sendChatMessage.mockRejectedValue(new TypeError('network down'))
    const { onClose } = renderComposer({}, <ChatProbe />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await screen.findByRole('button', { name: 'Retry send' })
    expect(screen.getByTestId('chat-probe').textContent).toContain('records:1')

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(
      await screen.findByText(
        'This selection turn may have saved. Choose Retry send or Abandon before closing.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Ask about this selection' })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(screen.getByRole('dialog', { name: 'Ask about this selection' })).toBeInTheDocument()
    const backdrop = screen.getByRole('dialog').parentElement!
    fireEvent.mouseDown(backdrop)
    expect(screen.getByRole('dialog', { name: 'Ask about this selection' })).toBeInTheDocument()
    expect(screen.getByTestId('chat-probe').textContent).toContain('records:1')
    expect(onClose).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Abandon' }))
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(false))
    expect(screen.getByTestId('chat-probe').textContent).toContain('records:0')
  })

  test('manual fallback while retryable abandons with warning before opening the manual dialog', async () => {
    const onManualQuote = vi.fn()
    sendChatMessage
      .mockRejectedValueOnce(
        new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
      )
      .mockRejectedValueOnce(
        new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
      )
    renderComposer({ onManualQuote }, <ChatProbe />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    const retry = await screen.findByRole('button', { name: 'Retry send' })
    fireEvent.click(retry)
    const manual = await screen.findByRole('button', { name: 'Quote into note' })
    fireEvent.click(manual)
    expect(onManualQuote).not.toHaveBeenCalled()
    expect(await screen.findByText(/You changed the turn/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('chat-probe').textContent).toContain('records:0'),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Quote into note' }))
    expect(onManualQuote).toHaveBeenCalledTimes(1)
  })

  test('provider unavailable preview and send provider_unavailable show the settings link without secrets', async () => {
    previewEvidence.mockResolvedValueOnce(
      previewOut({
        approval_token: null,
        provider: {
          available: false,
          reason_code: 'provider_not_configured',
          provider_key: 'secret-provider-key',
          label: 'secret-provider-label',
        },
      }),
    )
    const first = renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByText('The AI provider is not available right now.')
    const link = screen.getByRole('link', { name: 'Open AI settings' })
    expect(link.getAttribute('href')).toContain('/settings')
    expect(link.getAttribute('href')).toContain('tab=ai')
    expect(link.getAttribute('href')).toContain('section=providers')
    expect(document.body.textContent ?? '').not.toContain('secret-provider-key')
    expect(document.body.textContent ?? '').not.toContain('tok-secret')
    first.unmount()

    previewEvidence.mockResolvedValueOnce(previewOut())
    sendChatMessage.mockRejectedValueOnce(
      new ApiError('x', 409, null, {
        code: 'provider_unavailable',
        requestId: 'req-provider',
      }),
    )
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const send = await screen.findByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    fireEvent.click(send)
    await screen.findByText('The AI provider is not available right now.')
    expect(
      screen.getByRole('link', { name: 'Open AI settings' }).getAttribute('href'),
    ).toContain('/settings')
    expect(document.body.textContent ?? '').not.toContain('tok-secret')
  })

  test('profile change clears an open composer approval and closes it', async () => {
    previewEvidence.mockResolvedValue(
      previewOut({ approval_token: 'SECRET_PROFILE_TOKEN' }),
    )
    const { onClose } = renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByText('Provider: Local AI')
    expect(document.documentElement.outerHTML).not.toContain('SECRET_PROFILE_TOKEN')
    act(() => {
      window.dispatchEvent(new Event(PROFILE_CHANGED_EVENT))
    })
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(false))
    expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
    expect(screen.queryByText('Provider: Local AI')).not.toBeInTheDocument()
  })

  test('fresh preview is not aborted when active-chat metadata finishes loading', async () => {
    const sessionsBox: { resolve?: (value: unknown) => void } = {}
    listChatSessions.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          sessionsBox.resolve = resolve
        }),
    )
    useChatStore.setState({ session: { id: '4', publicId: 'uuid-4' } })
    const previewBox: { resolve?: (value: unknown) => void } = {}
    previewEvidence.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          previewBox.resolve = resolve
        }),
    )
    renderComposer()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(previewEvidence).toHaveBeenCalledTimes(1))
    act(() => {
      sessionsBox.resolve?.([
        {
          id: '4',
          public_id: 'uuid-4',
          course_id: '3',
          node_id: null,
          title: 'Active chat',
        },
      ])
    })
    previewBox.resolve?.(previewOut({ chat_session_id: 's-new', course_id: '3' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled(),
    )
    expect(screen.getByText('Provider: Local AI')).toBeInTheDocument()
  })

  test('local retry approval clears when the provider record reaches the absolute TTL', async () => {
    vi.useFakeTimers()
    try {
      sendChatMessage.mockRejectedValueOnce(new TypeError('network'))
      previewEvidence.mockResolvedValue(previewOut())
      renderComposer({}, <ChatProbe />)
      fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
      await act(async () => {
        for (let index = 0; index < 10; index += 1) {
          await Promise.resolve()
        }
      })
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeEnabled()
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Approve & send' }))
        for (let index = 0; index < 10; index += 1) {
          await Promise.resolve()
        }
      })
      expect(screen.getByRole('button', { name: 'Retry send' })).toBeInTheDocument()
      expect(screen.getByTestId('chat-probe').textContent).toContain('records:1')
      act(() => {
        vi.advanceTimersByTime(SELECTION_RETRY_TTL_MS + 2000)
      })
      expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument()
      expect(
        screen.getByText('This preview approval expired. Preview again.'),
      ).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Approve & send' })).toBeDisabled()
      expect(screen.getByTestId('chat-probe').textContent).toContain('records:0')
    } finally {
      vi.useRealTimers()
    }
  })

  test('privacy: draft selection, question and approval token never leak into storage, URL, query cache or hidden DOM', async () => {
    const secretSelection = 'SECRET_SELECTION_42'
    const secretQuestion = 'SECRET_QUESTION_77'
    const secretToken = 'SECRET_TOKEN_88'
    previewEvidence.mockResolvedValue(
      previewOut({ approval_token: secretToken }),
    )
    const { client } = renderComposer({ selectionText: secretSelection })
    fireEvent.change(screen.getByLabelText('Question (optional)'), {
      target: { value: secretQuestion },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByText('Provider: Local AI')

    const html = document.documentElement.outerHTML
    expect(html).not.toContain(secretToken)
    expect(window.location.href).not.toContain(secretSelection)
    expect(window.location.href).not.toContain(secretQuestion)
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
    expect(client.getMutationCache().getAll()).toHaveLength(0)
    expect(
      JSON.stringify(client.getQueryCache().getAll().map((query) => query.queryKey)),
    ).not.toContain(secretSelection)
    expect(JSON.stringify(client.getQueryCache().getAll().map((query) => query.queryKey))).not.toContain(
      secretToken,
    )

    for (const element of Array.from(document.querySelectorAll('*'))) {
      for (const attr of Array.from(element.attributes)) {
        if (attr.name === 'value' && element instanceof HTMLTextAreaElement) {
          continue
        }
        expect(attr.value).not.toContain(secretSelection)
        expect(attr.value).not.toContain(secretQuestion)
        expect(attr.value).not.toContain(secretToken)
      }
      if (element.getAttribute('role') === 'status' || element.hasAttribute('aria-live')) {
        expect(element.textContent ?? '').not.toContain(secretSelection)
        expect(element.textContent ?? '').not.toContain(secretQuestion)
        expect(element.textContent ?? '').not.toContain(secretToken)
      }
    }
    expect(screen.getAllByText(secretSelection).length).toBeGreaterThan(0)
    expect((screen.getByLabelText('Question (optional)') as HTMLTextAreaElement).value).toBe(
      secretQuestion,
    )
  })

  test('source selection preview shows server quote and stale revision shows Source changed with reload', async () => {
    const onReloadSource = vi.fn()
    previewEvidence.mockRejectedValueOnce(
      new ApiError('stale', 409, null, { code: 'source_revision_stale' }),
    )
    const { onClose, unmount } = renderComposer({
      source: {
        ...SOURCE,
        materialId: 'm1',
        title: 'main.py',
        extractionVersion: null,
        source: {
          materialId: 'm1',
          revisionId: 'rev-1',
          revisionKey: 'sha-1',
          unitKey: 'code',
          startByte: 6,
          endByte: 10,
        },
      },
      onReloadSource,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('Source changed')).toBeInTheDocument()
    expect(
      screen.getByText(
        'The source changed since this selection. Reload the current source and select again.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reload current source' }))
    expect(onReloadSource).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledWith(false)
    unmount()

    previewEvidence.mockResolvedValueOnce(
      previewOut({
        evidence: {
          source: 'source_selection',
          safe_label: 'main.py:2',
          retention: 'excerpt',
          quote: 'server quote text',
          quote_bytes: 17,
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
            line_start: 2,
            line_end: 3,
          },
        },
      }),
    )
    renderComposer({
      source: {
        ...SOURCE,
        materialId: 'm1',
        title: 'main.py',
        extractionVersion: null,
        source: {
          materialId: 'm1',
          revisionId: 'rev-1',
          revisionKey: 'sha-1',
          unitKey: 'code',
          startByte: 6,
          endByte: 10,
        },
      },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const previewBlock = await screen.findByTestId('source-preview-evidence')
    expect(previewBlock).toHaveTextContent('Server-resolved excerpt')
    expect(previewBlock).toHaveTextContent('main.py:2')
    expect(previewBlock).toHaveTextContent('main.py:2@sha-1')
    expect(previewBlock).toHaveTextContent('server quote text')
  })

  test('theory passage locators format v2 locators and keep legacy wording', async () => {
    previewEvidence.mockResolvedValueOnce(
      theoryPreview({
        theory: {
          retrieval_status: 'ok',
          degraded_reason: null,
          excluded_count: 0,
          omitted_due_to_budget: 0,
          passages: [
            {
              handle: 'p1',
              chunk_id: 'c1',
              material_id: 'm1',
              title: 'main.py',
              safe_label: 'main.py:2',
              locator: {
                coordinate_space: 'source',
                format_id: 'code',
                revision_key: 'sha-1',
                unit_key: 'code',
                line_start: 2,
                line_end: 3,
              },
              excerpt: 'code excerpt',
              truncated: false,
              verification_state: 'exact',
              linked_nodes: [],
              linked_concepts: [],
            },
            {
              handle: 'p2',
              chunk_id: 'c2',
              material_id: 'm2',
              title: 'analysis.ipynb',
              safe_label: 'analysis.ipynb',
              locator: {
                coordinate_space: 'source',
                format_id: 'notebook',
                revision_key: 'sha-2',
                unit_key: 'cell-0004',
                line_start: 1,
                line_end: 2,
              },
              excerpt: 'cell excerpt',
              truncated: false,
              verification_state: 'exact',
              linked_nodes: [],
              linked_concepts: [],
            },
            {
              handle: 'p3',
              chunk_id: 'chunk-3',
              material_id: 'm3',
              title: 'Notes',
              safe_label: 'Notes',
              locator: { coordinate_space: 'chunk', chunk_id: 'chunk-3' },
              excerpt: 'legacy excerpt',
              truncated: false,
              verification_state: 'exact',
              linked_nodes: [],
              linked_concepts: [],
            },
          ],
        },
      }),
    )
    renderComposer({ initialIntent: 'theory' })
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('main.py:2@sha-1')).toBeInTheDocument()
    expect(screen.getByText('analysis.ipynb#cell-0004')).toBeInTheDocument()
    expect(screen.getByText('chunk · chunk chunk-3')).toBeInTheDocument()
  })
})
