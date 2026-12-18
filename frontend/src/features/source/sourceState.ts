import { ApiError, type SourceSummaryOut, type SourceUnitSummaryOut } from '@/lib/api'
import { SOURCE_SELECTION_MAX_BYTES } from '@/lib/selectionLabel'

export const SOURCE_SLICE_MAX_BYTES = SOURCE_SELECTION_MAX_BYTES
export const SOURCE_SLICE_DEFAULT_BYTES = 16384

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
