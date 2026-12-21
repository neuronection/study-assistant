import type { TFunction } from 'i18next'

import { ApiError, apiDetailMessage } from '@/lib/api'

import type {
  McpBinding,
  McpScope,
  McpServerDescriptor,
} from '@/lib/api'

export type ConnectedClientsErrorKind =
  | 'offline'
  | 'network'
  | 'session-expired'
  | 'wrong-profile'
  | 'admin-disabled'
  | 'forbidden'
  | 'unsupported'
  | 'store-unavailable'
  | 'validation'
  | 'error'

export interface ConnectedClientsErrorInfo {
  kind: ConnectedClientsErrorKind
  requestId: string | null
  code: string | null
  message: string | null
}

/** Forward-compatible structured codes for an administrator-disabled
 * surface. T3.1 does not emit them yet; when a server or later phase starts
 * returning one of these codes the UI maps it to the dedicated state without
 * a guessed string match. */
export const ADMIN_DISABLED_CODES: ReadonlySet<string> = new Set([
  'admin_disabled',
  'mcp_clients_disabled',
  'mcp_server_disabled',
  'mcp_disabled',
  'clients_disabled',
])

const PROFILE_ERROR_RE = /forbidden_profile|profile not allowed/i
const NETWORK_ERROR_RE = /failed to fetch|networkerror|network error|load failed|fetch failed/i

/** 44px hit area for the shared modal close button: ModalContent always
 * renders its close control as a direct `button[aria-label]` child before
 * Tailwind's `hidden` etc. can't distinguish it, so target that child. */
export const CONNECTED_CLIENTS_DIALOG_CLASS =
  'connected-clients-dialog [&>button[aria-label]]:inline-flex [&>button[aria-label]]:min-h-11 [&>button[aria-label]]:min-w-11 [&>button[aria-label]]:items-center [&>button[aria-label]]:justify-center'

function isBrowserOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

/** Classify a list/action/audit failure into one honest user-facing state.
 * `requestId` is surfaced verbatim so a user can share it for support; no
 * server message beyond the already-sanitized API detail is shown. */
export function classifyConnectedClientsError(
  error: unknown,
): ConnectedClientsErrorInfo {
  if (error instanceof ApiError) {
    const code = error.code?.trim() || null
    const requestId = error.requestId?.trim() || null
    const message = apiDetailMessage(error.detail) ?? error.message
    const base = { requestId, code, message }
    if (error.status === 0) {
      return { ...base, kind: isBrowserOffline() ? 'offline' : 'network' }
    }
    if (error.status === 401) {
      return { ...base, kind: 'session-expired' }
    }
    if (error.status === 403) {
      if (
        code === 'forbidden_profile' ||
        (message !== null && PROFILE_ERROR_RE.test(message))
      ) {
        return { ...base, kind: 'wrong-profile' }
      }
      if (code !== null && ADMIN_DISABLED_CODES.has(code)) {
        return { ...base, kind: 'admin-disabled' }
      }
      return { ...base, kind: 'forbidden' }
    }
    if (error.status === 404 || error.status === 405 || error.status === 501) {
      return { ...base, kind: 'unsupported' }
    }
    if (
      error.status === 503 ||
      code === 'epoch_unavailable' ||
      code === 'store_unavailable'
    ) {
      return { ...base, kind: 'store-unavailable' }
    }
    if (error.status === 400 || error.status === 422) {
      return { ...base, kind: 'validation' }
    }
    return { ...base, kind: 'error' }
  }
  const message = error instanceof Error ? error.message : null
  const networkish =
    error instanceof TypeError ||
    (message !== null && NETWORK_ERROR_RE.test(message))
  if (networkish) {
    return {
      kind: isBrowserOffline() ? 'offline' : 'network',
      requestId: null,
      code: null,
      message,
    }
  }
  return {
    kind: isBrowserOffline() ? 'offline' : 'error',
    requestId: null,
    code: null,
    message,
  }
}

