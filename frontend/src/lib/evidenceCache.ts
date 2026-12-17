import type { QueryClient } from '@tanstack/react-query'

import type { EvidenceLinkOut, EvidenceOut } from './api'

const RETENTION_RANK: Record<string, number> = {
  excerpt: 0,
  reference_only: 1,
  redacted: 2,
}

export function retentionRank(retention: string): number {
  return RETENTION_RANK[retention] ?? 0
}

/**
 * Keep the most downgraded evidence row visible; incoming data wins on ties so
 * a fresher server/cache update can clear a stale local override.
 */
export function resolveEvidenceVersion(
  override: EvidenceOut | undefined,
  incoming: EvidenceOut,
): EvidenceOut {
  if (override === undefined || override.id !== incoming.id) {
    return incoming
  }
  const overrideRank = retentionRank(override.retention)
  const incomingRank = retentionRank(incoming.retention)
  if (incomingRank >= overrideRank) {
    return incoming
  }
  return override
}

/** Strip sensitive active fields when the server outcome cannot be confirmed. */
export function failClosedEvidence(evidence: EvidenceOut): EvidenceOut {
  return {
    ...evidence,
    quote: null,
    quote_truncated: false,
    quote_bytes: 0,
    locator: null,
    verification_state: null,
  }
}

function isEvidenceLink(value: unknown): value is EvidenceLinkOut {
  if (value === null || typeof value !== 'object') {
    return false
  }
  const record = value as { handle?: unknown; evidence?: unknown }
  if (typeof record.handle !== 'string') {
    return false
  }
  if (record.evidence === null || typeof record.evidence !== 'object') {
    return false
  }
  return typeof (record.evidence as { id?: unknown }).id === 'string'
}

/** Replace every cached link that points at the downgraded evidence row. */
export function replaceEvidenceInLinks<T>(value: T, updated: EvidenceOut): T {
  if (!Array.isArray(value)) {
    return value
  }
  let changed = false
  const next = value.map((entry) => {
    if (isEvidenceLink(entry) && entry.evidence.id === updated.id) {
      changed = true
      return { ...entry, evidence: updated }
    }
    return entry
  })
  return (changed ? next : value) as T
}

/** Update either an `EvidenceLinksOut` object (`{links}`) or a raw link array. */
export function replaceEvidenceInLinkResponse<T>(
  data: T,
  updated: EvidenceOut,
): T {
  if (Array.isArray(data)) {
    return replaceEvidenceInLinks(data, updated)
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { links?: unknown }
    if (Array.isArray(record.links)) {
      const nextLinks = replaceEvidenceInLinks(record.links, updated)
      if (nextLinks !== record.links) {
        return { ...record, links: nextLinks } as T
      }
    }
  }
  return data
}

/** Update cached chat message pages/arrays carrying `MessageOut.evidence`. */
export function replaceEvidenceInChatMessages<T>(
  data: T,
  updated: EvidenceOut,
): T {
  const replaceMessage = (message: unknown): unknown => {
    if (message === null || typeof message !== 'object') {
      return message
    }
    const record = message as { evidence?: unknown }
    if (!Array.isArray(record.evidence)) {
      return message
    }
    const nextEvidence = replaceEvidenceInLinks(record.evidence, updated)
    if (nextEvidence === record.evidence) {
      return message
    }
    return { ...record, evidence: nextEvidence }
  }
  if (Array.isArray(data)) {
    let changed = false
    const next = data.map((message) => {
      const replaced = replaceMessage(message)
      if (replaced !== message) {
        changed = true
      }
      return replaced
    })
    return (changed ? next : data) as T
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { pages?: unknown }
    if (Array.isArray(record.pages)) {
      let changed = false
      const pages = record.pages.map((page) => {
        const replaced = replaceEvidenceInChatMessages(page, updated)
        if (replaced !== page) {
          changed = true
        }
        return replaced
      })
      if (changed) {
        return { ...record, pages } as T
      }
    }
  }
  return data
}

function purgeEvidenceFromLinks<T>(value: T, evidenceId: string): T {
  if (!Array.isArray(value)) {
    return value
  }
  let changed = false
  const next = value.filter((entry) => {
    if (isEvidenceLink(entry) && entry.evidence.id === evidenceId) {
      changed = true
      return false
    }
    return true
  })
  return (changed ? next : value) as T
}

