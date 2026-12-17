import type { UnsupportedTypeDetail } from './hand-types'
import { resolveStepUp } from '@/components/auth/stepUpController'
import { stepUpChallengeOf } from '@/lib/stepUpChallenge'

export interface ApiErrorMeta {
  code?: string | null
  requestId?: string | null
  retryAfterSeconds?: number | null
}

export class ApiError extends Error {
  status: number
  detail: unknown
  code: string | null
  requestId: string | null
  retryAfterSeconds: number | null

  constructor(
    message: string,
    status: number,
    detail?: unknown,
    meta?: ApiErrorMeta,
  ) {
    super(message)
    this.status = status
    this.detail = detail
    this.code = meta?.code ?? null
    this.requestId = meta?.requestId ?? null
    this.retryAfterSeconds = meta?.retryAfterSeconds ?? null
  }
}

export type { UnsupportedTypeDetail } from './hand-types'

export function unsupportedTypeDetail(detail: unknown): UnsupportedTypeDetail | null {
  if (
    detail !== null &&
    typeof detail === 'object' &&
    !Array.isArray(detail) &&
    (detail as { reason?: unknown }).reason === 'unsupported_type'
  ) {
    return detail as UnsupportedTypeDetail
  }
  return null
}

export function apiDetailMessage(detail: unknown): string | null {
  if (typeof detail === 'string') {
    return detail.trim() ? detail : null
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((entry) => {
        if (entry === null || typeof entry !== 'object') {
          return String(entry)
        }
        const record = entry as { loc?: unknown; msg?: unknown }
        const loc = Array.isArray(record.loc)
          ? record.loc.filter((part) => part !== 'body').join('.')
          : ''
        const msg =
          typeof record.msg === 'string' ? record.msg : String(record.msg ?? '')
        return loc ? `${loc}: ${msg}` : msg
      })
      .filter((part) => part.length > 0)
    return parts.length > 0 ? parts.join('; ') : null
  }
  if (detail !== null && typeof detail === 'object') {
    const record = detail as { message?: unknown }
    if (typeof record.message === 'string' && record.message.trim()) {
      return record.message
    }
  }
  if (detail !== null && detail !== undefined) {
    return String(detail)
  }
  return null
}

function parseRetryAfter(response: Response): number | null {
  const raw = response.headers?.get('Retry-After') ?? null
  if (raw === null) {
    return null
  }
  const trimmed = raw.trim()
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number(trimmed)
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : null
  }
  const date = Date.parse(trimmed)
  if (Number.isFinite(date)) {
    const seconds = Math.max(0, Math.ceil((date - Date.now()) / 1000))
    return seconds
  }
  return null
}

function errorMetaFrom(
  response: Response,
  body: { detail?: unknown; request_id?: unknown } | null,
): ApiErrorMeta {
  const detail = body?.detail
  let code: string | null = null
  let requestId: string | null = response.headers?.get('X-Request-ID') ?? null
  if (
    detail !== null &&
    typeof detail === 'object' &&
    !Array.isArray(detail)
  ) {
    const record = detail as { code?: unknown; request_id?: unknown }
    if (typeof record.code === 'string' && record.code.trim().length > 0) {
      code = record.code.trim()
    }
    if (
      typeof record.request_id === 'string' &&
      record.request_id.trim().length > 0
    ) {
      requestId = record.request_id.trim()
    }
  }
  if (
    requestId === null &&
    typeof body?.request_id === 'string' &&
    body.request_id.trim().length > 0
  ) {
    requestId = body.request_id.trim()
  }
  return {
    code,
    requestId,
    retryAfterSeconds: parseRetryAfter(response),
  }
}

export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as {
    detail?: unknown
    request_id?: unknown
  } | null
  const meta = errorMetaFrom(response, body)
  return new ApiError(
    apiDetailMessage(body?.detail) ?? `request failed: ${response.status}`,
    response.status,
    body?.detail,
    meta,
  )
}

export async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw await apiErrorFromResponse(response)
  }
  return (await response.json()) as T
}

export async function expectOk(response: Response): Promise<void> {
  if (!response.ok) {
    throw await apiErrorFromResponse(response)
  }
}

let activeProfileId: string | null = null

