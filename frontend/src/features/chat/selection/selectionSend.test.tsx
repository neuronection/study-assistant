import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor, fireEvent, render, screen } from '@testing-library/react'
import { useEffect, useState } from 'react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import {
  StudyChatProvider,
  useStudyChatContext,
  PROFILE_CHANGED_EVENT,
  MAX_PENDING_SELECTION_SENDS,
  PENDING_TURN_TIMEOUT_MS,
  SELECTION_RETRY_TTL_MS,
  type SelectionSendOutcome,
  type SelectionTurnRequest,
} from '@/features/chat/useStudyChat'
import { createStudyChatTransport } from '@/features/chat/chatTransport'
import { SelectionSendNotices } from './SelectionSendNotices'
import { ApiError } from '@/lib/api'
import { useChatStore } from '@/lib/chat-store'
import { makeActiveSelection, useSelectionStore } from '@/features/library/selectionStore'

const sendChatMessage = vi.fn()
const stopChatTurn = vi.fn()
const handlers = new Map<string, (payload: unknown) => void>()
const topics: string[] = []

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...(args as [])),
    stopChatTurn: (...args: unknown[]) => stopChatTurn(...(args as [])),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({
    subscribe: (topic: string, handler: (payload: unknown) => void) => {
      topics.push(topic)
      handlers.set(topic, handler)
      return () => {
        if (handlers.get(topic) === handler) handlers.delete(topic)
      }
    },
  }),
}))

const request: SelectionTurnRequest = {
  sessionId: '9',
  sessionPublicId: 'uuid-9',
  composerId: 'composer-1',
  content: 'why?',
  mode: 'fresh',
  intent: 'ask',
  input: { kind: 'text', text: 'alpha beta', label: 'Notes' },
  retention: 'excerpt',
  approval_token: 'tok-secret',
  client_operation_id: 'sel-op-1',
}

function accepted() {
  return {
    user_message: {
      id: 'u1',
      role: 'user',
      markdown: '',
      blocks: [],
      citations: [],
      mentions: [],
      reads: [],
      tool_calls: [],
      proposals: [],
      grounded: null,
      variant_index: 1,
      variant_count: 1,
    },
    job_id: 'job-1',
  }
}

function renderProvider(sessionId: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderHook(() => useStudyChatContext(), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId={sessionId}>{children}</StudyChatProvider>
      </QueryClientProvider>
    ),
  })
}