/** Remove links pointing at `evidenceId` from an `{links}` response or array. */
export function purgeEvidenceFromLinkResponse<T>(
  data: T,
  evidenceId: string,
): T {
  if (Array.isArray(data)) {
    return purgeEvidenceFromLinks(data, evidenceId)
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { links?: unknown }
    if (Array.isArray(record.links)) {
      const nextLinks = purgeEvidenceFromLinks(record.links, evidenceId)
      if (nextLinks !== record.links) {
        return { ...record, links: nextLinks } as T
      }
    }
  }
  return data
}

/**
 * Remove matching evidence links from cached chat messages while preserving
 * every non-sensitive transcript field and unrelated evidence links.
 */
export function purgeEvidenceFromChatMessages<T>(
  data: T,
  evidenceId: string,
): T {
  const purgeMessage = (message: unknown): unknown => {
    if (message === null || typeof message !== 'object') {
      return message
    }
    const record = message as { evidence?: unknown }
    if (!Array.isArray(record.evidence)) {
      return message
    }
    const nextEvidence = purgeEvidenceFromLinks(record.evidence, evidenceId)
    if (nextEvidence === record.evidence) {
      return message
    }
    return { ...record, evidence: nextEvidence }
  }
  if (Array.isArray(data)) {
    let changed = false
    const next = data.map((message) => {
      const purged = purgeMessage(message)
      if (purged !== message) {
        changed = true
      }
      return purged
    })
    return (changed ? next : data) as T
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { pages?: unknown }
    if (Array.isArray(record.pages)) {
      let changed = false
      const pages = record.pages.map((page) => {
        const purged = purgeEvidenceFromChatMessages(page, evidenceId)
        if (purged !== page) {
          changed = true
        }
        return purged
      })
      if (changed) {
        return { ...record, pages } as T
      }
    }
  }
  return data
}

/**
 * Fail closed when a retention PATCH outcome is ambiguous and server truth
 * cannot be fetched: remove the cached evidence/full quote and strip matching
 * links from provenance and chat-message caches so an offline remount cannot
 * render the old quote or locator. Next online fetch retrieves server truth.
 */
export async function failClosedEvidenceCaches(
  queryClient: QueryClient,
  evidenceId: string,
): Promise<void> {
  await Promise.all([
    queryClient.cancelQueries({ queryKey: ['evidence', evidenceId] }),
    queryClient.cancelQueries({ queryKey: ['note-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['card-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['chat-messages'] }),
  ]).catch(() => undefined)

  queryClient.removeQueries({ queryKey: ['evidence', evidenceId] })
  queryClient.setQueriesData({ queryKey: ['note-evidence'] }, (data: unknown) =>
    purgeEvidenceFromLinkResponse(data, evidenceId),
  )
  queryClient.setQueriesData({ queryKey: ['card-evidence'] }, (data: unknown) =>
    purgeEvidenceFromLinkResponse(data, evidenceId),
  )
  queryClient.setQueriesData({ queryKey: ['chat-messages'] }, (data: unknown) =>
    purgeEvidenceFromChatMessages(data, evidenceId),
  )

  void Promise.all([
    queryClient.invalidateQueries({ queryKey: ['note-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['card-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['chat-messages'] }),
  ]).catch(() => undefined)
}

/**
 * After a confirmed retention downgrade, cancel in-flight evidence/link
 * fetches, write the returned masked evidence into the full-quote and link
 * caches so an offline remount cannot serve the cleared quote/locator, then
 * invalidate the affected link families so online surfaces refresh.
 */
export async function syncEvidenceRetentionCaches(
  queryClient: QueryClient,
  updated: EvidenceOut,
): Promise<void> {
  await Promise.all([
    queryClient.cancelQueries({ queryKey: ['evidence', updated.id] }),
    queryClient.cancelQueries({ queryKey: ['note-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['card-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['chat-messages'] }),
  ]).catch(() => undefined)

  queryClient.setQueryData(['evidence', updated.id], updated)
  queryClient.setQueriesData({ queryKey: ['note-evidence'] }, (data: unknown) =>
    replaceEvidenceInLinkResponse(data, updated),
  )
  queryClient.setQueriesData({ queryKey: ['card-evidence'] }, (data: unknown) =>
    replaceEvidenceInLinkResponse(data, updated),
  )
  queryClient.setQueriesData({ queryKey: ['chat-messages'] }, (data: unknown) =>
    replaceEvidenceInChatMessages(data, updated),
  )

  void Promise.all([
    queryClient.invalidateQueries({ queryKey: ['note-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['card-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['chat-messages'] }),
  ]).catch(() => undefined)
}
