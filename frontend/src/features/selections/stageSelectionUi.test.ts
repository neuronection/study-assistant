import { describe, expect, test } from 'vitest'

import en from '@/locales/en.json'
import { ApiError } from '@/lib/api'

import {
  canSaveExcerpt,
  classifyStageSelectionError,
  defaultRetentionForPreview,
  formatCountdown,
  isRetriableStageSelectionError,
  newClaimNonce,
  normalizeRetentionForPreview,
  readPreviewLocatorParts,
  readPreviewSelection,
  secondsUntil,
  stageCodeCopyKey,
} from './stageSelectionUi'

function apiError(status: number, code?: string, requestId?: string) {
  return new ApiError('api error', status, { code, message: code ?? 'err' }, {
    code,
    requestId,
  })
}

describe('stage selection error classification', () => {
  test('maps every closed native/harness code to an honest state', () => {
    expect(classifyStageSelectionError(apiError(401))).toMatchObject({
      kind: 'session-expired',
    })
    expect(classifyStageSelectionError(apiError(403, 'forbidden_profile'))).toMatchObject({
      kind: 'wrong-profile',
    })
    expect(classifyStageSelectionError(apiError(403, 'session_unavailable'))).toMatchObject({
      kind: 'session-unavailable',
    })
    expect(classifyStageSelectionError(apiError(403))).toMatchObject({
      kind: 'forbidden',
    })
    expect(classifyStageSelectionError(apiError(404, 'receipt_not_found'))).toMatchObject({
      kind: 'not-found',
    })
    expect(classifyStageSelectionError(apiError(409, 'receipt_already_claimed'))).toMatchObject({
      kind: 'already-claimed',
    })
    expect(classifyStageSelectionError(apiError(409, 'receipt_conflict'))).toMatchObject({
      kind: 'conflict',
    })
    expect(classifyStageSelectionError(apiError(410, 'receipt_expired'))).toMatchObject({
      kind: 'expired',
    })
    expect(classifyStageSelectionError(apiError(410, 'receipt_unavailable'))).toMatchObject({
      kind: 'unavailable',
    })
    expect(classifyStageSelectionError(apiError(410, 'receipt_revoked'))).toMatchObject({
      kind: 'revoked',
    })
    expect(classifyStageSelectionError(apiError(429, 'rate_limited'))).toMatchObject({
      kind: 'rate-limited',
    })
    expect(classifyStageSelectionError(apiError(503, 'feature_disabled'))).toMatchObject({
      kind: 'feature-disabled',
    })
    expect(classifyStageSelectionError(apiError(503, 'epoch_unavailable'))).toMatchObject({
      kind: 'restart-required',
    })
    expect(classifyStageSelectionError(apiError(503, 'stage_unavailable'))).toMatchObject({
      kind: 'store-unavailable',
    })
    expect(classifyStageSelectionError(apiError(503, 'platform_unsupported'))).toMatchObject({
      kind: 'platform-unsupported',
    })
    expect(classifyStageSelectionError(apiError(422, 'validation_error'))).toMatchObject({
      kind: 'validation',
    })
    expect(classifyStageSelectionError(apiError(500))).toMatchObject({
      kind: 'error',
    })
  })

  test('classifies offline and network failures and retryability', () => {
    expect(classifyStageSelectionError(new ApiError('zero', 0))).toMatchObject({
      kind: 'network',
    })
    Object.defineProperty(navigator, 'onLine', {
      configurable: true,
      value: false,
    })
    expect(classifyStageSelectionError(new TypeError('Failed to fetch'))).toMatchObject({
      kind: 'offline',
    })
    Object.defineProperty(navigator, 'onLine', {
      configurable: true,
      value: true,
    })
    for (const kind of [
      'offline',
      'network',
      'store-unavailable',
      'restart-required',
      'error',
    ] as const) {
      expect(isRetriableStageSelectionError(kind)).toBe(true)
    }
    for (const kind of [
      'session-expired',
      'wrong-profile',
      'forbidden',
      'not-found',
      'expired',
      'unavailable',
      'revoked',
      'already-claimed',
      'conflict',
      'feature-disabled',
      'validation',
    ] as const) {
      expect(isRetriableStageSelectionError(kind)).toBe(false)
    }
  })
})

