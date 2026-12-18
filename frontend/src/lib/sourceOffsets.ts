import {
  SELECTION_MAX_TEXT_BYTES,
  SOURCE_SELECTION_MAX_BYTES,
} from './selectionLabel'

export { SOURCE_SELECTION_MAX_BYTES }

export type SourceTerminator = '\r\n' | '\n' | '\r' | null

export interface SourceMapping {
  text: string
  byteLength: number
  lineCount: number
  /** 0-based UTF-8 byte offset of the first byte of each 1-based line. */
  lineStartsBytes: number[]
  /** 0-based UTF-16 offset of the first code unit of each 1-based line. */
  lineStartsUtf16: number[]
  /** UTF-8 byte offset where each line's content ends (its terminator starts). */
  lineContentEndsBytes: number[]
  /** UTF-16 offset where each line's content ends (its terminator starts). */
  lineContentEndsUtf16: number[]
  lineTerminators: SourceTerminator[]
}

export interface SourceSelectionRange {
  startUtf16: number
  endUtf16: number
  startByte: number
  endByte: number
  text: string
  bytes: number
  /** 1-based line containing start_byte. */
  lineStart: number
  /** Exclusive 1-based line index after the last selected line. */
  lineEnd: number
  /** Last selected 1-based line (lineEnd - 1). */
  lastLine: number
  /** 0-based UTF-16 column on lineStart. */
  columnStart: number
  /** 0-based UTF-16 column on the last selected line. */
  columnEnd: number
  oversized: boolean
}

export type SourceRangeRejection =
  | 'empty'
  | 'out_of_range'
  | 'invalid_boundary'
  | 'crlf_boundary'

export type SourceRangeResult =
  | { ok: true; range: SourceSelectionRange }
  | { ok: false; reason: SourceRangeRejection }

export type LineRangeResult =
  | { ok: true; startUtf16: number; endUtf16: number }
  | { ok: false; reason: 'bounds' | 'order' | 'empty' }

function utf8CodePointLength(codePoint: number): number {
  if (codePoint <= 0x7f) return 1
  if (codePoint <= 0x7ff) return 2
  if (codePoint <= 0xffff) return 3
  return 4
}

/**
 * Canonical unit text has at most one leading UTF-8 BOM stripped by the
 * server projector. The helper keeps the client mapping aligned if a BOM is
 * ever present in text supplied directly to the viewer.
 */
export function stripLeadingBom(text: string): string {
  return text.startsWith('\uFEFF') ? text.slice(1) : text
}

export function buildSourceMapping(text: string): SourceMapping {
  const lineStartsBytes = [0]
  const lineStartsUtf16 = [0]
  const lineContentEndsBytes: number[] = []
  const lineContentEndsUtf16: number[] = []
  const lineTerminators: SourceTerminator[] = []
  let byte = 0
  let index = 0
  while (index < text.length) {
    const code = text.charCodeAt(index)
    if (code === 0x0d) {
      lineContentEndsBytes.push(byte)
      lineContentEndsUtf16.push(index)
      if (text.charCodeAt(index + 1) === 0x0a) {
        lineTerminators.push('\r\n')
        byte += 2
        index += 2
      } else {
        lineTerminators.push('\r')
        byte += 1
        index += 1
      }
      lineStartsBytes.push(byte)
      lineStartsUtf16.push(index)
      continue
    }
    if (code === 0x0a) {
      lineContentEndsBytes.push(byte)
      lineContentEndsUtf16.push(index)
      lineTerminators.push('\n')
      byte += 1
      index += 1
      lineStartsBytes.push(byte)
      lineStartsUtf16.push(index)
      continue
    }
    const codePoint = text.codePointAt(index) ?? code
    const width = codePoint > 0xffff ? 2 : 1
    byte += utf8CodePointLength(codePoint)
    index += width
  }
  lineContentEndsBytes.push(byte)
  lineContentEndsUtf16.push(index)
  lineTerminators.push(null)
  return {
    text,
    byteLength: byte,
    lineCount: lineStartsBytes.length,
    lineStartsBytes,
    lineStartsUtf16,
    lineContentEndsBytes,
    lineContentEndsUtf16,
    lineTerminators,
  }
}

