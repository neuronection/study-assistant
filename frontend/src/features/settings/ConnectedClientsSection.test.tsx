import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, afterEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { ApiError } from '@/lib/api'
import { ConnectedClientsSection } from './ConnectedClientsSection'

expect.extend(matchers)

const listMcpClients = vi.fn()
const getMcpServerDescriptor = vi.fn()
const pairMcpClient = vi.fn()
const rotateMcpClient = vi.fn()
const revokeMcpClient = vi.fn()
const listMcpClientAudit = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listMcpClients: () => listMcpClients(),
    getMcpServerDescriptor: () => getMcpServerDescriptor(),
    pairMcpClient: (body: unknown) => pairMcpClient(body),
    rotateMcpClient: (id: string) => rotateMcpClient(id),
    revokeMcpClient: (id: string) => revokeMcpClient(id),
    listMcpClientAudit: (...args: unknown[]) => listMcpClientAudit(...args),
  }
})

const DESCRIPTOR = {
  name: 'study-assistant',
  version: '0.18.0',
  command: 'python -m studyassistant mcp',
  transport: 'stdio',
  instructions: 'Local read-only study access.',
  remote_enabled: false,
  local_only: true,
  descriptor_path: '/api/v1/mcp-server/descriptor',
  pairing_path: '/api/v1/me/mcp-clients/pair',
  exchange_path: '/api/v1/me/mcp-clients/exchange',
  tools: [],
}

const ACTIVE_BINDING = {
  id: 'b-1',
  client_id: 'claude-code',
  client_kind: 'harness',
  client_label: 'Claude Code',
  profile_id: 'profile-1',
  scopes: ['study.read'],
  allowed_course_ids: ['course-1', 'course-2', 'course-3', 'course-4'],
  allowed_node_ids: [],
  expires_at: '2027-01-17T10:00:00Z',
  epoch: 2,
  legacy_local_only: false,
  last_used_at: '2026-12-18T09:30:00Z',
  revoked_at: null,
  revoked_reason: null,
  created_at: '2026-12-18T08:00:00Z',
  updated_at: '2026-12-18T08:00:00Z',
  status: 'active',
}

const EXPIRED_BINDING = {
  ...ACTIVE_BINDING,
  id: 'b-2',
  client_id: 'desktop-app',
  client_kind: 'desktop',
  client_label: null,
  profile_id: 'profile-2',
  allowed_course_ids: null,
  allowed_node_ids: ['node-1'],
  expires_at: '2026-11-01T10:00:00Z',
  legacy_local_only: true,
  last_used_at: null,
  status: 'expired',
}

const REVOKED_BINDING = {
  ...ACTIVE_BINDING,
  id: 'b-3',
  client_id: 'old-cli',
  client_kind: 'cli',
  client_label: 'Old CLI',
  expires_at: '2027-01-17T10:00:00Z',
  last_used_at: '2026-12-01T09:00:00Z',
  revoked_at: '2026-12-02T09:00:00Z',
  revoked_reason: 'user_revoked',
  status: 'revoked',
}

const writeText = vi.fn()
const fetchSpy = vi.fn()

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ConnectedClientsSection />
    </QueryClientProvider>,
  )
}

function storageSnapshot(storage: Storage) {
  return Object.keys(storage)
    .sort()
    .map((key) => [key, storage.getItem(key)])
}

async function expectNoViolations(container: HTMLElement) {
  const results = await axe(container)
  const assertion = expect(results) as unknown as {
    toHaveNoViolations: () => void
  }
  assertion.toHaveNoViolations()
}

/** userEvent.setup replaces navigator.clipboard with its own stub; restore
 * our observable writeText mock after setting the user up. */
function setupUser(): ReturnType<typeof userEvent.setup> {
  const user = userEvent.setup()
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
  return user
}

const consoleSpies: Array<{ mockRestore: () => void; mock: { calls: unknown[][] } }> = []

