import type { TFunction } from 'i18next'

import {
  ApiError,
  apiDetailMessage,
  type StudyProposalKind,
  type StudyProposalStaleReason,
  type StudyProposalStatus,
} from '@/lib/api'

export type ProposalErrorKind =
  | 'offline'
  | 'network'
  | 'session-expired'
  | 'wrong-profile'
  | 'forbidden'
  | 'not-found'
  | 'stale'
  | 'expired'
  | 'rejected'
  | 'conflict'
  | 'store-unavailable'
  | 'validation'
  | 'error'

export interface ProposalErrorInfo {
  kind: ProposalErrorKind
  requestId: string | null
  code: string | null
  message: string | null
}

const PROFILE_ERROR_RE = /forbidden_profile|profile not allowed/i
const NETWORK_ERROR_RE =
  /failed to fetch|networkerror|network error|load failed|fetch failed/i

function isBrowserOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

export function classifyProposalError(error: unknown): ProposalErrorInfo {
  if (error instanceof ApiError) {
    const code = error.code?.trim() || null
    const requestId = error.requestId?.trim() || null
    const message = apiDetailMessage(error.detail) ?? error.message
    const base = { requestId, code, message }
    if (error.status === 0) {
      return { ...base, kind: isBrowserOffline() ? 'offline' : 'network' }
    }
    if (error.status === 401) {
      return { ...base, kind: 'session-expired' }
    }
    if (error.status === 403) {
      if (
        code === 'forbidden_profile' ||
        (message !== null && PROFILE_ERROR_RE.test(message))
      ) {
        return { ...base, kind: 'wrong-profile' }
      }
      return { ...base, kind: 'forbidden' }
    }
    if (error.status === 404) {
      return { ...base, kind: 'not-found' }
    }
    if (error.status === 409) {
      if (code === 'proposal_stale') return { ...base, kind: 'stale' }
      if (code === 'proposal_expired') return { ...base, kind: 'expired' }
      if (code === 'proposal_rejected') return { ...base, kind: 'rejected' }
      return { ...base, kind: 'conflict' }
    }
    if (
      error.status === 503 ||
      code === 'epoch_unavailable' ||
      code === 'store_unavailable'
    ) {
      return { ...base, kind: 'store-unavailable' }
    }
    if (error.status === 400 || error.status === 422) {
      return { ...base, kind: 'validation' }
    }
    return { ...base, kind: 'error' }
  }
  if (error instanceof Error && error.name === 'AbortError') {
    return { kind: 'error', requestId: null, code: null, message: null }
  }
  const message = error instanceof Error ? error.message : null
  const networkish =
    error instanceof TypeError ||
    (message !== null && NETWORK_ERROR_RE.test(message))
  if (networkish) {
    return {
      kind: isBrowserOffline() ? 'offline' : 'network',
      requestId: null,
      code: null,
      message,
    }
  }
  return {
    kind: isBrowserOffline() ? 'offline' : 'error',
    requestId: null,
    code: null,
    message,
  }
}

export function isRetriableProposalError(kind: ProposalErrorKind): boolean {
  return (
    kind === 'offline' ||
    kind === 'network' ||
    kind === 'store-unavailable' ||
    kind === 'error'
  )
}

export function proposalStatusLabel(
  status: StudyProposalStatus,
  t: TFunction,
): string {
  switch (status) {
    case 'pending':
      return t('proposals.status.pending')
    case 'approved':
      return t('proposals.status.approved')
    case 'rejected':
      return t('proposals.status.rejected')
    case 'expired':
      return t('proposals.status.expired')
    case 'stale':
      return t('proposals.status.stale')
  }
}

export function proposalStatusVariant(
  status: StudyProposalStatus,
): 'success' | 'warning' | 'danger' | 'outline' | 'secondary' {
  switch (status) {
    case 'pending':
      return 'secondary'
    case 'approved':
      return 'success'
    case 'rejected':
      return 'danger'
    case 'expired':
    case 'stale':
      return 'warning'
  }
}

export function proposalKindLabel(kind: StudyProposalKind, t: TFunction): string {
  return kind === 'note' ? t('proposals.kind.note') : t('proposals.kind.card')
}

export function staleReasonLabel(
  reason: StudyProposalStaleReason,
  t: TFunction,
): string {
  switch (reason) {
    case 'ttl_expired':
      return t('proposals.staleReason.ttl_expired')
    case 'binding_revoked':
      return t('proposals.staleReason.binding_revoked')
    case 'binding_expired':
      return t('proposals.staleReason.binding_expired')
    case 'binding_epoch_changed':
      return t('proposals.staleReason.binding_epoch_changed')
    case 'evidence_missing':
      return t('proposals.staleReason.evidence_missing')
    case 'evidence_retention_changed':
      return t('proposals.staleReason.evidence_retention_changed')
    case 'target_invalid':
      return t('proposals.staleReason.target_invalid')
    case 'duplicate_card':
      return t('proposals.staleReason.duplicate_card')
  }
}

export function clientKindText(kind: string, t: TFunction): string {
  switch (kind) {
    case 'harness':
      return t('settings.connectedClients.clientKindHarness')
    case 'desktop':
      return t('settings.connectedClients.clientKindDesktop')
    case 'cli':
      return t('settings.connectedClients.clientKindCli')
    case 'other':
      return t('settings.connectedClients.clientKindOther')
    default:
      return kind
  }
}

export function createdViaLabel(via: string, t: TFunction): string {
  switch (via) {
    case 'study_ui':
      return t('proposals.createdVia.study_ui')
    case 'desktop':
      return t('proposals.createdVia.desktop')
    case 'external_harness':
      return t('proposals.createdVia.external_harness')
    default:
      return via
  }
}

export function cardKindLabel(cardKind: string | null, t: TFunction): string {
  if (cardKind === null || cardKind.trim() === '') {
    return t('proposals.kind.card')
  }
  if (cardKind === 'card_basic') return t('cards.kind.basic')
  if (cardKind === 'card_cloze') return t('cards.kind.cloze')
  if (cardKind === 'card_reverse') return t('cards.kind.reverse')
  return cardKind
}
