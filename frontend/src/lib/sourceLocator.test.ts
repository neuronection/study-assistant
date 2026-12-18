import { describe, expect, test } from 'vitest'

import {
  formatEvidenceLocator,
  formatLegacyLocatorSummary,
  formatLocatorSummary,
  formatV2SourceLocator,
  isLegacyLocator,
  isSourceLocator,
  toSourceSelectionPayload,
} from './sourceLocator'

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

  test('keeps legacy v1 wording unchanged', () => {
    const legacy = {
      coordinate_space: 'chunk',
      chunk_id: 'chunk-1',
      page: 4,
      line: 9,
      cell: 'C2',
      char_start: 3,
      char_end: 8,
    }
    expect(formatLegacyLocatorSummary(legacy)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2',
    )
    expect(formatLocatorSummary(legacy)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2',
    )
    expect(formatEvidenceLocator(legacy)).toBe(
      'chunk · chunk chunk-1 · p. 4 · line 9 · cell C2 · chars 3–8',
    )
    expect(isLegacyLocator(legacy)).toBe(true)
    expect(isSourceLocator(legacy)).toBe(false)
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
