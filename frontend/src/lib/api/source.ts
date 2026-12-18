import type { components } from '@/lib/api-schema'

import { ApiError, apiErrorFromResponse, apiFetch } from './client'

type Schemas = components['schemas']

export type SourceCapabilitiesOut = Schemas['SourceCapabilitiesOut']
export type SourceUnitSummaryOut = Schemas['SourceUnitSummaryOut']
export type SourceSummaryOut = Schemas['SourceSummaryOut']
export type SourceSliceOut = Schemas['SourceSliceOut']
export type SourceSelectionInput = Schemas['SourceSelectionInput']

function isAbort(error: unknown): boolean {
  return (
    error instanceof DOMException
      ? error.name === 'AbortError'
      : error instanceof Error && error.name === 'AbortError'
  )
}

async function sourceFetch<T>(
  url: string,
  options?: { signal?: AbortSignal },
): Promise<T> {
  let response: Response
  try {
    response = await apiFetch(
      url,
      options?.signal !== undefined ? { signal: options.signal } : undefined,
    )
  } catch (error) {
    if (isAbort(error)) {
      throw error
    }
    if (error instanceof ApiError) {
      throw error
    }
    throw new ApiError('network_error', 0, null, { code: 'network_error' })
  }
  if (!response.ok) {
    throw await apiErrorFromResponse(response)
  }
  return (await response.json()) as T
}

export function getSourceSummary(
  materialId: string,
  params: { cursor?: string | null; limit?: number } = {},
  options?: { signal?: AbortSignal },
): Promise<SourceSummaryOut> {
  const query = new URLSearchParams()
  if (params.cursor !== undefined && params.cursor !== null && params.cursor.length > 0) {
    query.set('cursor', params.cursor)
  }
  if (params.limit !== undefined) {
    query.set('limit', String(params.limit))
  }
  const suffix = query.size > 0 ? `?${query.toString()}` : ''
  return sourceFetch<SourceSummaryOut>(
    `/api/v1/materials/${encodeURIComponent(materialId)}/source${suffix}`,
    options,
  )
}

export function getSourceSlice(
  materialId: string,
  unitKey: string,
  params: { start?: number; count?: number } = {},
  options?: { signal?: AbortSignal },
): Promise<SourceSliceOut> {
  const query = new URLSearchParams()
  if (params.start !== undefined) {
    query.set('start', String(params.start))
  }
  if (params.count !== undefined) {
    query.set('count', String(params.count))
  }
  const suffix = query.size > 0 ? `?${query.toString()}` : ''
  return sourceFetch<SourceSliceOut>(
    `/api/v1/materials/${encodeURIComponent(materialId)}/source/units/${encodeURIComponent(unitKey)}${suffix}`,
    options,
  )
}
