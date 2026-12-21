import type { components } from '@/lib/api-schema'

import { apiFetch, json } from './client'

type Schemas = components['schemas']

export type StagedSelectionItem = Schemas['StagedSelectionItemOut']
export type StagedSelectionList = Schemas['StagedSelectionListOut']
export type StagedSelectionPreview = Schemas['StagedSelectionPreviewOut']
export type StagedSelectionConsume = Schemas['StagedSelectionConsumeOut']
export type StagedSelectionDiscard = Schemas['StagedSelectionDiscardOut']
export type StagedSelectionRetention = Schemas['ConsumeIn']['retention']

type StagedSelectionFilter =
  | 'pending'
  | 'all'
  | 'staged'
  | 'claimed'
  | 'consumed'
  | 'discarded'
  | 'expired'
  | 'revoked'

interface ListStagedSelectionsParams {
  status?: StagedSelectionFilter
  limit?: number
  cursor?: string
}

interface StagedSelectionRequestOptions {
  signal?: AbortSignal
}

function receiptPath(receiptId: string): string {
  return `/api/v1/staged-selections/${encodeURIComponent(receiptId)}`
}

/** Native session-only staged-selection queue. Responses are no-store and
 * carry metadata only; preview content is returned only by the explicit claim
 * endpoint and never cached in URL/storage. */
export async function listStagedSelections(
  params: ListStagedSelectionsParams = {},
  options: StagedSelectionRequestOptions = {},
): Promise<StagedSelectionList> {
  const search = new URLSearchParams()
  if (params.status !== undefined) search.set('status', params.status)
  if (params.limit !== undefined) search.set('limit', String(params.limit))
  if (params.cursor !== undefined) search.set('cursor', params.cursor)
  const query = search.size > 0 ? `?${search.toString()}` : ''
  const response = await apiFetch(`/api/v1/staged-selections${query}`, {
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StagedSelectionList>(response)
}

export async function getStagedSelection(
  receiptId: string,
  options: StagedSelectionRequestOptions = {},
): Promise<StagedSelectionItem> {
  const response = await apiFetch(receiptPath(receiptId), {
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StagedSelectionItem>(response)
}

export async function claimStagedSelection(
  receiptId: string,
  body: { claim_nonce: string },
  options: StagedSelectionRequestOptions = {},
): Promise<StagedSelectionPreview> {
  const response = await apiFetch(`${receiptPath(receiptId)}/claim`, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ claim_nonce: body.claim_nonce }),
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StagedSelectionPreview>(response)
}

export async function consumeStagedSelection(
  receiptId: string,
  body: { claim_nonce: string; retention: StagedSelectionRetention },
  options: StagedSelectionRequestOptions = {},
): Promise<StagedSelectionConsume> {
  const response = await apiFetch(`${receiptPath(receiptId)}/consume`, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      claim_nonce: body.claim_nonce,
      retention: body.retention,
    }),
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StagedSelectionConsume>(response)
}

export async function discardStagedSelection(
  receiptId: string,
  options: StagedSelectionRequestOptions = {},
): Promise<StagedSelectionDiscard> {
  const response = await apiFetch(`${receiptPath(receiptId)}/discard`, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StagedSelectionDiscard>(response)
}
