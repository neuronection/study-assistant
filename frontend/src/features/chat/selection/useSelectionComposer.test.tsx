import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { StudyChatProvider } from '@/features/chat/useStudyChat'
import { ApiError } from '@/lib/api'
import type { SourceSelectionRef } from '@/lib/sourceLocator'
import {
  useSelectionComposer,
  type SelectionComposerSource,
  type UseSelectionComposerOptions,
} from './useSelectionComposer'

const listCourses = vi.fn()
const listChatSessions = vi.fn()
const courseTree = vi.fn()
const createChatSession = vi.fn()
const previewEvidence = vi.fn()
const sendChatMessage = vi.fn()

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
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/' } }),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a>,
}))

const baseLocator = {
  coordinate_space: 'source',
  format_id: 'code',
  revision_id: 'rev-1',
  revision_key: 'sha-1',
  unit_key: 'code',
  start_byte: 6,
  end_byte: 10,
  line_start: 1,
  line_end: 2,
}

const sourceRef: SourceSelectionRef = {
  materialId: 'm1',
  revisionId: 'rev-1',
  revisionKey: 'sha-1',
  unitKey: 'code',
  startByte: 6,
  endByte: 10,
}

const source: SelectionComposerSource = {
  materialId: 'm1',
  title: 'main.py',
  courseId: '3',
  nodeId: null,
  extractionVersion: null,
  source: sourceRef,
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
      locator: baseLocator,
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

function renderComposer(options: Partial<UseSelectionComposerOptions> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onClose = vi.fn()
  const hook = renderHook(
    (props: UseSelectionComposerOptions) => useSelectionComposer(props),
    {
      initialProps: {
        open: true,
        selectionText: 'beta',
        source,
        initialIntent: 'ask' as const,
        onClose,
        ...options,
      },
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>
          <StudyChatProvider sessionId={null}>{children}</StudyChatProvider>
        </QueryClientProvider>
      ),
    },
  )
  return { ...hook, onClose }
}

describe('useSelectionComposer source selections', () => {
  beforeEach(() => {
    vi.resetAllMocks()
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

  test('preview and send builders send source_selection only', async () => {
    const { result } = renderComposer()
    await waitFor(() => expect(result.current.courseId).toBe('3'))
    await act(async () => {
      await result.current.runPreview()
    })
    expect(previewEvidence).toHaveBeenCalledTimes(1)
    const previewInput = (
      previewEvidence.mock.calls[0]?.[0] as { input: Record<string, unknown> }
    ).input
    expect(previewInput).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'rev-1',
      unit_key: 'code',
      start_byte: 6,
      end_byte: 10,
    })
    expect(previewInput).not.toHaveProperty('text')
    expect(previewInput).not.toHaveProperty('label')
    await waitFor(() => expect(result.current.canSend).toBe(true))

    await act(async () => {
      await result.current.send()
    })
    expect(sendChatMessage).toHaveBeenCalledTimes(1)
    const sendOptions = sendChatMessage.mock.calls[0]?.[3] as {
      input: Record<string, unknown>
    }
    expect(sendOptions.input).toEqual(previewInput)
    expect(sendOptions.input).not.toHaveProperty('text')
    expect(sendOptions.input).not.toHaveProperty('label')
  })

  test('changing the source revision or range invalidates the preview and approval', async () => {
    const { result, rerender } = renderComposer()
    await waitFor(() => expect(result.current.courseId).toBe('3'))
    await act(async () => {
      await result.current.runPreview()
    })
    await waitFor(() => expect(result.current.canSend).toBe(true))
    expect(result.current.preview).not.toBeNull()

    rerender({
      open: true,
      selectionText: 'beta',
      source: {
        ...source,
        source: { ...sourceRef, revisionId: 'rev-2', revisionKey: 'sha-2' },
      },
      initialIntent: 'ask',
      onClose: vi.fn(),
    })
    await waitFor(() => expect(result.current.preview).toBeNull())
    expect(result.current.canSend).toBe(false)

    previewEvidence.mockResolvedValueOnce(
      previewOut({
        evidence: {
          ...previewOut().evidence,
          revision_key: 'sha-2',
          locator: {
            ...(previewOut().evidence as { locator: Record<string, unknown> }).locator,
            revision_id: 'rev-2',
            revision_key: 'sha-2',
          },
        },
      }),
    )
    await act(async () => {
      await result.current.runPreview()
    })
    await waitFor(() => expect(result.current.canSend).toBe(true))
    rerender({
      open: true,
      selectionText: 'beta',
      source: {
        ...source,
        source: { ...sourceRef, startByte: 4, endByte: 8 },
      },
      initialIntent: 'ask',
      onClose: vi.fn(),
    })
    await waitFor(() => expect(result.current.preview).toBeNull())
    expect(result.current.canSend).toBe(false)
  })

  test.each([
    ['missing locator', { locator: null }],
    ['non-source coordinate space', { locator: { ...baseLocator, coordinate_space: 'chunk' } }],
    ['revision_id mismatch', { locator: { ...baseLocator, revision_id: 'rev-other' } }],
    ['revision_key mismatch', { locator: { ...baseLocator, revision_key: 'sha-other' } }],
    ['evidence revision_key mismatch', { revision_key: 'sha-other' }],
    ['unit mismatch', { locator: { ...baseLocator, unit_key: 'other' } }],
    ['start mismatch', { locator: { ...baseLocator, start_byte: 4 } }],
    ['end mismatch', { locator: { ...baseLocator, end_byte: 12 } }],
  ] as const)('rejects a source preview with %s and clears approval', async (_name, overrides) => {
    previewEvidence.mockResolvedValueOnce(
      previewOut({
        evidence: {
          ...previewOut().evidence,
          ...overrides,
        },
      }),
    )
    const { result } = renderComposer()
    await waitFor(() => expect(result.current.courseId).toBe('3'))
    await act(async () => {
      await result.current.runPreview()
    })
    expect(result.current.preview).toBeNull()
    expect(result.current.canSend).toBe(false)
    expect(result.current.previewError).toMatchObject({
      kind: 'definitive',
      code: 'validation_error',
    })
    await act(async () => {
      await result.current.send()
    })
    expect(sendChatMessage).not.toHaveBeenCalled()
  })

  test('stale source revision preview surfaces source_revision_stale', async () => {
    previewEvidence.mockRejectedValueOnce(
      new ApiError('stale', 409, null, { code: 'source_revision_stale' }),
    )
    const { result } = renderComposer()
    await waitFor(() => expect(result.current.courseId).toBe('3'))
    await act(async () => {
      await result.current.runPreview()
    })
    expect(result.current.previewError).toMatchObject({
      code: 'source_revision_stale',
      kind: 'definitive',
    })
    expect(result.current.canSend).toBe(false)
  })
})
