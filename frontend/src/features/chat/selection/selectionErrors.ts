import {
  ApiError,
  normalizeEvidenceError,
  type EvidenceErrorSurface,
} from '@/lib/api'
import { SELECTION_SEND_TIMEOUT_MS } from '@/lib/selectionLabel'

export const SELECTION_SEND_TIMEOUT_CODE = 'timeout'

export class SelectionSendTimeoutError extends Error {
  code = SELECTION_SEND_TIMEOUT_CODE

  constructor() {
    super(SELECTION_SEND_TIMEOUT_CODE)
    this.name = 'SelectionSendTimeoutError'
  }
}

export function withSelectionTimeout<T>(
  promise: Promise<T>,
  timeoutMs = SELECTION_SEND_TIMEOUT_MS,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      reject(new SelectionSendTimeoutError())
    }, timeoutMs)
    promise.then(
      (value) => {
        window.clearTimeout(timer)
        resolve(value)
      },
      (error: unknown) => {
        window.clearTimeout(timer)
        reject(error)
      },
    )
  })
}

export interface SelectionFailure {
  kind: 'definitive' | 'transient' | 'ambiguous'
  code: string
  status: number
  requestId: string | null
  retryAfterSeconds: number | null
  resetSession: boolean
}

const DEFINITIVE_CODES = new Set([
  'session_not_found',
  'evidence_not_found',
  'course_not_found',
  'note_not_found',
  'approval_invalid',
  'approval_stale',
  'approval_expired',
  'approval_consumed',
  'approval_required',
  'provider_unavailable',
  'operation_conflict',
  'operation_unavailable',
  'note_evidence_limit',
  'retention_requires_excerpt',
  'validation_error',
  'attachments_not_allowed',
  'evidence_ids_not_allowed',
  'theory_course_required',
  'payload_too_large',
  'evidence_too_large',
  'feature_disabled',
  'source_revision_stale',
  'invalid_source_range',
  'source_not_found',
  'material_not_found',
  'invalid_cursor',
  'unauthorized',
  'forbidden',
  'request_failed',
])

const TRANSIENT_CODES = new Set([
  'rate_limited',
  'evidence_unavailable',
  'preview_rate_limited',
  'approval_capacity',
  'projection_busy',
])

const AMBIGUOUS_CODES = new Set([
  'network_error',
  'timeout',
  'server_error',
  'invalid_response',
  'gateway_error',
])

export const KNOWN_SELECTION_ERROR_CODES = Array.from(
  new Set([
    ...DEFINITIVE_CODES,
    ...TRANSIENT_CODES,
    ...AMBIGUOUS_CODES,
    'generic',
  ]),
)

export function normalizeSelectionApiError(
  error: unknown,
  surface: EvidenceErrorSurface,
): ApiError | SelectionSendTimeoutError {
  if (error instanceof SelectionSendTimeoutError) {
    return error
  }
  return normalizeEvidenceError(error, surface)
}

export function classifySendFailure(error: unknown): SelectionFailure {
  if (error instanceof SelectionSendTimeoutError) {
    return {
      kind: 'ambiguous',
      code: 'timeout',
      status: 0,
      requestId: null,
      retryAfterSeconds: null,
      resetSession: false,
    }
  }
  const normalized = normalizeSelectionApiError(error, 'send')
  if (normalized instanceof SelectionSendTimeoutError) {
    return classifySendFailure(normalized)
  }
  const code = normalized.code ?? 'request_failed'
  const requestId = normalized.requestId
  const retryAfterSeconds = normalized.retryAfterSeconds
  if (code === 'network_error') {
    return {
      kind: 'ambiguous',
      code,
      status: 0,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  const status = normalized.status
  if (status === 429) {
    return {
      kind: 'transient',
      code: 'rate_limited',
      status,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  if (status === 503) {
    if (normalized.code === 'evidence_unavailable') {
      return {
        kind: 'transient',
        code,
        status,
        requestId,
        retryAfterSeconds,
        resetSession: false,
      }
    }
    if (normalized.code === 'feature_disabled') {
      return {
        kind: 'definitive',
        code,
        status,
        requestId,
        retryAfterSeconds,
        resetSession: false,
      }
    }
    return {
      kind: 'ambiguous',
      code: 'gateway_error',
      status,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  if (status >= 500) {
    return {
      kind: 'ambiguous',
      code: code === 'server_error' ? 'server_error' : 'gateway_error',
      status,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  if (status === 429 || TRANSIENT_CODES.has(code)) {
    return {
      kind: 'transient',
      code,
      status,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  if (AMBIGUOUS_CODES.has(code)) {
    return {
      kind: 'ambiguous',
      code,
      status,
      requestId,
      retryAfterSeconds,
      resetSession: false,
    }
  }
  return {
    kind: 'definitive',
    code: DEFINITIVE_CODES.has(code) ? code : 'request_failed',
    status,
    requestId,
    retryAfterSeconds,
    resetSession: code === 'session_not_found',
  }
}

export interface PreviewFailure {
  kind:
    | 'rate'
    | 'feature_disabled'
    | 'transient'
    | 'ambiguous'
    | 'definitive'
  code: string
  status: number
  requestId: string | null
  retryAfterSeconds: number | null
  resetSession: boolean
}

export function classifyPreviewFailure(error: unknown): PreviewFailure {
  const normalized = normalizeSelectionApiError(error, 'preview')
  if (normalized instanceof SelectionSendTimeoutError) {
    return {
      kind: 'ambiguous',
      code: 'timeout',
      status: 0,
      requestId: null,
      retryAfterSeconds: null,
      resetSession: false,
    }
  }
  const status = normalized.status
  const code = normalized.code ?? 'request_failed'
  const base = {
    code,
    status,
    requestId: normalized.requestId,
    retryAfterSeconds: normalized.retryAfterSeconds,
    resetSession: code === 'session_not_found',
  }
  if (code === 'network_error' || code === 'timeout') {
    return { ...base, kind: 'ambiguous' }
  }
  if (status === 429 || code === 'preview_rate_limited' || code === 'approval_capacity') {
    return {
      ...base,
      kind: 'rate',
      code: code === 'approval_capacity' ? 'approval_capacity' : 'preview_rate_limited',
    }
  }
  if (code === 'feature_disabled') {
    return { ...base, kind: 'feature_disabled' }
  }
  if (code === 'evidence_unavailable') {
    return { ...base, kind: 'transient' }
  }
  if (status === 503) {
    return { ...base, kind: 'ambiguous', code: 'gateway_error' }
  }
  if (status >= 500) {
    return { ...base, kind: 'ambiguous' }
  }
  return {
    ...base,
    kind: 'definitive',
    code: DEFINITIVE_CODES.has(code) ? code : 'request_failed',
  }
}

export interface ManualFailure {
  ambiguous: boolean
  code: string
  status: number
  requestId: string | null
}

export function classifyManualFailure(
  error: unknown,
  surface: EvidenceErrorSurface = 'evidence',
): ManualFailure {
  const normalized = normalizeEvidenceError(error, surface)
  const status = normalized.status
  const code = normalized.code ?? 'request_failed'
  const ambiguous =
    code === 'network_error' ||
    code === 'timeout' ||
    code === 'server_error' ||
    status === 0 ||
    status >= 500
  return {
    ambiguous,
    code,
    status,
    requestId: normalized.requestId,
  }
}

export function selectionErrorKey(code: string | null | undefined): string {
  if (code && KNOWN_SELECTION_ERROR_CODES.includes(code)) {
    return `chat.selection.errors.${code}`
  }
  return 'chat.selection.errors.generic'
}
