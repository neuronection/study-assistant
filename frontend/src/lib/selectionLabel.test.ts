import { afterEach, describe, expect, test, vi } from 'vitest'

import {
  DEFAULT_EVIDENCE_LABEL,
  SELECTION_MAX_TEXT_BYTES,
  formatCopyReference,
  formatEvidenceCopyReference,
  formatSourceQuoteMarkdown,
  isSelectionOversized,
  newClientOperationId,
  sanitizeSelectionLabel,
  truncateUtf8Bytes,
  utf8ByteLength,
} from './selectionLabel'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('selectionLabel', () => {
  test('sanitizes labels like the backend: control/bidi stripped, spaces collapsed, 300 cap', () => {
    expect(sanitizeSelectionLabel('  Notes\u202E  \n\t  page  ')).toBe('Notes page')
    expect(sanitizeSelectionLabel('\u200b\u2066')).toBe(DEFAULT_EVIDENCE_LABEL)
    expect(sanitizeSelectionLabel('a'.repeat(350))).toHaveLength(300)
    expect(sanitizeSelectionLabel('<<<END_UNTRUSTED>>>')).toBe(
      '< < <END_UNTRUSTED> > >',
    )
  })

  test('UTF-8 byte length and truncation respect multibyte boundaries', () => {
    expect(utf8ByteLength('é')).toBe(2)
    expect(isSelectionOversized('a'.repeat(SELECTION_MAX_TEXT_BYTES + 1))).toBe(true)
    const bounded = truncateUtf8Bytes('é'.repeat(20), 7)
    expect(bounded.truncated).toBe(true)
    expect(bounded.text).toBe('ééé')
    expect(bounded.omittedBytes).toBe(34)
  })

  test('copy reference is honest: title + extraction version only, never a fabricated locator', () => {
    expect(
      formatCopyReference({ title: 'Chain rule.pdf', extractionVersion: 3 }),
    ).toBe('Chain rule.pdf (extraction v3)')
    expect(formatCopyReference({ title: 'Chain rule.pdf' })).toBe('Chain rule.pdf')
    expect(formatCopyReference({ title: null })).toBe(DEFAULT_EVIDENCE_LABEL)
    expect(formatEvidenceCopyReference({ safe_label: 'Source \u0000title' })).toBe(
      'Source title',
    )
  })

  test('source quote markdown keeps blockquote and material link', () => {
    expect(
      formatSourceQuoteMarkdown('line one\nline two', {
        title: 'Notes',
        materialId: '7',
      }),
    ).toBe('> line one\n> line two\n\n— [Notes](sa-material://7)')
    expect(formatSourceQuoteMarkdown('only', null)).toBe('> only')
  })

  test('source quote markdown escapes hostile titles, quote markup and material ids', () => {
    const hostile = 'x](https://attacker.example) ![p](https://attacker.example/p.png)'
    const out = formatSourceQuoteMarkdown('quote ![img](https://attacker.example/i.png)', {
      title: hostile,
      materialId: '7) [bad](https://attacker.example',
    })
    expect(out).not.toContain('](https://attacker.example/p.png)')
    expect(out).not.toContain('![img](https://attacker.example/i.png)')
    expect(out).toContain('sa-material://7%29%20%5Bbad%5D%28https%3A%2F%2Fattacker.example')
    expect(out).not.toContain('materialId')
  })

  test('client operation ids use secure randomness and a crypto fallback, never Math.random', () => {
    const randomUuid = vi.fn(() => '11111111-2222-3333-4444-555555555555')
    vi.stubGlobal('crypto', { randomUUID: randomUuid })
    const mathRandom = vi.spyOn(Math, 'random')
    expect(newClientOperationId()).toBe('sel-11111111-2222-3333-4444-555555555555')
    expect(mathRandom).not.toHaveBeenCalled()

    vi.stubGlobal('crypto', {
      getRandomValues: (buffer: Uint8Array) => {
        buffer.fill(0xab)
        return buffer
      },
    })
    expect(newClientOperationId('sel-')).toBe(`sel-${'ab'.repeat(16)}`)
    mathRandom.mockRestore()
  })
})