beforeEach(() => {
  listMcpClients.mockReset()
  getMcpServerDescriptor.mockReset().mockResolvedValue(DESCRIPTOR)
  pairMcpClient.mockReset()
  rotateMcpClient.mockReset()
  revokeMcpClient.mockReset()
  listMcpClientAudit.mockReset().mockResolvedValue([])
  writeText.mockReset().mockResolvedValue(undefined)
  fetchSpy.mockReset()
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
  Object.defineProperty(navigator, 'onLine', { configurable: true, value: true })
  vi.stubGlobal('fetch', fetchSpy)
  window.localStorage.clear()
  window.sessionStorage.clear()
  consoleSpies.splice(0)
  for (const method of ['log', 'info', 'warn', 'error'] as const) {
    const spy = vi.spyOn(console, method).mockImplementation(() => {})
    consoleSpies.push(spy as unknown as (typeof consoleSpies)[number])
  }
})

afterEach(() => {
  for (const spy of consoleSpies) spy.mockRestore()
  consoleSpies.splice(0)
  vi.unstubAllGlobals()
  window.localStorage.clear()
  window.sessionStorage.clear()
})

function expectNoSecretSideEffects(secret: string, hrefBefore: string) {
  expect(window.location.href).toBe(hrefBefore)
  expect(window.location.search).not.toContain(secret)
  expect(document.cookie).not.toContain(secret)
  expect(storageSnapshot(window.localStorage)).toEqual([])
  expect(storageSnapshot(window.sessionStorage)).toEqual([])
  expect(document.body.textContent ?? '').not.toContain(secret)
  const logged = consoleSpies
    .flatMap((spy) => spy.mock.calls)
    .flat(2)
    .map((value) => String(value))
    .join('\n')
  expect(logged).not.toContain(secret)
  expect(fetchSpy).not.toHaveBeenCalled()
}

