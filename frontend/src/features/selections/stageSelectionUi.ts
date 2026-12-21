import type { TFunction } from 'i18next'

import {
  ApiError,
  apiDetailMessage,
  type StagedSelectionPreview,
  type StagedSelectionRetention,
} from '@/lib/api'

export type StagedSelectionStatus =
  | 'staged'
  | 'claimed'
  | 'consumed'
  | 'discarded'
  | 'expired'
  | 'revoked'

export type StageSelectionErrorKind =
  | 'offline'
  | 'network'
  | 'session-expired'
  | 'session-unavailable'
  | 'wrong-profile'
  | 'forbidden'
  | 'not-found'
  | 'expired'
  | 'unavailable'
  | 'revoked'
  | 'already-claimed'
  | 'conflict'
  | 'feature-disabled'
  | 'store-unavailable'
  | 'restart-required'
  | 'platform-unsupported'
  | 'rate-limited'
  | 'validation'
  | 'error'

export interface StageSelectionErrorInfo {
  kind: StageSelectionErrorKind
  requestId: string | null
  code: string | null
  message: string | null
}

const PROFILE_ERROR_RE = /forbidden_profile|profile not allowed/i
const NETWORK_ERROR_RE =
  /failed to fetch|networkerror|network error|load failed|fetch failed/i

function isBrowserOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

