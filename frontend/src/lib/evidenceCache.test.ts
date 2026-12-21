import { QueryClient } from '@tanstack/react-query'
import { describe, expect, test } from 'vitest'

import type {
  ChatMessage,
  EvidenceLinkOut,
  EvidenceOut,
  StudyProposal,
} from './api'
import {
  failClosedEvidence,
  failClosedEvidenceCaches,
  purgeEvidenceFromProposals,
  replaceEvidenceInProposals,
  resolveEvidenceVersion,
  retentionRank,
  sanitizeFailClosedChatMessages,
  sanitizeFailClosedEvidence,
  sanitizeFailClosedEvidenceLinks,
  sanitizeFailClosedProposals,
  syncEvidenceRetentionCaches,
} from './evidenceCache'

function evidence(overrides: Partial<EvidenceOut> = {}): EvidenceOut {
  return {
    id: 'ev-1',
    evidence_kind: 'material',
    safe_label: 'Limits chapter',
    retention: 'excerpt',
    quote: 'A limit describes behavior near a point.',
    quote_truncated: false,
    quote_bytes: 41,
    locator_schema_version: 1,
    locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
    verification_state: 'exact',
    created_via: 'study_ui',
    material_id: 'm1',
    created_at: '2026-12-17T00:00:00Z',
    ...overrides,
  }
}

function link(
  row: EvidenceOut = evidence(),
  handle = 'e0',
): EvidenceLinkOut {
  return { handle, ordinal: 0, evidence: row }
}

function messageWithEvidence(links: EvidenceLinkOut[]): ChatMessage {
  return {
    id: 'm1',
    role: 'assistant',
    markdown: 'answer',
    blocks: [],
    citations: [],
    mentions: [],
    reads: [],
    tool_calls: [],
    proposals: [],
    grounded: true,
    variant_index: 1,
    variant_count: 1,
    evidence: links,
    warnings: [],
  }
}

function proposalWithEvidence(
  evidenceLink: EvidenceLinkOut,
  overrides: Partial<StudyProposal> = {},
): StudyProposal {
  return {
    id: 'proposal-1',
    kind: 'note',
    status: 'pending',
    created_via: 'external_harness',
    client_id: 'claude-code',
    client_kind: 'harness',
    binding_id: 'binding-1',
    course_id: 'course-1',
    course_title: 'Calculus',
    node_id: null,
    node_title: null,
    preview: {
      kind: 'note',
      title: 'Keep proposal title',
      body_md: 'Keep proposal body',
      body_truncated: false,
      tags: ['keep-tag'],
      card_kind: null,
      front_md: null,
      back_md: null,
      front_truncated: false,
      back_truncated: false,
    },
    evidence_links: [
      {
        handle: evidenceLink.handle,
        ordinal: evidenceLink.ordinal,
        evidence_id: evidenceLink.evidence.id,
        evidence: evidenceLink.evidence,
      },
    ],
    approval_path: '/proposals?proposal=proposal-1',
    result_kind: null,
    result_id: null,
    stale_reason: null,
    created_at: '2026-12-19T10:00:00Z',
    expires_at: '2026-12-26T10:00:00Z',
    decided_at: null,
    ...overrides,
  }
}

