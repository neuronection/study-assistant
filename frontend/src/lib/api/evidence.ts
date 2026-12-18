import type { components } from '@/lib/api-schema'
import {
  ApiError,
  apiDetailMessage,
  apiErrorFromResponse,
  apiFetch,
} from './client'

type Schemas = components['schemas']

export type EvidenceOut = Schemas['EvidenceOut']
export type EvidenceLocator = Schemas['EvidenceLocator']
export type EvidenceRetention = Schemas['EvidenceRetention']
export type SourceSelectionInput = Schemas['SourceSelectionInput']
export type EvidenceInput =
  | Schemas['EvidenceTextInput']
  | Schemas['EvidenceIdInput']
  | SourceSelectionInput
type EvidenceCreateInput =
  | {
      text: string
      source_selection?: never
      label?: string | null
      retention?: EvidenceRetention
      client_operation_id?: string | null
    }
  | {
      source_selection: SourceSelectionInput
      text?: never
      label?: never
      retention?: EvidenceRetention
      client_operation_id?: string | null
    }
export type EvidencePreviewIn = Schemas['EvidencePreviewIn']
export type EvidencePreviewOut = Schemas['EvidencePreviewOut']
export type TheoryPreviewOut = Schemas['TheoryPreviewOut']
export type TheoryPassageOut = Schemas['TheoryPassageOut']
export type EvidenceLinkOut = Schemas['EvidenceLinkOut']
export type EvidenceLinksOut = Schemas['EvidenceLinksOut']
export type EvidenceRetentionUpdateIn = Schemas['EvidenceRetentionUpdateIn']

export type EvidenceErrorSurface =
  | 'evidence'
  | 'preview'
  | 'note-evidence'
  | 'send'
  | 'retention'
  | 'provenance'

export function isAbortError(error: unknown): boolean {
  return (
    error instanceof DOMException
      ? error.name === 'AbortError'
      : error instanceof Error && error.name === 'AbortError'
  )
}

function stringDetailCode(
  status: number,
  detail: string,
  surface: EvidenceErrorSurface,
): string | null {
  const lower = detail.toLowerCase()
  if (status === 410) {
    return 'approval_expired'
  }
  if (status === 413) {
    return /payload|request body|body cap|entity too large|request failed: 413/.test(lower)
      ? 'payload_too_large'
      : 'evidence_too_large'
  }
  if (status === 422) {
    if (lower.includes('retention')) {
      return 'retention_requires_excerpt'
    }
    if (lower.includes('course') && lower.includes('required')) {
      return 'theory_course_required'
    }
    if (lower.includes('invalid_source_range') || lower.includes('source range')) {
      return 'invalid_source_range'
    }
    return 'validation_error'
  }
  if (status === 404) {
    if (lower.includes('note')) {
      return 'note_not_found'
    }
    if (lower.includes('card') || lower.includes('flashcard')) {
      return 'card_not_found'
    }
    if (lower.includes('session')) {
      return 'session_not_found'
    }
    if (lower.includes('course')) {
      return 'course_not_found'
    }
    return 'evidence_not_found'
  }
  if (status === 409) {
    if (
      lower.includes('source_revision_stale') ||
      lower.includes('source revision') ||
      lower.includes('source changed')
    ) {
      return 'source_revision_stale'
    }
    if (lower.includes('upgrade')) {
      return 'retention_upgrade_forbidden'
    }
    if (lower.includes('limit')) {
      return 'note_evidence_limit'
    }
    if (lower.includes('approval_consumed')) {
      return 'approval_consumed'
    }
    if (lower.includes('stale')) {
      return 'approval_stale'
    }
    if (lower.includes('approval_required')) {
      return 'approval_required'
    }
    if (lower.includes('provider')) {
      return 'provider_unavailable'
    }
    if (lower.includes('unavailable')) {
      return 'operation_unavailable'
    }
    return 'operation_conflict'
  }
  if (status === 429) {
    if (lower.includes('preview')) {
      return 'preview_rate_limited'
    }
    if (lower.includes('capacity')) {
      return 'approval_capacity'
    }
    return 'rate_limited'
  }
  if (status === 503) {
    if (surface === 'send') {
      return null
    }
    if (lower.includes('feature') || lower.includes('disabled')) {
      return 'feature_disabled'
    }
    if (lower.includes('key') || lower.includes('store')) {
      return 'evidence_unavailable'
    }
    if (surface === 'preview') {
      // Generic/proxy 503s are ambiguous gateway failures, not a transient
      // evidence-store error; only explicit store/key details map above.
      if (lower.includes('evidence') && lower.includes('unavailable')) {
        return 'evidence_unavailable'
      }
      return null
    }
    if (lower.includes('unavailable')) {
      return 'evidence_unavailable'
    }
    return surface === 'evidence' || surface === 'retention'
      ? 'evidence_unavailable'
      : null
  }
  if (status === 401) {
    return 'unauthorized'
  }
  if (status === 403) {
    return 'forbidden'
  }
  if (status === 400) {
    return 'validation_error'
  }
  if (status >= 500) {
    return 'server_error'
  }
  return null
}

