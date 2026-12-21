import type { TFunction } from 'i18next'
import { afterEach, describe, expect, test } from 'vitest'

import { ApiError, MCP_ENABLED_SCOPES } from '@/lib/api'
import {
  ADMIN_DISABLED_CODES,
  auditToolLabel,
  bindingLabel,
  bindingStatusKind,
  classifyConnectedClientsError,
  clientKindLabel,
  enabledScopesForDescriptor,
  isRetriableConnectedClientsError,
  parseAllowlistInput,
  scopeLabel,
  validateClientId,
  validateClientLabel,
} from './connectedClients'

function apiError(
  status: number,
  detail: unknown,
  meta?: { code?: string; requestId?: string },
): ApiError {
  return new ApiError('api error', status, detail, meta)
}

const originalOnLine = Object.getOwnPropertyDescriptor(Navigator.prototype, 'onLine')

function setOnLine(value: boolean) {
  Object.defineProperty(navigator, 'onLine', {
    configurable: true,
    value,
  })
}

afterEach(() => {
  delete (navigator as unknown as { onLine?: boolean }).onLine
  if (originalOnLine) {
    Object.defineProperty(Navigator.prototype, 'onLine', originalOnLine)
  }
})

describe('classifyConnectedClientsError', () => {
  test('maps 401 to an expired session', () => {
    expect(classifyConnectedClientsError(apiError(401, 'no session'))).toMatchObject({
      kind: 'session-expired',
      requestId: null,
    })
  })

  test('maps a forbidden_profile code or profile message to wrong-profile', () => {
    expect(
      classifyConnectedClientsError(
        apiError(403, { code: 'forbidden_profile', message: 'forbidden_profile' }, {
          code: 'forbidden_profile',
          requestId: 'req-profile',
        }),
      ),
    ).toMatchObject({ kind: 'wrong-profile', requestId: 'req-profile', code: 'forbidden_profile' })
    expect(
      classifyConnectedClientsError(apiError(403, 'profile not allowed')),
    ).toMatchObject({ kind: 'wrong-profile' })
  })

  test('maps forward-compatible admin-disabled structured codes', () => {
    for (const code of ADMIN_DISABLED_CODES) {
      expect(
        classifyConnectedClientsError(
          apiError(403, { code, message: 'disabled' }, { code }),
        ),
      ).toMatchObject({ kind: 'admin-disabled', code })
    }
    expect(classifyConnectedClientsError(apiError(403, 'disabled'))).toMatchObject({
      kind: 'forbidden',
    })
  })

  test.each([404, 405, 501])('maps %i to unsupported', (status) => {
    expect(classifyConnectedClientsError(apiError(status, 'nope'))).toMatchObject({
      kind: 'unsupported',
    })
  })

  test('maps 503/epoch_unavailable to store-unavailable with request id', () => {
    expect(
      classifyConnectedClientsError(
        apiError(
          503,
          { code: 'epoch_unavailable', message: 'store not ready', request_id: 'req-503' },
          { code: 'epoch_unavailable', requestId: 'req-503' },
        ),
      ),
    ).toEqual({
      kind: 'store-unavailable',
      requestId: 'req-503',
      code: 'epoch_unavailable',
      message: 'store not ready',
    })
  })

  test('maps 400/422 to validation and other statuses to generic error', () => {
    expect(classifyConnectedClientsError(apiError(422, 'bad'))).toMatchObject({
      kind: 'validation',
    })
    expect(
      classifyConnectedClientsError(
        apiError(500, 'boom', { requestId: 'req-500' }),
      ),
    ).toMatchObject({ kind: 'error', requestId: 'req-500', message: 'boom' })
  })

  test('maps network failures to offline only when the browser reports offline', () => {
    setOnLine(true)
    expect(classifyConnectedClientsError(new TypeError('Failed to fetch'))).toMatchObject({
      kind: 'network',
    })
    setOnLine(false)
    expect(classifyConnectedClientsError(new TypeError('Failed to fetch'))).toMatchObject({
      kind: 'offline',
    })
    expect(
      classifyConnectedClientsError(new ApiError('zero', 0)),
    ).toMatchObject({ kind: 'offline' })
  })

  test('maps an unknown failure to generic error', () => {
    setOnLine(true)
    expect(classifyConnectedClientsError(new Error('unexpected'))).toMatchObject({
      kind: 'error',
    })
  })

  test('marks only offline/network/store/generic errors as retriable', () => {
    expect(isRetriableConnectedClientsError('offline')).toBe(true)
    expect(isRetriableConnectedClientsError('network')).toBe(true)
    expect(isRetriableConnectedClientsError('store-unavailable')).toBe(true)
    expect(isRetriableConnectedClientsError('error')).toBe(true)
    expect(isRetriableConnectedClientsError('unsupported')).toBe(false)
    expect(isRetriableConnectedClientsError('wrong-profile')).toBe(false)
    expect(isRetriableConnectedClientsError('admin-disabled')).toBe(false)
    expect(isRetriableConnectedClientsError('forbidden')).toBe(false)
    expect(isRetriableConnectedClientsError('session-expired')).toBe(false)
  })
})

