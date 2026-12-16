import { PersonaImageError } from '@/components/ui/persona-fields'
import { ApiError } from '@/lib/api'

import { errorCode } from './personaTypes'

export type PersonaMediaUploadErrorKey =
  | 'uploadDisabled'
  | 'mediaDisabled'
  | 'uploadTooLarge'
  | 'uploadRateLimited'
  | 'uploadInvalid'
  | 'uploadUnavailable'
  | 'uploadFailed'

/** Extract a typed upload error code (ApiError detail code or transport status). */
export function personaMediaUploadErrorKey(error: unknown): PersonaMediaUploadErrorKey {
  if (!(error instanceof ApiError)) return 'uploadUnavailable'
  const code = errorCode(error.detail)
  if (code === 'media_upload_disabled') return 'uploadDisabled'
  if (code === 'media_disabled') return 'mediaDisabled'
  if (code === 'payload_too_large' || error.status === 413) return 'uploadTooLarge'
  if (code === 'media_upload_rate_limited' || error.status === 429) return 'uploadRateLimited'
  if (
    code === 'invalid_media' ||
    code === 'unsupported_media_type' ||
    code === 'invalid_media_kind' ||
    error.status === 415 ||
    error.status === 422
  ) {
    return 'uploadInvalid'
  }
  if (error.status === 0 || [404, 405, 501, 503].includes(error.status)) {
    return 'uploadUnavailable'
  }
  return 'uploadFailed'
}

/**
 * Only deliberate degradation falls back to local data-URL encoding: offline /
 * missing endpoint (status 0/404/405/501) or the typed operator kill-switches
 * (`503` with `media_upload_disabled` / `media_disabled`). Generic 503s,
 * non-ApiError failures, validation, permission, rate-limit and other server
 * errors surface instead of bypassing the server.
 */
export function personaMediaUploadFallbackEligible(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false
  if (error.status === 0 || [404, 405, 501].includes(error.status)) return true
  if (error.status === 503) {
    const code = errorCode(error.detail)
    return code === 'media_upload_disabled' || code === 'media_disabled'
  }
  return false
}

/**
 * Re-throw a non-fallback upload failure as a non-`upload` PersonaImageError
 * so the shared picker shows the field error without replacing the draft with
 * a data URL.
 */
export function personaUploadImageError(error: unknown): PersonaImageError {
  const code = error instanceof ApiError ? errorCode(error.detail) : null
  if (
    error instanceof ApiError &&
    (error.status === 413 || code === 'payload_too_large')
  ) {
    return new PersonaImageError('too-large')
  }
  if (
    error instanceof ApiError &&
    (error.status === 415 || code === 'unsupported_media_type')
  ) {
    return new PersonaImageError('unsupported')
  }
  return new PersonaImageError('decode')
}
