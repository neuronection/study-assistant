import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { lazy, Suspense, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import {
  focusDialogInitial,
  restoreDialogFocus,
  trapDialogTab,
} from '@/lib/dialogFocus'
import {
  ApiError,
  getEvidence,
  getSourceSummary,
  isAbortError,
  normalizeEvidenceError,
  updateEvidenceRetention,
  type EvidenceLinkOut,
  type EvidenceOut,
} from '@/lib/api'
import { EvidenceOriginChip } from '@/features/evidence/EvidenceOriginChip'
import {
  formatEvidenceLocator,
  isLegacyLocator,
  isSourceLocator,
} from '@/lib/sourceLocator'
import {
  failClosedEvidence,
  failClosedEvidenceCaches,
  resolveEvidenceVersion,
  retentionRank,
  sanitizeFailClosedEvidence,
  syncEvidenceRetentionCaches,
} from '@/lib/evidenceCache'
import {
  EVIDENCE_EXCERPT_PREVIEW_BYTES,
  formatEvidenceCopyReference,
  newClientOperationId,
  truncateUtf8Bytes,
} from '@/lib/selectionLabel'
const ManualCardDialog = lazy(() =>
  import('./ManualCardDialog').then((module) => ({
    default: module.ManualCardDialog,
  })),
)

type RetentionTarget = 'reference_only' | 'redacted'

export const TRUTH_GET_TIMEOUT_MS = 10_000
export const REFRESH_GET_TIMEOUT_MS = 10_000

const RETENTION_ERROR_CODES = new Set([
  'retention_upgrade_forbidden',
  'operation_conflict',
  'operation_unavailable',
  'evidence_unavailable',
  'evidence_not_found',
  'validation_error',
  'unauthorized',
  'forbidden',
  'payload_too_large',
  'rate_limited',
  'network_error',
  'server_error',
  'request_failed',
])

function retentionErrorKey(code: string | null | undefined): string {
  if (code && RETENTION_ERROR_CODES.has(code)) {
    return `chat.evidence.retentionErrors.${code}`
  }
  return 'chat.evidence.retentionErrors.generic'
}

function isAmbiguousRetentionFailure(error: ApiError): boolean {
  const code = error.code ?? ''
  return (
    error.status === 0 ||
    error.status >= 500 ||
    code === 'network_error' ||
    code === 'server_error' ||
    code === 'timeout' ||
    code === 'gateway_error'
  )
}

function locatorText(evidence: EvidenceOut, t: TFunction): string | null {
  return formatEvidenceLocator(evidence.locator, {
    label: evidence.safe_label,
    locatorSchemaVersion: evidence.locator_schema_version,
    t,
  })
}

type ChipSourceState = 'v1' | 'external' | 'stale' | 'missing' | 'current' | null

function useSourceChipState(evidence: EvidenceOut): ChipSourceState {
  const locator = evidence.locator
  const version: number | null | undefined = evidence.locator_schema_version
  const isExternal = version === 3
  const isV1 =
    locator !== null &&
    locator !== undefined &&
    ((version === 1 && !isSourceLocator(locator) && !isExternal) ||
      ((version === null || version === undefined) &&
        isLegacyLocator(locator, version)))
  const isV2 =
    evidence.locator_schema_version === 2 &&
    isSourceLocator(locator) &&
    typeof evidence.material_id === 'string' &&
    evidence.material_id.length > 0
  const query = useQuery({
    queryKey: ['source-summary', evidence.material_id ?? ''],
    queryFn: () => getSourceSummary(evidence.material_id as string),
    enabled: isV2,
    retry: false,
    staleTime: 30000,
  })
  if (isExternal) {
    return 'external'
  }
  if (isV1) {
    return 'v1'
  }
  if (!isV2) {
    return null
  }
  if (query.isError) {
    const error = query.error
    if (
      error instanceof ApiError &&
      (error.status === 404 ||
        error.code === 'material_not_found' ||
        error.code === 'source_not_found')
    ) {
      return 'missing'
    }
    return null
  }
  const summary = query.data
  if (summary === undefined) {
    return null
  }
  if (
    evidence.revision_id !== null &&
    evidence.revision_id !== undefined &&
    summary.revision_id !== evidence.revision_id
  ) {
    return 'stale'
  }
  if (
    locator !== null &&
    locator !== undefined &&
    typeof locator.revision_key === 'string' &&
    locator.revision_key.length > 0 &&
    summary.revision_key !== locator.revision_key
  ) {
    return 'stale'
  }
  return 'current'
}

function sourceStateKey(state: ChipSourceState): string | null {
  if (state === 'v1') return 'chat.evidence.v1Locator'
  if (state === 'external') return 'chat.evidence.externalLocator'
  if (state === 'stale') return 'chat.evidence.chipStale'
  if (state === 'missing') return 'chat.evidence.chipMissing'
  return null
}

function previewQuote(evidence: EvidenceOut): {
  text: string | null
  truncated: boolean
} {
  const quote = evidence.quote ?? null
  if (quote === null) {
    return { text: null, truncated: false }
  }
  if (evidence.quote_truncated) {
    return { text: quote, truncated: true }
  }
  const bounded = truncateUtf8Bytes(quote, EVIDENCE_EXCERPT_PREVIEW_BYTES)
  return { text: bounded.text, truncated: bounded.truncated }
}

function EvidenceChip({
  link,
  onOpen,
}: {
  link: EvidenceLinkOut
  onOpen: () => void
}) {
  const { t } = useTranslation()
  const status = useSourceChipState(link.evidence)
  const statusKey = sourceStateKey(status)
  const baseLabel = t('chat.evidence.chipLabel', {
    handle: link.handle,
    label: link.evidence.safe_label,
  })
  return (
    <button
      type="button"
      className="bg-subtle text-muted-foreground hover:text-foreground focus-visible:outline-ring inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] focus-visible:outline-2"
      aria-label={statusKey !== null ? `${baseLabel} — ${t(statusKey)}` : baseLabel}
      onClick={onOpen}
    >
      <span className="font-medium">{link.handle}</span>
      <span aria-hidden> · </span>
      <span>{link.evidence.safe_label}</span>
      {statusKey !== null ? (
        <span className="border-border text-muted-foreground rounded-full border px-1 text-[10px]">
          {t(statusKey)}
        </span>
      ) : null}
      <EvidenceOriginChip evidence={link.evidence} />
    </button>
  )
}

export function EvidenceChips({
  links,
  allowMakeCard = true,
  ariaLabel,
  testId,
}: {
  links: EvidenceLinkOut[]
  allowMakeCard?: boolean
  ariaLabel?: string
  testId?: string
}) {
  const [overrides, setOverrides] = useState<Record<string, EvidenceOut>>({})
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const [activeSnapshot, setActiveSnapshot] = useState<EvidenceLinkOut | null>(
    null,
  )

  useEffect(() => {
    if (links.length === 0) {
      return
    }
    setOverrides((current) => {
      let changed = false
      const next = { ...current }
      for (const link of links) {
        const incoming = link.evidence
        const existing = current[incoming.id]
        if (existing === undefined) {
          continue
        }
        const resolved = resolveEvidenceVersion(existing, incoming)
        if (resolved !== existing) {
          next[incoming.id] = resolved
          changed = true
        }
      }
      return changed ? next : current
    })
  }, [links])

  if (links.length === 0 && activeKey === null) {
    return null
  }
  const displayLinks = links.map((link) => ({
    ...link,
    evidence: resolveEvidenceVersion(
      overrides[link.evidence.id],
      link.evidence,
    ),
  }))
  const activeDisplayLink =
    activeKey === null
      ? null
      : (displayLinks.find(
          (link) =>
            `${link.handle}:${link.evidence.id}` === activeKey,
        ) ?? null)
  const renderedLinks = [...displayLinks]
  if (
    activeKey !== null &&
    activeDisplayLink === null &&
    activeSnapshot !== null
  ) {
    renderedLinks.push({
      ...activeSnapshot,
      evidence: resolveEvidenceVersion(
        overrides[activeSnapshot.evidence.id],
        activeSnapshot.evidence,
      ),
    })
  }
  const activeLink = activeDisplayLink ?? activeSnapshot
  return (
    <>
      <div
        className="mt-1 flex flex-wrap gap-1"
        role={ariaLabel ? 'group' : undefined}
        aria-label={ariaLabel}
        data-testid={testId}
      >
        {renderedLinks.map((link) => (
          <EvidenceChip
            key={`${link.handle}:${link.evidence.id}`}
            link={link}
            onOpen={() => {
              setActiveKey(`${link.handle}:${link.evidence.id}`)
              setActiveSnapshot({
                handle: link.handle,
                ordinal: link.ordinal,
                evidence: failClosedEvidence(link.evidence),
              })
            }}
          />
        ))}
      </div>
      {activeLink !== null ? (
        <EvidenceInspectorDialog
          link={activeLink}
          allowMakeCard={allowMakeCard}
          onEvidenceUpdated={(updated) => {
            setOverrides((current) => ({
              ...current,
              [updated.id]: updated,
            }))
            setActiveSnapshot((current) =>
              current !== null && current.evidence.id === updated.id
                ? {
                    ...current,
                    evidence: failClosedEvidence(updated),
                  }
                : current,
            )
          }}
          onClose={() => {
            setActiveKey(null)
            setActiveSnapshot(null)
          }}
        />
      ) : null}
    </>
  )
}

export function EvidenceInspectorDialog({
  link,
  onClose,
  allowMakeCard = true,
  onEvidenceUpdated,
}: {
  link: EvidenceLinkOut
  onClose: () => void
  allowMakeCard?: boolean
  onEvidenceUpdated?: (evidence: EvidenceOut) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const titleId = useId()
  const confirmTitleId = useId()
  const confirmDescId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const confirmRef = useRef<HTMLDivElement>(null)
  const retentionRetryRef = useRef<HTMLButtonElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const confirmOriginRef = useRef<HTMLElement | null>(null)
  const copyTimerRef = useRef<number | null>(null)
  const mountedRef = useRef(true)
  const requestGenerationRef = useRef(0)
  const activeRequestRef = useRef<AbortController | null>(null)
  const evidenceIdRef = useRef(link.evidence.id)
  const [evidence, setEvidence] = useState<EvidenceOut>(link.evidence)
  const sourceChipState = useSourceChipState(evidence)
  const sourceChipKey = sourceStateKey(sourceChipState)
  const [loadFull, setLoadFull] = useState(false)
  const [copied, setCopied] = useState(false)
  const [makeCardOpen, setMakeCardOpen] = useState(false)
  const [confirmTarget, setConfirmTarget] = useState<RetentionTarget | null>(null)
  const [pendingTarget, setPendingTarget] = useState<RetentionTarget | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [clientOperationId, setClientOperationId] = useState<string | null>(null)
  const [retentionError, setRetentionError] = useState<{
    code: string
    requestId: string | null
    target: RetentionTarget
    action: 'retry' | 'refresh'
  } | null>(null)
  const [announcement, setAnnouncement] = useState<string | null>(null)

  useEffect(() => {
    setEvidence(link.evidence)
  }, [link.evidence])

  useEffect(() => {
    evidenceIdRef.current = evidence.id
  }, [evidence.id])

  const fullAllowed = evidence.retention === 'excerpt'
  const full = useQuery({
    queryKey: ['evidence', evidence.id],
    queryFn: async ({ signal }) => {
      const data = await getEvidence(evidence.id, { signal })
      return sanitizeFailClosedEvidence(queryClient, data)
    },
    enabled: loadFull && fullAllowed,
    retry: false,
  })

  useEffect(() => {
    mountedRef.current = true
    originRef.current =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null
    dialogRef.current
      ?.querySelector<HTMLElement>('button, [href], [tabindex]:not([tabindex="-1"])')
      ?.focus()
    return () => {
      mountedRef.current = false
      requestGenerationRef.current += 1
      activeRequestRef.current?.abort()
      activeRequestRef.current = null
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current)
        copyTimerRef.current = null
      }
    }
  }, [])

  useEffect(() => {
    if (confirmTarget !== null) {
      focusDialogInitial(confirmRef.current)
    }
  }, [confirmTarget])

  useEffect(() => {
    if (announcement === null || confirmTarget !== null) {
      return
    }
    const origin = confirmOriginRef.current
    confirmOriginRef.current = null
    if (origin !== null && document.contains(origin)) {
      restoreDialogFocus(origin)
    } else {
      dialogRef.current
        ?.querySelector<HTMLElement>('[data-evidence-dialog-close]')
        ?.focus()
    }
  }, [announcement, confirmTarget])

  useEffect(() => {
    if (retentionError === null || confirmTarget !== null) {
      return
    }
    if (retentionRetryRef.current !== null) {
      retentionRetryRef.current.focus()
    } else {
      dialogRef.current?.focus()
    }
  }, [retentionError, confirmTarget])

  const busy = pendingTarget !== null || refreshing

  const close = () => {
    if (busy) {
      return
    }
    const origin = originRef.current
    restoreDialogFocus(origin)
    onClose()
  }

  const closeConfirm = () => {
    if (busy) {
      return
    }
    setConfirmTarget(null)
    const origin = confirmOriginRef.current
    confirmOriginRef.current = null
    restoreDialogFocus(origin)
  }

  const openConfirm = (target: RetentionTarget) => {
    if (busy || activeRequestRef.current !== null) {
      return
    }
    confirmOriginRef.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null
    setRetentionError(null)
    setAnnouncement(null)
    setClientOperationId(newClientOperationId('ret-'))
    setConfirmTarget(target)
  }

  const reconcileRetentionOutcome = async (
    targetEvidenceId: string,
    target: RetentionTarget,
    normalized: ApiError,
    generation: number,
    previousEvidence: EvidenceOut,
  ) => {
    const stillCurrent = () =>
      mountedRef.current &&
      generation === requestGenerationRef.current &&
      evidenceIdRef.current === targetEvidenceId
    // Independent request: deliberately not tied to the component abort
    // controller so server truth still settles after unmount. The timeout is
    // cleared only after the request settles (never in unmount cleanup) so a
    // hung GET still times out and purges fail-closed caches after unmount.
    const controller = new AbortController()
    let timer: number | undefined
    let truth: EvidenceOut | null
    const timeoutResult = new Promise<null>((resolve) => {
      timer = window.setTimeout(() => {
        controller.abort()
        resolve(null)
      }, TRUTH_GET_TIMEOUT_MS)
    })
    try {
      truth = await Promise.race([
        getEvidence(targetEvidenceId, { signal: controller.signal }).then(
          (value) => value,
          () => null,
        ),
        timeoutResult,
      ])
    } finally {
      if (timer !== undefined) {
        window.clearTimeout(timer)
      }
    }
    const confirmed =
      truth !== null &&
      truth.id === targetEvidenceId &&
      retentionRank(truth.retention) >= retentionRank(target)
    if (confirmed) {
      await syncEvidenceRetentionCaches(queryClient, truth as EvidenceOut)
    } else {
      await failClosedEvidenceCaches(
        queryClient,
        targetEvidenceId,
        previousEvidence,
      )
    }
    if (!stillCurrent()) {
      return
    }
    if (confirmed) {
      const confirmedTruth = truth as EvidenceOut
      setEvidence(confirmedTruth)
      onEvidenceUpdated?.(confirmedTruth)
      setRetentionError(null)
      setAnnouncement(
        t('chat.evidence.retentionUpdated', {
          retention: t(`chat.evidence.retention.${confirmedTruth.retention}`, {
            defaultValue: confirmedTruth.retention,
          }),
        }),
      )
      setClientOperationId(null)
      setPendingTarget(null)
      setConfirmTarget(null)
      return
    }
    const sanitized = failClosedEvidence(previousEvidence)
    setLoadFull(false)
    setEvidence(sanitized)
    onEvidenceUpdated?.(sanitized)
    setRetentionError({
      code: normalized.code ?? 'network_error',
      requestId: normalized.requestId,
      target,
      action: 'retry',
    })
    setPendingTarget(null)
    setConfirmTarget(null)
    const origin = confirmOriginRef.current
    confirmOriginRef.current = null
    restoreDialogFocus(origin)
  }

  const applyRetention = async (target: RetentionTarget) => {
    if (busy || activeRequestRef.current !== null || target === evidence.retention) {
      return
    }
    const targetEvidenceId = evidence.id
    const previousEvidence = evidence
    const generation = ++requestGenerationRef.current
    const controller = new AbortController()
    activeRequestRef.current = controller
    let operationId = clientOperationId
    if (operationId === null) {
      operationId = newClientOperationId('ret-')
      setClientOperationId(operationId)
    }
    setPendingTarget(target)
    setRetentionError(null)
    setAnnouncement(null)
    try {
      const updated = await updateEvidenceRetention(
        targetEvidenceId,
        {
          retention: target,
          client_operation_id: operationId,
        },
        { signal: controller.signal },
      )
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null
      }
      const confirmedPatch =
        updated.id === targetEvidenceId &&
        retentionRank(updated.retention) >= retentionRank(target)
      if (!confirmedPatch) {
        await failClosedEvidenceCaches(
          queryClient,
          targetEvidenceId,
          previousEvidence,
        )
        if (
          !mountedRef.current ||
          generation !== requestGenerationRef.current ||
          evidenceIdRef.current !== targetEvidenceId
        ) {
          return
        }
        const sanitized = failClosedEvidence(previousEvidence)
        setLoadFull(false)
        setEvidence(sanitized)
        onEvidenceUpdated?.(sanitized)
        setRetentionError({
          code: 'server_error',
          requestId: null,
          target,
          action: 'retry',
        })
        setPendingTarget(null)
        setConfirmTarget(null)
        const origin = confirmOriginRef.current
        confirmOriginRef.current = null
        restoreDialogFocus(origin)
        return
      }
      await syncEvidenceRetentionCaches(queryClient, updated)
      if (
        !mountedRef.current ||
        generation !== requestGenerationRef.current ||
        evidenceIdRef.current !== targetEvidenceId
      ) {
        return
      }
      setEvidence(updated)
      onEvidenceUpdated?.(updated)
      setAnnouncement(
        t('chat.evidence.retentionUpdated', {
          retention: t(`chat.evidence.retention.${updated.retention}`, {
            defaultValue: updated.retention,
          }),
        }),
      )
      setClientOperationId(null)
      setPendingTarget(null)
      setConfirmTarget(null)
    } catch (error) {
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null
      }
      if (isAbortError(error)) {
        const normalized = new ApiError('network_error', 0, null, {
          code: 'network_error',
        })
        await reconcileRetentionOutcome(
          targetEvidenceId,
          target,
          normalized,
          generation,
          previousEvidence,
        )
        return
      }
      const normalized = normalizeEvidenceError(error, 'retention')
      if (isAmbiguousRetentionFailure(normalized)) {
        await reconcileRetentionOutcome(
          targetEvidenceId,
          target,
          normalized,
          generation,
          previousEvidence,
        )
        return
      }
      if (
        !mountedRef.current ||
        generation !== requestGenerationRef.current ||
        evidenceIdRef.current !== targetEvidenceId
      ) {
        return
      }
      const code = normalized.code ?? 'request_failed'
      setRetentionError({
        code,
        requestId: normalized.requestId,
        target,
        action: code === 'retention_upgrade_forbidden' ? 'refresh' : 'retry',
      })
      setPendingTarget(null)
      setConfirmTarget(null)
      const origin = confirmOriginRef.current
      confirmOriginRef.current = null
      restoreDialogFocus(origin)
    }
  }

  const refreshEvidence = async (target: RetentionTarget) => {
    if (busy || activeRequestRef.current !== null) {
      return
    }
    const targetEvidenceId = evidence.id
    const previousEvidence = evidence
    const generation = ++requestGenerationRef.current
    const controller = new AbortController()
    activeRequestRef.current = controller
    setRefreshing(true)
    setRetentionError(null)
    setAnnouncement(null)
    let timer: number | undefined
    try {
      const timeout = new Promise<never>((_resolve, reject) => {
        timer = window.setTimeout(() => {
          controller.abort()
          reject(
            new ApiError('evidence refresh timed out', 0, null, {
              code: 'network_error',
            }),
          )
        }, REFRESH_GET_TIMEOUT_MS)
      })
      let refreshed: EvidenceOut
      try {
        refreshed = await Promise.race([
          getEvidence(targetEvidenceId, { signal: controller.signal }),
          timeout,
        ])
      } finally {
        if (timer !== undefined) {
          window.clearTimeout(timer)
        }
      }
      const confirmedRefresh =
        refreshed.id === targetEvidenceId &&
        retentionRank(refreshed.retention) >= retentionRank(target)
      if (!confirmedRefresh) {
        throw new ApiError('evidence response mismatch', 0, null, {
          code: 'server_error',
        })
      }
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null
      }
      await syncEvidenceRetentionCaches(queryClient, refreshed)
      if (
        !mountedRef.current ||
        generation !== requestGenerationRef.current ||
        evidenceIdRef.current !== targetEvidenceId
      ) {
        return
      }
      setEvidence(refreshed)
      onEvidenceUpdated?.(refreshed)
      setAnnouncement(t('chat.evidence.evidenceRefreshed'))
      setClientOperationId(null)
      setRefreshing(false)
    } catch (error) {
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null
      }
      await failClosedEvidenceCaches(
        queryClient,
        targetEvidenceId,
        previousEvidence,
      )
      if (
        !mountedRef.current ||
        generation !== requestGenerationRef.current ||
        evidenceIdRef.current !== targetEvidenceId
      ) {
        return
      }
      const normalized = isAbortError(error)
        ? new ApiError('network_error', 0, null, { code: 'network_error' })
        : normalizeEvidenceError(error, 'retention')
      const sanitized = failClosedEvidence(previousEvidence)
      setLoadFull(false)
      setEvidence(sanitized)
      onEvidenceUpdated?.(sanitized)
      setRetentionError({
        code: normalized.code ?? 'request_failed',
        requestId: normalized.requestId,
        target,
        action: 'refresh',
      })
      setRefreshing(false)
    }
  }

  const fullLoaded = fullAllowed && full.data !== undefined && full.data !== null
  const preview = previewQuote(evidence)
  const fullText = fullLoaded ? full.data.quote ?? null : null
  const locator = locatorText(evidence, t)
  const fullNotFound =
    full.isError &&
    ((full.error instanceof ApiError && full.error.status === 404) ||
      (full.error instanceof ApiError && full.error.code === 'evidence_not_found'))
  const fullOtherError = full.isError && !fullNotFound

  const copyReference = async () => {
    try {
      await navigator.clipboard.writeText(
        formatEvidenceCopyReference(evidence),
      )
      setCopied(true)
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current)
      }
      copyTimerRef.current = window.setTimeout(() => {
        copyTimerRef.current = null
        setCopied(false)
      }, 1500)
    } catch {
      setCopied(false)
    }
  }

  const retentionLabel = (retention: string) =>
    t(`chat.evidence.retention.${retention}`, { defaultValue: retention })
  const canDowngrade =
    evidence.retention === 'excerpt' || evidence.retention === 'reference_only'

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          close()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        tabIndex={-1}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy}
        className="bg-surface border-border flex max-h-[85vh] w-full max-w-xl flex-col gap-3 overflow-y-auto rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
        onKeyDown={(event) => {
          if (confirmTarget !== null) {
            return
          }
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            close()
            return
          }
          if (event.key === 'Tab') {
            trapDialogTab(event, dialogRef.current)
          }
        }}
      >
        <h2 id={titleId} className="text-sm font-semibold">
          {t('chat.evidence.inspectorTitle', { handle: link.handle })}
        </h2>
        <div className="grid gap-1 text-xs">
          <p>
            <span className="text-muted-foreground">
              {t('chat.evidence.sourceLabel')}:
            </span>{' '}
            <span>{evidence.safe_label}</span>
          </p>
          <p>
            <span className="text-muted-foreground">
              {t('chat.evidence.retentionLabel')}:
            </span>{' '}
            <span>{retentionLabel(evidence.retention)}</span>
          </p>
          <p>
            <span className="text-muted-foreground">
              {t('chat.evidence.locatorLabel')}:
            </span>{' '}
            <span>{locator ?? t('chat.evidence.noLocator')}</span>
          </p>
          <p className="flex flex-wrap items-center gap-1">
            <span className="text-muted-foreground">
              {t('chat.evidence.origin')}:
            </span>{' '}
            <EvidenceOriginChip
              evidence={evidence}
              testId="evidence-origin-chip-dialog"
            />
          </p>
          {sourceChipKey !== null ? (
            <p role="status" className="text-warning text-[11px]">
              {t(sourceChipKey)}
            </p>
          ) : null}
        </div>
        <div className="bg-subtle border-border rounded-md border p-2">
          {fullLoaded ? (
            fullText === null ? (
              <p className="text-muted-foreground text-xs">
                {t('chat.evidence.quoteUnavailable')}
              </p>
            ) : (
              <p className="max-h-56 overflow-y-auto text-xs whitespace-pre-wrap break-words">
                {fullText}
              </p>
            )
          ) : preview.text === null ? (
            <p className="text-muted-foreground text-xs">
              {t('chat.evidence.quoteUnavailable')}
            </p>
          ) : (
            <p className="max-h-56 overflow-y-auto text-xs whitespace-pre-wrap break-words">
              {preview.text}
              {preview.truncated ? (
                <span className="text-muted-foreground">
                  {' '}
                  {t('chat.evidence.quoteTruncated')}
                </span>
              ) : null}
            </p>
          )}
          {fullAllowed &&
          (evidence.quote_truncated || preview.truncated) &&
          !fullLoaded &&
          !full.isFetching &&
          !full.isError ? (
            <div className="mt-2">
              <Button
                size="sm"
                variant="outline"
                disabled={full.isFetching}
                onClick={() => setLoadFull(true)}
              >
                {full.isFetching ? <Spinner /> : null}
                {full.isFetching
                  ? t('chat.evidence.loadingFullQuote')
                  : t('chat.evidence.loadFullQuote')}
              </Button>
            </div>
          ) : null}
          {fullAllowed && full.isFetching ? (
            <p className="text-muted-foreground mt-1 text-[11px]" role="status">
              {t('chat.evidence.loadingFullQuote')}
            </p>
          ) : null}
          {fullAllowed && fullNotFound ? (
            <p className="text-warning mt-1 text-[11px]" role="alert">
              {t('chat.evidence.fullQuoteNotFound')}
            </p>
          ) : null}
          {fullAllowed && fullOtherError ? (
            <div role="alert" className="text-warning mt-1 flex flex-wrap items-center gap-2 text-[11px]">
              <p>{t('chat.evidence.fullQuoteLoadFailed')}</p>
              <Button
                size="sm"
                variant="outline"
                disabled={full.isFetching}
                onClick={() => void full.refetch()}
              >
                {t('chat.evidence.loadFullQuote')}
              </Button>
            </div>
          ) : null}
        </div>
        {canDowngrade ? (
          <div
            role="group"
            aria-label={t('chat.evidence.retentionActions')}
            className="flex flex-col gap-1"
          >
            <span className="text-muted-foreground text-[11px] font-medium">
              {t('chat.evidence.retentionActions')}
            </span>
            <div className="flex flex-wrap gap-2">
              {evidence.retention === 'excerpt' ? (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => openConfirm('reference_only')}
                >
                  {t('chat.evidence.keepReferenceOnly')}
                </Button>
              ) : null}
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => openConfirm('redacted')}
              >
                {t('chat.evidence.redactSource')}
              </Button>
            </div>
          </div>
        ) : null}
        {retentionError !== null ? (
          <div
            role="alert"
            className="border-danger/40 bg-danger/10 flex flex-col gap-2 rounded-md border p-2 text-xs"
          >
            <p>{t(retentionErrorKey(retentionError.code))}</p>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                ref={retentionRetryRef}
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() =>
                  void (retentionError.action === 'refresh'
                    ? refreshEvidence(retentionError.target)
                    : applyRetention(retentionError.target))
                }
              >
                {retentionError.action === 'refresh'
                  ? t('chat.evidence.refreshEvidence')
                  : t('chat.evidence.retry')}
              </Button>
              {retentionError.requestId !== null ? (
                <details className="text-muted-foreground">
                  <summary>{t('chat.evidence.errorDetails')}</summary>
                  <code className="break-all">{retentionError.requestId}</code>
                </details>
              ) : null}
            </div>
          </div>
        ) : null}
        {pendingTarget !== null && confirmTarget === null ? (
          <p role="status" className="text-muted-foreground text-xs">
            {t('chat.evidence.retentionUpdating')}
          </p>
        ) : null}
        {refreshing ? (
          <p role="status" className="text-muted-foreground text-xs">
            {t('chat.evidence.refreshingEvidence')}
          </p>
        ) : null}
        {announcement !== null ? (
          <p
            role="status"
            aria-live="polite"
            className="text-muted-foreground text-xs"
          >
            {announcement}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => void copyReference()}>
            {copied
              ? t('chat.evidence.referenceCopied')
              : t('chat.evidence.copyReference')}
          </Button>
          {allowMakeCard ? (
            <Button size="sm" onClick={() => setMakeCardOpen(true)}>
              {t('chat.evidence.makeCard')}
            </Button>
          ) : null}
        </div>
        <div className="flex justify-end">
          <Button
            size="sm"
            variant="ghost"
            data-evidence-dialog-close=""
            onClick={close}
          >
            {t('common.close')}
          </Button>
        </div>
        {allowMakeCard && makeCardOpen ? (
          <Suspense fallback={null}>
            <ManualCardDialog
              open={makeCardOpen}
              onClose={() => setMakeCardOpen(false)}
              initialFront={evidence.quote ?? evidence.safe_label}
              existingEvidence={evidence}
            />
          </Suspense>
        ) : null}
      </div>
      {confirmTarget !== null ? (
        <div
          className="fixed inset-0 z-[90] flex items-center justify-center bg-black/50 p-4"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              closeConfirm()
            }
          }}
        >
          <div
            ref={confirmRef}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby={confirmTitleId}
            aria-describedby={confirmDescId}
            aria-busy={busy}
            className="bg-surface border-border flex w-full max-w-md flex-col gap-3 rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                event.preventDefault()
                event.stopPropagation()
                closeConfirm()
                return
              }
              if (event.key === 'Tab') {
                trapDialogTab(event, confirmRef.current)
              }
            }}
          >
            <h3 id={confirmTitleId} className="text-sm font-semibold">
              {t('chat.evidence.confirmRetentionTitle', {
                retention: retentionLabel(confirmTarget),
              })}
            </h3>
            <p id={confirmDescId} className="text-muted-foreground text-xs">
              {t(
                confirmTarget === 'reference_only'
                  ? 'chat.evidence.confirmReferenceOnlyIrreversible'
                  : 'chat.evidence.confirmRedactedIrreversible',
              )}
            </p>
            {pendingTarget !== null ? (
              <p role="status" className="text-muted-foreground text-xs">
                {t('chat.evidence.retentionUpdating')}
              </p>
            ) : null}
            <div className="flex justify-end gap-2">
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={closeConfirm}
              >
                {t('common.cancel')}
              </Button>
              <Button
                size="sm"
                variant={confirmTarget === 'redacted' ? 'destructive' : 'default'}
                disabled={busy}
                onClick={() => void applyRetention(confirmTarget)}
              >
                {pendingTarget !== null
                  ? t('chat.evidence.retentionUpdating')
                  : confirmTarget === 'reference_only'
                    ? t('chat.evidence.keepReferenceOnly')
                    : t('chat.evidence.redactSource')}
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}