describe('binding helpers', () => {
  test('normalizes binding status and label fallback', () => {
    expect(bindingStatusKind('active')).toBe('active')
    expect(bindingStatusKind('expired')).toBe('expired')
    expect(bindingStatusKind('revoked')).toBe('revoked')
    expect(bindingStatusKind('stale')).toBe('stale')
    expect(bindingStatusKind('mystery')).toBe('unknown')
    expect(bindingLabel({ client_id: 'cli-1', client_label: '  ' })).toBe('cli-1')
    expect(bindingLabel({ client_id: 'cli-1', client_label: 'Laptop' })).toBe('Laptop')
  })

  test('label helpers fall back to raw values for unknown kinds/scopes', () => {
    const t = ((key: string) => key) as unknown as TFunction
    expect(clientKindLabel('harness', t)).toBe(
      'settings.connectedClients.clientKindHarness',
    )
    expect(clientKindLabel('desktop', t)).toBe(
      'settings.connectedClients.clientKindDesktop',
    )
    expect(clientKindLabel('cli', t)).toBe('settings.connectedClients.clientKindCli')
    expect(clientKindLabel('other', t)).toBe(
      'settings.connectedClients.clientKindOther',
    )
    expect(clientKindLabel('custom', t)).toBe('custom')
    expect(scopeLabel('study.read', t)).toBe('settings.connectedClients.scopeRead')
    expect(scopeLabel('study.stage', t)).toBe('settings.connectedClients.scopeStage')
    expect(scopeLabel('study.propose', t)).toBe(
      'settings.connectedClients.scopePropose',
    )
    expect(scopeLabel('study.write', t)).toBe('study.write')
  })

  test('base pairing scopes include read and propose and stage stays fail-closed', () => {
    expect([...MCP_ENABLED_SCOPES]).toEqual(['study.read', 'study.propose'])
    expect(MCP_ENABLED_SCOPES).not.toContain('study.stage')
    expect(enabledScopesForDescriptor(null)).toEqual([
      'study.read',
      'study.propose',
    ])
    expect(
      enabledScopesForDescriptor({
        name: 'study-assistant',
        version: '0.18.0',
        command: 'python -m studyassistant mcp',
        transport: 'stdio',
        instructions: '',
        remote_enabled: false,
        local_only: true,
        stage_enabled: false,
        stage_platform_supported: false,
        descriptor_path: '/api/v1/mcp-server/descriptor',
        pairing_path: '/api/v1/me/mcp-clients/pair',
        exchange_path: '/api/v1/me/mcp-clients/exchange',
        tools: [],
      }),
    ).toEqual(['study.read', 'study.propose'])
    expect(
      enabledScopesForDescriptor({
        name: 'study-assistant',
        version: '0.18.0',
        command: 'python -m studyassistant mcp',
        transport: 'stdio',
        instructions: '',
        remote_enabled: false,
        local_only: true,
        stage_enabled: true,
        stage_platform_supported: true,
        descriptor_path: '/api/v1/mcp-server/descriptor',
        pairing_path: '/api/v1/me/mcp-clients/pair',
        exchange_path: '/api/v1/me/mcp-clients/exchange',
        tools: [],
      }),
    ).toEqual(['study.read', 'study.stage', 'study.propose'])
    expect(
      enabledScopesForDescriptor({
        name: 'study-assistant',
        version: '0.18.0',
        command: 'python -m studyassistant mcp',
        transport: 'stdio',
        instructions: '',
        remote_enabled: false,
        local_only: true,
        stage_enabled: true,
        stage_platform_supported: false,
        descriptor_path: '/api/v1/mcp-server/descriptor',
        pairing_path: '/api/v1/me/mcp-clients/pair',
        exchange_path: '/api/v1/me/mcp-clients/exchange',
        tools: [],
      }),
    ).toEqual(['study.read', 'study.propose'])
  })

  test('labels structured stage audit rows while keeping unknown tools raw', () => {
    const t = ((key: string) => key) as unknown as TFunction
    expect(auditToolLabel('study_stage_selection', t)).toBe(
      'settings.connectedClients.auditToolStageSelection',
    )
    expect(auditToolLabel('mcp.stage.restore_reset', t)).toBe(
      'settings.connectedClients.auditToolStageRestoreReset',
    )
    expect(auditToolLabel('list_courses', t)).toBe('list_courses')
  })
})

describe('allowlist and client field validation', () => {
  test('parses comma-separated safe IDs and empty means no limit', () => {
    expect(parseAllowlistInput('')).toEqual({ ids: null, error: null })
    expect(parseAllowlistInput('   ')).toEqual({ ids: null, error: null })
    expect(parseAllowlistInput('course-1, node_2')).toEqual({
      ids: ['course-1', 'node_2'],
      error: null,
    })
    expect(parseAllowlistInput('a,,b')).toEqual({ ids: ['a', 'b'], error: null })
  })

  test('rejects unsafe, over-long and duplicate allowlist IDs', () => {
    expect(parseAllowlistInput('course 1')).toEqual({ ids: null, error: 'invalid' })
    expect(parseAllowlistInput('a'.repeat(65))).toEqual({ ids: null, error: 'invalid' })
    expect(parseAllowlistInput('a,b,a')).toEqual({ ids: null, error: 'duplicate' })
    const tooMany = Array.from({ length: 101 }, (_, index) => `id-${index}`).join(',')
    expect(parseAllowlistInput(tooMany)).toEqual({ ids: null, error: 'invalid' })
  })

  test('validates client id and optional label control/length bounds', () => {
    expect(validateClientId('')).toBe('required')
    expect(validateClientId('   ')).toBe('required')
    expect(validateClientId('a'.repeat(201))).toBe('invalid')
    expect(validateClientId('bad\u0001id')).toBe('invalid')
    expect(validateClientId(' claude-code ')).toBeNull()
    expect(validateClientLabel('')).toBeNull()
    expect(validateClientLabel('a'.repeat(201))).toBe('invalid')
    expect(validateClientLabel('bad\u007f')).toBe('invalid')
    expect(validateClientLabel(' Laptop ')).toBeNull()
  })
})
