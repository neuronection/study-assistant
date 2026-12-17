import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { StudyChatPanel } from './StudyChatPanel'
import { StudyChatProvider } from './useStudyChat'
import { useChatStore } from '@/lib/chat-store'

const listChatSessions = vi.fn()
const listChatMessages = vi.fn()
const getChatContext = vi.fn()
const sendChatMessage = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listChatSessions: () => listChatSessions(),
    listChatMessages: (id: string) => listChatMessages(id),
    getChatContext: (id: string) => getChatContext(id),
    sendChatMessage: (...args: unknown[]) => sendChatMessage(...(args as [])),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

const SESSION = {
  id: '4',
  public_id: 'uuid-4',
  course_id: '7',
  node_id: null,
  title: 'New chat',
  quizme: false,
  use_embeddings: null,
  created_at: new Date().toISOString(),
}

function renderPanel() {
  listChatSessions.mockResolvedValue([SESSION])
  getChatContext.mockResolvedValue({
    session_id: '4',
    course_id: '7',
    node: null,
    registry: [],
    latest_notes: [],
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rootRoute = createRootRoute()
  const route = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => (
      <QueryClientProvider client={client}>
        <StudyChatProvider sessionId="4">
          <StudyChatPanel onSessionCreated={() => undefined} />
        </StudyChatProvider>
      </QueryClientProvider>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([route]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  return render(<RouterProvider router={router} />)
}

describe('StudyChatPanel pending selection turn', () => {
  beforeEach(() => {
    vi.clearAllMocks()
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

  test('a pending turn shows waiting state and clears once the assistant message appears via polling', async () => {
    listChatMessages.mockResolvedValueOnce([])
    listChatMessages.mockResolvedValue([
      { id: 'u1', role: 'user', markdown: 'question', citations: [], grounded: null },
      { id: 'a1', role: 'assistant', markdown: 'answer', citations: [], grounded: true },
    ])
    useChatStore.getState().setPendingTurn('4', {
      jobId: 'job-1',
      userMessageId: 'u1',
      startedAt: Date.now(),
    })
    renderPanel()
    expect(await screen.findByRole('status')).toHaveAttribute(
      'aria-label',
      'Thinking…',
    )
    await waitFor(
      () => expect(useChatStore.getState().pendingTurns['4']).toBeUndefined(),
      { timeout: 5000 },
    )
    expect(await screen.findByText('answer')).toBeInTheDocument()
  })

  test('an assistant message on opening clears a stale pending turn immediately', async () => {
    listChatMessages.mockResolvedValue([
      { id: 'u1', role: 'user', markdown: 'question', citations: [], grounded: null },
      { id: 'a1', role: 'assistant', markdown: 'done', citations: [], grounded: true },
    ])
    useChatStore.getState().setPendingTurn('4', {
      jobId: 'job-1',
      userMessageId: 'u1',
      startedAt: Date.now(),
    })
    renderPanel()
    await waitFor(() => expect(useChatStore.getState().pendingTurns['4']).toBeUndefined())
  })
})