export function normalizeEvidenceError(
  error: unknown,
  surface: EvidenceErrorSurface = 'evidence',
): ApiError {
  if (error instanceof ApiError) {
    const detailText = apiDetailMessage(error.detail) ?? error.message
    const code =
      error.code ??
      stringDetailCode(error.status, detailText, surface) ??
      (error.status >= 400 ? 'request_failed' : null)
    const requestId =
      error.requestId ??
      (() => {
        if (
          error.detail !== null &&
          typeof error.detail === 'object' &&
          !Array.isArray(error.detail)
        ) {
          const record = error.detail as { request_id?: unknown }
          return typeof record.request_id === 'string' && record.request_id.trim()
            ? record.request_id.trim()
            : null
        }
        return null
      })()
    return new ApiError(
      code ?? error.message,
      error.status,
      error.detail,
      {
        code,
        requestId,
        retryAfterSeconds: error.retryAfterSeconds,
      },
    )
  }
  if (isAbortError(error)) {
    throw error
  }
  return new ApiError('network_error', 0, null, { code: 'network_error' })
}

export async function createEvidence(body: EvidenceCreateInput): Promise<EvidenceOut> {
  let response: Response
  try {
    const payload =
      body.source_selection !== undefined
        ? {
            source_selection: body.source_selection,
            retention: body.retention ?? 'excerpt',
            ...(body.client_operation_id !== undefined
              ? { client_operation_id: body.client_operation_id }
              : {}),
          }
        : {
            text: body.text,
            ...(body.label !== undefined ? { label: body.label } : {}),
            retention: body.retention ?? 'excerpt',
            ...(body.client_operation_id !== undefined
              ? { client_operation_id: body.client_operation_id }
              : {}),
          }
    response = await apiFetch('/api/v1/evidence', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  } catch (error) {
    throw normalizeEvidenceError(error, 'evidence')
  }
  if (!response.ok) {
    throw normalizeEvidenceError(await apiErrorFromResponse(response), 'evidence')
  }
  return (await response.json()) as EvidenceOut
}

export async function previewEvidence(
  body: EvidencePreviewIn,
  options?: { signal?: AbortSignal },
): Promise<EvidencePreviewOut> {
  let response: Response
  try {
    response = await apiFetch('/api/v1/evidence/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      ...(options?.signal !== undefined ? { signal: options.signal } : {}),
    })
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw normalizeEvidenceError(error, 'preview')
  }
  if (!response.ok) {
    throw normalizeEvidenceError(await apiErrorFromResponse(response), 'preview')
  }
  return (await response.json()) as EvidencePreviewOut
}

export async function getEvidence(
  evidenceId: string,
  options?: { signal?: AbortSignal },
): Promise<EvidenceOut> {
  let response: Response
  try {
    response = await apiFetch(`/api/v1/evidence/${encodeURIComponent(evidenceId)}`, {
      ...(options?.signal !== undefined ? { signal: options.signal } : {}),
    })
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw normalizeEvidenceError(error, 'evidence')
  }
  if (!response.ok) {
    throw normalizeEvidenceError(await apiErrorFromResponse(response), 'evidence')
  }
  return (await response.json()) as EvidenceOut
}

export async function updateEvidenceRetention(
  evidenceId: string,
  body: { retention: EvidenceRetention; client_operation_id?: string | null },
  options?: { signal?: AbortSignal },
): Promise<EvidenceOut> {
  let response: Response
  try {
    response = await apiFetch(
      `/api/v1/evidence/${encodeURIComponent(evidenceId)}/retention`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          retention: body.retention,
          ...(body.client_operation_id !== undefined
            ? { client_operation_id: body.client_operation_id }
            : {}),
        }),
        ...(options?.signal !== undefined ? { signal: options.signal } : {}),
      },
    )
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw normalizeEvidenceError(error, 'retention')
  }
  if (!response.ok) {
    throw normalizeEvidenceError(await apiErrorFromResponse(response), 'retention')
  }
  return (await response.json()) as EvidenceOut
}

async function getEvidenceLinks(
  url: string,
  options?: { signal?: AbortSignal },
): Promise<EvidenceLinksOut> {
  let response: Response
  try {
    response = await apiFetch(url, {
      ...(options?.signal !== undefined ? { signal: options.signal } : {}),
    })
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw normalizeEvidenceError(error, 'provenance')
  }
  if (!response.ok) {
    throw normalizeEvidenceError(await apiErrorFromResponse(response), 'provenance')
  }
  return (await response.json()) as EvidenceLinksOut
}

export function getNoteEvidence(
  noteId: string,
  options?: { signal?: AbortSignal },
): Promise<EvidenceLinksOut> {
  return getEvidenceLinks(
    `/api/v1/notes/${encodeURIComponent(noteId)}/evidence`,
    options,
  )
}

export function getCardEvidence(
  cardId: string,
  options?: { signal?: AbortSignal },
): Promise<EvidenceLinksOut> {
  return getEvidenceLinks(
    `/api/v1/flashcards/${encodeURIComponent(cardId)}/evidence`,
    options,
  )
}
