import type { TFunction } from 'i18next'

import type { EvidenceLocator } from '@/lib/api/evidence'

export interface SourceSelectionRef {
  materialId: string
  revisionId: string
  revisionKey: string
  unitKey: string
  startByte: number
  endByte: number
}

export interface SourceSelectionPayload {
  kind: 'source_selection'
  material_id: string
  revision_id: string
  unit_key: string
  start_byte: number
  end_byte: number
}

export function toSourceSelectionPayload(
  source: SourceSelectionRef,
): SourceSelectionPayload {
  return {
    kind: 'source_selection',
    material_id: source.materialId,
    revision_id: source.revisionId,
    unit_key: source.unitKey,
    start_byte: source.startByte,
    end_byte: source.endByte,
  }
}

type LocatorLike = Partial<EvidenceLocator> & Record<string, unknown>

export function isSourceLocator(
  locator: LocatorLike | null | undefined,
): locator is EvidenceLocator {
  if (locator === null || locator === undefined) {
    return false
  }
  if (locator.coordinate_space === 'external') {
    return false
  }
  return (
    locator.coordinate_space === 'source' ||
    (typeof locator.unit_key === 'string' &&
      typeof locator.revision_key === 'string' &&
      typeof locator.format_id === 'string')
  )
}

/** Schema-v3 external selection locators come from staged harness selections:
 * display-only, unresolved against Study source, never a v1 locator. */
export function isExternalLocator(
  locator: LocatorLike | null | undefined,
): boolean {
  if (locator === null || locator === undefined) {
    return false
  }
  return locator.coordinate_space === 'external'
}

export function isLegacyLocator(
  locator: LocatorLike | null | undefined,
  locatorSchemaVersion?: number | null,
): boolean {
  if (locator === null || locator === undefined) {
    return false
  }
  if (
    locatorSchemaVersion !== undefined &&
    locatorSchemaVersion !== null &&
    locatorSchemaVersion !== 1
  ) {
    return false
  }
  return !isSourceLocator(locator) && !isExternalLocator(locator)
}

export function formatV2SourceLocator(
  locator: LocatorLike | null | undefined,
  options: { label?: string | null; filename?: string | null } = {},
): string | null {
  if (locator === null || locator === undefined || !isSourceLocator(locator)) {
    return null
  }
  const label =
    (options.label ?? options.filename ?? '').trim() ||
    (options.filename ?? '').trim()
  const formatId = typeof locator.format_id === 'string' ? locator.format_id : ''
  const revisionKey =
    typeof locator.revision_key === 'string' ? locator.revision_key : ''
  if (formatId === 'notebook') {
    const unitKey = typeof locator.unit_key === 'string' ? locator.unit_key : ''
    if (label.length > 0 && unitKey.length > 0) {
      return label.endsWith(`#${unitKey}`) ? label : `${label}#${unitKey}`
    }
    if (label.length > 0) {
      return label
    }
    return unitKey.length > 0 ? unitKey : null
  }
  const lineStart =
    typeof locator.line_start === 'number' && Number.isFinite(locator.line_start)
      ? Math.trunc(locator.line_start)
      : null
  let base = label
  if (base.length === 0) {
    base =
      typeof locator.unit_key === 'string' && locator.unit_key.length > 0
        ? locator.unit_key
        : 'source'
  }
  const hasLine =
    lineStart !== null && new RegExp(`:${lineStart}$`).test(base)
  if (lineStart !== null && !hasLine) {
    base = `${base}:${lineStart}`
  }
  return revisionKey.length > 0 ? `${base}@${revisionKey}` : base
}

function numericValue(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.trunc(value)
    : null
}

function localized(
  t: TFunction | undefined,
  key: string,
  values?: Record<string, unknown>,
): string {
  if (t === undefined) return key
  return t(key, values as never) as unknown as string
}

/** Format an external/unsaved v3 locator without claiming source resolution.
 * All user-facing copy comes from the caller's localized translator. */
export function formatExternalLocator(
  locator: LocatorLike | null | undefined,
  options: { t?: TFunction } = {},
): string | null {
  if (locator === null || locator === undefined || !isExternalLocator(locator)) {
    return null
  }
  const { t } = options
  const parts: string[] = [localized(t, 'selections.preview.locatorExternal')]
  const lineStart = numericValue(locator.line_start)
  const columnStart = numericValue(locator.column_start)
  const lineEnd = numericValue(locator.line_end)
  const columnEnd = numericValue(locator.column_end)
  if (
    lineStart !== null &&
    columnStart !== null &&
    lineEnd !== null &&
    columnEnd !== null
  ) {
    parts.push(
      localized(t, 'selections.preview.locatorLines', {
        startLine: lineStart,
        startColumn: columnStart,
        endLine: lineEnd,
        endColumn: columnEnd,
      }),
    )
  }
  if (locator.revision === 'snapshot') {
    parts.push(localized(t, 'selections.preview.revisionSnapshot'))
  } else if (locator.revision === 'unsaved') {
    parts.push(localized(t, 'selections.preview.revisionUnsaved'))
  }
  if (typeof locator.unit_key === 'string' && locator.unit_key.length > 0) {
    parts.push(
      localized(t, 'selections.preview.locatorUnit', {
        unit: locator.unit_key,
      }),
    )
  }
  return parts.join(' · ')
}