export function classifyStageSelectionError(
  error: unknown,
): StageSelectionErrorInfo {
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
      if (code === 'session_unavailable') {
        return { ...base, kind: 'session-unavailable' }
      }
      return { ...base, kind: 'forbidden' }
    }
    if (error.status === 404) {
      return { ...base, kind: 'not-found' }
    }
    if (error.status === 409) {
      if (code === 'receipt_already_claimed') {
        return { ...base, kind: 'already-claimed' }
      }
      return { ...base, kind: 'conflict' }
    }
    if (error.status === 410) {
      if (code === 'receipt_revoked') return { ...base, kind: 'revoked' }
      if (code === 'receipt_unavailable') {
        return { ...base, kind: 'unavailable' }
      }
      if (code === 'receipt_expired' || code === 'expired') {
        return { ...base, kind: 'expired' }
      }
      return { ...base, kind: 'unavailable' }
    }
    if (error.status === 429 || code === 'rate_limited') {
      return { ...base, kind: 'rate-limited' }
    }
    if (error.status === 503) {
      if (code === 'feature_disabled') {
        return { ...base, kind: 'feature-disabled' }
      }
      if (code === 'epoch_unavailable') {
        return { ...base, kind: 'restart-required' }
      }
      if (code === 'platform_unsupported') {
        return { ...base, kind: 'platform-unsupported' }
      }
      return { ...base, kind: 'store-unavailable' }
    }
    if (error.status === 400 || error.status === 413 || error.status === 422) {
      return { ...base, kind: 'validation' }
    }
    return { ...base, kind: 'error' }
  }
  if (error instanceof Error && error.name === 'AbortError') {
    return { kind: 'error', requestId: null, code: null, message: null }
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

export function isRetriableStageSelectionError(
  kind: StageSelectionErrorKind,
): boolean {
  return (
    kind === 'offline' ||
    kind === 'network' ||
    kind === 'store-unavailable' ||
    kind === 'restart-required' ||
    kind === 'error'
  )
}

export function stageStatusLabel(
  status: string,
  t: TFunction,
): string {
  const key =
    status === 'staged' ||
    status === 'claimed' ||
    status === 'consumed' ||
    status === 'discarded' ||
    status === 'expired' ||
    status === 'revoked'
      ? status
      : 'staged'
  return t(`selections.status.${key}`)
}

export function stageStatusVariant(
  status: string,
): 'success' | 'warning' | 'danger' | 'outline' | 'secondary' {
  switch (status) {
    case 'consumed':
      return 'success'
    case 'discarded':
    case 'revoked':
      return 'danger'
    case 'expired':
      return 'warning'
    case 'claimed':
      return 'secondary'
    default:
      return 'outline'
  }
}

export function stageIntentLabel(intent: string, t: TFunction): string {
  if (
    intent === 'explain' ||
    intent === 'quiz' ||
    intent === 'quote' ||
    intent === 'theory'
  ) {
    return t(`selections.intent.${intent}`)
  }
  return intent
}

export function stageSelectionKindLabel(kind: string, t: TFunction): string {
  if (kind === 'text' || kind === 'code' || kind === 'cell') {
    return t(`selections.selectionKind.${kind}`)
  }
  return kind
}

export function stageExpireReasonLabel(
  reason: string | null | undefined,
  t: TFunction,
): string | null {
  if (reason === null || reason === undefined || reason === '') {
    return null
  }
  const known = new Set([
    'ttl_expired',
    'payload_unavailable',
    'binding_revoked',
    'binding_expired',
    'binding_epoch_changed',
    'session_ended',
    'stage_disabled',
  ])
  if (!known.has(reason)) {
    return t('selections.expireReason.generic')
  }
  return t(`selections.expireReason.${reason}`)
}

export interface PreviewSelection {
  kind: string
  text: string
  redacted: boolean
  label: string | null
  language: string | null
  locator: Record<string, unknown> | null
}

export function readPreviewSelection(
  raw: Record<string, unknown>,
): PreviewSelection {
  const kind = typeof raw.kind === 'string' ? raw.kind : ''
  const text = typeof raw.text === 'string' ? raw.text : ''
  const redacted = raw.redacted === true
  const label =
    typeof raw.label === 'string' && raw.label.trim().length > 0
      ? raw.label
      : null
  const language =
    typeof raw.language === 'string' && raw.language.trim().length > 0
      ? raw.language
      : null
  const locator =
    raw.locator !== null &&
    raw.locator !== undefined &&
    typeof raw.locator === 'object' &&
    !Array.isArray(raw.locator)
      ? (raw.locator as Record<string, unknown>)
      : null
  return { kind, text, redacted, label, language, locator }
}

/** An excerpt requires non-empty, non-redacted selection text. */
export function canSaveExcerpt(
  selection: Pick<PreviewSelection, 'redacted' | 'text'>,
): boolean {
  return !selection.redacted && selection.text.trim().length > 0
}

export function defaultRetentionForPreview(
  preview: Pick<StagedSelectionPreview, 'selection'>,
): StagedSelectionRetention {
  return canSaveExcerpt(readPreviewSelection(preview.selection))
    ? 'excerpt'
    : 'reference_only'
}

export function normalizeRetentionForPreview(
  preview: Pick<StagedSelectionPreview, 'selection'>,
  requested: StagedSelectionRetention,
): StagedSelectionRetention {
  if (
    requested === 'excerpt' &&
    !canSaveExcerpt(readPreviewSelection(preview.selection))
  ) {
    return 'reference_only'
  }
  return requested
}

export interface PreviewLocatorParts {
  lineStart: number | null
  columnStart: number | null
  lineEnd: number | null
  columnEnd: number | null
  revision: 'snapshot' | 'unsaved' | null
  unitId: string | null
}

function intValue(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.trunc(value)
    : null
}

function coordinatePair(
  value: unknown,
): [number, number] | null {
  if (!Array.isArray(value) || value.length !== 2) return null
  const first = intValue(value[0])
  const second = intValue(value[1])
  if (first === null || second === null) return null
  return [first, second]
}

export function readPreviewLocatorParts(
  locator: Record<string, unknown> | null,
): PreviewLocatorParts | null {
  if (locator === null) return null
  const start = coordinatePair(locator.start)
  const end = coordinatePair(locator.end)
  const revision =
    locator.revision === 'snapshot' || locator.revision === 'unsaved'
      ? locator.revision
      : null
  if (start === null || end === null) {
    if (revision === null) return null
    return {
      lineStart: null,
      columnStart: null,
      lineEnd: null,
      columnEnd: null,
      revision,
      unitId:
        typeof locator.unit_id === 'string' && locator.unit_id.length > 0
          ? locator.unit_id
          : null,
    }
  }
  return {
    lineStart: start[0],
    columnStart: start[1],
    lineEnd: end[0],
    columnEnd: end[1],
    revision,
    unitId:
      typeof locator.unit_id === 'string' && locator.unit_id.length > 0
        ? locator.unit_id
        : null,
  }
}

/** Generate a 32-byte base64url claim nonce (43 chars, server pattern
 * `^[A-Za-z0-9_-]{32,128}$`). Never persisted, logged or put in a URL. */
export function newClaimNonce(): string {
  const bytes = new Uint8Array(32)
  globalThis.crypto.getRandomValues(bytes)
  const alphabet =
    'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
  let out = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const b0 = bytes[i] ?? 0
    const b1 = bytes[i + 1]
    const b2 = bytes[i + 2]
    out += alphabet[b0 >> 2]
    if (b1 === undefined) {
      out += alphabet[(b0 & 3) << 4]
      break
    }
    out += alphabet[((b0 & 3) << 4) | (b1 >> 4)]
    if (b2 === undefined) {
      out += alphabet[(b1 & 15) << 2]
      break
    }
    out += alphabet[((b1 & 15) << 2) | (b2 >> 6)]
    out += alphabet[b2 & 63]
  }
  return out
}

