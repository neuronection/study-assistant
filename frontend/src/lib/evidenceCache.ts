import type { QueryClient } from '@tanstack/react-query'

import type {
  EvidenceLinkOut,
  EvidenceOut,
  StudyProposal,
} from './api'

const RETENTION_RANK: Record<string, number> = {
  excerpt: 0,
  reference_only: 1,
  redacted: 2,
}

export function retentionRank(retention: string): number {
  return RETENTION_RANK[retention] ?? 0
}

function hasSensitiveEvidenceFields(evidence: EvidenceOut): boolean {
  return (
    (evidence.quote ?? null) !== null ||
    (evidence.locator ?? null) !== null ||
    (evidence.verification_state ?? null) !== null ||
    (evidence.quote_bytes ?? 0) > 0 ||
    evidence.quote_truncated === true
  )
}

/**
 * Keep the most downgraded evidence row visible; incoming data wins on ties so
 * a fresher server/cache update can clear a stale local override, except that
 * a fail-closed (sanitized) same-rank override is never replaced by raw
 * incoming quote/locator fields.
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
  if (incomingRank > overrideRank) {
    return incoming
  }
  if (incomingRank < overrideRank) {
    return override
  }
  if (
    hasSensitiveEvidenceFields(incoming) &&
    !hasSensitiveEvidenceFields(override)
  ) {
    return override
  }
  return incoming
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

type FailClosedOverrides = Map<string, EvidenceOut | null>

const failClosedOverridesByClient = new WeakMap<QueryClient, FailClosedOverrides>()

function failClosedOverridesFor(queryClient: QueryClient): FailClosedOverrides {
  let overrides = failClosedOverridesByClient.get(queryClient)
  if (overrides === undefined) {
    overrides = new Map()
    failClosedOverridesByClient.set(queryClient, overrides)
  }
  return overrides
}

function applyFailClosedOverridesToLinks<T>(
  value: T,
  overrides: FailClosedOverrides,
): T {
  if (!Array.isArray(value)) {
    return value
  }
  let changed = false
  const next = value.map((entry) => {
    if (!isEvidenceLink(entry)) {
      return entry
    }
    const evidenceId = entry.evidence.id
    if (!overrides.has(evidenceId)) {
      return entry
    }
    const override = overrides.get(evidenceId) ?? null
    const resolved =
      override === null
        ? failClosedEvidence(entry.evidence)
        : failClosedEvidence(resolveEvidenceVersion(override, entry.evidence))
    changed = true
    return { ...entry, evidence: resolved }
  })
  return (changed ? next : value) as T
}

/**
 * Apply the per-QueryClient fail-closed override to a single evidence row
 * (the `['evidence', id]` full-quote query), including refetched results.
 * Rows with no override or an unrelated id are returned unchanged.
 */
export function sanitizeFailClosedEvidence(
  queryClient: QueryClient,
  data: EvidenceOut,
): EvidenceOut
export function sanitizeFailClosedEvidence(
  queryClient: QueryClient,
  data: EvidenceOut | null,
): EvidenceOut | null
export function sanitizeFailClosedEvidence(
  queryClient: QueryClient,
  data: EvidenceOut | null,
): EvidenceOut | null {
  if (data === null) {
    return data
  }
  const overrides = failClosedOverridesByClient.get(queryClient)
  if (overrides === undefined || overrides.size === 0) {
    return data
  }
  if (!overrides.has(data.id)) {
    return data
  }
  const override = overrides.get(data.id) ?? null
  if (override === null) {
    return failClosedEvidence(data)
  }
  return failClosedEvidence(resolveEvidenceVersion(override, data))
}

/**
 * Apply the per-QueryClient fail-closed overrides to a provenance link
 * response (`{links}` or raw link array), including automatic refetch results.
 */
