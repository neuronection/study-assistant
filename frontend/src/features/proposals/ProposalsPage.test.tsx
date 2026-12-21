import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { ApiError, type StudyProposal } from '@/lib/api'

import { ProposalsPage, ProposalsView } from './ProposalsPage'

expect.extend(matchers)

const listProposals = vi.fn()
const getProposal = vi.fn()
const approveProposal = vi.fn()
const rejectProposal = vi.fn()
const updateEvidenceRetention = vi.fn()
const navigateSpy = vi.fn()
let mockSearch: { proposal?: string } = {}

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listProposals: (...args: unknown[]) => listProposals(...args),
    getProposal: (...args: unknown[]) => getProposal(...args),
    approveProposal: (...args: unknown[]) => approveProposal(...args),
    rejectProposal: (...args: unknown[]) => rejectProposal(...args),
    updateEvidenceRetention: (...args: unknown[]) =>
      updateEvidenceRetention(...args),
  }
})

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    to,
    params,
    search,
    children,
    ...rest
  }: {
    to: string
    params?: { noteId?: string }
    search?: { from?: string }
    children: React.ReactNode
  } & Record<string, unknown>) => {
    const path = to.replace('$noteId', params?.noteId ?? '')
    const href = search?.from
      ? `${path}?from=${encodeURIComponent(search.from)}`
      : path
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    )
  },
  useNavigate: () => navigateSpy,
  useSearch: () => mockSearch,
}))

function makeProposal(overrides: Partial<StudyProposal> = {}): StudyProposal {
  return {
    id: 'p-1',
    kind: 'note',
    status: 'pending',
    created_via: 'external_harness',
    client_id: 'claude-code',
    client_kind: 'harness',
    binding_id: 'binding-1',
    course_id: 'course-1',
    course_title: 'Calculus',
    node_id: 'node-1',
    node_title: 'Limits',
    preview: {
      kind: 'note',
      title: 'Derivative notes',
      body_md: 'A derivative measures **rate of change**.',
      body_truncated: false,
      tags: ['limits'],
      card_kind: null,
      front_md: null,
      back_md: null,
      front_truncated: false,
      back_truncated: false,
    },
    evidence_links: [
      {
        handle: 'e0',
        ordinal: 0,
        evidence_id: 'ev-1',
        evidence: {
          id: 'ev-1',
          evidence_kind: 'material',
          safe_label: 'Lecture notes',
          retention: 'excerpt',
          quote: 'A derivative measures change.',
          quote_truncated: false,
          quote_bytes: 30,
          locator_schema_version: 1,
          locator: { chunk_id: 'chunk-1' },
          verification_state: 'exact',
          created_via: 'external_harness',
          material_id: 'material-1',
          created_at: '2026-12-19T09:00:00Z',
        },
      },
    ],
    approval_path: '/proposals?proposal=p-1',
    result_kind: null,
    result_id: null,
    stale_reason: null,
    created_at: '2026-12-19T10:00:00Z',
    expires_at: '2026-12-26T10:00:00Z',
    decided_at: null,
    ...overrides,
  }
}

function renderWithClient(node: React.ReactNode, client?: QueryClient) {
  const activeClient =
    client ??
    new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
  return {
    client: activeClient,
    ...render(
      <QueryClientProvider client={activeClient}>{node}</QueryClientProvider>,
    ),
  }
}

function renderView(selectedId: string | null = null, client?: QueryClient) {
  const onSelect = vi.fn()
  const view = renderWithClient(
    <ProposalsView selectedId={selectedId} onSelect={onSelect} />,
    client,
  )
  return { ...view, onSelect }
}

async function expectNoViolations(container: HTMLElement) {
  const results = await axe(container)
  const assertion = expect(results) as unknown as {
    toHaveNoViolations: () => void
  }
  assertion.toHaveNoViolations()
}

beforeEach(() => {
  vi.clearAllMocks()
  mockSearch = {}
  listProposals.mockResolvedValue({ items: [], next_cursor: null })
  getProposal.mockReset()
  approveProposal.mockReset()
  rejectProposal.mockReset()
  updateEvidenceRetention.mockReset()
  window.localStorage.clear()
  window.sessionStorage.clear()
})