describe('stage selection UI helpers', () => {
  test('generates a 43-char base64url nonce matching the server pattern', () => {
    const first = newClaimNonce()
    const second = newClaimNonce()
    expect(first).toMatch(/^[A-Za-z0-9_-]{32,128}$/)
    expect(first).toHaveLength(43)
    expect(second).not.toBe(first)
  })

  test('reads preview locator parts and inert selection fields safely', () => {
    const selection = readPreviewSelection({
      kind: 'cell',
      text: 'print(1)',
      redacted: false,
      label: '  cell  ',
      language: 'python',
      locator: {
        start: [2, 0],
        end: [3, 4],
        revision: 'snapshot',
        unit_id: 'cell-0000',
      },
    })
    expect(selection).toEqual({
      kind: 'cell',
      text: 'print(1)',
      redacted: false,
      label: '  cell  ',
      language: 'python',
      locator: {
        start: [2, 0],
        end: [3, 4],
        revision: 'snapshot',
        unit_id: 'cell-0000',
      },
    })
    expect(readPreviewLocatorParts(selection.locator)).toEqual({
      lineStart: 2,
      columnStart: 0,
      lineEnd: 3,
      columnEnd: 4,
      revision: 'snapshot',
      unitId: 'cell-0000',
    })
    expect(readPreviewLocatorParts({ revision: 'unsaved' })).toMatchObject({
      revision: 'unsaved',
      lineStart: null,
    })
    expect(readPreviewLocatorParts({})).toBeNull()
  })

  test('formats countdowns and clamps expired values to zero', () => {
    const now = Date.parse('2026-12-20T10:00:00Z')
    expect(secondsUntil('2026-12-20T10:01:05Z', now)).toBe(65)
    expect(secondsUntil('2026-12-20T09:59:00Z', now)).toBe(0)
    expect(secondsUntil(null, now)).toBe(0)
    expect(formatCountdown(65)).toBe('01:05')
    expect(formatCountdown(0)).toBe('00:00')
  })

  test('selects reference-only default and disables excerpt for redacted or empty selection text', () => {
    const preview = (
      redacted: boolean,
      text: string,
    ): { selection: Record<string, unknown> } => ({
      selection: {
        kind: 'text',
        text,
        redacted,
        label: null,
        language: null,
        locator: null,
      },
    })
    expect(canSaveExcerpt({ redacted: true, text: 'secret' })).toBe(false)
    expect(canSaveExcerpt({ redacted: false, text: '   ' })).toBe(false)
    expect(canSaveExcerpt({ redacted: false, text: 'plain selection' })).toBe(true)
    expect(defaultRetentionForPreview(preview(true, 'secret'))).toBe(
      'reference_only',
    )
    expect(defaultRetentionForPreview(preview(false, '   '))).toBe(
      'reference_only',
    )
    expect(defaultRetentionForPreview(preview(false, 'plain selection'))).toBe(
      'excerpt',
    )
    expect(
      normalizeRetentionForPreview(preview(true, 'secret'), 'excerpt'),
    ).toBe('reference_only')
    expect(
      normalizeRetentionForPreview(preview(true, 'secret'), 'redacted'),
    ).toBe('redacted')
    expect(
      normalizeRetentionForPreview(preview(false, 'plain'), 'reference_only'),
    ).toBe('reference_only')
  })

  test('maps closed stage codes to platform/restart copy keys in the catalogue', () => {
    const expected: Record<string, string> = {
      stage_unavailable: 'Open Study Assistant to stage a selection',
      unauthorized: 'Pair this client again in Study Connected clients',
      forbidden_scope:
        'Stage selection is turned off or this client is not allowed',
      epoch_unavailable:
        'Study needs a restart before MCP tools can be used',
      restart_required: 'Stage selection requires a Study restart',
      platform_unsupported:
        'Stage selection is not supported on this platform',
      rate_limited: 'Too many stage requests; wait a minute',
      feature_disabled: 'Stage selection is turned off',
      already_claimed: 'Already claimed',
      not_found: 'Selection not found',
    }
    expect(expected).toBeDefined()
    for (const [code, copy] of Object.entries(expected)) {
      const key = stageCodeCopyKey(code)
      expect(key).not.toBeNull()
      const value = key
        ?.split('.')
        .reduce<unknown>((node, part) => {
          if (node && typeof node === 'object') {
            return (node as Record<string, unknown>)[part]
          }
          return undefined
        }, en)
      expect(typeof value).toBe('string')
      if (
        code === 'stage_unavailable' ||
        code === 'unauthorized' ||
        code === 'forbidden_scope' ||
        code === 'epoch_unavailable' ||
        code === 'restart_required' ||
        code === 'platform_unsupported' ||
        code === 'rate_limited' ||
        code === 'feature_disabled'
      ) {
        expect(value).toBe(copy)
      }
    }
    expect(stageCodeCopyKey('unknown_code')).toBe('selections.errors.generic.title')
    expect(stageCodeCopyKey(null)).toBeNull()
  })

  test('ships the fallback disclosure and origin copy in the English catalogue', () => {
    expect(en.chat.evidence.clientUnavailable).toBe('Client unavailable')
    expect(en.selections.preview.disclosure).toBe(
      'This selection came from {{client}}. Study has not checked it against your materials. It stays in memory only until you claim it or it expires (10 minutes); it is not included in backups unless you save it as evidence. No model runs and no note or card is created automatically.',
    )
    expect(en.selections.preview.targetHint).toBe(
      'Suggested by client — choose target yourself',
    )
    expect(en.chat.evidence.externalLocator).toBe(
      'External selection — not verified against Study source',
    )
    expect(en.selections.preview.redactedByClient).toBe('Redacted by client')
    expect(en.selections.preview.questionScrollLabel).toBe(
      'Client question (scrollable)',
    )
    expect(en.selections.preview.selectionScrollLabel).toBe(
      'Staged selection text (scrollable)',
    )
    expect(en.selections.preview.locatorExternal).toBe('External selection')
    expect(en.selections.preview.locatorLines).toBe(
      'Lines {{startLine}}:{{startColumn}}–{{endLine}}:{{endColumn}}',
    )
    expect(en.selections.preview.revisionSnapshot).toBe('Snapshot')
    expect(en.selections.preview.revisionUnsaved).toBe('Unsaved')
    expect(en.selections.preview.locatorUnit).toBe('Unit {{unit}}')
  })
})