describe('ConnectedClientsSection', () => {
  test('shows a stable loading state, then the empty state', async () => {
    let resolveList!: (rows: unknown[]) => void
    listMcpClients.mockReturnValue(
      new Promise((resolve) => {
        resolveList = resolve
      }),
    )
    renderSection()
    expect(await screen.findByTestId('connected-clients-loading')).toBeInTheDocument()
    expect(screen.getByText('Loading connected clients…')).toBeInTheDocument()
    expect(screen.getByText('Connected clients')).toBeInTheDocument()
    resolveList([])
    expect(await screen.findByTestId('connected-clients-empty')).toBeInTheDocument()
    expect(screen.getByText('No connected clients')).toBeInTheDocument()
    expect(await screen.findByText('No client activity yet.')).toBeInTheDocument()
  })

  test('lists bindings with kind, client id, profile, scopes, limits, expiry, last use and statuses', async () => {
    listMcpClients.mockResolvedValue([
      ACTIVE_BINDING,
      EXPIRED_BINDING,
      REVOKED_BINDING,
    ])
    renderSection()

    const active = await screen.findByTestId('connected-client-b-1')
    expect(within(active).getByText('Claude Code')).toBeInTheDocument()
    expect(within(active).getByText('Harness')).toBeInTheDocument()
    expect(within(active).getByText('claude-code')).toBeInTheDocument()
    expect(within(active).getByText('profile-1')).toBeInTheDocument()
    expect(within(active).getByText('Read study data')).toBeInTheDocument()
    expect(within(active).getByText(/course-1, course-2, course-3/)).toBeInTheDocument()
    expect(within(active).getByText('+1 more')).toBeInTheDocument()
    expect(within(active).getByText('None allowed')).toBeInTheDocument()
    expect(within(active).getByTestId('connected-client-status-b-1')).toHaveTextContent(
      'Active',
    )
    expect(active.querySelector('time[datetime="2026-12-18T09:30:00Z"]')).not.toBeNull()
    expect(active.querySelector('time[datetime="2027-01-17T10:00:00Z"]')).not.toBeNull()
    const activeRotate = within(active).getByRole('button', {
      name: 'Rotate token for Claude Code',
    })
    expect(activeRotate).toBeEnabled()
    expect(activeRotate.className).toContain('min-h-11')
    expect(within(active).getByRole('button', { name: 'Revoke Claude Code' })).toBeEnabled()

    const expired = screen.getByTestId('connected-client-b-2')
    expect(within(expired).getAllByText('desktop-app').length).toBeGreaterThanOrEqual(2)
    expect(within(expired).getByText('Desktop app')).toBeInTheDocument()
    expect(within(expired).getByText('Legacy local-only')).toBeInTheDocument()
    expect(within(expired).getByText('All courses')).toBeInTheDocument()
    expect(within(expired).getByText('node-1')).toBeInTheDocument()
    expect(within(expired).getByText('Never')).toBeInTheDocument()
    expect(within(expired).getByTestId('connected-client-status-b-2')).toHaveTextContent(
      'Expired',
    )
    expect(within(expired).getByText(/binding expired/i)).toBeInTheDocument()

    const revoked = screen.getByTestId('connected-client-b-3')
    expect(within(revoked).getByText('Old CLI')).toBeInTheDocument()
    expect(within(revoked).getByTestId('connected-client-status-b-3')).toHaveTextContent(
      'Revoked',
    )
    expect(within(revoked).getByText(/Revoked: user_revoked/)).toBeInTheDocument()
    expect(
      within(revoked).getByRole('button', { name: 'Rotate token for Old CLI' }),
    ).toBeDisabled()
    expect(
      within(revoked).getByRole('button', { name: 'Revoke Old CLI' }),
    ).toBeDisabled()

    expect(active.querySelectorAll('bdi').length).toBeGreaterThan(0)
    expect(active.querySelector('code')?.getAttribute('dir')).toBe('ltr')
  })

  test('renders only the redacted audit columns and never details or hashes', async () => {
    listMcpClients.mockResolvedValue([ACTIVE_BINDING])
    listMcpClientAudit.mockResolvedValue([
      {
        id: 'a-1',
        binding_id: 'b-1',
        created_via: 'stdio',
        tool: 'list_courses',
        outcome: 'ok',
        details: {
          raw_content_sentinel: 'RAW_CONTENT_SENTINEL_42',
          query_sha256: 'hashsentinel',
        },
        created_at: '2026-12-18T09:10:00Z',
      },
      {
        id: 'a-2',
        binding_id: null,
        created_via: 'management',
        tool: 'mcp.pairing.issue',
        outcome: 'denied',
        details: null,
        created_at: '2026-12-18T09:11:00Z',
      },
      {
        id: 'a-3',
        binding_id: 'missing-binding',
        created_via: 'http',
        tool: 'study_future_tool',
        outcome: 'error',
        details: {},
        created_at: '2026-12-18T09:12:00Z',
      },
    ])
    renderSection()

    expect(await screen.findByText('list_courses')).toBeInTheDocument()
    expect(screen.getByText('mcp.pairing.issue')).toBeInTheDocument()
    expect(screen.getByText('study_future_tool')).toBeInTheDocument()
    expect(screen.getByText('Account')).toBeInTheDocument()
    expect(screen.getByText('Unknown client')).toBeInTheDocument()
    expect(screen.getAllByText('Claude Code').length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('OK')).toBeInTheDocument()
    expect(screen.getByText('Denied')).toBeInTheDocument()
    expect(screen.getByText('Error')).toBeInTheDocument()
    expect(screen.getByText(/Redacted audit/)).toBeInTheDocument()

    const body = document.body.textContent ?? ''
    expect(body).not.toContain('RAW_CONTENT_SENTINEL_42')
    expect(body).not.toContain('hashsentinel')
    expect(body).not.toContain('query_sha256')
    expect(body).not.toContain('raw_content_sentinel')
    expect(body).not.toContain('stdio')
    expect(body).not.toContain('created_via')
  })

  test.each([
    ['session-expired', () => new ApiError('expired', 401), null, false],
    [
      'wrong-profile',
      () =>
        new ApiError(
          'profile',
          403,
          { code: 'forbidden_profile', message: 'profile not allowed' },
          { code: 'forbidden_profile', requestId: 'req-wrong-profile' },
        ),
      'req-wrong-profile',
      false,
    ],
    [
      'admin-disabled',
      () =>
        new ApiError(
          'disabled',
          403,
          { code: 'admin_disabled', message: 'disabled by admin' },
          { code: 'admin_disabled', requestId: 'req-admin' },
        ),
      'req-admin',
      false,
    ],
    ['forbidden', () => new ApiError('no', 403, 'not allowed'), null, false],
    ['unsupported', () => new ApiError('no route', 404, 'Not Found'), null, false],
    [
      'store-unavailable',
      () =>
        new ApiError(
          'not ready',
          503,
          { code: 'epoch_unavailable', message: 'not ready', request_id: 'req-503' },
          { code: 'epoch_unavailable', requestId: 'req-503' },
        ),
      'req-503',
      true,
    ],
    [
      'error',
      () => new ApiError('boom', 500, 'boom', { requestId: 'req-500' }),
      'req-500',
      true,
    ],
    ['network', () => new TypeError('Failed to fetch'), null, true],
  ] as const)(
    'maps %s list failures to a dedicated state with request id/retry where appropriate',
    async (kind, makeError, requestId, retriable) => {
      listMcpClients.mockRejectedValue(makeError())
      renderSection()
      expect(
        await screen.findByTestId(`connected-clients-error-${kind}`),
      ).toBeInTheDocument()
      if (requestId) {
        expect(screen.getByTestId('connected-clients-request-id')).toHaveTextContent(
          requestId,
        )
      } else {
        expect(screen.queryByTestId('connected-clients-request-id')).not.toBeInTheDocument()
      }
      expect(screen.queryByRole('button', { name: 'Retry' }) !== null).toBe(retriable)
      expect(listMcpClientAudit).not.toHaveBeenCalled()
    },
  )

  test('shows the offline state when network fails while offline', async () => {
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: false })
    listMcpClients.mockRejectedValue(new TypeError('Failed to fetch'))
    renderSection()
    expect(await screen.findByTestId('connected-clients-error-offline')).toBeInTheDocument()
    expect(screen.getByText("You're offline")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  test('retrying a failed list refetches and recovers', async () => {
    const user = setupUser()
    listMcpClients
      .mockRejectedValueOnce(new ApiError('boom', 500, 'boom', { requestId: 'req-1' }))
      .mockResolvedValueOnce([])
    renderSection()
    expect(await screen.findByTestId('connected-clients-error-error')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('connected-clients-empty')).toBeInTheDocument()
    expect(listMcpClients).toHaveBeenCalledTimes(2)
  })

  test('audit failure shows its own request id and retries', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([ACTIVE_BINDING])
    listMcpClientAudit
      .mockRejectedValueOnce(
        new ApiError(
          'not ready',
          503,
          { code: 'epoch_unavailable', message: 'not ready' },
          { code: 'epoch_unavailable', requestId: 'req-audit' },
        ),
      )
      .mockResolvedValueOnce([])
    renderSection()
    const panel = await screen.findByTestId('connected-clients-error-store-unavailable')
    expect(within(panel).getByTestId('connected-clients-request-id')).toHaveTextContent(
      'req-audit',
    )
    await user.click(within(panel).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No client activity yet.')).toBeInTheDocument()
  })

  test('pairs a local client, reveals the code once, copies it and drops it after dismissal', async () => {
    const user = setupUser()
    const hrefBefore = window.location.href
    listMcpClients.mockResolvedValue([])
    pairMcpClient.mockResolvedValue({
      code: 'PAIRING_SECRET_CODE_123',
      client_id: 'claude-code',
      client_kind: 'harness',
      scopes: ['study.read'],
      expires_at: '2026-12-19T10:05:00Z',
    })
    renderSection()
    await user.click(
      (await screen.findAllByRole('button', { name: 'Connect client' }))[0],
    )
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Connect a client')).toBeInTheDocument()
    expect(within(dialog).getByText(/SA_MCP_REMOTE_ENABLED=false/)).toBeInTheDocument()
    const remoteTab = within(dialog).getByRole('tab', { name: 'Remote (off)' })
    expect(remoteTab).toBeDisabled()
    expect(remoteTab).toHaveAttribute('aria-disabled', 'true')

    await user.type(within(dialog).getByLabelText('Client ID'), 'claude-code')
    await user.type(within(dialog).getByLabelText('Label (optional)'), 'Claude Code Laptop')
    await user.type(
      within(dialog).getByLabelText('Course limits (optional)'),
      'course-a, course-b',
    )
    await user.type(within(dialog).getByLabelText('Node limits (optional)'), 'node-1')
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))

    await waitFor(() =>
      expect(pairMcpClient).toHaveBeenCalledWith({
        client_id: 'claude-code',
        client_kind: 'harness',
        client_label: 'Claude Code Laptop',
        scopes: ['study.read'],
        allowed_course_ids: ['course-a', 'course-b'],
        allowed_node_ids: ['node-1'],
        ttl_seconds: 300,
      }),
    )
    const secretValue = await screen.findByTestId('connected-client-secret-value')
    expect(secretValue).toHaveTextContent('PAIRING_SECRET_CODE_123')
    expect(secretValue).toHaveAttribute('dir', 'ltr')
    expect(screen.getByRole('alert')).toHaveTextContent(/shown once/i)
    expect(screen.getByText(/never exchanges the code/i)).toBeInTheDocument()
    expect(screen.getByText(/\/api\/v1\/me\/mcp-clients\/exchange/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Copy code' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('PAIRING_SECRET_CODE_123'))
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Done' }))
    await waitFor(() =>
      expect(screen.queryByTestId('connected-client-secret-value')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText('PAIRING_SECRET_CODE_123')).not.toBeInTheDocument()
    expect(pairMcpClient).toHaveBeenCalledTimes(1)
    expectNoSecretSideEffects('PAIRING_SECRET_CODE_123', hrefBefore)
  })

  test('pairing dialog validates fields and reports pair errors with request id', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([])
    renderSection()
    await user.click(
      (await screen.findAllByRole('button', { name: 'Connect client' }))[0],
    )
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))
    expect(within(dialog).getByText('Client ID is required.')).toBeInTheDocument()
    expect(pairMcpClient).not.toHaveBeenCalled()

    await user.type(within(dialog).getByLabelText('Client ID'), 'claude-code')
    await user.type(within(dialog).getByLabelText('Course limits (optional)'), 'bad id')
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))
    expect(
      within(dialog).getByText(
        'Use up to 100 comma-separated IDs made of letters, numbers, dashes or underscores.',
      ),
    ).toBeInTheDocument()
    expect(pairMcpClient).not.toHaveBeenCalled()

    await user.clear(within(dialog).getByLabelText('Course limits (optional)'))
    await user.type(within(dialog).getByLabelText('Course limits (optional)'), 'a,a')
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))
    expect(
      within(dialog).getByText('Remove duplicate IDs from the list.'),
    ).toBeInTheDocument()
    expect(pairMcpClient).not.toHaveBeenCalled()

    await user.clear(within(dialog).getByLabelText('Course limits (optional)'))
    pairMcpClient.mockRejectedValueOnce(
      new ApiError(
        'profile',
        403,
        { code: 'forbidden_profile', message: 'profile not allowed' },
        { code: 'forbidden_profile', requestId: 'req-pair' },
      ),
    )
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))
    const errorPanel = await within(dialog).findByTestId(
      'connected-clients-error-wrong-profile',
    )
    expect(within(errorPanel).getByTestId('connected-clients-request-id')).toHaveTextContent(
      'req-pair',
    )
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.queryByTestId('connected-client-secret-value')).not.toBeInTheDocument()
  })

  test('connect dialog uses 44px controls, keyboard Escape close and honest remote-disabled copy', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([])
    renderSection()
    await user.click(
      (await screen.findAllByRole('button', { name: 'Connect client' }))[0],
    )
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true))
    expect(within(dialog).getByLabelText('Client ID').className).toContain('min-h-11')
    expect(within(dialog).getByLabelText('Label (optional)').className).toContain(
      'min-h-11',
    )
    expect(within(dialog).getByLabelText('Client kind').className).toContain('min-h-11')
    expect(
      within(dialog).getByRole('button', { name: 'Create pairing code' }).className,
    ).toContain('min-h-11')
    expect(within(dialog).getByRole('button', { name: 'Cancel' }).className).toContain(
      'min-h-11',
    )
    const localTab = within(dialog).getByRole('tab', { name: 'This device' })
    expect(localTab.className).toContain('min-h-11')
    const remoteTab = within(dialog).getByRole('tab', { name: 'Remote (off)' })
    expect(remoteTab.className).toContain('min-h-11')
    expect(remoteTab).toBeDisabled()
    expect(within(dialog).getByText(/no hosted OAuth or remote endpoint/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/may receive the study content/)).toBeInTheDocument()
    const readBox = within(dialog).getByRole('checkbox', { name: /Read study data/ })
    expect(readBox).toBeChecked()
    expect(readBox).toBeDisabled()
    const stageBox = within(dialog).getByRole('checkbox', { name: /Stage study plan/ })
    expect(stageBox).toBeDisabled()
    expect(stageBox.closest('label')?.className).toContain('min-h-11')
    const proposeBox = within(dialog).getByRole('checkbox', {
      name: /Propose notes and cards/,
    })
    expect(proposeBox).toBeDisabled()
    expect(
      within(dialog).getByText(/Stage and propose scopes stay off until H1/),
    ).toBeInTheDocument()

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  test('rotates behind confirmation, shows the new token once and clears it on dismissal', async () => {
    const user = setupUser()
    const hrefBefore = window.location.href
    listMcpClients.mockResolvedValue([ACTIVE_BINDING])
    rotateMcpClient.mockResolvedValue({
      binding_id: 'b-1',
      token: 'ROTATED_SECRET_TOKEN_789',
      client_id: 'claude-code',
      client_kind: 'harness',
      profile_id: 'profile-1',
      scopes: ['study.read'],
      expires_at: '2027-01-18T10:00:00Z',
      epoch: 2,
    })
    renderSection()
    await screen.findByText('Claude Code')
    await user.click(
      screen.getByRole('button', { name: 'Rotate token for Claude Code' }),
    )
    const confirmDialog = await screen.findByRole('dialog')
    expect(within(confirmDialog).getByText("Rotate this client's token?")).toBeInTheDocument()
    await user.click(within(confirmDialog).getByRole('button', { name: 'Rotate token' }))
    await waitFor(() => expect(rotateMcpClient).toHaveBeenCalledWith('b-1'))

    const secretValue = await screen.findByTestId('connected-client-secret-value')
    expect(secretValue).toHaveTextContent('ROTATED_SECRET_TOKEN_789')
    expect(screen.getByText('New client token')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Copy token' }))
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith('ROTATED_SECRET_TOKEN_789'),
    )
    await user.click(screen.getByRole('button', { name: 'Done' }))
    await waitFor(() =>
      expect(screen.queryByTestId('connected-client-secret-value')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText('ROTATED_SECRET_TOKEN_789')).not.toBeInTheDocument()
    expectNoSecretSideEffects('ROTATED_SECRET_TOKEN_789', hrefBefore)
  })

  test('dismissing the one-time code with Escape clears it from the DOM', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([])
    pairMcpClient.mockResolvedValue({
      code: 'ESCAPE_SECRET_CODE',
      client_id: 'claude-code',
      client_kind: 'harness',
      scopes: ['study.read'],
      expires_at: '2026-12-19T10:05:00Z',
    })
    renderSection()
    await user.click(
      (await screen.findAllByRole('button', { name: 'Connect client' }))[0],
    )
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Client ID'), 'claude-code')
    await user.click(within(dialog).getByRole('button', { name: 'Create pairing code' }))
    await screen.findByTestId('connected-client-secret-value')
    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByTestId('connected-client-secret-value')).not.toBeInTheDocument(),
    )
    expect(screen.queryByText('ESCAPE_SECRET_CODE')).not.toBeInTheDocument()
  })

  test('cancelling rotate confirmation leaves the token unchanged', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([ACTIVE_BINDING])
    renderSection()
    await screen.findByText('Claude Code')
    await user.click(
      screen.getByRole('button', { name: 'Rotate token for Claude Code' }),
    )
    const confirmDialog = await screen.findByRole('dialog')
    await user.click(within(confirmDialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(rotateMcpClient).not.toHaveBeenCalled()
  })

  test('revokes behind confirmation, updates the list and shows the notice', async () => {
    const user = setupUser()
    listMcpClients
      .mockResolvedValueOnce([ACTIVE_BINDING])
      .mockResolvedValue([
        {
          ...REVOKED_BINDING,
          id: 'b-1',
          client_id: 'claude-code',
          client_label: 'Claude Code',
        },
      ])
    revokeMcpClient.mockResolvedValue(REVOKED_BINDING)
    renderSection()
    await screen.findByText('Claude Code')
    await user.click(screen.getByRole('button', { name: 'Revoke Claude Code' }))
    const confirmDialog = await screen.findByRole('dialog')
    expect(within(confirmDialog).getByText('Revoke this client?')).toBeInTheDocument()
    await user.click(within(confirmDialog).getByRole('button', { name: 'Revoke client' }))
    await waitFor(() => expect(revokeMcpClient).toHaveBeenCalledWith('b-1'))
    expect(await screen.findByText('Client revoked: Claude Code.')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('connected-client-status-b-1')).toHaveTextContent(
        'Revoked',
      ),
    )
  })

  test('revoke failure maps to an error panel with the request id', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([ACTIVE_BINDING])
    revokeMcpClient.mockRejectedValue(
      new ApiError('boom', 500, 'boom', { requestId: 'req-revoke' }),
    )
    renderSection()
    await screen.findByText('Claude Code')
    await user.click(screen.getByRole('button', { name: 'Revoke Claude Code' }))
    const confirmDialog = await screen.findByRole('dialog')
    await user.click(within(confirmDialog).getByRole('button', { name: 'Revoke client' }))
    const errorPanel = await screen.findByTestId('connected-clients-error-error')
    expect(within(errorPanel).getByTestId('connected-clients-request-id')).toHaveTextContent(
      'req-revoke',
    )
    expect(screen.getByText('Could not update connected client')).toBeInTheDocument()
  })

  test('refresh reloads bindings and audit', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([])
    listMcpClientAudit.mockResolvedValue([])
    renderSection()
    await screen.findByTestId('connected-clients-empty')
    await screen.findByText('No client activity yet.')
    const listCalls = listMcpClients.mock.calls.length
    const auditCalls = listMcpClientAudit.mock.calls.length
    await user.click(screen.getByRole('button', { name: 'Refresh connected clients' }))
    await waitFor(() => expect(listMcpClients.mock.calls.length).toBe(listCalls + 1))
    await waitFor(() => expect(listMcpClientAudit.mock.calls.length).toBe(auditCalls + 1))
  })

  test('has no axe violations with bindings and an open dialog', async () => {
    const user = setupUser()
    listMcpClients.mockResolvedValue([ACTIVE_BINDING, REVOKED_BINDING])
    const { container } = renderSection()
    await screen.findByText('Claude Code')
    await expectNoViolations(container)
    await user.click(screen.getByRole('button', { name: 'Connect client' }))
    const dialog = await screen.findByRole('dialog')
    await expectNoViolations(dialog)
  })
})