export function secondsUntil(
  expiresAt: string | null | undefined,
  nowMs: number,
): number {
  if (expiresAt === null || expiresAt === undefined) return 0
  const target = Date.parse(expiresAt)
  if (!Number.isFinite(target)) return 0
  return Math.max(0, Math.ceil((target - nowMs) / 1000))
}

export function formatCountdown(totalSeconds: number): string {
  const safe = Math.max(0, Math.trunc(totalSeconds))
  const minutes = Math.floor(safe / 60)
  const seconds = safe % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

/** Closed harness/native stage error codes mapped to client-side copy keys
 * (code-to-copy mapping; never an extra JSON field on the closed tool shape). */
const STAGE_CODE_COPY_KEYS: Record<string, string> = {
  invalid_request: 'selections.errors.validation.title',
  validation_error: 'selections.errors.validation.title',
  unauthorized: 'selections.harness.unauthorized',
  forbidden_scope: 'selections.harness.forbiddenScope',
  forbidden_profile: 'selections.errors.wrongProfile.title',
  forbidden: 'selections.harness.forbiddenScope',
  not_found: 'selections.errors.notFound.title',
  receipt_not_found: 'selections.errors.notFound.title',
  rate_limited: 'selections.errors.rateLimited.title',
  expired: 'selections.status.expired',
  receipt_expired: 'selections.status.expired',
  receipt_unavailable: 'selections.errors.unavailable.title',
  receipt_revoked: 'selections.errors.revoked.title',
  operation_conflict: 'selections.errors.conflict.title',
  receipt_conflict: 'selections.errors.conflict.title',
  receipt_already_claimed: 'selections.errors.alreadyClaimed.title',
  already_claimed: 'selections.errors.alreadyClaimed.title',
  epoch_unavailable: 'selections.harness.epochUnavailable',
  restart_required: 'selections.errors.restartRequired.title',
  stage_unavailable: 'selections.harness.stageUnavailable',
  platform_unsupported: 'selections.errors.platformUnsupported.title',
  feature_disabled: 'selections.errors.featureDisabled.title',
  session_unavailable: 'selections.harness.unauthorized',
  internal_error: 'selections.errors.generic.title',
}

export function stageCodeCopyKey(code: string | null | undefined): string | null {
  if (code === null || code === undefined) return null
  return STAGE_CODE_COPY_KEYS[code.trim()] ?? 'selections.errors.generic.title'
}