export function isRetriableConnectedClientsError(
  kind: ConnectedClientsErrorKind,
): boolean {
  return (
    kind === 'offline' ||
    kind === 'network' ||
    kind === 'store-unavailable' ||
    kind === 'error'
  )
}

export type BindingStatusKind =
  | 'active'
  | 'expired'
  | 'revoked'
  | 'stale'
  | 'unknown'

export function bindingStatusKind(status: string): BindingStatusKind {
  if (
    status === 'active' ||
    status === 'expired' ||
    status === 'revoked' ||
    status === 'stale'
  ) {
    return status
  }
  return 'unknown'
}

/** Human label for a binding; never used as an HTML sink. */
export function bindingLabel(binding: Pick<McpBinding, 'client_id' | 'client_label'>): string {
  const label = binding.client_label?.trim()
  return label ? label : binding.client_id
}

export type AllowlistParseResult = {
  ids: string[] | null
  error: 'invalid' | 'duplicate' | null
}

const SAFE_REF_RE = /^[A-Za-z0-9_-]{1,64}$/
const MAX_ALLOWLIST_ITEMS = 100

/** Parse the optional comma-separated course/node limit field using the
 * server's safe-id bounds. Empty input means no limit (`null`). */
export function parseAllowlistInput(raw: string): AllowlistParseResult {
  const trimmed = raw.trim()
  if (trimmed === '') {
    return { ids: null, error: null }
  }
  const parts = trimmed
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part !== '')
  if (parts.length === 0) {
    return { ids: null, error: null }
  }
  if (parts.length > MAX_ALLOWLIST_ITEMS) {
    return { ids: null, error: 'invalid' }
  }
  const seen = new Set<string>()
  for (const part of parts) {
    if (!SAFE_REF_RE.test(part)) {
      return { ids: null, error: 'invalid' }
    }
    if (seen.has(part)) {
      return { ids: null, error: 'duplicate' }
    }
    seen.add(part)
  }
  return { ids: parts, error: null }
}

function hasControlChar(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

export function validateClientId(value: string): 'required' | 'invalid' | null {
  const trimmed = value.trim()
  if (trimmed === '') return 'required'
  if (trimmed.length > 200 || hasControlChar(trimmed)) return 'invalid'
  return null
}

export function validateClientLabel(value: string): 'invalid' | null {
  const trimmed = value.trim()
  if (trimmed === '') return null
  if (trimmed.length > 200 || hasControlChar(trimmed)) return 'invalid'
  return null
}

export function clientKindLabel(kind: string, t: TFunction): string {
  switch (kind) {
    case 'harness':
      return t('settings.connectedClients.clientKindHarness')
    case 'desktop':
      return t('settings.connectedClients.clientKindDesktop')
    case 'cli':
      return t('settings.connectedClients.clientKindCli')
    case 'other':
      return t('settings.connectedClients.clientKindOther')
    default:
      return kind
  }
}

/** Pairing scopes offered by the dialog for the canonical descriptor.
 * Stage is fail-closed: it is offered only when the descriptor's boot-snapshot
 * flag reports `stage_enabled === true` and the local stage IPC platform is
 * supported (`stage_platform_supported === true`; Windows v1 is unsupported). */
export function enabledScopesForDescriptor(
  descriptor: McpServerDescriptor | null,
): McpScope[] {
  return descriptor?.stage_enabled === true &&
    descriptor?.stage_platform_supported === true
    ? ['study.read', 'study.stage', 'study.propose']
    : ['study.read', 'study.propose']
}

export function auditToolLabel(tool: string, t: TFunction): string {
  if (tool === 'study_stage_selection') {
    return t('settings.connectedClients.auditToolStageSelection')
  }
  if (tool === 'mcp.stage.restore_reset') {
    return t('settings.connectedClients.auditToolStageRestoreReset')
  }
  return tool
}

export function scopeLabel(scope: string, t: TFunction): string {
  switch (scope) {
    case 'study.read':
      return t('settings.connectedClients.scopeRead')
    case 'study.stage':
      return t('settings.connectedClients.scopeStage')
    case 'study.propose':
      return t('settings.connectedClients.scopePropose')
    default:
      return scope
  }
}