describe('evidenceCache', () => {
  test('evidenceCache direction: retentionRank is excerpt < reference_only < redacted', () => {
    expect(retentionRank('excerpt')).toBe(0)
    expect(retentionRank('reference_only')).toBe(1)
    expect(retentionRank('redacted')).toBe(2)
    expect(retentionRank('redacted')).toBeGreaterThan(
      retentionRank('reference_only'),
    )
    expect(retentionRank('reference_only')).toBeGreaterThan(
      retentionRank('excerpt'),
    )
    // Confirmation requires truth to be at least as downgraded as the target.
    expect(retentionRank('excerpt') >= retentionRank('reference_only')).toBe(false)
    expect(retentionRank('excerpt') >= retentionRank('redacted')).toBe(false)
    expect(retentionRank('reference_only') >= retentionRank('reference_only')).toBe(true)
    expect(retentionRank('redacted') >= retentionRank('reference_only')).toBe(true)
    expect(retentionRank('redacted') >= retentionRank('redacted')).toBe(true)
  })

  test('failClosedEvidence clears active sensitive fields and keeps identity', () => {
    const sanitized = failClosedEvidence(evidence({ id: 'ev-keep' }))
    expect(sanitized).toMatchObject({
      id: 'ev-keep',
      evidence_kind: 'material',
      safe_label: 'Limits chapter',
      retention: 'excerpt',
      material_id: 'm1',
      created_at: '2026-12-17T00:00:00Z',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
  })

  test('resolveEvidenceVersion never lets raw same-rank data replace a sanitized override', () => {
    const sanitized = failClosedEvidence(evidence())
    const raw = evidence({ quote: 'RAW_STALE_QUOTE' })
    expect(resolveEvidenceVersion(sanitized, raw)).toBe(sanitized)
    const confirmed = evidence({ quote: 'CONFIRMED_QUOTE' })
    expect(resolveEvidenceVersion(sanitized, confirmed)).toBe(sanitized)
    expect(resolveEvidenceVersion(confirmed, raw)).toBe(raw)
    const redacted = evidence({
      retention: 'redacted',
      quote: null,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(resolveEvidenceVersion(raw, redacted)).toBe(redacted)
    expect(resolveEvidenceVersion(redacted, raw)).toBe(redacted)
  })

  test('failClosedEvidenceCaches purges evidence, provenance links and message evidence while preserving unrelated data', async () => {
    const client = new QueryClient()
    const target = link(evidence({ id: 'ev-purge' }))
    const other = link(
      evidence({
        id: 'ev-other',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_bytes: 11,
      }),
      'e1',
    )
    const message = messageWithEvidence([target, other])
    client.setQueryData(['evidence', 'ev-purge'], target.evidence)
    client.setQueryData(['note-evidence', 'n1'], { links: [target, other] })
    client.setQueryData(['card-evidence', 'c1'], { links: [target, other] })
    client.setQueryData(['chat-messages', 's1'], [message])

    await failClosedEvidenceCaches(client, 'ev-purge')

    expect(client.getQueryData(['evidence', 'ev-purge'])).toBeUndefined()
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['note-evidence', 'n1'])
        ?.links.map((entry) => entry.evidence.id),
    ).toEqual(['ev-other'])
    expect(
      client.getQueryData<{ links: EvidenceLinkOut[] }>(['card-evidence', 'c1'])
        ?.links.map((entry) => entry.evidence.id),
    ).toEqual(['ev-other'])
    const cached = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(cached?.[0]?.markdown).toBe('answer')
    expect(cached?.[0]?.evidence?.map((entry) => entry.evidence.id)).toEqual([
      'ev-other',
    ])
  })

  test('fail-closed override sanitizes link and chat refetch payloads per QueryClient until confirmed sync', async () => {
    const client = new QueryClient()
    const otherClient = new QueryClient()
    const previous = evidence({
      id: 'ev-fail-closed',
      quote: 'OVERRIDE_OLD_QUOTE',
      quote_truncated: false,
      quote_bytes: 18,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-old' },
    })
    const target = link(previous)
    const other = link(
      evidence({
        id: 'ev-free',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_bytes: 11,
      }),
      'e1',
    )
    const stalePayload = { links: [target, other] }
    const staleMessages = [messageWithEvidence([target, other])]

    await failClosedEvidenceCaches(client, 'ev-fail-closed', previous)

    const sanitizedLinks = sanitizeFailClosedEvidenceLinks(client, stalePayload)
    expect(sanitizedLinks.links[0]?.evidence).toMatchObject({
      id: 'ev-fail-closed',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(sanitizedLinks.links[1]?.evidence.quote).toBe('OTHER_QUOTE')
    expect(JSON.stringify(sanitizedLinks)).not.toContain('OVERRIDE_OLD_QUOTE')
    expect(JSON.stringify(sanitizedLinks)).not.toContain('chunk-old')

    const sanitizedMessages = sanitizeFailClosedChatMessages(client, staleMessages)
    expect(sanitizedMessages[0]?.evidence?.[0]?.evidence).toMatchObject({
      id: 'ev-fail-closed',
      quote: null,
      locator: null,
      verification_state: null,
    })
    expect(sanitizedMessages[0]?.evidence?.[1]?.evidence.quote).toBe('OTHER_QUOTE')
    expect(JSON.stringify(sanitizedMessages)).not.toContain('OVERRIDE_OLD_QUOTE')
    expect(JSON.stringify(sanitizedMessages)).not.toContain('chunk-old')

    // Overrides are scoped to the QueryClient that observed the failure.
    expect(sanitizeFailClosedEvidenceLinks(otherClient, stalePayload)).toBe(stalePayload)
    expect(sanitizeFailClosedChatMessages(otherClient, staleMessages)).toBe(staleMessages)

    const masked = evidence({
      id: 'ev-fail-closed',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-confirmed' },
      verification_state: null,
    })
    await syncEvidenceRetentionCaches(client, masked)
    const afterSync = sanitizeFailClosedEvidenceLinks(client, stalePayload)
    expect(afterSync).toBe(stalePayload)
    expect(
      sanitizeFailClosedEvidenceLinks(client, { links: [link(masked)] }).links[0]
        ?.evidence.locator,
    ).toEqual({ coordinate_space: 'chunk', chunk_id: 'chunk-confirmed' })
  })

  test('syncEvidenceRetentionCaches writes confirmed masked evidence to evidence and link caches', async () => {
    const client = new QueryClient()
    const target = link(evidence({ id: 'ev-sync' }))
    const other = link(
      evidence({
        id: 'ev-other-sync',
        safe_label: 'Other source',
        quote: 'OTHER_QUOTE',
        quote_bytes: 11,
      }),
      'e1',
    )
    const updated = evidence({
      id: 'ev-sync',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 41,
      verification_state: null,
    })
    const message = messageWithEvidence([target, other])
    client.setQueryData(['note-evidence', 'n1'], { links: [target, other] })
    client.setQueryData(['card-evidence', 'c1'], { links: [target, other] })
    client.setQueryData(['chat-messages', 's1'], [message])

    await syncEvidenceRetentionCaches(client, updated)

    expect(client.getQueryData<EvidenceOut>(['evidence', 'ev-sync'])).toMatchObject({
      retention: 'reference_only',
      quote: null,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
    })
    const note = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'n1',
    ])
    expect(note?.links[0]?.evidence).toMatchObject({
      id: 'ev-sync',
      retention: 'reference_only',
      quote: null,
    })
    expect(note?.links[1]?.evidence.id).toBe('ev-other-sync')
    const cached = client.getQueryData<ChatMessage[]>(['chat-messages', 's1'])
    expect(cached?.[0]?.evidence?.[0]?.evidence).toMatchObject({
      id: 'ev-sync',
      retention: 'reference_only',
      quote: null,
    })
    expect(JSON.stringify(note)).not.toContain('A limit describes behavior near a point.')
  })

  test('single-row sanitizer applies fail-closed override and respects rank and other client', async () => {
    const client = new QueryClient()
    const otherClient = new QueryClient()
    const raw = evidence({
      id: 'ev-one',
      quote: 'RAW_FULL_QUOTE',
      quote_truncated: false,
      quote_bytes: 15,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-raw' },
    })
    const unrelated = evidence({
      id: 'ev-unrelated',
      safe_label: 'Unrelated source',
      quote: 'UNRELATED_QUOTE',
      quote_bytes: 16,
    })

    expect(sanitizeFailClosedEvidence(client, raw)).toBe(raw)
    expect(sanitizeFailClosedEvidence(client, null)).toBeNull()

    await failClosedEvidenceCaches(client, 'ev-one')
    const nullOverride = sanitizeFailClosedEvidence(client, raw)
    expect(nullOverride).toMatchObject({
      id: 'ev-one',
      safe_label: 'Limits chapter',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(JSON.stringify(nullOverride)).not.toContain('RAW_FULL_QUOTE')
    expect(JSON.stringify(nullOverride)).not.toContain('chunk-raw')
    expect(sanitizeFailClosedEvidence(client, unrelated)).toBe(unrelated)
    expect(sanitizeFailClosedEvidence(otherClient, raw)).toBe(raw)

    const rankClient = new QueryClient()
    const rankOtherClient = new QueryClient()
    const redactedOverride = evidence({
      id: 'ev-rank',
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    await failClosedEvidenceCaches(rankClient, 'ev-rank', redactedOverride)
    const rankIncomingExcerpt = evidence({
      id: 'ev-rank',
      quote: 'RANK_INCOMING_QUOTE',
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-rank' },
    })
    const rankResolved = sanitizeFailClosedEvidence(
      rankClient,
      rankIncomingExcerpt,
    )
    expect(rankResolved).toMatchObject({
      id: 'ev-rank',
      retention: 'redacted',
      quote: null,
      locator: null,
      verification_state: null,
    })

    const excerptOverride = evidence({
      id: 'ev-rank-other',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    await failClosedEvidenceCaches(
      rankOtherClient,
      'ev-rank-other',
      excerptOverride,
    )
    const higherRankIncoming = evidence({
      id: 'ev-rank-other',
      retention: 'reference_only',
      quote: 'HIGHER_RANK_QUOTE',
      quote_truncated: false,
      quote_bytes: 17,
      locator: { coordinate_space: 'chunk', chunk_id: 'chunk-higher' },
    })
    const higherRankResolved = sanitizeFailClosedEvidence(
      rankOtherClient,
      higherRankIncoming,
    )
    expect(higherRankResolved).toMatchObject({
      id: 'ev-rank-other',
      retention: 'reference_only',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(JSON.stringify(higherRankResolved)).not.toContain(
      'HIGHER_RANK_QUOTE',
    )
    expect(JSON.stringify(higherRankResolved)).not.toContain('chunk-higher')
  })

  test('failClosedEvidenceCaches purges proposal list/detail evidence and sanitizes stale proposal refetches', async () => {
    const client = new QueryClient()
    const otherClient = new QueryClient()
    const previous = evidence({
      id: 'ev-proposal',
      quote: 'PROPOSAL_OLD_QUOTE',
      quote_bytes: 19,
      locator: { coordinate_space: 'chunk', chunk_id: 'proposal-old-chunk' },
    })
    const proposal = proposalWithEvidence(link(previous))
    const staleList = { items: [proposal], next_cursor: null }

    client.setQueryData(['study-proposals', 'profile-1', 'pending'], {
      pages: [staleList],
      pageParams: [undefined],
    })
    client.setQueryData(['study-proposal', 'profile-1', proposal.id], proposal)

    await failClosedEvidenceCaches(client, 'ev-proposal', previous)

    const list = client.getQueryData<{
      pages: { items: StudyProposal[]; next_cursor: null }[]
    }>(['study-proposals', 'profile-1', 'pending'])
    expect(list?.pages[0]?.items[0]?.evidence_links).toEqual([])
    expect(list?.pages[0]?.items[0]?.preview.title).toBe('Keep proposal title')
    expect(list?.pages[0]?.items[0]?.preview.body_md).toBe('Keep proposal body')
    expect(list?.pages[0]?.items[0]?.stale_reason).toBeNull()
    const detail = client.getQueryData<StudyProposal>([
      'study-proposal',
      'profile-1',
      proposal.id,
    ])
    expect(detail?.evidence_links).toEqual([])
    expect(detail?.preview.title).toBe('Keep proposal title')
    expect(JSON.stringify(detail)).not.toContain('PROPOSAL_OLD_QUOTE')
    expect(JSON.stringify(detail)).not.toContain('proposal-old-chunk')

    const sanitizedList = sanitizeFailClosedProposals(client, staleList)
    expect(sanitizedList.items[0]?.evidence_links[0]?.evidence).toMatchObject({
      id: 'ev-proposal',
      retention: 'excerpt',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    expect(sanitizedList.items[0]?.preview.title).toBe('Keep proposal title')
    expect(JSON.stringify(sanitizedList)).not.toContain('PROPOSAL_OLD_QUOTE')
    expect(JSON.stringify(sanitizedList)).not.toContain('proposal-old-chunk')

    const sanitizedDetail = sanitizeFailClosedProposals(client, proposal)
    expect(sanitizedDetail.evidence_links[0]?.evidence.quote).toBeNull()
    expect(sanitizedDetail.evidence_links[0]?.evidence.locator).toBeNull()
    expect(sanitizeFailClosedProposals(otherClient, staleList)).toBe(staleList)
  })

  test('syncEvidenceRetentionCaches scrubs proposal list/detail while preserving unrelated evidence and fields', async () => {
    const client = new QueryClient()
    const targetEvidence = evidence({
      id: 'ev-proposal-sync',
      quote: 'PROPOSAL_SYNC_OLD_QUOTE',
      quote_bytes: 24,
      locator: { coordinate_space: 'chunk', chunk_id: 'proposal-sync-old' },
    })
    const otherEvidence = evidence({
      id: 'ev-unrelated',
      safe_label: 'Other source',
      quote: 'UNRELATED_QUOTE',
      quote_bytes: 15,
    })
    const proposal = proposalWithEvidence(link(targetEvidence))
    proposal.evidence_links.push({
      handle: 'e1',
      ordinal: 1,
      evidence_id: otherEvidence.id,
      evidence: otherEvidence,
    })
    const updated = evidence({
      id: 'ev-proposal-sync',
      retention: 'redacted',
      quote: null,
      quote_truncated: false,
      quote_bytes: 0,
      locator: null,
      verification_state: null,
    })
    client.setQueryData(['study-proposals', 'profile-1', 'pending'], {
      pages: [{ items: [proposal], next_cursor: null }],
      pageParams: [undefined],
    })
    client.setQueryData(['study-proposal', 'profile-1', proposal.id], proposal)

    await syncEvidenceRetentionCaches(client, updated)

    const detail = client.getQueryData<StudyProposal>([
      'study-proposal',
      'profile-1',
      proposal.id,
    ])
    expect(detail?.preview.title).toBe('Keep proposal title')
    expect(detail?.evidence_links.map((entry) => entry.evidence.id)).toEqual([
      'ev-proposal-sync',
      'ev-unrelated',
    ])
    expect(detail?.evidence_links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
      verification_state: null,
    })
    expect(detail?.evidence_links[1]?.evidence.quote).toBe('UNRELATED_QUOTE')
    expect(JSON.stringify(detail)).not.toContain('PROPOSAL_SYNC_OLD_QUOTE')
    expect(JSON.stringify(detail)).not.toContain('proposal-sync-old')

    const list = client.getQueryData<{
      pages: { items: StudyProposal[]; next_cursor: null }[]
    }>(['study-proposals', 'profile-1', 'pending'])
    expect(list?.pages[0]?.items[0]?.evidence_links[0]?.evidence).toMatchObject({
      retention: 'redacted',
      quote: null,
      locator: null,
    })
    expect(list?.pages[0]?.items[0]?.preview.body_md).toBe('Keep proposal body')
    expect(JSON.stringify(list)).not.toContain('PROPOSAL_SYNC_OLD_QUOTE')

    const withoutTarget = purgeEvidenceFromProposals(
      { items: [proposal], next_cursor: null },
      'ev-proposal-sync',
    )
    expect(withoutTarget.items[0]?.evidence_links.map((entry) => entry.evidence.id)).toEqual([
      'ev-unrelated',
    ])
    expect(withoutTarget.items[0]?.preview.body_md).toBe('Keep proposal body')

    const replaced = replaceEvidenceInProposals(
      { items: [proposal], next_cursor: null },
      updated,
    )
    expect(replaced.items[0]?.evidence_links[0]?.evidence.retention).toBe('redacted')
    expect(replaced.items[0]?.evidence_links[1]?.evidence.id).toBe('ev-unrelated')
  })
})

describe('evidenceCache v3 receipt evidence', () => {
  const external = evidence({
    id: 'ev-v3',
    evidence_kind: 'receipt',
    retention: 'reference_only',
    quote: null,
    quote_bytes: 0,
    locator_schema_version: 3,
    locator: {
      coordinate_space: 'external',
      line_start: 2,
      column_start: 0,
      line_end: 3,
      column_end: 4,
      revision: 'snapshot',
      unit_key: 'cell-0000',
    },
    verification_state: 'unverified',
    created_via: 'external_harness',
    client_binding_id: 'binding-1',
  })

  test('retention rank prefers the more downgraded v3 row and fail-closed strips locator', () => {
    const redacted = { ...external, retention: 'redacted', locator: null }
    expect(resolveEvidenceVersion(redacted, external).retention).toBe('redacted')
    expect(resolveEvidenceVersion(external, redacted).retention).toBe('redacted')
    const sanitized = failClosedEvidence(external)
    expect(sanitized.locator).toBeNull()
    expect(sanitized.quote).toBeNull()
    expect(sanitized.verification_state).toBeNull()
    expect(sanitized.locator_schema_version).toBe(3)
    expect(sanitized.client_binding_id).toBe('binding-1')
  })

  test('fail-closed purge removes or masks cached v3 links', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    client.setQueryData(['note-evidence', 'note-v3'], { links: [link(external)] })
    await failClosedEvidenceCaches(client, external.id, external)
    const data = client.getQueryData<{ links: EvidenceLinkOut[] }>([
      'note-evidence',
      'note-v3',
    ])
    expect(data?.links ?? []).toEqual([])
    expect(JSON.stringify(data ?? {})).not.toContain('coordinate_space')
    expect(JSON.stringify(data ?? {})).not.toContain('cell-0000')
  })
})
