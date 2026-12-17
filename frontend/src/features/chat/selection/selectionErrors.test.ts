import { describe, expect, test } from 'vitest'

import { ApiError } from '@/lib/api'
import {
  SelectionSendTimeoutError,
  classifyManualFailure,
  classifyPreviewFailure,
  classifySendFailure,
  selectionErrorKey,
  withSelectionTimeout,
} from './selectionErrors'

describe('selectionErrors', () => {
  test('classifies definitive, transient and ambiguous send failures', () => {
    expect(
      classifySendFailure(new ApiError('x', 409, null, { code: 'approval_stale' })),
    ).toMatchObject({ kind: 'definitive', code: 'approval_stale' })
    expect(
      classifySendFailure(
        new ApiError('x', 404, null, { code: 'session_not_found', requestId: 'req-1' }),
      ),
    ).toMatchObject({
      kind: 'definitive',
      code: 'session_not_found',
      resetSession: true,
      requestId: 'req-1',
    })
    expect(
      classifySendFailure(
        new ApiError('x', 429, null, { retryAfterSeconds: 7 }),
      ),
    ).toMatchObject({ kind: 'transient', code: 'rate_limited', retryAfterSeconds: 7 })
    expect(
      classifySendFailure(
        new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
      ),
    ).toMatchObject({ kind: 'transient', code: 'evidence_unavailable' })
    expect(
      classifySendFailure(
        new ApiError('x', 503, null, { code: 'feature_disabled' }),
      ),
    ).toMatchObject({ kind: 'definitive', code: 'feature_disabled' })
    expect(classifySendFailure(new ApiError('Service Unavailable', 503))).toMatchObject({
      kind: 'ambiguous',
      code: 'gateway_error',
    })
    expect(classifySendFailure(new ApiError('Bad Gateway', 502))).toMatchObject({
      kind: 'ambiguous',
    })
    expect(classifySendFailure(new TypeError('network'))).toMatchObject({
      kind: 'ambiguous',
      code: 'network_error',
    })
    expect(classifySendFailure(new SelectionSendTimeoutError())).toMatchObject({
      kind: 'ambiguous',
      code: 'timeout',
    })
    expect(
      classifySendFailure(
        new ApiError('x', 422, null, { code: 'validation_error' }),
      ),
    ).toMatchObject({ kind: 'definitive', code: 'validation_error' })
  })

  test('classifies preview failures including rate, feature and ambiguous', () => {
    expect(
      classifyPreviewFailure(
        new ApiError('x', 429, null, { code: 'preview_rate_limited' }),
      ),
    ).toMatchObject({ kind: 'rate', code: 'preview_rate_limited' })
    expect(
      classifyPreviewFailure(
        new ApiError('x', 429, null, { code: 'approval_capacity' }),
      ),
    ).toMatchObject({ kind: 'rate', code: 'approval_capacity' })
    expect(
      classifyPreviewFailure(
        new ApiError('x', 503, null, { code: 'feature_disabled' }),
      ),
    ).toMatchObject({ kind: 'feature_disabled' })
    expect(
      classifyPreviewFailure(
        new ApiError('x', 503, null, { code: 'evidence_unavailable' }),
      ),
    ).toMatchObject({ kind: 'transient' })
    expect(classifyPreviewFailure(new TypeError('offline'))).toMatchObject({
      kind: 'ambiguous',
    })
  })

  test('manual failures flag ambiguous outcomes for 5xx and network', () => {
    expect(classifyManualFailure(new ApiError('x', 500))).toMatchObject({
      ambiguous: true,
    })
    expect(classifyManualFailure(new TypeError('offline')).ambiguous).toBe(true)
    expect(
      classifyManualFailure(new ApiError('x', 422, null, { code: 'validation_error' })),
    ).toMatchObject({ ambiguous: false, code: 'validation_error' })
  })

  test('timeout stops waiting without aborting the underlying promise', async () => {
    const box: { resolve?: (value: string) => void } = {}
    const pending = new Promise<string>((resolve) => {
      box.resolve = resolve
    })
    await expect(withSelectionTimeout(pending, 5)).rejects.toBeInstanceOf(
      SelectionSendTimeoutError,
    )
    box.resolve?.('late')
  })

  test('maps known error codes to locale keys without arbitrary keys', () => {
    expect(selectionErrorKey('approval_stale')).toBe(
      'chat.selection.errors.approval_stale',
    )
    expect(selectionErrorKey('unknown-code')).toBe('chat.selection.errors.generic')
    expect(selectionErrorKey(null)).toBe('chat.selection.errors.generic')
  })
})
