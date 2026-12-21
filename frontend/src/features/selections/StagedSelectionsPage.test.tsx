import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import {
  ApiError,
  setActiveProfile,
  type EvidenceOut,
  type StagedSelectionItem,
  type StagedSelectionPreview,
} from '@/lib/api'

import { StagedSelectionsPage, StagedSelectionsView } from './StagedSelectionsPage'

expect.extend(matchers)

const listStagedSelections = vi.fn()
const getStagedSelection = vi.fn()
const claimStagedSelection = vi.fn()
const consumeStagedSelection = vi.fn()
const discardStagedSelection = vi.fn()
const getEvidence = vi.fn()
const getMcpServerDescriptor = vi.fn()
const navigateSpy = vi.fn()
let mockSearch: { receipt?: string } = {}

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listStagedSelections: (...args: unknown[]) => listStagedSelections(...args),
    getStagedSelection: (...args: unknown[]) => getStagedSelection(...args),
    claimStagedSelection: (...args: unknown[]) => claimStagedSelection(...args),
    consumeStagedSelection: (...args: unknown[]) => consumeStagedSelection(...args),
    discardStagedSelection: (...args: unknown[]) => discardStagedSelection(...args),
    getEvidence: (...args: unknown[]) => getEvidence(...args),
    getMcpServerDescriptor: () => getMcpServerDescriptor(),
  }
})

vi.mock('@/features/chat/selection/EvidenceInspector', () => ({
  EvidenceInspectorDialog: ({
    link,
    onClose,
  }: {
    link: { handle: string; evidence: EvidenceOut }
    onClose: () => void
  }) => (
    <div role="dialog" aria-label={`Evidence ${link.handle}`}>
      <span>{link.evidence.safe_label}</span>
      <button type="button" onClick={onClose}>
        Close evidence
      </button>
    </div>
  ),
}))

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigateSpy,
  useSearch: () => mockSearch,
  Link: ({
    to,
    children,
    ...rest
  }: {
    to: string
    children: React.ReactNode
  } & Record<string, unknown>) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}))

function makeItem(overrides: Partial<StagedSelectionItem> = {}): StagedSelectionItem {
  return {
    id: 'receipt-1',
    status: 'staged',
    expire_reason: null,
    created_via: 'external_harness',
    client_id: 'claude-code',
    client_kind: 'harness',
    intent: 'explain',
    selection_kind: 'text',
    has_question: true,
    byte_size: 42,
    suggested_course_id: null,
    suggested_node_id: null,
    claim_path: '/selections?receipt=receipt-1',
    result_evidence_id: null,
    created_at: '2026-12-20T10:00:00Z',
    expires_at: '2099-01-01T00:00:00Z',
    claimed_at: null,
    decided_at: null,
    ...overrides,
  }
}

function makePreview(
  overrides: Partial<StagedSelectionPreview> = {},
): StagedSelectionPreview {
  return {
    receipt_id: 'receipt-1',
    status: 'claimed',
    expires_at: '2099-01-01T00:00:00Z',
    intent: 'explain',
    question: 'Why does this hold?',
    selection: {
      kind: 'text',
      label: 'Lecture excerpt',
      text: 'Plain selection text',
      redacted: false,
      locator: {
        start: [2, 0],
        end: [3, 4],
        revision: 'snapshot',
        unit_id: 'unit-1',
      },
    },
    client: { client_id: 'claude-code', client_kind: 'harness' },
    suggested_course_id: 'course-suggested',
    suggested_node_id: 'node-suggested',
    created_via: 'external_harness',
    provenance: {
      created_via: 'external_harness',
      client_binding_id: 'binding-1',
    },
    ...overrides,
  }
}

function makeEvidence(overrides: Partial<EvidenceOut> = {}): EvidenceOut {
  return {
    id: 'ev-result-1',
    evidence_kind: 'receipt',
    safe_label: 'Lecture excerpt',
    retention: 'reference_only',
    quote: null,
    quote_truncated: false,
    quote_bytes: 0,
    locator_schema_version: 3,
    locator: null,
    verification_state: 'unverified',
    created_via: 'external_harness',
    client_binding_id: 'binding-1',
    created_at: '2026-12-20T10:02:00Z',
    ...overrides,
  }
}

const DESCRIPTOR = {
  name: 'study-assistant',
  version: '0.18.0',
  command: 'python -m studyassistant mcp',
  transport: 'stdio',
  instructions: 'Local read-only study access.',
  remote_enabled: false,
  local_only: true,
  stage_enabled: true,
  stage_platform_supported: true,
  descriptor_path: '/api/v1/mcp-server/descriptor',
  pairing_path: '/api/v1/me/mcp-clients/pair',
  exchange_path: '/api/v1/me/mcp-clients/exchange',
  tools: [],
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
    <StagedSelectionsView selectedId={selectedId} onSelect={onSelect} />,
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

function storageSnapshot(storage: Storage) {
  return Object.keys(storage)
    .sort()
    .map((key) => [key, storage.getItem(key)])
}

beforeEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
  setActiveProfile(null)
  mockSearch = {}
  window.localStorage.clear()
  window.sessionStorage.clear()
  Object.defineProperty(navigator, 'onLine', {
    configurable: true,
    value: true,
  })
  getMcpServerDescriptor.mockReset().mockResolvedValue(DESCRIPTOR)
  listStagedSelections.mockResolvedValue({ items: [], next_cursor: null })
  getStagedSelection.mockReset()
  claimStagedSelection.mockReset()
  consumeStagedSelection.mockReset()
  discardStagedSelection.mockReset()
  getEvidence.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
  setActiveProfile(null)
  vi.unstubAllGlobals()
})

