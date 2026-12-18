import { describe, expect, test } from 'vitest'

import {
  buildSourceMapping,
  byteOffsetToUtf16,
  lineNumberOfUtf16,
  lineRangeToUtf16,
  selectionRangeFromUtf16,
  stripLeadingBom,
  uniqueSubstringRange,
  utf16ToByteOffset,
} from './sourceOffsets'

describe('sourceOffsets golden mapping', () => {
  const text = '😀a\tb\r\nc\rd\n'
  const mapping = buildSourceMapping(text)

  test('builds line starts with CRLF, CR and LF terminators', () => {
    expect(mapping.byteLength).toBe(13)
    expect(mapping.lineCount).toBe(4)
    expect(mapping.lineStartsBytes).toEqual([0, 9, 11, 13])
    expect(mapping.lineStartsUtf16).toEqual([0, 7, 9, 11])
    expect(mapping.lineContentEndsBytes).toEqual([7, 10, 12, 13])
    expect(mapping.lineTerminators).toEqual(['\r\n', '\r', '\n', null])
  })

  test('maps emoji, combining marks and tabs through UTF-8 and UTF-16 boundaries', () => {
    expect(utf16ToByteOffset(mapping, 0)).toBe(0)
    expect(utf16ToByteOffset(mapping, 2)).toBe(4)
    expect(utf16ToByteOffset(mapping, 3)).toBe(5)
    expect(utf16ToByteOffset(mapping, 4)).toBe(6)
    expect(byteOffsetToUtf16(mapping, 4)).toBe(2)
    expect(byteOffsetToUtf16(mapping, 5)).toBe(3)
    expect(byteOffsetToUtf16(mapping, 6)).toBe(4)
    expect(byteOffsetToUtf16(mapping, 2)).toBeNull()

    const combining = buildSourceMapping('e\u0301x')
    expect(combining.byteLength).toBe(4)
    expect(utf16ToByteOffset(combining, 2)).toBe(3)
    expect(byteOffsetToUtf16(combining, 3)).toBe(2)
    const marked = selectionRangeFromUtf16(combining, 0, 2)
    expect(marked.ok).toBe(true)
    if (marked.ok) {
      expect(marked.range.text).toBe('e\u0301')
      expect(marked.range.startByte).toBe(0)
      expect(marked.range.endByte).toBe(3)
      expect(marked.range.columnEnd).toBe(2)
    }
    const tabbed = selectionRangeFromUtf16(mapping, 4, 5)
    expect(tabbed.ok && tabbed.range.lineStart).toBe(1)
    if (tabbed.ok) {
      expect(tabbed.range.columnStart).toBe(4)
      expect(tabbed.range.columnEnd).toBe(5)
    }
  })

  test('half-open line_end and column_end on the last selected line', () => {
    const multiline = buildSourceMapping('xxAB\nmid\nyyCDzz\n')
    const range = selectionRangeFromUtf16(multiline, 2, 13)
    expect(range.ok).toBe(true)
    if (range.ok) {
      expect(range.range.text).toBe('AB\nmid\nyyCD')
      expect(range.range.lineStart).toBe(1)
      expect(range.range.columnStart).toBe(2)
      expect(range.range.lineEnd).toBe(4)
      expect(range.range.lastLine).toBe(3)
      expect(range.range.columnEnd).toBe(4)
      expect(range.range.startByte).toBe(2)
      expect(range.range.endByte).toBe(13)
    }
    const single = selectionRangeFromUtf16(multiline, 2, 4)
    expect(single.ok).toBe(true)
    if (single.ok) {
      expect(single.range.lineStart).toBe(1)
      expect(single.range.lineEnd).toBe(2)
      expect(single.range.columnStart).toBe(2)
      expect(single.range.columnEnd).toBe(4)
    }
    const endOfLast = buildSourceMapping('a\nb')
    const atEnd = selectionRangeFromUtf16(endOfLast, 0, 3)
    expect(atEnd.ok).toBe(true)
    if (atEnd.ok) {
      expect(atEnd.range.lineStart).toBe(1)
      expect(atEnd.range.lineEnd).toBe(3)
      expect(atEnd.range.lastLine).toBe(2)
      expect(atEnd.range.columnStart).toBe(0)
      expect(atEnd.range.columnEnd).toBe(1)
    }
  })

  test('after LF, CRLF, CR and at unit end column_end derives from end_byte', () => {
    const afterCrlf = selectionRangeFromUtf16(mapping, 0, 7)
    expect(afterCrlf.ok).toBe(true)
    if (afterCrlf.ok) {
      expect(afterCrlf.range.endByte).toBe(9)
      expect(afterCrlf.range.lineEnd).toBe(2)
      expect(afterCrlf.range.columnEnd).toBe(5)
      expect(afterCrlf.range.lastLine).toBe(1)
    }
    const afterCr = selectionRangeFromUtf16(mapping, 7, 9)
    expect(afterCr.ok).toBe(true)
    if (afterCr.ok) {
      expect(afterCr.range.startByte).toBe(9)
      expect(afterCr.range.endByte).toBe(11)
      expect(afterCr.range.lineStart).toBe(2)
      expect(afterCr.range.lineEnd).toBe(3)
      expect(afterCr.range.columnEnd).toBe(1)
    }
    const afterLf = selectionRangeFromUtf16(mapping, 9, 11)
    expect(afterLf.ok).toBe(true)
    if (afterLf.ok) {
      expect(afterLf.range.startByte).toBe(11)
      expect(afterLf.range.endByte).toBe(13)
      expect(afterLf.range.lineStart).toBe(3)
      expect(afterLf.range.lineEnd).toBe(4)
      expect(afterLf.range.columnEnd).toBe(1)
    }
  })

  test('rejects mid-CRLF, mid-UTF-8 and empty ranges', () => {
    const splittingStart = selectionRangeFromUtf16(mapping, 6, 7)
    expect(splittingStart).toEqual({ ok: false, reason: 'crlf_boundary' })
    const splittingEnd = selectionRangeFromUtf16(mapping, 0, 6)
    expect(splittingEnd).toEqual({ ok: false, reason: 'crlf_boundary' })
    expect(selectionRangeFromUtf16(mapping, 2, 2)).toEqual({
      ok: false,
      reason: 'empty',
    })
    expect(selectionRangeFromUtf16(mapping, 1, 2)).toEqual({
      ok: false,
      reason: 'invalid_boundary',
    })
  })

  test('BOM is stripped logically and never counted in offsets', () => {
    const stripped = stripLeadingBom('\uFEFFab')
    expect(stripped).toBe('ab')
    const bomless = buildSourceMapping(stripped)
    expect(bomless.byteLength).toBe(2)
    expect(bomless.lineStartsBytes).toEqual([0])
    const range = selectionRangeFromUtf16(bomless, 1, 2)
    expect(range.ok).toBe(true)
    if (range.ok) {
      expect(range.range.startByte).toBe(1)
      expect(range.range.endByte).toBe(2)
      expect(range.range.columnStart).toBe(1)
    }
  })

  test('line ranges, line numbers and unique substring selection', () => {
    const lines = buildSourceMapping('first\nsecond\nthird\n')
    expect(lineNumberOfUtf16(lines, 8)).toBe(2)
    expect(lineRangeToUtf16(lines, 2, 3)).toEqual({
      ok: true,
      startUtf16: 6,
      endUtf16: 18,
    })
    expect(lineRangeToUtf16(lines, 0, 1)).toEqual({ ok: false, reason: 'bounds' })
    expect(lineRangeToUtf16(lines, 3, 2)).toEqual({ ok: false, reason: 'order' })
    expect(lineRangeToUtf16(lines, 4, 4)).toEqual({ ok: false, reason: 'empty' })

    expect(uniqueSubstringRange(lines, 'zzz')).toEqual({
      ok: false,
      reason: 'not_found',
    })
    expect(uniqueSubstringRange(lines, 'r')).toEqual({
      ok: false,
      reason: 'ambiguous',
    })
    expect(uniqueSubstringRange(lines, 'second')).toEqual({
      ok: true,
      startUtf16: 6,
      endUtf16: 12,
    })
    expect(uniqueSubstringRange(lines, '')).toEqual({
      ok: false,
      reason: 'empty',
    })
  })

  test('oversized ranges are flagged against the 65,536-byte cap', () => {
    const large = buildSourceMapping('x'.repeat(66000))
    const range = selectionRangeFromUtf16(large, 0, 66000)
    expect(range.ok).toBe(true)
    if (range.ok) {
      expect(range.range.bytes).toBe(66000)
      expect(range.range.oversized).toBe(true)
    }
  })
})