export function isUtf16Boundary(text: string, offset: number): boolean {
  if (!Number.isInteger(offset) || offset < 0 || offset > text.length) {
    return false
  }
  if (offset === 0 || offset === text.length) {
    return true
  }
  const previous = text.charCodeAt(offset - 1)
  const current = text.charCodeAt(offset)
  const previousIsHigh = previous >= 0xd800 && previous <= 0xdbff
  const currentIsLow = current >= 0xdc00 && current <= 0xdfff
  return !(previousIsHigh && currentIsLow)
}

export function utf16ToByteOffset(mapping: SourceMapping, utf16Offset: number): number {
  if (
    !Number.isInteger(utf16Offset) ||
    utf16Offset < 0 ||
    utf16Offset > mapping.text.length ||
    !isUtf16Boundary(mapping.text, utf16Offset)
  ) {
    return -1
  }
  let line = 0
  for (let index = 0; index < mapping.lineStartsUtf16.length; index += 1) {
    if ((mapping.lineStartsUtf16[index] ?? 0) <= utf16Offset) {
      line = index
    } else {
      break
    }
  }
  const lineStartUtf16 = mapping.lineStartsUtf16[line] ?? 0
  const lineStartByte = mapping.lineStartsBytes[line] ?? 0
  const prefix = mapping.text.slice(lineStartUtf16, utf16Offset)
  return lineStartByte + new TextEncoder().encode(prefix).length
}

export function byteOffsetToUtf16(
  mapping: SourceMapping,
  byteOffset: number,
): number | null {
  if (
    !Number.isInteger(byteOffset) ||
    byteOffset < 0 ||
    byteOffset > mapping.byteLength
  ) {
    return null
  }
  let line = 0
  for (let index = 0; index < mapping.lineStartsBytes.length; index += 1) {
    if ((mapping.lineStartsBytes[index] ?? 0) <= byteOffset) {
      line = index
    } else {
      break
    }
  }
  let byte = mapping.lineStartsBytes[line] ?? 0
  let index = mapping.lineStartsUtf16[line] ?? 0
  const limit =
    mapping.lineStartsUtf16[line + 1] ?? mapping.text.length
  while (byte < byteOffset && index < limit) {
    const codePoint = mapping.text.codePointAt(index) ?? 0
    const width = codePoint > 0xffff ? 2 : 1
    const bytes = utf8CodePointLength(codePoint)
    if (byte + bytes > byteOffset) {
      return null
    }
    byte += bytes
    index += width
  }
  return byte === byteOffset ? index : null
}

export function isCrlfSplitBoundary(
  mapping: SourceMapping,
  byteOffset: number,
): boolean {
  for (let line = 0; line < mapping.lineCount; line += 1) {
    if (mapping.lineTerminators[line] !== '\r\n') {
      continue
    }
    const contentEnd = mapping.lineContentEndsBytes[line] ?? 0
    if (byteOffset === contentEnd + 1) {
      return true
    }
    if (byteOffset < contentEnd) {
      break
    }
  }
  return false
}

function lineIndexAtByte(mapping: SourceMapping, byteOffset: number): number {
  let line = 0
  for (let index = 0; index < mapping.lineStartsBytes.length; index += 1) {
    if ((mapping.lineStartsBytes[index] ?? 0) <= byteOffset) {
      line = index
    } else {
      break
    }
  }
  return line
}

