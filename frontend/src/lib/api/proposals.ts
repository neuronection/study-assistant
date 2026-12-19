import type { components } from '@/lib/api-schema'

import { apiFetch, json } from './client'

type Schemas = components['schemas']

export type StudyProposal = Schemas['StudyProposalOut']
export type StudyProposalList = Schemas['StudyProposalListOut']
export type StudyProposalPreview = Schemas['StudyProposalPreviewOut']
export type StudyProposalKind = Schemas['StudyProposalKind']
export type StudyProposalStatus = Schemas['StudyProposalStatus']
export type StudyProposalStaleReason = Schemas['StudyProposalStaleReason']
export type StudyProposalEvidenceLink = Schemas['StudyProposalEvidenceLinkOut']

interface ListProposalsParams {
  status?: StudyProposalStatus
  kind?: StudyProposalKind
  course_id?: string
  node_id?: string
  limit?: number
  cursor?: string
}

interface ProposalRequestOptions {
  signal?: AbortSignal
}

function proposalPath(proposalId: string): string {
  return `/api/v1/proposals/${encodeURIComponent(proposalId)}`
}

/** Native session-only proposal queue. Responses are no-store and carry
 * safe previews only; no token or raw client credential is accepted. */
export async function listProposals(
  params: ListProposalsParams = {},
  options: ProposalRequestOptions = {},
): Promise<StudyProposalList> {
  const search = new URLSearchParams()
  if (params.status !== undefined) search.set('status', params.status)
  if (params.kind !== undefined) search.set('kind', params.kind)
  if (params.course_id !== undefined) search.set('course_id', params.course_id)
  if (params.node_id !== undefined) search.set('node_id', params.node_id)
  if (params.limit !== undefined) search.set('limit', String(params.limit))
  if (params.cursor !== undefined) search.set('cursor', params.cursor)
  const query = search.size > 0 ? `?${search.toString()}` : ''
  const response = await apiFetch(`/api/v1/proposals${query}`, {
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StudyProposalList>(response)
}

export async function getProposal(
  proposalId: string,
  options: ProposalRequestOptions = {},
): Promise<StudyProposal> {
  const response = await apiFetch(proposalPath(proposalId), {
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StudyProposal>(response)
}

export async function approveProposal(
  proposalId: string,
  options: ProposalRequestOptions = {},
): Promise<StudyProposal> {
  const response = await apiFetch(`${proposalPath(proposalId)}/approve`, {
    method: 'POST',
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StudyProposal>(response)
}

export async function rejectProposal(
  proposalId: string,
  options: ProposalRequestOptions = {},
): Promise<StudyProposal> {
  const response = await apiFetch(`${proposalPath(proposalId)}/reject`, {
    method: 'POST',
    cache: 'no-store',
    ...(options.signal !== undefined ? { signal: options.signal } : {}),
  })
  return json<StudyProposal>(response)
}