describe('StagedSelectionsView', () => {
  test('shows loading then an accessible empty pending state and requests pending rows', async () => {
    let resolveList: (value: { items: StagedSelectionItem[]; next_cursor: null }) => void =
      () => undefined
    listStagedSelections.mockReturnValue(
      new Promise((resolve) => {
        resolveList = resolve
      }),
    )
    renderView()
    expect(await screen.findByTestId('selections-list-loading')).toBeInTheDocument()
    expect(screen.getByText('Loading staged selections…')).toBeInTheDocument()
    expect(screen.getByTestId('selection-detail-empty')).toBeInTheDocument()
    resolveList({ items: [], next_cursor: null })
    expect(await screen.findByTestId('selections-empty')).toBeInTheDocument()
    expect(screen.getByText('No staged selections waiting')).toBeInTheDocument()
    expect(listStagedSelections).toHaveBeenCalledWith(
      { status: 'pending', limit: 50 },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  test('lists metadata, filters all statuses, loads more and selects a row without content', async () => {
    const user = userEvent.setup()
    const item = makeItem({ suggested_course_id: 'course-1' })
    listStagedSelections
      .mockResolvedValueOnce({ items: [item], next_cursor: 'cursor-1' })
      .mockResolvedValueOnce({
        items: [makeItem({ id: 'receipt-2', status: 'claimed' })],
        next_cursor: 'cursor-1',
      })
      .mockResolvedValueOnce({
        items: [makeItem({ id: 'receipt-3', status: 'expired' })],
        next_cursor: null,
      })
    const { onSelect } = renderView()
    const list = await screen.findByTestId('selections-list')
    expect(within(list).getByText(/Explain/)).toBeInTheDocument()
    expect(within(list).getByText('claude-code')).toBeInTheDocument()
    expect(within(list).getByText(/Includes a question/)).toBeInTheDocument()
    expect(within(list).getByText(/Target suggested/)).toBeInTheDocument()
    expect(within(list).queryByText('Plain selection text')).not.toBeInTheDocument()

    await user.click(screen.getByTestId('stage-row-receipt-1'))
    expect(onSelect).toHaveBeenCalledWith('receipt-1')

    await user.selectOptions(screen.getByLabelText('Show'), 'all')
    await waitFor(() =>
      expect(listStagedSelections).toHaveBeenLastCalledWith(
        { status: 'all', limit: 50 },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    )
    await user.click(screen.getByTestId('selections-load-more'))
    await waitFor(() =>
      expect(listStagedSelections).toHaveBeenLastCalledWith(
        { status: 'all', limit: 50, cursor: 'cursor-1' },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    )
    expect(await screen.findByTestId('stage-row-receipt-3')).toBeInTheDocument()
  })

  test.each([
    ['network', () => new TypeError('Failed to fetch'), true],
    ['session-expired', () => new ApiError('expired', 401), false],
    [
      'wrong-profile',
      () =>
        new ApiError('profile', 403, { code: 'forbidden_profile' }, {
          code: 'forbidden_profile',
        }),
      false,
    ],
    ['forbidden', () => new ApiError('forbidden', 403), false],
    [
      'not-found',
      () => new ApiError('missing', 404, { code: 'receipt_not_found' }, {
        code: 'receipt_not_found',
      }),
      false,
    ],
    [
      'feature-disabled',
      () =>
        new ApiError('off', 503, { code: 'feature_disabled' }, {
          code: 'feature_disabled',
        }),
      false,
    ],
    [
      'store-unavailable',
      () =>
        new ApiError('unavailable', 503, { code: 'stage_unavailable' }, {
          code: 'stage_unavailable',
        }),
      true,
    ],
    [
      'restart-required',
      () =>
        new ApiError('epoch', 503, { code: 'epoch_unavailable' }, {
          code: 'epoch_unavailable',
        }),
      true,
    ],
    ['validation', () => new ApiError('bad', 422), false],
    [
      'error',
      () => new ApiError('boom', 500, { request_id: 'req-500' }, { requestId: 'req-500' }),
      true,
    ],
    [
      'session-unavailable',
      () =>
        new ApiError('unavailable', 403, { code: 'session_unavailable' }, {
          code: 'session_unavailable',
        }),
      false,
    ],
    [
      'expired',
      () =>
        new ApiError('expired', 410, { code: 'receipt_expired' }, {
          code: 'receipt_expired',
        }),
      false,
    ],
    [
      'unavailable',
      () =>
        new ApiError('unavailable', 410, { code: 'receipt_unavailable' }, {
          code: 'receipt_unavailable',
        }),
      false,
    ],
    [
      'revoked',
      () =>
        new ApiError('revoked', 410, { code: 'receipt_revoked' }, {
          code: 'receipt_revoked',
        }),
      false,
    ],
    [
      'already-claimed',
      () =>
        new ApiError('claimed', 409, { code: 'receipt_already_claimed' }, {
          code: 'receipt_already_claimed',
        }),
      false,
    ],
    [
      'conflict',
      () =>
        new ApiError('changed', 409, { code: 'receipt_conflict' }, {
          code: 'receipt_conflict',
        }),
      false,
    ],
    [
      'rate-limited',
      () =>
        new ApiError('slow', 429, { code: 'rate_limited' }, {
          code: 'rate_limited',
        }),
      false,
    ],
    [
      'platform-unsupported',
      () =>
        new ApiError('unsupported', 503, { code: 'platform_unsupported' }, {
          code: 'platform_unsupported',
        }),
      false,
    ],
  ] as const)(
    'maps list failure %s to an honest state with retry only when retriable',
    async (kind, makeError, retriable) => {
      listStagedSelections.mockRejectedValueOnce(makeError())
      renderView()
      expect(
        await screen.findByTestId(`selections-list-error-${kind}`),
      ).toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: 'Retry' }) !== null,
      ).toBe(retriable)
      if (kind === 'feature-disabled') {
        expect(screen.getByText('Stage selection is turned off')).toBeInTheDocument()
      }
    },
  )

  test('shows the offline state when the browser is offline and recovers on retry', async () => {    const user = userEvent.setup()
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: false })
    listStagedSelections
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ items: [], next_cursor: null })
    renderView()
    expect(
      await screen.findByTestId('selections-list-error-offline'),
    ).toBeInTheDocument()
    expect(screen.getByText("You're offline")).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('selections-empty')).toBeInTheDocument()
  })

  test('claims, renders inert preview safely, chooses retention, confirms save and shows result', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    const malicious =
      '<script>alert(1)</script><img src="https://evil.example/x.png" onerror="alert(1)"><a href="https://evil.example">click</a>'
    const preview = makePreview({
      selection: {
        kind: 'text',
        label: `Label ${malicious}`,
        text: `Selection ${malicious}`,
        redacted: false,
        locator: {
          start: [2, 0],
          end: [3, 4],
          revision: 'unsaved',
          unit_id: 'unit-1',
        },
      },
      question: `Question ${malicious}`,
    })
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(preview)
    consumeStagedSelection.mockResolvedValue({
      receipt_id: 'receipt-1',
      status: 'consumed',
      result_evidence_id: 'ev-result-1',
      retention: 'reference_only',
    })
    const hrefBefore = window.location.href
    renderView('receipt-1')

    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    await user.click(screen.getByTestId('stage-claim'))
    const previewPanel = await screen.findByTestId('stage-claim-preview')
    expect(document.activeElement).toBe(previewPanel)
    expect(claimStagedSelection).toHaveBeenCalledWith(
      'receipt-1',
      { claim_nonce: expect.stringMatching(/^[A-Za-z0-9_-]{32,128}$/) },
    )
    const claimNonce = (claimStagedSelection.mock.calls[0]?.[1] as {
      claim_nonce: string
    }).claim_nonce
    expect(claimNonce).toHaveLength(43)

    expect(previewPanel.querySelector('script')).toBeNull()
    expect(previewPanel.querySelector('img')).toBeNull()
    expect(previewPanel.querySelector('a')).toBeNull()
    const selectionPre = within(previewPanel).getByTestId('stage-selection-text')
    expect(within(previewPanel).getByTestId('stage-selection-text')).toHaveTextContent(
      malicious,
    )
    expect(selectionPre).toHaveAttribute('tabindex', '0')
    expect(selectionPre).toHaveAccessibleName(
      'Staged selection text (scrollable)',
    )
    const questionPre = within(previewPanel).getByLabelText(
      'Client question (scrollable)',
    )
    expect(questionPre.tagName).toBe('PRE')
    expect(questionPre).toHaveAttribute('tabindex', '0')
    expect(questionPre).toHaveTextContent(`Question ${malicious}`)
    expect(previewPanel.textContent).toContain(`Label ${malicious}`)
    expect(previewPanel.textContent).toContain(`Question ${malicious}`)
    expect(
      within(previewPanel).getByText(
        /This selection came from claude-code\. Study has not checked it against your materials\./,
      ),
    ).toBeInTheDocument()
    expect(
      within(previewPanel).getByText('Suggested by client — choose target yourself'),
    ).toBeInTheDocument()
    expect(within(previewPanel).getByText('course-suggested')).toBeInTheDocument()
    expect(within(previewPanel).getByText('node-suggested')).toBeInTheDocument()
    expect(within(previewPanel).queryByRole('link')).not.toBeInTheDocument()
    expect(within(previewPanel).queryByRole('textbox')).not.toBeInTheDocument()
    expect(
      within(previewPanel).getByText(/External selection/),
    ).toBeInTheDocument()
    expect(
      within(previewPanel).getByText(/Lines 2:0–3:4/),
    ).toBeInTheDocument()
    expect(within(previewPanel).getByText(/Unsaved/)).toBeInTheDocument()
    expect(
      within(previewPanel).getByText(
        'External and unresolved; Study cannot jump to a source.',
      ),
    ).toBeInTheDocument()
    expect(
      within(previewPanel).queryByText(/Legacy locator/),
    ).not.toBeInTheDocument()
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'Selection claimed for preview',
    )
    expect(window.location.href).toBe(hrefBefore)
    expect(window.location.search).not.toContain('Selection')
    expect(storageSnapshot(window.localStorage)).toEqual([])
    expect(storageSnapshot(window.sessionStorage)).toEqual([])
    expect(document.body.textContent ?? '').not.toContain(claimNonce)

    expect(within(previewPanel).getByRole('radio', { name: 'Excerpt' })).toBeChecked()
    await user.click(
      within(previewPanel).getByRole('radio', { name: 'Reference only' }),
    )
    const saveButton = within(previewPanel).getByRole('button', {
      name: 'Save reference only',
    })
    await user.click(saveButton)
    let dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    expect(dialog.textContent).toContain('claude-code')
    expect(dialog.contains(document.activeElement)).toBe(true)
    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Save this selection as evidence?' }),
      ).not.toBeInTheDocument(),
    )
    await waitFor(() => expect(document.activeElement).toBe(saveButton))

    await user.click(saveButton)
    dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(
      within(dialog).getByRole('button', { name: 'Save reference only' }),
    )
    await waitFor(() =>
      expect(consumeStagedSelection).toHaveBeenCalledWith('receipt-1', {
        claim_nonce: claimNonce,
        retention: 'reference_only',
      }),
    )
    const result = await screen.findByTestId('stage-result-consumed')
    expect(result).toHaveTextContent('Saved as evidence')
    expect(result).toHaveTextContent('ev-result-1')
    await waitFor(() => expect(document.activeElement).toBe(result))
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'Selection saved as evidence.',
    )
    expect(storageSnapshot(window.localStorage)).toEqual([])
    expect(storageSnapshot(window.sessionStorage)).toEqual([])
    expect(document.body.textContent ?? '').not.toContain(claimNonce)

    getEvidence.mockResolvedValue({
      id: 'ev-result-1',
      evidence_kind: 'receipt',
      safe_label: 'Lecture excerpt',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator_schema_version: 3,
      locator: null,
      verification_state: 'unverified',
      created_via: 'external_harness',
      client_binding_id: 'binding-1',
      created_at: '2026-12-20T10:02:00Z',
    })
    await user.click(screen.getByTestId('stage-result-view-evidence'))
    expect(
      await screen.findByRole('dialog', { name: 'Evidence ev-result-1' }),
    ).toBeInTheDocument()
    expect(getEvidence).toHaveBeenCalledWith('ev-result-1')
  })

  test('discards a claimed preview behind a focus-trapped confirmation and creates nothing', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    discardStagedSelection.mockResolvedValue({
      receipt_id: 'receipt-1',
      status: 'discarded',
    })
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const preview = await screen.findByTestId('stage-claim-preview')
    const discardTrigger = within(preview).getByRole('button', { name: 'Discard' })
    await user.click(discardTrigger)
    let dialog = await screen.findByRole('dialog', {
      name: 'Discard this staged selection?',
    })
    expect(dialog.contains(document.activeElement)).toBe(true)
    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Discard this staged selection?' }),
      ).not.toBeInTheDocument(),
    )
    await waitFor(() => expect(document.activeElement).toBe(discardTrigger))
    await user.click(discardTrigger)
    dialog = await screen.findByRole('dialog', {
      name: 'Discard this staged selection?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Discard' }))
    await waitFor(() =>
      expect(discardStagedSelection).toHaveBeenCalledWith('receipt-1'),
    )
    const discardedResult = await screen.findByTestId('stage-result-discarded')
    expect(discardedResult).toHaveTextContent('Nothing was saved')
    await waitFor(() => expect(document.activeElement).toBe(discardedResult))
    expect(consumeStagedSelection).not.toHaveBeenCalled()
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'Selection discarded. Nothing was saved.',
    )
  })

  test('shows claimed-in-another-window state with owner discard and expiry reasons', async () => {
    const user = userEvent.setup()
    const claimed = makeItem({
      id: 'receipt-claimed',
      status: 'claimed',
      claimed_at: '2026-12-20T10:01:00Z',
    })
    listStagedSelections.mockResolvedValue({
      items: [claimed],
      next_cursor: null,
    })
    getStagedSelection.mockResolvedValue(claimed)
    discardStagedSelection.mockResolvedValue({
      receipt_id: 'receipt-claimed',
      status: 'discarded',
    })
    const view = renderView('receipt-claimed')
    const state = await screen.findByTestId('stage-state-claimed')
    expect(state).toHaveTextContent('Already claimed')
    expect(state).toHaveTextContent('bound to that window')
    await user.click(screen.getByTestId('stage-state-discard'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Discard this staged selection?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Discard' }))
    await waitFor(() =>
      expect(discardStagedSelection).toHaveBeenCalledWith('receipt-claimed'),
    )
    view.unmount()

    listStagedSelections.mockResolvedValue({
      items: [
        makeItem({
          id: 'receipt-expired',
          status: 'expired',
          expire_reason: 'payload_unavailable',
        }),
      ],
      next_cursor: null,
    })
    getStagedSelection.mockResolvedValue(
      makeItem({
        id: 'receipt-expired',
        status: 'expired',
        expire_reason: 'payload_unavailable',
      }),
    )
    const expiredView = renderView('receipt-expired')
    const expiredState = await screen.findByTestId('stage-state-expired')
    expect(expiredState).toHaveTextContent('This selection has expired')
    expect(expiredState).toHaveTextContent('no longer in memory')
    expiredView.unmount()

    getStagedSelection.mockResolvedValue(
      makeItem({
        id: 'receipt-revoked',
        status: 'revoked',
        expire_reason: 'binding_revoked',
      }),
    )
    const revokedView = renderView('receipt-revoked')
    const revokedState = await screen.findByTestId('stage-state-revoked')
    expect(revokedState).toHaveTextContent('no longer available')
    expect(revokedState).toHaveTextContent('Client binding revoked.')
    revokedView.unmount()

    const consumed = makeItem({
      id: 'receipt-consumed',
      status: 'consumed',
      result_evidence_id: 'ev-consumed',
      decided_at: '2026-12-20T10:02:00Z',
    })
    getStagedSelection.mockResolvedValue(consumed)
    renderView('receipt-consumed')
    expect(await screen.findByTestId('stage-state-consumed')).toHaveTextContent(
      'Saved as evidence',
    )
    expect(screen.getByTestId('stage-result-consumed')).toHaveTextContent(
      'ev-consumed',
    )
  })

  test('handles already-claimed and conflict action errors with live announcements', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockRejectedValueOnce(
      new ApiError(
        'claimed',
        409,
        { code: 'receipt_already_claimed', message: 'receipt already claimed' },
        { code: 'receipt_already_claimed', requestId: 'req-claim' },
      ),
    )
    const view = renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    expect(
      await screen.findByTestId('selections-action-error-already-claimed'),
    ).toHaveTextContent('Already claimed')
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'Already claimed by another window or session.',
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    view.unmount()

    claimStagedSelection.mockResolvedValueOnce(makePreview())
    consumeStagedSelection.mockRejectedValueOnce(
      new ApiError(
        'conflict',
        409,
        { code: 'receipt_conflict', message: 'receipt conflict' },
        { code: 'receipt_conflict', requestId: 'req-conflict' },
      ),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    await user.click(screen.getByTestId('stage-save'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Save excerpt' }))
    expect(
      await screen.findByTestId('selections-action-error-conflict'),
    ).toHaveTextContent('This selection changed')
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByTestId('selections-action-error-conflict'),
      ),
    )
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'This staged selection changed.',
    )
  })

  test('announces expiry and swaps to an honest expired state when countdown reaches zero', async () => {
    const item = makeItem({
      expires_at: new Date(Date.now() + 100).toISOString(),
    })
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    renderView('receipt-1')
    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    await waitFor(
      () =>
        expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
          'This staged selection has expired.',
        ),
      { timeout: 3000 },
    )
    expect(await screen.findByTestId('stage-state-expired')).toBeInTheDocument()
  })

  test('supports deep links and preserves the receipt query across selection navigation', async () => {
    const user = userEvent.setup()
    mockSearch = { receipt: 'receipt-deep' }
    listStagedSelections.mockResolvedValue({
      items: [makeItem({ id: 'receipt-deep' })],
      next_cursor: null,
    })
    getStagedSelection.mockResolvedValue(makeItem({ id: 'receipt-deep' }))
    renderWithClient(<StagedSelectionsPage />)
    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    expect(getStagedSelection).toHaveBeenCalledWith(
      'receipt-deep',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    await user.click(screen.getByTestId('stage-row-receipt-deep'))
    expect(navigateSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        to: '/selections',
        replace: true,
        search: expect.any(Function),
      }),
    )
    const call = navigateSpy.mock.calls.at(-1)?.[0] as {
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(call.search({ tab: 'keep' })).toEqual({
      tab: 'keep',
      receipt: 'receipt-deep',
    })
  })

  test('gates the page on localized platformUnsupported when the descriptor reports an unsupported platform', async () => {
    getMcpServerDescriptor.mockResolvedValue({
      ...DESCRIPTOR,
      stage_enabled: true,
      stage_platform_supported: false,
    })
    listStagedSelections.mockResolvedValue({
      items: [makeItem()],
      next_cursor: null,
    })
    renderView('receipt-1')
    const error = await screen.findByTestId(
      'selections-platform-error-platform-unsupported',
    )
    expect(error).toHaveTextContent(
      'Stage selection is not supported on this platform',
    )
    expect(error).toHaveTextContent('Not supported in this version.')
    expect(screen.queryByTestId('selections-list')).not.toBeInTheDocument()
    expect(screen.queryByTestId('stage-claim')).not.toBeInTheDocument()
    expect(listStagedSelections).not.toHaveBeenCalled()
    expect(getStagedSelection).not.toHaveBeenCalled()
  })

  test('gates list and detail controls while the platform descriptor is loading', async () => {
    getMcpServerDescriptor.mockReturnValue(new Promise(() => undefined))
    renderView('receipt-1')
    const checking = await screen.findByTestId('selections-platform-checking')
    expect(checking).toHaveTextContent(
      'Checking whether staged selections are supported…',
    )
    expect(screen.queryByTestId('selections-list-loading')).not.toBeInTheDocument()
    expect(screen.queryByTestId('selection-detail-empty')).not.toBeInTheDocument()
    expect(screen.queryByTestId('stage-claim')).not.toBeInTheDocument()
    expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument()
    expect(listStagedSelections).not.toHaveBeenCalled()
    expect(getStagedSelection).not.toHaveBeenCalled()
  })

  test('gates on descriptor error with an unavailable state and recovers on Retry', async () => {
    const user = userEvent.setup()
    getMcpServerDescriptor
      .mockRejectedValueOnce(new Error('descriptor unavailable'))
      .mockResolvedValueOnce(DESCRIPTOR)
    listStagedSelections.mockResolvedValue({
      items: [makeItem()],
      next_cursor: null,
    })
    getStagedSelection.mockResolvedValue(makeItem())
    renderView('receipt-1')
    const unavailable = await screen.findByTestId('selections-platform-unavailable')
    expect(unavailable).toHaveTextContent('Platform support check unavailable')
    expect(unavailable).toHaveTextContent(
      'Could not confirm whether this platform supports staged selections. Try again.',
    )
    expect(screen.queryByTestId('selections-list')).not.toBeInTheDocument()
    expect(screen.queryByTestId('stage-claim')).not.toBeInTheDocument()
    expect(listStagedSelections).not.toHaveBeenCalled()
    expect(getStagedSelection).not.toHaveBeenCalled()
    await user.click(within(unavailable).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    expect(listStagedSelections).toHaveBeenCalled()
  })

  test('list row status badge follows local expiry instead of showing Staged with an expired timer', async () => {
    listStagedSelections.mockResolvedValue({
      items: [
        makeItem({
          expires_at: new Date(Date.now() - 1000).toISOString(),
        }),
      ],
      next_cursor: null,
    })
    renderView()
    const badge = await screen.findByTestId('stage-row-status-receipt-1')
    expect(badge).toHaveTextContent('Expired')
    expect(badge).not.toHaveTextContent('Staged')
  })

  test('marks a redacted preview and forces reference-only retention with excerpt disabled', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(
      makePreview({
        selection: {
          kind: 'text',
          label: 'Redacted excerpt',
          text: 'server withheld content',
          redacted: true,
          locator: null,
        },
      }),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const previewPanel = await screen.findByTestId('stage-claim-preview')
    expect(within(previewPanel).getByTestId('stage-preview-redacted')).toHaveTextContent(
      'Redacted by client',
    )
    expect(
      within(previewPanel).getByRole('radio', { name: 'Excerpt' }),
    ).toBeDisabled()
    expect(
      within(previewPanel).getByRole('radio', { name: 'Reference only' }),
    ).toBeChecked()
    const saveButton = within(previewPanel).getByRole('button', {
      name: 'Save reference only',
    })
    expect(saveButton).toBeEnabled()
  })

  test('disables excerpt and defaults to reference only for empty selection text', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(
      makePreview({
        selection: {
          kind: 'text',
          label: 'Empty excerpt',
          text: '   ',
          redacted: false,
          locator: null,
        },
      }),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const previewPanel = await screen.findByTestId('stage-claim-preview')
    expect(within(previewPanel).queryByTestId('stage-preview-redacted')).toBeNull()
    expect(
      within(previewPanel).getByRole('radio', { name: 'Excerpt' }),
    ).toBeDisabled()
    expect(
      within(previewPanel).getByRole('radio', { name: 'Reference only' }),
    ).toBeChecked()
    expect(
      within(previewPanel).getByRole('button', { name: 'Save reference only' }),
    ).toBeEnabled()
  })

  test('clears stale preview on consume conflict and prefers the refreshed terminal state', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    const terminal = makeItem({
      status: 'consumed',
      result_evidence_id: 'ev-other-window',
      decided_at: '2026-12-20T10:05:00Z',
    })
    let refreshed = false
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockImplementation(() =>
      Promise.resolve(refreshed ? terminal : item),
    )
    claimStagedSelection.mockResolvedValue(makePreview())
    consumeStagedSelection.mockImplementationOnce(async () => {
      refreshed = true
      throw new ApiError(
        'conflict',
        409,
        { code: 'receipt_conflict', message: 'receipt conflict' },
        { code: 'receipt_conflict', requestId: 'req-conflict' },
      )
    })
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    await user.click(screen.getByTestId('stage-save'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(
      within(dialog).getByRole('button', { name: 'Save excerpt' }),
    )
    expect(
      await screen.findByTestId('selections-action-error-conflict'),
    ).toBeDefined()
    expect(
      await screen.findByTestId('stage-result-consumed'),
    ).toHaveTextContent('ev-other-window')
    await waitFor(() =>
      expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument(),
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
      'This staged selection changed.',
    )
  })

  test('resets preview, retention, confirmation and nonce when the active profile changes', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const firstPreview = await screen.findByTestId('stage-claim-preview')
    await user.click(
      within(firstPreview).getByRole('radio', { name: 'Reference only' }),
    )
    await user.click(screen.getByTestId('stage-save'))
    await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    const listCallsBefore = listStagedSelections.mock.calls.length
    act(() => {
      setActiveProfile('profile-2')
    })
    await waitFor(() =>
      expect(listStagedSelections.mock.calls.length).toBeGreaterThan(
        listCallsBefore,
      ),
    )
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Save this selection as evidence?' }),
      ).not.toBeInTheDocument(),
    )
    await waitFor(() =>
      expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument(),
    )
    await user.click(await screen.findByTestId('stage-claim'))
    const newPreview = await screen.findByTestId('stage-claim-preview')
    expect(
      within(newPreview).getByRole('radio', { name: 'Excerpt' }),
    ).toBeChecked()
    expect(
      within(newPreview).getByRole('radio', { name: 'Reference only' }),
    ).not.toBeChecked()
    const nonces = claimStagedSelection.mock.calls.map(
      (call) => (call[1] as { claim_nonce: string }).claim_nonce,
    )
    expect(nonces).toHaveLength(2)
    expect(nonces[1]).not.toBe(nonces[0])
  })

  test('resets stored results, inspected evidence and retentions when the active profile changes', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    consumeStagedSelection.mockResolvedValue({
      receipt_id: 'receipt-1',
      status: 'consumed',
      result_evidence_id: 'ev-profile-reset',
      retention: 'reference_only',
    })
    getEvidence.mockResolvedValue(
      makeEvidence({ id: 'ev-profile-reset', retention: 'reference_only' }),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const preview = await screen.findByTestId('stage-claim-preview')
    await user.click(
      within(preview).getByRole('radio', { name: 'Reference only' }),
    )
    await user.click(screen.getByTestId('stage-save'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(
      within(dialog).getByRole('button', { name: 'Save reference only' }),
    )
    const result = await screen.findByTestId('stage-result-consumed')
    expect(result).toHaveTextContent('ev-profile-reset')
    await user.click(screen.getByTestId('stage-result-view-evidence'))
    expect(
      await screen.findByRole('dialog', { name: 'Evidence ev-profile-reset' }),
    ).toBeInTheDocument()
    act(() => {
      setActiveProfile('profile-2')
    })
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Evidence ev-profile-reset' }),
      ).not.toBeInTheDocument(),
    )
    await waitFor(() =>
      expect(screen.queryByTestId('stage-result-consumed')).not.toBeInTheDocument(),
    )
    await user.click(await screen.findByTestId('stage-claim'))
    const newPreview = await screen.findByTestId('stage-claim-preview')
    expect(
      within(newPreview).getByRole('radio', { name: 'Excerpt' }),
    ).toBeChecked()
  })

  test('clears a claimed preview and nonce when its expiry fires', async () => {
    const user = userEvent.setup()
    const expiresAt = new Date(Date.now() + 1200).toISOString()
    const item = makeItem({ expires_at: expiresAt })
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview({ expires_at: expiresAt }))
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    await waitFor(
      () =>
        expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument(),
      { timeout: 5000 },
    )
    expect(screen.getByTestId('stage-state-expired')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('selections-announcer')).toHaveTextContent(
        'This staged selection has expired.',
      ),
    )
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId('stage-state-expired')),
    )
    expect(screen.queryByTestId('stage-save')).not.toBeInTheDocument()
    const firstNonce = (
      claimStagedSelection.mock.calls[0]?.[1] as { claim_nonce: string }
    ).claim_nonce
    getStagedSelection.mockResolvedValue(
      makeItem({ expires_at: '2099-01-01T00:00:00Z' }),
    )
    claimStagedSelection.mockResolvedValue(makePreview())
    await user.click(screen.getByRole('button', { name: 'Refresh' }))
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    const secondNonce = (
      claimStagedSelection.mock.calls[1]?.[1] as { claim_nonce: string }
    ).claim_nonce
    expect(secondNonce).not.toBe(firstNonce)
  })

  test('keeps preview and nonce after a retriable consume error and restores focus/retry after pending clears', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    let rejectConsume: (reason?: unknown) => void = () => undefined
    consumeStagedSelection.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectConsume = reject
        }),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    const initialNonce = (
      claimStagedSelection.mock.calls[0]?.[1] as { claim_nonce: string }
    ).claim_nonce
    const saveButton = screen.getByTestId('stage-save')
    await user.click(saveButton)
    const dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Save excerpt' }))
    expect(saveButton).toBeDisabled()
    expect(document.activeElement).not.toBe(saveButton)
    await act(async () => {
      rejectConsume(
        new ApiError('temporarily unavailable', 503, {
          code: 'stage_unavailable',
        }, { code: 'stage_unavailable' }),
      )
    })
    const errorPanel = await screen.findByTestId(
      'selections-action-error-store-unavailable',
    )
    expect(errorPanel).toHaveTextContent('Stage store is unavailable')
    expect(screen.getByTestId('stage-claim-preview')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('stage-save')).toBeEnabled())
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId('stage-save')),
    )
    consumeStagedSelection.mockResolvedValueOnce({
      receipt_id: 'receipt-1',
      status: 'consumed',
      result_evidence_id: 'ev-retry',
      retention: 'excerpt',
    })
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    const result = await screen.findByTestId('stage-result-consumed')
    expect(result).toHaveTextContent('ev-retry')
    expect(consumeStagedSelection).toHaveBeenCalledTimes(2)
    const firstCallNonce = (
      consumeStagedSelection.mock.calls[0]?.[1] as { claim_nonce: string }
    ).claim_nonce
    const secondCallNonce = (
      consumeStagedSelection.mock.calls[1]?.[1] as { claim_nonce: string }
    ).claim_nonce
    expect(firstCallNonce).toBe(initialNonce)
    expect(secondCallNonce).toBe(initialNonce)
  })

  test('keeps preview and nonce after a retriable discard error and Retry keeps the claim usable', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    discardStagedSelection
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    const initialNonce = (
      claimStagedSelection.mock.calls[0]?.[1] as { claim_nonce: string }
    ).claim_nonce
    const discardTrigger = screen.getByTestId('stage-discard')
    await user.click(discardTrigger)
    let dialog = await screen.findByRole('dialog', {
      name: 'Discard this staged selection?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Discard' }))
    expect(
      await screen.findByTestId('selections-action-error-network'),
    ).toHaveTextContent('Could not reach the server')
    expect(screen.getByTestId('stage-claim-preview')).toBeInTheDocument()
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId('stage-discard')),
    )
    expect(discardTrigger).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() =>
      expect(discardStagedSelection).toHaveBeenCalledTimes(2),
    )
    expect(
      await screen.findByTestId('selections-action-error-network'),
    ).toBeInTheDocument()
    expect(screen.getByTestId('stage-claim-preview')).toBeInTheDocument()
    consumeStagedSelection.mockResolvedValueOnce({
      receipt_id: 'receipt-1',
      status: 'consumed',
      result_evidence_id: 'ev-after-discard-error',
      retention: 'excerpt',
    })
    await user.click(screen.getByTestId('stage-save'))
    dialog = await screen.findByRole('dialog', {
      name: 'Save this selection as evidence?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Save excerpt' }))
    const result = await screen.findByTestId('stage-result-consumed')
    expect(result).toHaveTextContent('ev-after-discard-error')
    expect(consumeStagedSelection).toHaveBeenCalledWith('receipt-1', {
      claim_nonce: initialNonce,
      retention: 'excerpt',
    })
    expect(discardStagedSelection).toHaveBeenCalledWith('receipt-1')
  })

  test('clears preview and nonce on a non-retriable discard error and focuses the error panel', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockResolvedValue(item)
    claimStagedSelection.mockResolvedValue(makePreview())
    discardStagedSelection.mockRejectedValueOnce(
      new ApiError(
        'conflict',
        409,
        { code: 'receipt_conflict', message: 'receipt conflict' },
        { code: 'receipt_conflict', requestId: 'req-discard' },
      ),
    )
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    const initialNonce = (
      claimStagedSelection.mock.calls[0]?.[1] as { claim_nonce: string }
    ).claim_nonce
    await user.click(screen.getByTestId('stage-discard'))
    const dialog = await screen.findByRole('dialog', {
      name: 'Discard this staged selection?',
    })
    await user.click(within(dialog).getByRole('button', { name: 'Discard' }))
    const errorPanel = await screen.findByTestId(
      'selections-action-error-conflict',
    )
    expect(errorPanel).toHaveTextContent('This selection changed')
    await waitFor(() =>
      expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument(),
    )
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByTestId('selections-action-error-conflict'),
      ),
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    claimStagedSelection.mockResolvedValue(makePreview())
    await user.click(screen.getByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    const secondNonce = (
      claimStagedSelection.mock.calls[1]?.[1] as { claim_nonce: string }
    ).claim_nonce
    expect(secondNonce).not.toBe(initialNonce)
  })

  test('focuses the error panel after a terminal claim failure instead of body', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    const terminal = makeItem({
      status: 'revoked',
      expire_reason: 'binding_revoked',
    })
    let refreshed = false
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockImplementation(() =>
      Promise.resolve(refreshed ? terminal : item),
    )
    claimStagedSelection.mockImplementationOnce(async () => {
      refreshed = true
      throw new ApiError(
        'revoked',
        410,
        { code: 'receipt_revoked', message: 'receipt revoked' },
        { code: 'receipt_revoked', requestId: 'req-claim-terminal' },
      )
    })
    renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    const errorPanel = await screen.findByTestId(
      'selections-action-error-revoked',
    )
    expect(errorPanel).toHaveTextContent('Revoked')
    expect(errorPanel).toHaveTextContent(
      'Binding, session or server changed. Ask the client to stage it again.',
    )
    expect(await screen.findByTestId('stage-state-revoked')).toBeInTheDocument()
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByTestId('selections-action-error-revoked'),
      ),
    )
    expect(document.activeElement).not.toBe(document.body)
  })

  test('terminal selectedItem status precedes and clears a stale preview without a catch-side clear', async () => {
    const user = userEvent.setup()
    const item = makeItem()
    const terminal = makeItem({
      status: 'consumed',
      result_evidence_id: 'ev-other-window',
      decided_at: '2026-12-20T10:05:00Z',
    })
    let refreshedStatus: 'staged' | 'consumed' = 'staged'
    listStagedSelections.mockResolvedValue({ items: [item], next_cursor: null })
    getStagedSelection.mockImplementation(() =>
      Promise.resolve(refreshedStatus === 'consumed' ? terminal : item),
    )
    claimStagedSelection.mockResolvedValue(makePreview())
    const { client } = renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    await waitFor(() => expect(screen.getByTestId('stage-save')).toBeEnabled())
    refreshedStatus = 'consumed'
    await act(async () => {
      await client.invalidateQueries({
        queryKey: ['staged-selection', 'default', 'receipt-1'],
      })
    })
    expect(await screen.findByTestId('stage-result-consumed')).toHaveTextContent(
      'ev-other-window',
    )
    expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument()
    expect(screen.queryByTestId('selections-action-error')).not.toBeInTheDocument()
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId('stage-state-consumed')),
    )
    refreshedStatus = 'staged'
    await act(async () => {
      await client.invalidateQueries({
        queryKey: ['staged-selection', 'default', 'receipt-1'],
      })
    })
    expect(await screen.findByTestId('stage-claim')).toBeInTheDocument()
    expect(screen.queryByTestId('stage-claim-preview')).not.toBeInTheDocument()
  })

  test('passes axe with list, metadata and inert preview rendered', async () => {
    listStagedSelections.mockResolvedValue({
      items: [makeItem()],
      next_cursor: null,
    })
    getStagedSelection.mockResolvedValue(makeItem())
    claimStagedSelection.mockResolvedValue(makePreview())
    const user = userEvent.setup()
    const { container } = renderView('receipt-1')
    await user.click(await screen.findByTestId('stage-claim'))
    await screen.findByTestId('stage-claim-preview')
    await expectNoViolations(container)
  })
})