export function selectionRangeFromUtf16(
  mapping: SourceMapping,
  startUtf16: number,
  endUtf16: number,
): SourceRangeResult {
  if (!Number.isInteger(startUtf16) || !Number.isInteger(endUtf16)) {
    return { ok: false, reason: 'out_of_range' }
  }
  if (
    startUtf16 < 0 ||
    endUtf16 > mapping.text.length ||
    endUtf16 < startUtf16
  ) {
    return { ok: false, reason: 'out_of_range' }
  }
  if (endUtf16 === startUtf16) {
    return { ok: false, reason: 'empty' }
  }
  if (
    !isUtf16Boundary(mapping.text, startUtf16) ||
    !isUtf16Boundary(mapping.text, endUtf16)
  ) {
    return { ok: false, reason: 'invalid_boundary' }
  }
  const startByte = utf16ToByteOffset(mapping, startUtf16)
  const endByte = utf16ToByteOffset(mapping, endUtf16)
  if (startByte < 0 || endByte < 0 || byteOffsetToUtf16(mapping, startByte) === null || byteOffsetToUtf16(mapping, endByte) === null) {
    return { ok: false, reason: 'invalid_boundary' }
  }
  if (endByte <= startByte) {
    return { ok: false, reason: 'empty' }
  }
  if (
    isCrlfSplitBoundary(mapping, startByte) ||
    isCrlfSplitBoundary(mapping, endByte)
  ) {
    return { ok: false, reason: 'crlf_boundary' }
  }
  const startLine0 = lineIndexAtByte(mapping, startByte)
  const endLastLine0 = lineIndexAtByte(mapping, endByte - 1)
  const startLineUtf16 = mapping.lineStartsUtf16[startLine0] ?? 0
  const lastLineUtf16 = mapping.lineStartsUtf16[endLastLine0] ?? 0
  const lastLineContentEnd =
    mapping.lineContentEndsUtf16[endLastLine0] ?? lastLineUtf16
  const columnStart = startUtf16 - startLineUtf16
  const rawColumnEnd = endUtf16 - lastLineUtf16
  const columnEnd = Math.min(
    Math.max(0, rawColumnEnd),
    Math.max(0, lastLineContentEnd - lastLineUtf16),
  )
  const bytes = endByte - startByte
  return {
    ok: true,
    range: {
      startUtf16,
      endUtf16,
      startByte,
      endByte,
      text: mapping.text.slice(startUtf16, endUtf16),
      bytes,
      lineStart: startLine0 + 1,
      lineEnd: endLastLine0 + 2,
      lastLine: endLastLine0 + 1,
      columnStart,
      columnEnd,
      oversized: bytes > SELECTION_MAX_TEXT_BYTES,
    },
  }
}

export function lineRangeToUtf16(
  mapping: SourceMapping,
  startLine: number,
  endLine: number,
): LineRangeResult {
  if (
    !Number.isInteger(startLine) ||
    !Number.isInteger(endLine) ||
    startLine < 1 ||
    endLine < 1 ||
    startLine > mapping.lineCount ||
    endLine > mapping.lineCount
  ) {
    return { ok: false, reason: 'bounds' }
  }
  if (endLine < startLine) {
    return { ok: false, reason: 'order' }
  }
  const startUtf16 = mapping.lineStartsUtf16[startLine - 1] ?? 0
  const endUtf16 = mapping.lineContentEndsUtf16[endLine - 1] ?? startUtf16
  if (endUtf16 <= startUtf16) {
    return { ok: false, reason: 'empty' }
  }
  return { ok: true, startUtf16, endUtf16 }
}

export type UniqueSubstringResult =
  | { ok: true; startUtf16: number; endUtf16: number }
  | { ok: false; reason: 'empty' | 'not_found' | 'ambiguous' }

export function uniqueSubstringRange(
  mapping: SourceMapping,
  needle: string,
): UniqueSubstringResult {
  if (needle.length === 0) {
    return { ok: false, reason: 'empty' }
  }
  const first = mapping.text.indexOf(needle)
  if (first < 0) {
    return { ok: false, reason: 'not_found' }
  }
  const second = mapping.text.indexOf(needle, first + 1)
  if (second >= 0) {
    return { ok: false, reason: 'ambiguous' }
  }
  return { ok: true, startUtf16: first, endUtf16: first + needle.length }
}

export function lineNumberOfUtf16(
  mapping: SourceMapping,
  utf16Offset: number,
): number {
  let line = 0
  for (let index = 0; index < mapping.lineStartsUtf16.length; index += 1) {
    if ((mapping.lineStartsUtf16[index] ?? 0) <= utf16Offset) {
      line = index
    } else {
      break
    }
  }
  return line + 1
}
