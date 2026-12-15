import { afterEach, describe, expect, test, vi } from 'vitest'

import { ApiError, uploadPersonaMedia } from '@/lib/api'
import { markProfileSettled } from '@/lib/api/client'

import {
  personaMediaUploadErrorKey,
  type PersonaMediaUploadErrorKey,
} from './personaMediaUpload'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('persona media upload client', () => {
  test('maps typed ApiError detail codes to fallback notices', () => {
    const cases: Array<[unknown, PersonaMediaUploadErrorKey]> = [
      [new ApiError('disabled', 503, { code: 'media_upload_disabled' }), 'uploadDisabled'],
      [new ApiError('disabled', 503, { code: 'media_disabled' }), 'mediaDisabled'],
      [new ApiError('big', 413, { code: 'payload_too_large' }), 'uploadTooLarge'],
      [new ApiError('slow', 429, { code: 'media_upload_rate_limited' }), 'uploadRateLimited'],
      [new ApiError('bad', 415, { code: 'unsupported_media_type' }), 'uploadInvalid'],
      [new ApiError('down', 503, { code: 'other' }), 'uploadUnavailable'],
      [new ApiError('network', 0), 'uploadUnavailable'],
      [new ApiError('teapot', 418, { code: 'other' }), 'uploadFailed'],
      [new Error('network'), 'uploadUnavailable'],
    ]
    for (const [error, expected] of cases) {
      expect(personaMediaUploadErrorKey(error)).toBe(expected)
    }
  })

  test('rejects files over the 5 MiB cap before any request', async () => {
    const file = new File(['x'], 'huge.png', { type: 'image/png' })
    Object.defineProperty(file, 'size', { value: 5 * 1024 * 1024 + 1 })
    const Xhr = vi.fn()
    vi.stubGlobal('XMLHttpRequest', Xhr)
    await expect(uploadPersonaMedia(file, 'avatar')).rejects.toMatchObject({
      status: 413,
      detail: { code: 'payload_too_large' },
    })
    expect(Xhr).not.toHaveBeenCalled()
  })

  test('uploads multipart with kind, reports progress and parses the asset', async () => {
    markProfileSettled()
    const assetId = 'a'.repeat(64)
    const sent: Array<{ url: string; method: string; body: FormData; headers: Record<string, string> }> =
      []
    class FakeXhr {
      status = 201
      responseText = JSON.stringify({
        asset_id: assetId,
        kind: 'avatar',
        url: `/api/v1/personas/media/${assetId}`,
        thumb_url: `/api/v1/personas/media/${assetId}/thumb`,
        width: 512,
        height: 512,
        bytes: 100,
        content_type: 'image/webp',
        sha256: assetId,
      })
      upload = { onprogress: null as ((event: ProgressEvent) => void) | null }
      onload: (() => void) | null = null
      onerror: (() => void) | null = null
      onabort: (() => void) | null = null
      method = ''
      url = ''
      headers: Record<string, string> = {}
      body: FormData | null = null

      open(method: string, url: string) {
        this.method = method
        this.url = url
      }

      setRequestHeader(key: string, value: string) {
        this.headers[key] = value
      }

      send(body: FormData) {
        this.body = body
        sent.push({ url: this.url, method: this.method, body, headers: this.headers })
        this.upload.onprogress?.({
          lengthComputable: true,
          loaded: 40,
          total: 100,
        } as ProgressEvent)
        this.onload?.()
      }

      abort() {
        this.onabort?.()
      }
    }
    vi.stubGlobal('XMLHttpRequest', FakeXhr)
    const onProgress = vi.fn()
    const file = new File(['x'], 'avatar.png', { type: 'image/png' })
    const result = await uploadPersonaMedia(file, 'avatar', { onProgress })
    expect(result.asset_id).toBe(assetId)
    expect(sent).toHaveLength(1)
    expect(sent[0]?.method).toBe('POST')
    expect(sent[0]?.url).toBe('/api/v1/personas/media?kind=avatar')
    expect(sent[0]?.body).toBeInstanceOf(FormData)
    expect(sent[0]?.body.get('file')).toBeTruthy()
    expect(onProgress).toHaveBeenCalledWith(40)
  })

  test('extracts the server detail code on upload failure', async () => {
    markProfileSettled()
    class FakeXhr {
      status = 503
      responseText = JSON.stringify({
        detail: { code: 'media_upload_disabled', message: 'uploads are disabled' },
      })
      upload = { onprogress: null }
      onload: (() => void) | null = null
      onerror: (() => void) | null = null
      onabort: (() => void) | null = null
      open() {}
      setRequestHeader() {}
      send() {
        this.onload?.()
      }
      abort() {}
    }
    vi.stubGlobal('XMLHttpRequest', FakeXhr)
    const file = new File(['x'], 'avatar.png', { type: 'image/png' })
    await expect(uploadPersonaMedia(file, 'tag')).rejects.toMatchObject({
      status: 503,
      message: 'uploads are disabled',
      detail: { code: 'media_upload_disabled' },
    })
  })
})