describe('ProposalsView', () => {
  test('shows a stable loading state then an accessible empty state', async () => {
    let resolveList: (value: { items: StudyProposal[]; next_cursor: null }) => void =
      () => undefined
    listProposals.mockReturnValue(
      new Promise((resolve) => {
        resolveList = resolve
      }),
    )
    renderView()
    expect(await screen.findByTestId('proposals-list-loading')).toBeInTheDocument()
    expect(screen.getByText('Loading proposals…')).toBeInTheDocument()
    expect(screen.getByTestId('proposal-detail-empty')).toBeInTheDocument()
    resolveList({ items: [], next_cursor: null })
    expect(await screen.findByTestId('proposals-empty')).toBeInTheDocument()
    expect(screen.getByText('No proposals waiting')).toBeInTheDocument()
    expect(listProposals).toHaveBeenCalledWith(
      { status: 'pending', limit: 50 },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  test('lists pending proposals, switches to all statuses and selects a row', async () => {
    const user = userEvent.setup()
    const note = makeProposal()
    const card = makeProposal({
      id: 'p-2',
      kind: 'card',
      preview: {
        kind: 'card',
        title: null,
        body_md: null,
        body_truncated: false,
        tags: [],
        card_kind: 'card_basic',
        front_md: 'What is a limit?',
        back_md: 'Approaching a value.',
        front_truncated: false,
        back_truncated: false,
      },
      course_title: 'Analysis',
    })
    listProposals.mockResolvedValue({ items: [note, card], next_cursor: null })
    const { onSelect } = renderView()
    const list = await screen.findByTestId('proposals-list')
    expect(within(list).getByText('Derivative notes')).toBeInTheDocument()
    expect(within(list).getByText('What is a limit?')).toBeInTheDocument()
    expect(within(list).getByText('Calculus')).toBeInTheDocument()
    expect(within(list).getAllByText('Pending').length).toBeGreaterThan(0)

    await user.click(screen.getByTestId('proposal-row-p-2'))
    expect(onSelect).toHaveBeenCalledWith('p-2')

    await user.selectOptions(screen.getByLabelText('Show'), 'all')
    await waitFor(() =>
      expect(listProposals).toHaveBeenLastCalledWith(
        { limit: 50 },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    )
  })

  test('renders a deep-linked note with origin, evidence chips and inspector', async () => {
    const user = userEvent.setup()
    const proposal = makeProposal()
    listProposals.mockResolvedValue({ items: [proposal], next_cursor: null })
    getProposal.mockResolvedValue(proposal)
    renderView('p-1')
    const detail = await screen.findByTestId('proposal-detail')
    expect(within(detail).getAllByText('Derivative notes').length).toBeGreaterThan(0)
    expect(within(detail).getByTestId('proposal-preview-note').textContent).toContain(
      'A derivative measures rate of change.',
    )
    expect(within(detail).getByText('claude-code')).toBeInTheDocument()
    expect(within(detail).getByText('Harness')).toBeInTheDocument()
    expect(
      within(detail).getAllByText('External harness').length,
    ).toBeGreaterThan(0)
    expect(within(detail).getByText('Calculus')).toBeInTheDocument()
    expect(within(detail).getByText('Limits')).toBeInTheDocument()
    expect(within(detail).getByText('limits')).toBeInTheDocument()
    expect(within(detail).getByText('Pending')).toBeInTheDocument()
    expect(getProposal).toHaveBeenCalledWith('p-1', expect.any(Object))

    const evidence = within(detail).getByTestId('proposal-evidence')
    const chip = within(evidence).getByRole('button', {
      name: /Evidence e0: Lecture notes/,
    })
    await user.click(chip)
    const inspector = await screen.findByRole('dialog', { name: 'Evidence e0' })
    expect(inspector).toHaveTextContent('A derivative measures change.')
    expect(screen.queryByRole('button', { name: 'Make card' })).not.toBeInTheDocument()
    expect(document.body.textContent).not.toContain('token')
  })

  test('renders card front/back inertly with no scripts, images or links from untrusted markdown', async () => {
    const malicious = makeProposal({
      id: 'p-card',
      kind: 'card',
      preview: {
        kind: 'card',
        title: null,
        body_md: null,
        body_truncated: false,
        tags: [],
        card_kind: 'card_basic',
        front_md:
          '<script>alert(1)</script>![diagram](https://evil.example/a.png)[click](javascript:alert(2)) **question**',
        back_md: '<svg onload="alert(3)"></svg> answer',
        front_truncated: true,
        back_truncated: false,
      },
    })
    listProposals.mockResolvedValue({ items: [malicious], next_cursor: null })
    getProposal.mockResolvedValue(malicious)
    const { container } = renderView('p-card')
    const preview = await screen.findByTestId('proposal-preview-card')
    expect(within(preview).getByText('Front')).toBeInTheDocument()
    expect(within(preview).getByText('Back')).toBeInTheDocument()
    expect(within(preview).getByText('basic')).toBeInTheDocument()
    expect(within(preview).getAllByText(/Preview truncated/).length).toBeGreaterThan(0)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(preview.querySelector('svg')).toBeNull()
    expect(preview.querySelector('a')).toBeNull()
    expect(preview.querySelector('a[href^="javascript"]')).toBeNull()
    expect(preview.textContent).toContain('question')
  })

  test('shows not-found for a deep link with a back action', async () => {
    const user = userEvent.setup()
    listProposals.mockResolvedValue({ items: [], next_cursor: null })
    getProposal.mockRejectedValue(
      new ApiError('missing', 404, { code: 'proposal_not_found' }, {
        code: 'proposal_not_found',
        requestId: 'req-404',
      }),
    )
    const { onSelect } = renderView('missing')
    const panel = await screen.findByTestId('proposals-detail-error-not-found')
    expect(within(panel).getByText('Proposal not found')).toBeInTheDocument()
    expect(within(panel).getByText('req-404')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Back to proposals' }))
    expect(onSelect).toHaveBeenCalledWith(null)
  })

  test.each([
    [
      'session-expired',
      new ApiError('expired', 401),
      null,
      'Your session has expired',
      false,
    ],
    [
      'wrong-profile',
      new ApiError(
        'profile',
        403,
        { code: 'forbidden_profile', message: 'profile not allowed' },
        { code: 'forbidden_profile', requestId: 'req-profile' },
      ),
      'req-profile',
      "This profile isn't available",
      false,
    ],
    [
      'forbidden',
      new ApiError('no', 403, 'not allowed'),
      null,
      'Not allowed',
      false,
    ],
    [
      'store-unavailable',
      new ApiError(
        'not ready',
        503,
        { code: 'epoch_unavailable', message: 'not ready' },
        { code: 'epoch_unavailable', requestId: 'req-503' },
      ),
      'req-503',
      'Proposal store is unavailable',
      true,
    ],
    [
      'validation',
      new ApiError('bad', 422, 'bad'),
      null,
      'Check the request',
      false,
    ],
    [
      'error',
      new ApiError('boom', 500, 'boom', { requestId: 'req-500' }),
      'req-500',
      'Something went wrong',
      true,
    ],
  ] as const)(
    'maps list failure %s to a dedicated state',
    async (kind, error, requestId, title, retriable) => {
      listProposals.mockRejectedValue(error)
      renderView()
      const panel = await screen.findByTestId(`proposals-list-error-${kind}`)
      expect(within(panel).getByText(title)).toBeInTheDocument()
      if (requestId) {
        expect(within(panel).getByText(requestId)).toBeInTheDocument()
      }
      expect(within(panel).queryByRole('button', { name: 'Retry' }) !== null).toBe(
        retriable,
      )
    },
  )

  test('shows offline state when a network failure occurs while offline, then retries', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: false })
    listProposals
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ items: [], next_cursor: null })
    renderView()
    const panel = await screen.findByTestId('proposals-list-error-offline')
    expect(within(panel).getByText("You're offline")).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('proposals-empty')).toBeInTheDocument()
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true })
  })

  test.each([
    ['stale', 'duplicate_card', 'Out of date', 'An identical card already exists in this topic.'],
    ['expired', 'ttl_expired', 'Expired', 'The 7-day approval window elapsed.'],
    ['rejected', null, 'Rejected', 'Rejected — nothing was created.'],
  ] as const)(
    'renders %s proposals without approval actions or evidence leaks',
    async (status, reason, statusLabel, hint) => {
      const proposal = makeProposal({
        status,
        stale_reason: reason,
        decided_at: '2026-12-20T10:00:00Z',
      })
      listProposals.mockResolvedValue({ items: [], next_cursor: null })
      getProposal.mockResolvedValue(proposal)
      renderView('p-1')
      const detail = await screen.findByTestId('proposal-detail')
      expect(within(detail).getByText(statusLabel)).toBeInTheDocument()
      expect(within(detail).getByText(new RegExp(hint.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))).toBeInTheDocument()
      expect(within(detail).queryByTestId('proposal-approve')).not.toBeInTheDocument()
      expect(within(detail).queryByTestId('proposal-reject')).not.toBeInTheDocument()
      expect(document.body.textContent).not.toContain('TOKEN_SENTINEL')
    },
  )

  test('approves behind a focus-trapped confirmation with busy state, no optimistic success and a result link', async () => {
    const user = userEvent.setup()
    const pending = makeProposal()
    const approved = makeProposal({
      status: 'approved',
      result_kind: 'note',
      result_id: 'note-42',
      decided_at: '2026-12-20T10:00:00Z',
    })
    listProposals.mockResolvedValue({ items: [pending], next_cursor: null })
    getProposal.mockResolvedValue(pending)
    let resolveApprove: (value: StudyProposal) => void = () => undefined
    approveProposal.mockReturnValue(
      new Promise((resolve) => {
        resolveApprove = resolve
      }),
    )
    const hrefBefore = window.location.href
    renderView('p-1')
    const detail = await screen.findByTestId('proposal-detail')

    await user.click(within(detail).getByTestId('proposal-approve'))
    const dialog = await screen.findByRole('dialog', { name: 'Approve this proposal?' })
    expect(dialog.contains(document.activeElement)).toBe(true)
    expect(dialog).toHaveTextContent('Derivative notes')
    expect(dialog).toHaveTextContent('Calculus')
    expect(dialog).toHaveTextContent('No AI model runs')
    expect(dialog.className).toContain('proposal-dialog')
    const close = dialog.querySelector(':scope > button[aria-label]')
    expect(close).not.toBeNull()
    for (const button of Array.from(dialog.querySelectorAll('button'))) {
      if (button === close) continue
      expect(button.className).toContain('min-h-11')
    }

    const confirm = within(dialog).getByRole('button', { name: 'Approve' })
    await user.click(confirm)
    expect(approveProposal).toHaveBeenCalledWith('p-1')
    expect(within(dialog).getByRole('button', { name: /Approving/ })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled()
    expect(within(detail).getByText('Pending')).toBeInTheDocument()
    expect(within(detail).queryByTestId('proposal-success')).not.toBeInTheDocument()

    resolveApprove(approved)
    await waitFor(() =>
      expect(within(detail).getByText('Approved')).toBeInTheDocument(),
    )
    expect(within(detail).getByTestId('proposal-success')).toHaveTextContent(
      'Note created.',
    )
    const link = within(detail).getByTestId('proposal-result-link')
    expect(link).toHaveAttribute('href', expect.stringContaining('/note/note-42'))
    expect(within(detail).queryByTestId('proposal-approve')).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(window.location.href).toBe(hrefBefore)
    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)
    expect(document.body.textContent).toContain('Note created.')
  })

  test('rejects behind confirmation and links approved cards to review', async () => {
    const user = userEvent.setup()
    const pending = makeProposal()
    const rejected = makeProposal({
      status: 'rejected',
      decided_at: '2026-12-20T10:00:00Z',
    })
    listProposals.mockResolvedValue({ items: [pending], next_cursor: null })
    getProposal.mockResolvedValueOnce(pending).mockResolvedValue(rejected)
    rejectProposal.mockResolvedValue(rejected)
    const { unmount } = renderView('p-1')
    const detail = await screen.findByTestId('proposal-detail')

    await user.click(within(detail).getByTestId('proposal-reject'))
    const dialog = await screen.findByRole('dialog', { name: 'Reject this proposal?' })
    expect(dialog).toHaveTextContent('nothing will be created')
    await user.click(within(dialog).getByRole('button', { name: 'Reject' }))
    await waitFor(() =>
      expect(within(detail).getByTestId('proposal-success')).toHaveTextContent(
        'Proposal rejected. Nothing was created.',
      ),
    )
    expect(within(detail).getByText('Rejected')).toBeInTheDocument()
    expect(within(detail).queryByTestId('proposal-reject')).not.toBeInTheDocument()
    unmount()

    const cardPending = makeProposal({
      id: 'p-card',
      kind: 'card',
      preview: {
        kind: 'card',
        title: null,
        body_md: null,
        body_truncated: false,
        tags: [],
        card_kind: 'card_basic',
        front_md: 'Front',
        back_md: 'Back',
        front_truncated: false,
        back_truncated: false,
      },
    })
    const cardApproved = makeProposal({
      ...cardPending,
      status: 'approved',
      result_kind: 'card',
      result_id: 'card-9',
      decided_at: '2026-12-20T10:00:00Z',
    })
    getProposal.mockReset().mockResolvedValueOnce(cardPending).mockResolvedValue(cardApproved)
    approveProposal.mockResolvedValue(cardApproved)
    const { onSelect } = renderView('p-card')
    const cardDetail = await screen.findByTestId('proposal-detail')
    await user.click(within(cardDetail).getByTestId('proposal-approve'))
    const cardDialog = await screen.findByRole('dialog', { name: 'Approve this proposal?' })
    expect(cardDialog).toHaveTextContent('creates a card')
    expect(cardDialog).toHaveTextContent('review schedule is not changed')
    await user.click(within(cardDialog).getByRole('button', { name: 'Approve' }))
    await waitFor(() =>
      expect(within(cardDetail).getByTestId('proposal-success')).toHaveTextContent(
        'Card created.',
      ),
    )
    expect(within(cardDetail).getByTestId('proposal-result-link')).toHaveAttribute(
      'href',
      '/review',
    )
    expect(onSelect).not.toHaveBeenCalled()
  })

  test.each([
    [
      'proposal_stale',
      'stale',
      'This proposal is out of date',
      makeProposal({
        status: 'stale',
        stale_reason: 'duplicate_card',
        decided_at: '2026-12-20T10:00:00Z',
      }),
      'Out of date',
    ],
    [
      'proposal_expired',
      'expired',
      'This proposal has expired',
      makeProposal({
        status: 'expired',
        stale_reason: 'ttl_expired',
        decided_at: '2026-12-20T10:00:00Z',
      }),
      'Expired',
    ],
    [
      'proposal_rejected',
      'rejected',
      'This proposal was rejected',
      makeProposal({
        status: 'rejected',
        decided_at: '2026-12-20T10:00:00Z',
      }),
      'Rejected',
    ],
  ] as const)(
    'refetches and explains %s conflicts without creating anything',
    async (code, kind, title, refreshed, statusLabel) => {
      const user = userEvent.setup()
      const pending = makeProposal()
      listProposals.mockResolvedValue({ items: [pending], next_cursor: null })
      getProposal.mockResolvedValueOnce(pending).mockResolvedValue(refreshed)
      approveProposal.mockRejectedValue(
        new ApiError('conflict', 409, { code }, { code, requestId: 'req-409' }),
      )
      renderView('p-1')
      const detail = await screen.findByTestId('proposal-detail')
      await user.click(within(detail).getByTestId('proposal-approve'))
      const dialog = await screen.findByRole('dialog')
      await user.click(within(dialog).getByRole('button', { name: 'Approve' }))
      const panel = await screen.findByTestId(`proposal-action-error-${kind}`)
      expect(within(panel).getByText(title)).toBeInTheDocument()
      expect(within(panel).getByText('req-409')).toBeInTheDocument()
      await waitFor(() => expect(getProposal).toHaveBeenCalledTimes(2))
      expect(within(detail).getByText(statusLabel)).toBeInTheDocument()
      expect(within(detail).queryByTestId('proposal-approve')).not.toBeInTheDocument()
      expect(within(detail).queryByTestId('proposal-result-link')).not.toBeInTheDocument()
    },
  )

  test('handles reject conflict by refetching the approved state', async () => {
    const user = userEvent.setup()
    const pending = makeProposal()
    const approved = makeProposal({
      status: 'approved',
      result_kind: 'note',
      result_id: 'note-1',
      decided_at: '2026-12-20T10:00:00Z',
    })
    listProposals.mockResolvedValue({ items: [pending], next_cursor: null })
    getProposal.mockResolvedValueOnce(pending).mockResolvedValue(approved)
    rejectProposal.mockRejectedValue(
      new ApiError('conflict', 409, { code: 'proposal_conflict' }, {
        code: 'proposal_conflict',
        requestId: 'req-reject-conflict',
      }),
    )
    renderView('p-1')
    const detail = await screen.findByTestId('proposal-detail')
    await user.click(within(detail).getByTestId('proposal-reject'))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Reject' }))
    const panel = await screen.findByTestId('proposal-action-error-conflict')
    expect(within(panel).getByText('This proposal changed')).toBeInTheDocument()
    await waitFor(() => expect(getProposal).toHaveBeenCalledTimes(2))
    expect(within(detail).getByText('Approved')).toBeInTheDocument()
    expect(within(detail).getByTestId('proposal-result-link')).toBeInTheDocument()
  })

  test('page wrapper reads the deep link and updates the search on selection', async () => {
    const user = userEvent.setup()
    const proposal = makeProposal()
    mockSearch = { proposal: 'p-1' }
    listProposals.mockResolvedValue({ items: [proposal], next_cursor: null })
    getProposal.mockResolvedValue(proposal)
    renderWithClient(<ProposalsPage />)
    await screen.findByTestId('proposal-detail')
    expect(getProposal).toHaveBeenCalledWith('p-1', expect.any(Object))
    await user.click(screen.getByRole('button', { name: 'Close proposal' }))
    expect(navigateSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        to: '/proposals',
        replace: true,
        search: expect.any(Function),
      }),
    )
    const call = navigateSpy.mock.calls[0][0] as {
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(call.search({ proposal: 'p-1' })).toEqual({ proposal: undefined })
  })

  test('loads older proposals with next_cursor while keeping the filter, busy state and deep link', async () => {
    const user = userEvent.setup()
    const first = makeProposal({ id: 'p-1' })
    const older = makeProposal({
      id: 'p-older',
      preview: {
        ...first.preview,
        title: 'Older proposal',
      },
    })
    let resolveOlder: (value: {
      items: StudyProposal[]
      next_cursor: null
    }) => void = () => undefined
    listProposals
      .mockResolvedValueOnce({ items: [first], next_cursor: 'cursor-2' })
      .mockReturnValueOnce(
        new Promise((resolve) => {
          resolveOlder = resolve
        }),
      )
    getProposal.mockResolvedValue(first)
    renderView('p-1')
    await screen.findByTestId('proposal-detail')
    const button = await screen.findByTestId('proposals-load-more')
    expect(button).toHaveTextContent('Load more')
    expect(button.className).toContain('min-h-11')
    await user.click(button)
    await waitFor(() =>
      expect(listProposals).toHaveBeenLastCalledWith(
        { status: 'pending', limit: 50, cursor: 'cursor-2' },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    )
    expect(button).toBeDisabled()
    expect(button).toHaveTextContent('Loading more…')
    resolveOlder({ items: [older], next_cursor: null })
    expect(await screen.findByTestId('proposal-row-p-older')).toBeInTheDocument()
    expect(screen.getByTestId('proposal-row-p-1')).toBeInTheDocument()
    expect(screen.queryByTestId('proposals-load-more')).not.toBeInTheDocument()
    expect(getProposal).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('proposal-detail')).toHaveTextContent('Derivative notes')
  })

  test('renders the complete detail body for review even when the list preview is truncated', async () => {
    const longBody = `BEGIN_FULL_REVIEW ${'LONG_REVIEW_SENTENCE '.repeat(260)}END_FULL_REVIEW <script>alert(1)</script> ![x](https://evil.example/a.png) [link](javascript:alert(2))`
    expect(longBody.length).toBeGreaterThan(5000)
    const listProposal = makeProposal({
      preview: {
        ...makeProposal().preview,
        body_md: 'BEGIN_FULL_REVIEW truncated list preview',
        body_truncated: true,
      },
    })
    const detailProposal = makeProposal({
      preview: {
        ...listProposal.preview,
        body_md: longBody,
        body_truncated: false,
      },
    })
    listProposals.mockResolvedValue({ items: [listProposal], next_cursor: null })
    getProposal.mockResolvedValue(detailProposal)
    const { container } = renderView('p-1')
    const detail = await screen.findByTestId('proposal-detail')
    const preview = within(detail).getByTestId('proposal-preview-note')
    expect(preview.textContent).toContain('BEGIN_FULL_REVIEW')
    expect(preview.textContent).toContain('END_FULL_REVIEW')
    expect(preview.textContent).toContain('LONG_REVIEW_SENTENCE')
    expect(within(detail).queryByText(/Preview truncated/)).not.toBeInTheDocument()
    const scroll = within(detail).getByTestId('proposal-note-body-scroll')
    expect(scroll.className).toContain('overflow-y-auto')
    expect(within(detail).getByTestId('proposal-approve')).toBeEnabled()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(preview.querySelector('svg')).toBeNull()
    expect(preview.querySelector('a')).toBeNull()
  })

  test('renders complete card front and back from the detail record before approval', async () => {
    const longFront = `CARD_FRONT_BEGIN ${'FRONT_TEXT '.repeat(500)}CARD_FRONT_END`
    const longBack = `CARD_BACK_BEGIN ${'BACK_TEXT '.repeat(500)}CARD_BACK_END`
    expect(longFront.length).toBeGreaterThan(5000)
    expect(longBack.length).toBeGreaterThan(5000)
    const card = makeProposal({
      id: 'p-card-full',
      kind: 'card',
      preview: {
        kind: 'card',
        title: null,
        body_md: null,
        body_truncated: false,
        tags: [],
        card_kind: 'card_basic',
        front_md: longFront,
        back_md: longBack,
        front_truncated: false,
        back_truncated: false,
      },
    })
    listProposals.mockResolvedValue({ items: [card], next_cursor: null })
    getProposal.mockResolvedValue(card)
    renderView('p-card-full')
    const detail = await screen.findByTestId('proposal-detail')
    const preview = within(detail).getByTestId('proposal-preview-card')
    expect(preview.textContent).toContain('CARD_FRONT_BEGIN')
    expect(preview.textContent).toContain('CARD_FRONT_END')
    expect(preview.textContent).toContain('CARD_BACK_BEGIN')
    expect(preview.textContent).toContain('CARD_BACK_END')
    expect(within(detail).queryByText(/Preview truncated/)).not.toBeInTheDocument()
    expect(within(preview).getByTestId('proposal-card-scroll').className).toContain(
      'overflow-y-auto',
    )
    expect(within(detail).getByTestId('proposal-approve')).toBeEnabled()
  })

  test('downgrading evidence from the proposal inspector scrubs proposal caches across offline remount and failed refetch', async () => {
    const user = userEvent.setup()
    const client = new QueryClient({
      defaultOptions: {
        queries: {
          retry: false,
          refetchOnMount: false,
          refetchOnWindowFocus: false,
        },
      },
    })
    const stale = makeProposal()
    stale.evidence_links = [
      {
        ...stale.evidence_links[0],
        evidence: {
          ...stale.evidence_links[0].evidence,
          quote: 'PROPOSAL_OLD_QUOTE',
          quote_bytes: 19,
          locator: { coordinate_space: 'chunk', chunk_id: 'proposal-old-chunk' },
        },
      },
    ]
    const maskedEvidence = {
      ...stale.evidence_links[0].evidence,
      retention: 'redacted' as const,
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    }
    const masked = makeProposal({
      ...stale,
      evidence_links: [
        {
          ...stale.evidence_links[0],
          evidence: maskedEvidence,
        },
      ],
    })
    let serverProposal = stale
    listProposals.mockImplementation(async () => ({
      items: [serverProposal],
      next_cursor: null,
    }))
    getProposal.mockImplementation(async () => serverProposal)
    updateEvidenceRetention.mockImplementation(async () => {
      serverProposal = masked
      return maskedEvidence
    })

    const first = renderView('p-1', client)
    const detail = await screen.findByTestId('proposal-detail')
    await user.click(
      within(detail).getByRole('button', { name: /Evidence e0: Lecture notes/ }),
    )
    const inspector = await screen.findByRole('dialog', { name: 'Evidence e0' })
    expect(inspector).toHaveTextContent('PROPOSAL_OLD_QUOTE')
    await user.click(within(inspector).getByRole('button', { name: 'Redact source' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Change retention to Redacted?',
    })
    await user.click(
      within(confirm).getByRole('button', { name: 'Redact source' }),
    )
    expect(
      await screen.findByText('Retention updated to Redacted.'),
    ).toBeInTheDocument()
    await user.click(
      within(screen.getByRole('dialog', { name: 'Evidence e0' })).getByRole(
        'button',
        { name: 'Close' },
      ),
    )
    await waitFor(() => {
      const dump = JSON.stringify(
        client.getQueryCache().getAll().map((query) => query.state.data),
      )
      expect(dump).not.toContain('PROPOSAL_OLD_QUOTE')
      expect(dump).not.toContain('proposal-old-chunk')
      expect(dump).toContain('Derivative notes')
    })
    first.unmount()

    Object.defineProperty(navigator, 'onLine', { configurable: true, value: false })
    listProposals.mockRejectedValue(new TypeError('Failed to fetch'))
    getProposal.mockRejectedValue(new TypeError('Failed to fetch'))
    const second = renderView('p-1', client)
    const remounted = await screen.findByTestId('proposal-detail')
    expect(remounted).toHaveTextContent('Derivative notes')
    await user.click(
      within(remounted).getByRole('button', { name: /Evidence e0: Lecture notes/ }),
    )
    const remountedInspector = await screen.findByRole('dialog', {
      name: 'Evidence e0',
    })
    expect(remountedInspector).not.toHaveTextContent('PROPOSAL_OLD_QUOTE')
    expect(remountedInspector).not.toHaveTextContent('proposal-old-chunk')
    expect(remountedInspector).toHaveTextContent('No quote is stored for this retention.')
    expect(remountedInspector).toHaveTextContent('No source locator')
    await user.click(
      within(remountedInspector).getByRole('button', { name: 'Close' }),
    )
    await client.refetchQueries({ queryKey: ['study-proposal'] })
    await waitFor(() => {
      const dump = JSON.stringify(
        client.getQueryCache().getAll().map((query) => query.state.data),
      )
      expect(dump).not.toContain('PROPOSAL_OLD_QUOTE')
      expect(dump).not.toContain('proposal-old-chunk')
    })
    expect(document.body.textContent).not.toContain('PROPOSAL_OLD_QUOTE')
    expect(document.body.textContent).not.toContain('proposal-old-chunk')
    second.unmount()
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true })
  })

  test('has no axe violations with a list and detail rendered', async () => {
    const proposal = makeProposal()
    listProposals.mockResolvedValue({ items: [proposal], next_cursor: null })
    getProposal.mockResolvedValue(proposal)
    const { container } = renderView('p-1')
    await screen.findByTestId('proposal-detail')
    await expectNoViolations(container)
  })
})
