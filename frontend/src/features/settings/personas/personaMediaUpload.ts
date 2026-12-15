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
  if (code === 'payload_too_large') return 'uploadTooLarge'
  if (code === 'media_upload_rate_limited') return 'uploadRateLimited'
  if (code === 'invalid_media' || code === 'unsupported_media_type' || code === 'invalid_media_kind') {
    return 'uploadInvalid'
  }
  if (error.status === 0 || error.status >= 500) return 'uploadUnavailable'
  return 'uploadFailed'
}
