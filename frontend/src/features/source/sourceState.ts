import {
  ApiError,
  getSourceSlice,
  getSourceSummary,
  type SourceSliceOut,
  type SourceSummaryOut,
  type SourceUnitSummaryOut,
} from '@/lib/api'
import { SOURCE_SELECTION_MAX_BYTES } from '@/lib/selectionLabel'

export const SOURCE_SLICE_MAX_BYTES = SOURCE_SELECTION_MAX_BYTES
export const SOURCE_SLICE_DEFAULT_BYTES = 16384
export const SOURCE_SLICE_MAX_PAGES = 64
export const SOURCE_SLICE_BOUNDARY_ADJUSTMENT = 4
export const SOURCE_SUMMARY_MAX_PAGES = 20
export const SOURCE_SUMMARY_PAGE_LIMIT = 200

export type SourceSliceFetcher = (
  materialId: string,
  unitKey: string,
  params: { start?: number; count?: number },
  options?: { signal?: AbortSignal },
) => Promise<SourceSliceOut>

export function isInvalidSourceRangeError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.code === 'invalid_source_range' ||
      (error.status === 422 && error.code === null))
  )
}

function sourceIntegrityError(): ApiError {
  return new ApiError('source response mismatch', 422, null, {
    code: 'invalid_source_response',
  })
}

export async function fetchPagedSourceSummary(
  materialId: string,
  options: {
    signal?: AbortSignal
    fetchSummary?: typeof getSourceSummary
  } = {},
): Promise<SourceSummaryOut> {
  const fetchSummary = options.fetchSummary ?? getSourceSummary
  const first = await fetchSummary(materialId, {}, { signal: options.signal })
  if (first.material_id !== materialId) {
    throw sourceIntegrityError()
  }
  const units = [...first.units]
  const seenCursors = new Set<string>()
  const seenUnitKeys = new Set<string>()
  let cursor: string | null = first.next_cursor ?? null
  let pages = 0
  while (cursor !== null && cursor.length > 0) {
    if (pages >= SOURCE_SUMMARY_MAX_PAGES || seenCursors.has(cursor)) {
      throw sourceIntegrityError()
    }
    seenCursors.add(cursor)
    pages += 1
    const next = await fetchSummary(
      materialId,
      { cursor, limit: SOURCE_SUMMARY_PAGE_LIMIT },
      { signal: options.signal },
    )
    if (
      next.material_id !== first.material_id ||
      next.revision_id !== first.revision_id ||
      next.revision_key !== first.revision_key ||
      next.format_id !== first.format_id ||
      next.projector_version !== first.projector_version ||
      next.projection_status !== first.projection_status ||
      next.refusal_code !== first.refusal_code ||
      next.truncated !== first.truncated ||
      next.capabilities.read_only !== first.capabilities.read_only ||
      next.capabilities.selection !== first.capabilities.selection ||
      next.capabilities.outputs_hidden !== first.capabilities.outputs_hidden ||
      next.capabilities.symbols !== first.capabilities.symbols
    ) {
      throw sourceIntegrityError()
    }
    units.push(...next.units)
    cursor = next.next_cursor ?? null
  }
  const sorted = [...units].sort((a, b) => a.ordinal - b.ordinal)
  for (const unit of sorted) {
    if (seenUnitKeys.has(unit.unit_key)) {
      throw sourceIntegrityError()
    }
    seenUnitKeys.add(unit.unit_key)
    if (
      first.format_id === 'notebook' &&
      unit.unit_key !== `cell-${String(unit.ordinal).padStart(4, '0')}`
    ) {
      throw sourceIntegrityError()
    }
  }
  return { ...first, units: sorted, next_cursor: null }
}

async function fetchSliceWithBoundaryRetry(
  fetchSlice: SourceSliceFetcher,
  materialId: string,
  unitKey: string,
  start: number,
  baseCount: number,
  signal: AbortSignal | undefined,
): Promise<SourceSliceOut> {
  let lastError: unknown = null
  for (
    let adjustment = 0;
    adjustment <= SOURCE_SLICE_BOUNDARY_ADJUSTMENT;
    adjustment += 1
  ) {
    const count = baseCount - adjustment
    if (count <= 0) {
      break
    }
    try {
      return await fetchSlice(
        materialId,
        unitKey,
        { start, count },
        { signal },
      )
    } catch (error) {
      lastError = error
      if (
        adjustment === SOURCE_SLICE_BOUNDARY_ADJUSTMENT ||
        !isInvalidSourceRangeError(error)
      ) {
        throw error
      }
    }
  }
  throw lastError ?? sourceIntegrityError()
}