// §15 boot gate — the shell's first render wave fires profile-scoped
// queries before the active profile is settled (localStorage restore +
// web-mode Default adoption), and in server identity mode those would
// all 400 ("X-Profile-Id required"). Profile-scoped requests therefore
// wait on `markProfileSettled`, which AppShell calls once the selection
// is decided. Exempt prefixes mirror the backend's
// PROFILE_BIND_EXEMPT_PREFIXES (main.py) so auth/instance/profile
// traffic is never blocked.
let profileSettled = false
let profileWaiters: Array<() => void> = []

export function markProfileSettled(): void {
  if (profileSettled) {
    return
  }
  profileSettled = true
  for (const resolve of profileWaiters.splice(0)) {
    resolve()
  }
}

/** Read-only probe for surfaces that must not fetch before the boot gate
 * settles (the persona switcher stays hidden until then). */
export function isProfileSettled(): boolean {
  return profileSettled
}

/** Test seam — the settled state is process-wide module state. */
export function resetProfileGateForTests(): void {
  profileSettled = false
  profileWaiters = []
}

const PROFILE_EXEMPT_PREFIXES: readonly string[] = [
  '/api/v1/auth',
  '/api/v1/me',
  '/api/v1/profiles',
  '/api/v1/admin',
  '/api/v1/health',
  '/api/v1/instance',
  '/api/v1/desktop',
  '/api/v1/shell',
  '/api/docs',
]

function needsProfileGate(url: string): boolean {
  if (profileSettled || !url.startsWith('/api/')) {
    return false
  }
  return !PROFILE_EXEMPT_PREFIXES.some((prefix) => url.startsWith(prefix))
}

let shellToken: string | null = null
try {
  const fromUrl = new URLSearchParams(window.location.search).get('shell')
  if (fromUrl) sessionStorage.setItem('nx_shell', fromUrl)
  shellToken = fromUrl ?? sessionStorage.getItem('nx_shell')
} catch {
  shellToken = null
}

/** Fired when a request cannot be authenticated even after a refresh
 * attempt — the AuthGate listens and drops back to the login screen. */
export const UNAUTHENTICATED_EVENT = 'nx:unauthenticated'

export function hasShellToken(): boolean {
  return shellToken !== null
}

function cookieValue(name: string): string | null {
  const prefix = `${name}=`
  const match = document.cookie.split('; ').find((part) => part.startsWith(prefix))
  return match ? decodeURIComponent(match.slice(prefix.length)) : null
}

export function setActiveProfile(profileId: string | null): void {
  activeProfileId = profileId
}

export function getActiveProfile(): string | null {
  return activeProfileId
}

function waitForProfileGate(): Promise<void> {
  return new Promise<void>((resolve) => {
    profileWaiters.push(resolve)
  })
}

function requestHeaders(init?: HeadersInit): Headers {
  const headers = new Headers(init)
  if (activeProfileId !== null) {
    headers.set('X-Profile-Id', activeProfileId)
  }
  if (shellToken !== null && !headers.has('X-Shell-Token')) {
    headers.set('X-Shell-Token', shellToken)
  }
  const csrf = cookieValue('sa_csrf')
  if (csrf !== null && !headers.has('X-CSRF-Token')) {
    headers.set('X-CSRF-Token', csrf)
  }
  return headers
}

async function rawFetch(url: string, init: RequestInit): Promise<Response> {
  if (needsProfileGate(url)) {
    await waitForProfileGate()
  }
  return fetch(url, { ...init, headers: requestHeaders(init.headers) })
}

let refreshInFlight: Promise<boolean> | null = null

/** Rotate the refresh cookie once (deduplicated) — true when a new
 * session was established. */
export function tryRefreshSession(): Promise<boolean> {
  if (refreshInFlight === null) {
    refreshInFlight = rawFetch('/api/v1/auth/refresh', { method: 'POST' })
      .then((response) => response.ok)
      .catch(() => false)
      .finally(() => {
        refreshInFlight = null
      })
  }
  return refreshInFlight
}

