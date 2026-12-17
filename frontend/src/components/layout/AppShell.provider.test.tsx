import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { AppShell } from './AppShell'
import { SelectionComposer } from '@/features/chat/selection/SelectionComposer'
import { useChatStore } from '@/lib/chat-store'

const outletHolder = vi.hoisted(() => ({
  Component: null as React.ComponentType | null,
}))

const api = vi.hoisted(() => ({
  previewEvidence: null as null | ((...args: unknown[]) => unknown),
  sendChatMessage: null as null | ((...args: unknown[]) => unknown),
  createChatSession: null as null | ((...args: unknown[]) => unknown),
  courseTree: null as null | ((...args: unknown[]) => unknown),
  listChatSessions: null as null | ((...args: unknown[]) => unknown),
}))

vi.mock('./CommandPalette', () => ({
  CommandPalette: () => null,
}))

vi.mock('./useCommandPaletteOpen', () => ({
  useCommandPaletteOpen: () => ({ open: false, close: vi.fn(), openPalette: vi.fn() }),
}))

vi.mock('@/features/chat/StudyChatPanel', () => ({
  StudyChatPanel: () => <div data-testid="chat-panel" />,
}))

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => Promise.resolve([{ id: '3', title: 'Calculus' }]),
    listProfiles: () => Promise.resolve([]),
    getMyProfile: () =>
      Promise.resolve({
        schemaVersion: 1,
        userId: 'u-ada',
        displayName: 'Ada Lovelace',
        fullName: 'Ada Lovelace',
        email: 'ada@example.com',
        avatarUrl: null,
        bio: '',
        timezone: null,
        links: [],
        details: { schemaVersion: 1, product: 'study' },
        updatedAt: '2026-01-01T00:00:00Z',
      }),
    getInstanceConfig: () =>
      Promise.resolve({ demo_mode: false, auth_mode: 'open', registration_enabled: true }),
    getUpdateCheck: () =>
      Promise.resolve({
        current_version: '0.12.1',
        latest_version: '0.12.1',
        update_available: false,
        release_url: 'https://example.invalid',
        checked_at: null,
        error: null,
      }),
    getScratchpad: () =>
      Promise.resolve({ content_count: 0, course: { id: '3', title: 'Calculus' } }),
    previewEvidence: (...args: unknown[]) => api.previewEvidence?.(...args),
    sendChatMessage: (...args: unknown[]) => api.sendChatMessage?.(...args),
    createChatSession: (...args: unknown[]) => api.createChatSession?.(...args),
    courseTree: (...args: unknown[]) => api.courseTree?.(...args),
    listChatSessions: (...args: unknown[]) => api.listChatSessions?.(...args),
  }
})

vi.mock('@tanstack/react-router', () => ({
  Outlet: () => {
    const Component = outletHolder.Component
    return Component ? <Component /> : null
  },
  Link: ({
    children,
    to,
    params,
    search,
  }: {
    children: React.ReactNode
    to: string
    params?: Record<string, string>
    search?: Record<string, string>
  }) => {
    let href = to
    for (const [key, value] of Object.entries(params ?? {})) {
      href = href.replace(`$${key}`, value)
    }
    if (search) {
      href += `?${new URLSearchParams(search).toString()}`
    }
    return <a href={href}>{children}</a>
  },
  useLocation: (options?: { select?: (location: { pathname: string }) => unknown }) =>
    options?.select ? options.select({ pathname: '/' }) : { pathname: '/' },
  useNavigate: () => vi.fn(),
  useParams: () => ({}),
  useSearch: () => ({}),
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/' } }),
}))

function previewOut() {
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
      safe_label: 'Notes',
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
  }
}

function LibraryComposerProbe() {
  const [open, setOpen] = useState(true)
  if (!open) {
    return <div data-testid="composer-closed" />
  }
  return (
    <SelectionComposer
      open
      selectionText="alpha beta"
      source={{
        materialId: '7',
        title: 'Notes',
        courseId: '3',
        nodeId: null,
        extractionVersion: 2,
      }}
      initialIntent="ask"
      onClose={() => setOpen(false)}
    />
  )
}

describe('AppShell global provider with chat closed', () => {
  beforeEach(() => {
    const createChatSession = vi.fn().mockResolvedValue({
      id: 's-new',
      public_id: 'uuid-new',
      course_id: '3',
      node_id: null,
      title: 'Selection chat',
    })
    const previewEvidence = vi.fn().mockResolvedValue(previewOut())
    const sendChatMessage = vi.fn().mockResolvedValue({
      user_message: { id: 'u1', role: 'user', markdown: '', citations: [] },
      job_id: 'job-1',
    })
    api.createChatSession = createChatSession
    api.previewEvidence = previewEvidence
    api.sendChatMessage = sendChatMessage
    api.courseTree = vi
      .fn()
      .mockResolvedValue([{ id: 'root', title: 'Calculus', is_root: true, children: [] }])
    api.listChatSessions = vi.fn().mockResolvedValue([])
    outletHolder.Component = LibraryComposerProbe
    useChatStore.setState({
      open: false,
      session: null,
      pendingSend: null,
      pendingTurns: {},
      viewerAsks: {},
      selectionAsks: {},
    })
    localStorage.clear()
  })

  test('a library composer previews and sends through the app provider while the chat panel is closed', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <AppShell />
      </QueryClientProvider>,
    )
    expect(
      await screen.findByRole('dialog', { name: 'Ask about this selection' }),
    ).toBeInTheDocument()
    expect(useChatStore.getState().open).toBe(false)
    expect(screen.queryByTestId('chat-panel')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('Provider: Local AI')).toBeInTheDocument()
    const send = screen.getByRole('button', { name: 'Approve & send' })
    await waitFor(() => expect(send).toBeEnabled())
    await act(async () => {
      fireEvent.click(send)
    })
    await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(1))
    expect(api.sendChatMessage).toHaveBeenCalledWith(
      's-new',
      '',
      undefined,
      expect.objectContaining({ approval_token: 'tok-secret' }),
    )
    expect(await screen.findByTestId('composer-closed')).toBeInTheDocument()
    await waitFor(() => expect(useChatStore.getState().session).toEqual({
      id: 's-new',
      publicId: 'uuid-new',
    }))
    expect(useChatStore.getState().open).toBe(true)
  })
})