describe('selection turn transport and provider', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    handlers.clear()
    topics.length = 0
    sendChatMessage.mockResolvedValue(accepted())
    stopChatTurn.mockResolvedValue({ stopped: true })
    useChatStore.setState({
      open: false,
      session: null,
      pendingSend: null,
      pendingTurns: {},
      viewerAsks: {},
      selectionAsks: {},
      width: 384,
    })
  })

  test('transport sendSelectionTurn arms the WS epoch and sends the selection payload', async () => {
    const transport = createStudyChatTransport({
      getSessionId: () => '9',
      phaseLabel: (phase) => phase,
    })
    const seen: string[] = []
    transport.subscribe({ onEvent: (event) => seen.push(event.event) })
    await transport.sendSelectionTurn({
      sessionId: '9',
      content: 'why?',
      mode: 'fresh',
      intent: 'ask',
      input: { kind: 'text', text: 'alpha', label: 'Notes' },
      retention: 'excerpt',
      approval_token: 'tok',
      client_operation_id: 'sel-op',
    })
    expect(sendChatMessage).toHaveBeenCalledWith(
      '9',
      'why?',
      undefined,
      expect.objectContaining({
        mode: 'fresh',
        intent: 'ask',
        input: { kind: 'text', text: 'alpha', label: 'Notes' },
        retention: 'excerpt',
        approval_token: 'tok',
        client_operation_id: 'sel-op',
      }),
    )
    transport.push({ type: 'delta', text: 'straggler' })
    expect(seen).toEqual([])
    transport.push({ type: 'flow_started', flow: 'chat' })
    expect(seen).toEqual(['flow_started'])
  })

  test('accepted selection turn adopts/opens the session, sets pendingTurns, streams WS events', async () => {
    const { result } = renderProvider()
    await act(async () => {
      const outcome = await result.current.sendSelectionTurn(request)
      expect(outcome.status).toBe('accepted')
    })
    await waitFor(() => expect(useChatStore.getState().open).toBe(true))
    expect(useChatStore.getState().session).toEqual({
      id: '9',
      publicId: 'uuid-9',
    })
    expect(useChatStore.getState().pendingTurns['9']).toMatchObject({
      jobId: 'job-1',
      userMessageId: 'u1',
    })
    expect(JSON.stringify(useChatStore.getState().pendingTurns)).not.toContain('tok-secret')
    expect(JSON.stringify(useChatStore.getState().pendingTurns)).not.toContain('alpha beta')
    expect(result.current.sessionId).toBe('9')
    expect(topics).toContain('chat:9')

    const handler = handlers.get('chat:9')
    expect(handler).toBeDefined()
    act(() => {
      handler!({ type: 'flow_started', flow: 'chat' })
      handler!({ type: 'delta', text: 'The answer ' })
    })
    await waitFor(() => expect(result.current.stream.text).toBe('The answer '))
  })

  test('ambiguous failure keeps a retry record in memory (no token in metadata) and retry reuses exact payload', async () => {
    sendChatMessage
      .mockRejectedValueOnce(new TypeError('network'))
      .mockResolvedValueOnce(accepted())
    const { result } = renderProvider()
    const box: { outcome?: SelectionSendOutcome } = {}
    await act(async () => {
      box.outcome = await result.current.sendSelectionTurn(request)
    })
    expect(box.outcome).toMatchObject({ status: 'failed' })
    if (box.outcome?.status !== 'failed') throw new Error('expected failure')
    const outcome = box.outcome
    expect(outcome.failure).toMatchObject({ kind: 'ambiguous', code: 'network_error' })
    expect(outcome.recordId).not.toBeNull()
    const recordId = outcome.recordId as string
    const metadata = result.current.pendingSelectionSends
    expect(metadata).toHaveLength(1)
    expect(metadata[0]).toMatchObject({
      status: 'ambiguous',
      code: 'network_error',
      composerAlive: false,
    })
    expect(JSON.stringify(metadata)).not.toContain('tok-secret')
    expect(JSON.stringify(metadata)).not.toContain('alpha beta')

    await act(async () => {
      const retried = await result.current.retrySelectionSend(recordId)
      expect(retried?.status).toBe('accepted')
    })
    expect(sendChatMessage).toHaveBeenCalledTimes(2)
    const first = sendChatMessage.mock.calls[0]
    const second = sendChatMessage.mock.calls[1]
    expect(second).toEqual(first)
    expect(result.current.pendingSelectionSends).toHaveLength(0)
  })

  test('definitive failure clears the record and surfaces a notice when no composer is alive', async () => {
    sendChatMessage.mockRejectedValue(
      new ApiError('x', 409, null, { code: 'approval_stale', requestId: 'req-4' }),
    )
    const outcomes: SelectionSendOutcome[] = []
    function Harness() {
      const chat = useStudyChatContext()
      return (
        <div>
          <button
            type="button"
            onClick={() =>
              void chat.sendSelectionTurn(request).then((outcome) => {
                outcomes.push(outcome)
              })
            }
          >
            fail
          </button>
          <SelectionSendNotices />
        </div>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId={null}>
          <Harness />
        </StudyChatProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'fail' }))
    expect(
      await screen.findByText('Something changed since the preview. Preview again.'),
    ).toBeInTheDocument()
    expect(outcomes[0]).toMatchObject({
      status: 'failed',
      recordId: null,
      failure: { kind: 'definitive', code: 'approval_stale' },
    })
    expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument()
    expect(screen.getByText('req-4')).toBeInTheDocument()
    expect(view.container.textContent ?? '').not.toContain('tok-secret')
    expect(view.container.textContent ?? '').not.toContain('alpha beta')
  })

  test('transient failures keep the token for retry up to the record cap; profile change clears transient and prior state', async () => {
    sendChatMessage.mockRejectedValue(
      new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
    )
    useChatStore.setState({
      open: true,
      session: { id: '4', publicId: 'uuid-4' },
      pendingSend: { content: 'prior ask', mode: 'send' },
      pendingTurns: { '4': { jobId: 'job', userMessageId: 'u', startedAt: 1 } },
      viewerAsks: { '7': { id: '4', publicId: 'uuid-4' } },
      selectionAsks: { key: { id: '4', publicId: 'uuid-4' } },
    })
    useSelectionStore.getState().setActive(
      makeActiveSelection('secret selection', {
        materialId: '7',
        title: 'Notes',
        courseId: '3',
        nodeId: null,
      }),
    )
    const { result } = renderProvider()
    const outcomes: (SelectionSendOutcome | undefined)[] = []
    for (let index = 0; index < MAX_PENDING_SELECTION_SENDS + 1; index += 1) {
      await act(async () => {
        outcomes[index] = await result.current.sendSelectionTurn({
          ...request,
          client_operation_id: `sel-op-${index}`,
        })
      })
    }
    expect(outcomes[MAX_PENDING_SELECTION_SENDS]).toEqual({
      status: 'busy',
      reason: 'capacity',
    })
    expect(result.current.pendingSelectionSends.length).toBe(
      MAX_PENDING_SELECTION_SENDS,
    )
    expect(result.current.pendingSelectionSends.every((entry) => entry.code === 'evidence_unavailable')).toBe(true)
    expect(result.current.pendingSelectionSends.every((entry) => entry.attempts === 1)).toBe(true)

    act(() => {
      window.dispatchEvent(new Event(PROFILE_CHANGED_EVENT))
    })
    expect(result.current.pendingSelectionSends).toHaveLength(0)
    expect(result.current.selectionNotices).toHaveLength(0)
    expect(result.current.sessionId).toBeNull()
    expect(useChatStore.getState().pendingTurns).toEqual({})
    expect(useChatStore.getState().session).toBeNull()
    expect(useChatStore.getState().open).toBe(false)
    expect(useChatStore.getState().pendingSend).toBeNull()
    expect(useChatStore.getState().viewerAsks).toEqual({})
    expect(useChatStore.getState().selectionAsks).toEqual({})
    expect(useSelectionStore.getState().active).toBeNull()
  })

  test('busy stream rejects a selection send deterministically and a later normal chat send is not replaced', async () => {
    sendChatMessage.mockResolvedValue(accepted())
    const { result } = renderProvider('4')
    await act(async () => {
      await result.current.send('normal question')
    })
    expect(result.current.stream.status).toBe('pending')
    const box: { outcome?: SelectionSendOutcome } = {}
    await act(async () => {
      box.outcome = await result.current.sendSelectionTurn(request)
    })
    expect(box.outcome).toEqual({ status: 'busy', reason: 'stream' })
    expect(sendChatMessage).toHaveBeenCalledTimes(1)
    expect(result.current.pendingSelectionSends).toHaveLength(0)

    act(() => {
      result.current.stream.reset()
    })
    await act(async () => {
      await result.current.send('later message')
    })
    expect(sendChatMessage).toHaveBeenCalledTimes(2)
    expect(sendChatMessage).toHaveBeenLastCalledWith('4', 'later message', [])
  })

  test('transient and ambiguous failures restore the previous session; abandon clears the record', async () => {
    sendChatMessage
      .mockRejectedValueOnce(
        new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
      )
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValue(accepted())
    const { result } = renderProvider('4')
    const outcomes: SelectionSendOutcome[] = []
    await act(async () => {
      outcomes.push(await result.current.sendSelectionTurn(request))
    })
    expect(outcomes[0]).toMatchObject({
      status: 'failed',
      failure: { kind: 'transient', code: 'evidence_unavailable' },
    })
    expect(result.current.sessionId).toBe('4')
    expect(result.current.pendingSelectionSends).toHaveLength(1)
    const recordId = result.current.pendingSelectionSends[0].id
    act(() => {
      result.current.abandonSelectionSend(recordId)
    })
    expect(result.current.sessionId).toBe('4')
    expect(result.current.pendingSelectionSends).toHaveLength(0)

    await act(async () => {
      outcomes.push(await result.current.sendSelectionTurn(request))
    })
    expect(outcomes[1]).toMatchObject({
      status: 'failed',
      failure: { kind: 'ambiguous', code: 'network_error' },
    })
    expect(result.current.sessionId).toBe('4')
  })

  test('TTL is absolute (retry does not extend it) and expired records are pruned', async () => {
    vi.useFakeTimers()
    try {
      sendChatMessage
        .mockRejectedValueOnce(
          new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
        )
        .mockRejectedValueOnce(
          new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
        )
      const { result } = renderProvider()
      await act(async () => {
        await result.current.sendSelectionTurn(request)
      })
      const recordId = result.current.pendingSelectionSends[0].id
      act(() => {
        vi.advanceTimersByTime(200000)
      })
      await act(async () => {
        await result.current.retrySelectionSend(recordId)
      })
      expect(result.current.pendingSelectionSends).toHaveLength(1)
      act(() => {
        vi.advanceTimersByTime(SELECTION_RETRY_TTL_MS - 200000 + 2000)
      })
      expect(result.current.pendingSelectionSends).toHaveLength(0)
    } finally {
      vi.useRealTimers()
    }
  })

  test('pending turns expire in the provider even when the chat panel is closed and reset the live stream', async () => {
    vi.useFakeTimers()
    try {
      sendChatMessage.mockResolvedValue(accepted())
      const { result } = renderProvider('9')
      await act(async () => {
        await result.current.send('pending question')
      })
      expect(result.current.stream.status).toBe('pending')
      useChatStore.setState({
        pendingTurns: {
          '9': { jobId: 'job-1', userMessageId: 'u1', startedAt: Date.now() },
        },
      })
      act(() => {
        vi.advanceTimersByTime(PENDING_TURN_TIMEOUT_MS + 1000)
      })
      expect(useChatStore.getState().pendingTurns).toEqual({})
      expect(result.current.stream.status).toBe('idle')
    } finally {
      vi.useRealTimers()
    }
  })

  test('same-session adoption does not leave a stale adoptingRef that skips reset when returning to that chat', async () => {
    sendChatMessage.mockResolvedValue(accepted())
    let latest: ReturnType<typeof useStudyChatContext> | null = null
    function Probe() {
      latest = useStudyChatContext()
      return null
    }
    function App({ sessionId }: { sessionId: string }) {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      return (
        <QueryClientProvider client={client}>
          <StudyChatProvider sessionId={sessionId}>
            <Probe />
          </StudyChatProvider>
        </QueryClientProvider>
      )
    }
    const { rerender } = render(<App sessionId="X" />)
    act(() => {
      latest!.adoptSession({ id: 'X' })
    })
    rerender(<App sessionId="Y" />)
    await waitFor(() => expect(latest!.sessionId).toBe('Y'))
    await waitFor(() => expect(handlers.has('chat:Y')).toBe(true))
    await act(async () => {
      await latest!.send('Y question')
    })
    const yHandler = handlers.get('chat:Y')!
    act(() => {
      yHandler({ type: 'flow_started', flow: 'chat' })
      yHandler({ type: 'delta', text: 'Y live text' })
    })
    await waitFor(() => expect(latest!.stream.text).toBe('Y live text'))

    rerender(<App sessionId="X" />)
    await waitFor(() => expect(latest!.stream.status).toBe('idle'))
    expect(latest!.stream.text).toBeNull()
    expect(latest!.stream.live).toBeNull()
  })

  test('route/session prop change during an in-flight selection send still records the accepted turn', async () => {
    let resolveSend: ((value: unknown) => void) | undefined
    sendChatMessage.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSend = resolve
        }),
    )
    let latest: ReturnType<typeof useStudyChatContext> | null = null
    function Probe() {
      latest = useStudyChatContext()
      return null
    }
    function App({ sessionId }: { sessionId: string }) {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      return (
        <QueryClientProvider client={client}>
          <StudyChatProvider sessionId={sessionId}>
            <Probe />
          </StudyChatProvider>
        </QueryClientProvider>
      )
    }
    const { rerender } = render(<App sessionId="X" />)
    let sendPromise: Promise<SelectionSendOutcome> | undefined
    act(() => {
      sendPromise = latest!.sendSelectionTurn(request)
    })
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    rerender(<App sessionId="Y" />)
    await waitFor(() => expect(latest!.sessionId).toBe('Y'))
    let outcome: SelectionSendOutcome | undefined
    await act(async () => {
      resolveSend?.(accepted())
      outcome = await sendPromise
    })
    expect(outcome?.status).toBe('accepted')
    expect(useChatStore.getState().session).toEqual({
      id: '9',
      publicId: 'uuid-9',
    })
    expect(useChatStore.getState().pendingTurns['9']).toMatchObject({
      jobId: 'job-1',
      userMessageId: 'u1',
    })
  })

  test('a sending retry near TTL is not pruned and an accepted response is still processed', async () => {
    vi.useFakeTimers()
    try {
      let pendingResolve: ((value: unknown) => void) | undefined
      sendChatMessage
        .mockRejectedValueOnce(
          new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
        )
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              pendingResolve = resolve
            }),
        )
      const { result } = renderProvider()
      await act(async () => {
        await result.current.sendSelectionTurn(request)
      })
      const recordId = result.current.pendingSelectionSends[0].id
      act(() => {
        vi.advanceTimersByTime(SELECTION_RETRY_TTL_MS - 5000)
      })
      let retryPromise: Promise<SelectionSendOutcome | null> | undefined
      await act(async () => {
        retryPromise = result.current.retrySelectionSend(recordId)
        for (let index = 0; index < 6; index += 1) {
          await Promise.resolve()
        }
      })
      expect(sendChatMessage).toHaveBeenCalledTimes(2)
      expect(result.current.pendingSelectionSends[0]).toMatchObject({
        id: recordId,
        status: 'sending',
      })
      act(() => {
        vi.advanceTimersByTime(10000)
      })
      expect(result.current.pendingSelectionSends).toHaveLength(1)
      expect(result.current.pendingSelectionSends[0]).toMatchObject({
        id: recordId,
        status: 'sending',
      })
      let outcome: SelectionSendOutcome | null | undefined
      await act(async () => {
        pendingResolve?.(accepted())
        outcome = await retryPromise
      })
      expect(outcome?.status).toBe('accepted')
      expect(result.current.pendingSelectionSends).toHaveLength(0)
    } finally {
      vi.useRealTimers()
    }
  })

  test('SelectionSendNotices surfaces a busy retry result and keeps the record retryable', async () => {
    sendChatMessage
      .mockRejectedValueOnce(new TypeError('network'))
      .mockResolvedValue(accepted())
    function Harness() {
      const chat = useStudyChatContext()
      return (
        <div>
          <button
            type="button"
            onClick={() => void chat.sendSelectionTurn(request)}
          >
            fail
          </button>
          <button type="button" onClick={() => void chat.send('normal')}>
            normal
          </button>
          <SelectionSendNotices />
        </div>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId="4">
          <Harness />
        </StudyChatProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'fail' }))
    expect(
      await screen.findByRole('button', { name: 'Retry send' }),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'normal' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(2))
    fireEvent.click(screen.getByRole('button', { name: 'Retry send' }))
    expect(
      await screen.findByText(
        'Another chat turn is active. Wait for it to finish, then try again.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry send' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Abandon' })).toBeInTheDocument()
  })

  test('an in-flight send finishes after the composer unmounts and keeps the session adoption', async () => {
    let resolveSend: ((value: unknown) => void) | undefined
    sendChatMessage.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSend = resolve
        }),
    )
    function Composer() {
      const chat = useStudyChatContext()
      const register = chat.registerSelectionComposer
      useEffect(() => register('c-unmount'), [register])
      return (
        <button
          type="button"
          onClick={() =>
            void chat.sendSelectionTurn({ ...request, composerId: 'c-unmount' })
          }
        >
          go
        </button>
      )
    }
    function App() {
      const [show, setShow] = useState(true)
      return (
        <div>
          {show ? <Composer /> : null}
          <button type="button" onClick={() => setShow(false)}>
            unmount-composer
          </button>
          <SelectionSendNotices />
        </div>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId={null}>
          <App />
        </StudyChatProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'go' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: 'unmount-composer' }))
    resolveSend?.(accepted())
    await waitFor(() => expect(useChatStore.getState().session).toEqual({
      id: '9',
      publicId: 'uuid-9',
    }))
    expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument()
  })

  test('an ambiguous failure after the composer unmounts surfaces Retry/Abandon without secrets', async () => {
    let rejectSend: ((error: unknown) => void) | undefined
    sendChatMessage.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectSend = reject
        }),
    )
    function Composer() {
      const chat = useStudyChatContext()
      const register = chat.registerSelectionComposer
      useEffect(() => register('c-unmount'), [register])
      return (
        <button
          type="button"
          onClick={() =>
            void chat.sendSelectionTurn({ ...request, composerId: 'c-unmount' })
          }
        >
          go
        </button>
      )
    }
    function App() {
      const [show, setShow] = useState(true)
      return (
        <div>
          {show ? <Composer /> : null}
          <button type="button" onClick={() => setShow(false)}>
            unmount-composer
          </button>
          <SelectionSendNotices />
        </div>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId={null}>
          <App />
        </StudyChatProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'go' }))
    await waitFor(() => expect(sendChatMessage).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: 'unmount-composer' }))
    rejectSend?.(new TypeError('network'))
    expect(
      await screen.findByRole('button', { name: 'Retry send' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Abandon' })).toBeInTheDocument()
    expect(view.container.textContent ?? '').not.toContain('tok-secret')
    expect(view.container.textContent ?? '').not.toContain('alpha beta')
  })

  test('SelectionSendNotices renders Retry/Abandon for an unmounted composer record', async () => {
    sendChatMessage.mockRejectedValue(new TypeError('offline'))
    function Harness() {
      const chat = useStudyChatContext()
      return (
        <div>
          <button
            type="button"
            onClick={() => void chat.sendSelectionTurn(request)}
          >
            fail
          </button>
          <SelectionSendNotices />
        </div>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId={null}>
          <Harness />
        </StudyChatProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'fail' }))
    expect(await screen.findByRole('button', { name: 'Retry send' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Abandon' })).toBeInTheDocument()
    expect(document.body.textContent ?? '').not.toContain('tok-secret')
    fireEvent.click(screen.getByRole('button', { name: 'Abandon' }))
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Retry send' })).not.toBeInTheDocument(),
    )
  })

  test('retry snapshot preserves source_selection fields and never adds client quote or label', async () => {
    sendChatMessage
      .mockRejectedValueOnce(new TypeError('network'))
      .mockResolvedValueOnce(accepted())
    const sourceRequest: SelectionTurnRequest = {
      ...request,
      input: {
        kind: 'source_selection',
        material_id: 'm1',
        revision_id: 'rev-1',
        unit_key: 'code',
        start_byte: 6,
        end_byte: 10,
      },
    }
    const { result } = renderProvider()
    const box: { outcome?: SelectionSendOutcome } = {}
    await act(async () => {
      box.outcome = await result.current.sendSelectionTurn(sourceRequest)
    })
    if (box.outcome?.status !== 'failed') throw new Error('expected failure')
    const recordId = box.outcome.recordId as string
    await act(async () => {
      const retried = await result.current.retrySelectionSend(recordId)
      expect(retried?.status).toBe('accepted')
    })
    expect(sendChatMessage).toHaveBeenCalledTimes(2)
    for (const call of sendChatMessage.mock.calls) {
      const options = call[3] as { input: Record<string, unknown> }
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
    }
  })
})