export async function apiFetch(
  url: string,
  init: RequestInit & { stepUpRetried?: boolean } = {},
): Promise<Response> {
  const response = await rawFetch(url, init)
  if (response.status === 403 && !url.startsWith('/api/v1/auth/')) {
    // A gated admin mutation answered `403 step_up_required`: ask the
    // mounted provider for the password proof, then replay exactly once.
    // A cancel (or `step_up_unavailable`) leaves the action untouched.
    const challenge = await stepUpChallengeOf(response)
    if (
      challenge?.code === 'step_up_required' &&
      !init.stepUpRetried &&
      (await resolveStepUp(challenge))
    ) {
      return apiFetch(url, { ...init, stepUpRetried: true })
    }
    return response
  }
  if (response.status !== 401 || url.startsWith('/api/v1/auth/')) {
    return response
  }
  // Expired access with a live refresh cookie: rotate + retry once,
  // silently. Otherwise tell the world the session is gone.
  if (await tryRefreshSession()) {
    const retried = await rawFetch(url, init)
    if (retried.status !== 401) {
      return retried
    }
    window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
    return retried
  }
  window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
  return response
}

export interface ApiUploadOptions {
  onProgress?: (percent: number | null) => void
  signal?: AbortSignal
}

/** Multipart upload with upload progress; same auth/error semantics as apiFetch. */
export async function apiUploadJson<T>(
  url: string,
  form: FormData,
  options: ApiUploadOptions = {},
): Promise<T> {
  if (needsProfileGate(url)) {
    await waitForProfileGate()
  }
  if (typeof XMLHttpRequest === 'undefined') {
    const response = await apiFetch(url, {
      method: 'POST',
      body: form,
      signal: options.signal,
    })
    return json<T>(response)
  }
  const send = (): Promise<{ status: number; body: unknown }> =>
    new Promise((resolve, reject) => {
      if (options.signal?.aborted) {
        reject(new DOMException('Upload aborted', 'AbortError'))
        return
      }
      const xhr = new XMLHttpRequest()
      xhr.open('POST', url)
      const headers = requestHeaders()
      headers.forEach((value, key) => xhr.setRequestHeader(key, value))
      const onProgress = (event: ProgressEvent) => {
        if (!options.onProgress) return
        if (event.lengthComputable && event.total > 0) {
          options.onProgress(Math.round((event.loaded / event.total) * 100))
        } else {
          options.onProgress(null)
        }
      }
      if (xhr.upload) {
        xhr.upload.onprogress = onProgress
      } else {
        xhr.onprogress = onProgress
      }
      const onAbort = () => {
        xhr.abort()
      }
      options.signal?.addEventListener('abort', onAbort, { once: true })
      const cleanup = () => options.signal?.removeEventListener('abort', onAbort)
      xhr.onload = () => {
        cleanup()
        let body: unknown
        try {
          body = xhr.responseText ? JSON.parse(xhr.responseText) : null
        } catch {
          body = null
        }
        resolve({ status: xhr.status, body })
      }
      xhr.onerror = () => {
        cleanup()
        reject(new ApiError('upload failed', 0))
      }
      xhr.onabort = () => {
        cleanup()
        reject(new DOMException('Upload aborted', 'AbortError'))
      }
      xhr.send(form)
    })

  const errorOf = (result: { status: number; body: unknown }): ApiError => {
    const detail =
      result.body !== null &&
      typeof result.body === 'object' &&
      'detail' in result.body
        ? (result.body as { detail: unknown }).detail
        : undefined
    return new ApiError(
      apiDetailMessage(detail) ?? `request failed: ${result.status}`,
      result.status,
      detail,
    )
  }

  let result = await send()
  if (result.status === 401 && !url.startsWith('/api/v1/auth/')) {
    if (await tryRefreshSession()) {
      result = await send()
      if (result.status !== 401 && result.status >= 200 && result.status < 300) {
        return result.body as T
      }
      if (result.status === 401) {
        window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
      }
      throw errorOf(result)
    }
    window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
    throw errorOf(result)
  }
  if (result.status >= 200 && result.status < 300) {
    return result.body as T
  }
  throw errorOf(result)
}

export function blobUrl(sha: string): string {
  return `/api/v1/blobs/${sha}`
}

export function audioFilename(blob: Blob): string {
  if (blob.type.includes('mp4')) return 'dictation.m4a'
  if (blob.type.includes('ogg')) return 'dictation.ogg'
  if (blob.type.includes('wav')) return 'dictation.wav'
  return 'dictation.webm'
}
