import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ChatPage } from './ChatPage'
import { useChatStore } from '@/lib/chat-store'

const navigate = vi.fn()

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Outlet: () => null,
}))

const activeSession = vi.hoisted(() => ({
  value: null as unknown as
    | { chatId: string | null; sessionId: string | null; session: unknown; isResolving: boolean }
    | undefined,
}))

vi.mock('./useChatSession', () => ({
  useActiveChatSession: () =>
    activeSession.value ?? {
      chatId: 'uuid-9',
      sessionId: '9',
      session: { id: '9', public_id: 'uuid-9' },
      isResolving: false,
    },
}))

vi.mock('./StudyChatPanel', () => ({
  StudyChatPanel: ({ onCollapse }: { onCollapse?: () => void }) => (
    <button type="button" onClick={onCollapse}>
      collapse
    </button>
  ),
}))

vi.mock('./StudyChatSessionList', () => ({
  StudyChatSessionList: () => null,
}))

vi.mock('./useStudyChat', () => ({
  useStudyChatContext: () => ({}),
  StudyChatProvider: () => {
    throw new Error('ChatPage must not mount a nested StudyChatProvider')
  },
}))

function defaultSession(): void {
  activeSession.value = {
    chatId: 'uuid-9',
    sessionId: '9',
    session: { id: '9', public_id: 'uuid-9' },
    isResolving: false,
  }
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ChatPage />
    </QueryClientProvider>
  )
}

describe('ChatPage', () => {
  beforeEach(() => {
    navigate.mockReset()
    useChatStore.setState({ open: false, session: null })
  })

  test('collapse opens the sidepanel pinned to the current session', async () => {
    defaultSession()
    renderPage()

    fireEvent.click(screen.getByRole('button', { name: 'collapse' }))

    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/' }))
    expect(useChatStore.getState().open).toBe(true)
    expect(useChatStore.getState().session).toEqual({ id: '9', publicId: 'uuid-9' })
  })

  test('collapse without a resolved session opens a fresh sidepanel', async () => {
    activeSession.value = { chatId: null, sessionId: null, session: null, isResolving: false }
    renderPage()

    fireEvent.click(screen.getByRole('button', { name: 'collapse' }))

    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/' }))
    expect(useChatStore.getState().open).toBe(true)
    expect(useChatStore.getState().session).toBeNull()
  })
})