export async function fetchSourceUnitText(
  materialId: string,
  summary: SourceSummaryOut,
  unit: SourceUnitSummaryOut,
  options: {
    signal?: AbortSignal
    fetchSlice?: SourceSliceFetcher
  } = {},
): Promise<string> {
  const fetchSlice = options.fetchSlice ?? getSourceSlice
  const pieces: string[] = []
  let start = 0
  let completed = false
  for (let page = 0; page < SOURCE_SLICE_MAX_PAGES; page += 1) {
    const slice = await fetchSliceWithBoundaryRetry(
      fetchSlice,
      materialId,
      unit.unit_key,
      start,
      SOURCE_SLICE_MAX_BYTES,
      options.signal,
    )
    if (
      slice.revision_id !== summary.revision_id ||
      slice.revision_key !== summary.revision_key ||
      slice.unit_key !== unit.unit_key ||
      slice.unit_byte_length !== unit.bytes
    ) {
      throw sourceIntegrityError()
    }
    if (
      slice.start_byte !== start ||
      slice.end_byte < start ||
      slice.end_byte > unit.bytes
    ) {
      throw sourceIntegrityError()
    }
    if (slice.eof && slice.end_byte !== unit.bytes) {
      throw sourceIntegrityError()
    }
    if (slice.end_byte <= start) {
      if (!slice.eof || start < unit.bytes) {
        throw sourceIntegrityError()
      }
      completed = true
      break
    }
    pieces.push(slice.text)
    start = slice.end_byte
    if (slice.eof) {
      completed = true
      break
    }
    if (start >= unit.bytes) {
      throw sourceIntegrityError()
    }
  }
  if (!completed) {
    throw sourceIntegrityError()
  }
  return pieces.join('')
}

export const SOURCE_REFUSAL_CODES = [
  'unsupported_format',
  'file_too_large',
  'binary_or_undecodable',
  'unsafe_text',
  'malformed_notebook',
  'duplicate_key',
  'depth_exceeded',
  'too_many_cells',
  'cell_too_large',
  'line_index_exceeded',
  'projected_too_large',
  'notebook_timeout',
  'projection_failed',
] as const

export type SourceRefusalCode = (typeof SOURCE_REFUSAL_CODES)[number]

export type SourceSummaryState =
  | { kind: 'pending' }
  | { kind: 'refused'; refusalCode: string | null }
  | { kind: 'unsupported'; formatId: string | null }
  | { kind: 'ready' }

export function sourceSummaryState(summary: SourceSummaryOut): SourceSummaryState {
  if (summary.projection_status === 'pending') {
    return { kind: 'pending' }
  }
  if (summary.projection_status === 'refused') {
    return { kind: 'refused', refusalCode: summary.refusal_code ?? null }
  }
  if (summary.format_id !== 'code' && summary.format_id !== 'notebook') {
    return { kind: 'unsupported', formatId: summary.format_id }
  }
  return { kind: 'ready' }
}

export function sourceRefusalKey(code: string | null | undefined): string {
  if (
    typeof code === 'string' &&
    (SOURCE_REFUSAL_CODES as readonly string[]).includes(code)
  ) {
    return `source.refusals.${code}`
  }
  return 'source.refusals.generic'
}

export type SourceErrorStateKind = 'notFound' | 'disabled' | 'offline' | 'busy' | 'error'

export interface SourceErrorState {
  kind: SourceErrorStateKind
  code: string | null
  retryable: boolean
}

export function classifySourceError(error: unknown): SourceErrorState {
  if (error instanceof ApiError) {
    const code = error.code
    if (
      code === 'material_not_found' ||
      code === 'source_not_found' ||
      error.status === 404
    ) {
      return { kind: 'notFound', code, retryable: false }
    }
    if (code === 'feature_disabled') {
      return { kind: 'disabled', code, retryable: false }
    }
    if (code === 'projection_busy') {
      return { kind: 'busy', code, retryable: true }
    }
    if (error.status === 0 || code === 'network_error') {
      return { kind: 'offline', code: code ?? 'network_error', retryable: true }
    }
    if (
      error.status >= 400 &&
      error.status < 500 &&
      error.status !== 429
    ) {
      return { kind: 'error', code, retryable: false }
    }
    return { kind: 'error', code, retryable: true }
  }
  return { kind: 'offline', code: 'network_error', retryable: true }
}

export function sourceUnitForView(
  summary: SourceSummaryOut,
): SourceUnitSummaryOut | null {
  if (summary.units.length === 0) {
    return null
  }
  if (summary.format_id === 'code') {
    return (
      summary.units.find((unit) => unit.unit_key === 'code') ??
      summary.units[0] ??
      null
    )
  }
  return summary.units[0] ?? null
}

export function sourceFormatLabel(formatId: string): string {
  if (formatId === 'notebook') {
    return 'notebook'
  }
  if (formatId === 'code') {
    return 'code'
  }
  return formatId
}