export function formatLegacyLocatorSummary(
  locator: LocatorLike | null | undefined,
): string | null {
  if (locator === null || locator === undefined) {
    return null
  }
  const parts: string[] = []
  if (typeof locator.coordinate_space === 'string') parts.push(locator.coordinate_space)
  if (typeof locator.chunk_id === 'string') parts.push(`chunk ${locator.chunk_id}`)
  if (typeof locator.page === 'number') parts.push(`p. ${locator.page}`)
  if (typeof locator.line === 'number') parts.push(`line ${locator.line}`)
  if (typeof locator.cell === 'string') parts.push(`cell ${locator.cell}`)
  return parts.length > 0 ? parts.join(' · ') : null
}

export function formatLegacyEvidenceLocator(
  locator: LocatorLike | null | undefined,
): string | null {
  if (locator === null || locator === undefined) {
    return null
  }
  const parts: string[] = []
  if (typeof locator.coordinate_space === 'string') {
    parts.push(locator.coordinate_space)
  }
  if (typeof locator.chunk_id === 'string') parts.push(`chunk ${locator.chunk_id}`)
  if (typeof locator.page === 'number') parts.push(`p. ${locator.page}`)
  if (typeof locator.line === 'number') parts.push(`line ${locator.line}`)
  if (typeof locator.cell === 'string') parts.push(`cell ${locator.cell}`)
  if (typeof locator.char_start === 'number') {
    parts.push(`chars ${locator.char_start}–${locator.char_end ?? locator.char_start}`)
  }
  if (typeof locator.unit_key === 'string') {
    parts.push(locator.unit_key)
  }
  return parts.length > 0 ? parts.join(' · ') : null
}

interface LocatorFormatOptions {
  label?: string | null
  filename?: string | null
  locatorSchemaVersion?: number | null
  t?: TFunction
}

export function formatLocatorSummary(
  locator: LocatorLike | null | undefined,
  options: LocatorFormatOptions = {},
): string | null {
  const version = options.locatorSchemaVersion
  if (version !== undefined && version !== null) {
    if (version === 3) return formatExternalLocator(locator, options)
    if (version === 2) {
      return isSourceLocator(locator)
        ? formatV2SourceLocator(locator, options)
        : null
    }
    if (version === 1) {
      return !isExternalLocator(locator) && !isSourceLocator(locator)
        ? formatLegacyLocatorSummary(locator)
        : null
    }
    return null
  }
  if (isExternalLocator(locator)) {
    return formatExternalLocator(locator, options)
  }
  if (isSourceLocator(locator)) {
    return formatV2SourceLocator(locator, options)
  }
  return formatLegacyLocatorSummary(locator)
}

export function formatEvidenceLocator(
  locator: LocatorLike | null | undefined,
  options: LocatorFormatOptions = {},
): string | null {
  const version = options.locatorSchemaVersion
  if (version !== undefined && version !== null) {
    if (version === 3) return formatExternalLocator(locator, options)
    if (version === 2) {
      return isSourceLocator(locator)
        ? formatV2SourceLocator(locator, options)
        : null
    }
    if (version === 1) {
      return !isExternalLocator(locator) && !isSourceLocator(locator)
        ? formatLegacyEvidenceLocator(locator)
        : null
    }
    return null
  }
  if (isExternalLocator(locator)) {
    return formatExternalLocator(locator, options)
  }
  if (isSourceLocator(locator)) {
    return formatV2SourceLocator(locator, options)
  }
  return formatLegacyEvidenceLocator(locator)
}

export function locatorStaleReason(
  evidence: {
    locator?: LocatorLike | null
    locator_schema_version?: number | null
  },
  summary: { revision_id?: string | null; revision_key?: string | null },
): 'stale' | null {
  if (!isSourceLocator(evidence.locator)) {
    return null
  }
  const locator = evidence.locator
  if (
    typeof locator.revision_key === 'string' &&
    locator.revision_key.length > 0 &&
    summary.revision_key !== undefined &&
    summary.revision_key !== null &&
    locator.revision_key !== summary.revision_key
  ) {
    return 'stale'
  }
  return null
}
