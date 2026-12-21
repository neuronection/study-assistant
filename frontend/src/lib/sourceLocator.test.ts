import { describe, expect, test } from 'vitest'
import type { TFunction } from 'i18next'

import en from '@/locales/en.json'
import {
  formatEvidenceLocator,
  formatExternalLocator,
  formatLegacyLocatorSummary,
  formatLocatorSummary,
  formatV2SourceLocator,
  isExternalLocator,
  isLegacyLocator,
  isSourceLocator,
  toSourceSelectionPayload,
} from './sourceLocator'

/** Minimal English-catalogue translator so these tests fail on a missing key. */
const t = ((key: string, options?: Record<string, unknown>) => {
  const raw = key
    .split('.')
    .reduce<unknown>(
      (node, part) =>
        node && typeof node === 'object'
          ? (node as Record<string, unknown>)[part]
          : undefined,
      en,
    )
  if (typeof raw !== 'string') return key
  return raw.replace(/{{(\w+)}}/g, (_, name: string) =>
    String(options?.[name] ?? ''),
  )
}) as unknown as TFunction

const codeLocator = {
  coordinate_space: 'source',
  format_id: 'code',
  revision_key: 'sha-abc',
  unit_key: 'code',
  start_byte: 10,
  end_byte: 20,
  line_start: 2,
  line_end: 3,
  column_start: 0,
  column_end: 4,
}

const notebookLocator = {
  coordinate_space: 'source',
  format_id: 'notebook',
  revision_key: 'sha-abc',
  unit_key: 'cell-0001',
  line_start: 1,
  line_end: 2,
}

describe('sourceLocator', () => {
  test('formats v2 code and notebook locators', () => {
    expect(formatV2SourceLocator(codeLocator, { label: 'main.py:2' })).toBe(
      'main.py:2@sha-abc',
    )
    expect(formatV2SourceLocator(codeLocator, { label: 'main.py' })).toBe(
      'main.py:2@sha-abc',
    )
    expect(
      formatV2SourceLocator(notebookLocator, { label: 'analysis.ipynb' }),
    ).toBe('analysis.ipynb#cell-0001')
    expect(
      formatV2SourceLocator(notebookLocator, { label: 'analysis.ipynb#cell-0001' }),
    ).toBe('analysis.ipynb#cell-0001')
  })

  test('keeps v1 wording unchanged', () => {
    const v1 = {
      coordinate_space: 'chunk',
      chunk_id: 'chunk-1',
      page: 4,
      line: 9,
      cell: 'C2',
      char_start: 3,
      char_end: 8,
    }
    expect(formatLegacyLocatorSummary(v1)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2',
    )
    expect(formatLocatorSummary(v1)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2',
    )
    expect(formatEvidenceLocator(v1)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2 · chars 3–8',
    )
    expect(isLegacyLocator(v1)).toBe(true)
    expect(isSourceLocator(v1)).toBe(false)
    expect(isSourceLocator(codeLocator)).toBe(true)
  })

  test('locator summaries use the v2 formatter for source selections', () => {
    expect(formatLocatorSummary(codeLocator, { label: 'main.py:2' })).toBe(
      'main.py:2@sha-abc',
    )
    expect(formatEvidenceLocator(notebookLocator, { label: 'analysis.ipynb' })).toBe(
      'analysis.ipynb#cell-0001',
    )
    expect(formatLocatorSummary(null)).toBeNull()
  })

  test('treats v3 external locators as external/unresolved, never v1 or source', () => {
    const external = {
      coordinate_space: 'external',
      line_start: 2,
      column_start: 0,
      line_end: 3,
      column_end: 4,
      revision: 'snapshot',
      unit_key: 'cell-0000',
    }
    const unsaved = {
      coordinate_space: 'external',
      line_start: 0,
      column_start: 0,
      line_end: 1,
      column_end: 2,
      revision: 'unsaved',
    }
    expect(isExternalLocator(external)).toBe(true)
    expect(isExternalLocator(unsaved)).toBe(true)
    expect(isExternalLocator(codeLocator)).toBe(false)
    expect(isSourceLocator(external)).toBe(false)
    expect(isLegacyLocator(external)).toBe(false)
    expect(isLegacyLocator(external, 3)).toBe(false)
    expect(formatExternalLocator(external, { t })).toBe(
      'External selection · Lines 2:0–3:4 · Snapshot · Unit cell-0000',
    )
    expect(
      formatEvidenceLocator(external, { locatorSchemaVersion: 3, t }),
    ).toBe('External selection · Lines 2:0–3:4 · Snapshot · Unit cell-0000')
    expect(
      formatEvidenceLocator(unsaved, { locatorSchemaVersion: 3, t }),
    ).toBe('External selection · Lines 0:0–1:2 · Unsaved')
    expect(formatLocatorSummary(external, { t })).toBe(
      'External selection · Lines 2:0–3:4 · Snapshot · Unit cell-0000',
    )
    expect(
      formatExternalLocator({ ...external, coordinate_space: 'chunk' }, { t }),
    ).toBeNull()
    expect(formatEvidenceLocator(external, { t })).not.toMatch(/chunk/i)
  })

  test('validates locator schema versions and never labels unknown/future locators as v1 or external', () => {
    const v1 = {
      coordinate_space: 'chunk',
      chunk_id: 'chunk-1',
      line: 9,
    }
    const future = {
      coordinate_space: 'chunk',
      chunk_id: 'chunk-future',
      line: 9,
    }
    expect(isLegacyLocator(v1, 1)).toBe(true)
    expect(isLegacyLocator(v1, 2)).toBe(false)
    expect(isLegacyLocator(v1, 4)).toBe(false)
    expect(isLegacyLocator(v1, null)).toBe(true)
    expect(
      formatLocatorSummary(future, { locatorSchemaVersion: 4, t }),
    ).toBeNull()
    expect(
      formatEvidenceLocator(future, { locatorSchemaVersion: 4, t }),
    ).toBeNull()
    expect(
      formatLocatorSummary(codeLocator, { locatorSchemaVersion: 4, t }),
    ).toBeNull()
    expect(
      formatEvidenceLocator(codeLocator, { locatorSchemaVersion: 3, t }),
    ).toBeNull()
    expect(
      formatLocatorSummary(v1, { locatorSchemaVersion: 2, t }),
    ).toBeNull()
    expect(
      formatLocatorSummary(v1, { locatorSchemaVersion: 1, t }),
    ).toBe('chunk · chunk chunk-1 · line 9')
  })

  test('builds the source_selection payload without client quote or label', () => {
    expect(
      toSourceSelectionPayload({
        materialId: 'm1',
        revisionId: 'r1',
        revisionKey: 'rev-key',
        unitKey: 'code',
        startByte: 4,
        endByte: 9,
      }),
    ).toEqual({
      kind: 'source_selection',
      material_id: 'm1',
      revision_id: 'r1',
      unit_key: 'code',
      start_byte: 4,
      end_byte: 9,
    })
  })
})