export function sanitizeFailClosedEvidenceLinks<T>(
  queryClient: QueryClient,
  data: T,
): T {
  const overrides = failClosedOverridesByClient.get(queryClient)
  if (overrides === undefined || overrides.size === 0) {
    return data
  }
  if (Array.isArray(data)) {
    return applyFailClosedOverridesToLinks(data, overrides)
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { links?: unknown }
    if (Array.isArray(record.links)) {
      const nextLinks = applyFailClosedOverridesToLinks(record.links, overrides)
      if (nextLinks !== record.links) {
        return { ...record, links: nextLinks } as T
      }
    }
  }
  return data
}

/**
 * Apply the per-QueryClient fail-closed overrides to chat message payloads
 * (message arrays or paginated `{pages}` caches), including refetch results.
 */
export function sanitizeFailClosedChatMessages<T>(
  queryClient: QueryClient,
  data: T,
): T {
  const overrides = failClosedOverridesByClient.get(queryClient)
  if (overrides === undefined || overrides.size === 0) {
    return data
  }
  const sanitizeMessage = (message: unknown): unknown => {
    if (message === null || typeof message !== 'object') {
      return message
    }
    const record = message as { evidence?: unknown }
    if (!Array.isArray(record.evidence)) {
      return message
    }
    const nextEvidence = applyFailClosedOverridesToLinks(record.evidence, overrides)
    if (nextEvidence === record.evidence) {
      return message
    }
    return { ...record, evidence: nextEvidence }
  }
  if (Array.isArray(data)) {
    let changed = false
    const next = data.map((message) => {
      const sanitized = sanitizeMessage(message)
      if (sanitized !== message) {
        changed = true
      }
      return sanitized
    })
    return (changed ? next : data) as T
  }
  if (data !== null && typeof data === 'object') {
    const record = data as { pages?: unknown }
    if (Array.isArray(record.pages)) {
      let changed = false
      const pages = record.pages.map((page) => {
        const sanitized = sanitizeFailClosedChatMessages(queryClient, page)
        if (sanitized !== page) {
          changed = true
        }
        return sanitized
      })
      if (changed) {
        return { ...record, pages } as T
      }
    }
  }
  return data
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

/** Apply the per-QueryClient fail-closed overrides to proposal caches
 * (list pages, detail records and refetch results) without touching proposal
 * fields outside `evidence_links`. */
export function sanitizeFailClosedProposals<T>(
  queryClient: QueryClient,
  data: T,
): T {
  const overrides = failClosedOverridesByClient.get(queryClient)
  if (overrides === undefined || overrides.size === 0) {
    return data
  }
  return mapProposalData(data, (proposal) => {
    const nextLinks = applyFailClosedOverridesToLinks(
      proposal.evidence_links,
      overrides,
    )
    if (nextLinks === proposal.evidence_links) {
      return proposal
    }
    return { ...proposal, evidence_links: nextLinks }
  })
}

function mapProposalData<T>(
  data: T,
  mapProposal: (proposal: StudyProposal) => StudyProposal,
): T {
  if (Array.isArray(data)) {
    let changed = false
    const next = data.map((entry) => {
      const mapped = mapProposalData(entry, mapProposal)
      if (mapped !== entry) {
        changed = true
      }
      return mapped
    })
    return (changed ? next : data) as T
  }
  if (data === null || typeof data !== 'object') {
    return data
  }
  const record = data as Record<string, unknown>
  if (Array.isArray(record.evidence_links) && typeof record.id === 'string') {
    return mapProposal(record as unknown as StudyProposal) as T
  }
  if (Array.isArray(record.items)) {
    const items = mapProposalData(record.items, mapProposal)
    return (items === record.items ? data : { ...record, items }) as T
  }
  if (Array.isArray(record.pages)) {
    const pages = mapProposalData(record.pages, mapProposal)
    return (pages === record.pages ? data : { ...record, pages }) as T
  }
  return data
}

/** Replace downgraded evidence rows in cached proposal list/detail data while
 * preserving non-evidence proposal fields and unrelated evidence links. */
export function replaceEvidenceInProposals<T>(
  data: T,
  updated: EvidenceOut,
): T {
  return mapProposalData(data, (proposal) => {
    const nextLinks = replaceEvidenceInLinks(proposal.evidence_links, updated)
    if (nextLinks === proposal.evidence_links) {
      return proposal
    }
    return { ...proposal, evidence_links: nextLinks }
  })
}

/** Remove matching evidence links from cached proposal list/detail data while
 * preserving non-evidence proposal fields and unrelated evidence links. */
export function purgeEvidenceFromProposals<T>(
  data: T,
  evidenceId: string,
): T {
  return mapProposalData(data, (proposal) => {
    const nextLinks = purgeEvidenceFromLinks(proposal.evidence_links, evidenceId)
    if (nextLinks === proposal.evidence_links) {
      return proposal
    }
    return { ...proposal, evidence_links: nextLinks }
  })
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
 * render the old quote or locator. Also register a per-QueryClient override for
 * `evidenceId` so later automatic GET/refetch results are sanitized through
 * `failClosedEvidence` and can never restore the target row's sensitive fields;
 * the override clears only on confirmed truth/PATCH sync. Do not
 * invalidate/refetch here: active link/transcript observers would immediately
 * fetch stale pre-commit data and re-cache the old quote/locator.
 */
export async function failClosedEvidenceCaches(
  queryClient: QueryClient,
  evidenceId: string,
  failClosedRow?: EvidenceOut,
): Promise<void> {
  const overrides = failClosedOverridesFor(queryClient)
  const existing = overrides.get(evidenceId)
  if (failClosedRow !== undefined) {
    const sanitized = failClosedEvidence(failClosedRow)
    overrides.set(
      evidenceId,
      existing == null
        ? sanitized
        : resolveEvidenceVersion(existing, sanitized),
    )
  } else if (!overrides.has(evidenceId)) {
    overrides.set(evidenceId, null)
  }

  await Promise.all([
    queryClient.cancelQueries({ queryKey: ['evidence', evidenceId] }),
    queryClient.cancelQueries({ queryKey: ['note-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['card-evidence'] }),
    queryClient.cancelQueries({ queryKey: ['chat-messages'] }),
    queryClient.cancelQueries({ queryKey: ['study-proposals'] }),
    queryClient.cancelQueries({ queryKey: ['study-proposal'] }),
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
  queryClient.setQueriesData({ queryKey: ['study-proposals'] }, (data: unknown) =>
    purgeEvidenceFromProposals(data, evidenceId),
  )
  queryClient.setQueriesData({ queryKey: ['study-proposal'] }, (data: unknown) =>
    purgeEvidenceFromProposals(data, evidenceId),
  )
}

/**
 * After a confirmed retention downgrade, cancel in-flight evidence/link
 * fetches, clear the fail-closed override for this confirmed evidence id, write
 * the returned masked evidence into the full-quote and link caches so an
 * offline remount cannot serve the cleared quote/locator, then invalidate the
 * affected link families so online surfaces refresh.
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
    queryClient.cancelQueries({ queryKey: ['study-proposals'] }),
    queryClient.cancelQueries({ queryKey: ['study-proposal'] }),
  ]).catch(() => undefined)

  failClosedOverridesByClient.get(queryClient)?.delete(updated.id)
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
  queryClient.setQueriesData({ queryKey: ['study-proposals'] }, (data: unknown) =>
    replaceEvidenceInProposals(data, updated),
  )
  queryClient.setQueriesData({ queryKey: ['study-proposal'] }, (data: unknown) =>
    replaceEvidenceInProposals(data, updated),
  )

  void Promise.all([
    queryClient.invalidateQueries({ queryKey: ['note-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['card-evidence'] }),
    queryClient.invalidateQueries({ queryKey: ['chat-messages'] }),
    queryClient.invalidateQueries({ queryKey: ['study-proposals'] }),
    queryClient.invalidateQueries({ queryKey: ['study-proposal'] }),
  ]).catch(() => undefined)
}
