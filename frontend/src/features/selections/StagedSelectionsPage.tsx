import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useNavigate, useSearch } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import {
  Check,
  Eye,
  FileText,
  Inbox,
  Loader2,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
  X,
} from 'lucide-react'
import {
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type Ref,
} from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import { EvidenceInspectorDialog } from '@/features/chat/selection/EvidenceInspector'
import {
  clientKindText,
  createdViaLabel,
} from '@/features/proposals/proposalUi'
import {
  ApiError,
  claimStagedSelection,
  consumeStagedSelection,
  discardStagedSelection,
  getActiveProfile,
  getEvidence,
  getMcpServerDescriptor,
  getStagedSelection,
  listStagedSelections,
  subscribeActiveProfile,
  type EvidenceOut,
  type StagedSelectionItem,
  type StagedSelectionPreview,
  type StagedSelectionRetention,
} from '@/lib/api'
import { formatDateTime } from '@/lib/format'

import {
  StageClaimPreview,
  StageConfirmDialog,
  type StageConfirmRequest,
} from './StageClaimDialog'
import {
  classifyStageSelectionError,
  defaultRetentionForPreview,
  formatCountdown,
  isRetriableStageSelectionError,
  newClaimNonce,
  normalizeRetentionForPreview,
  secondsUntil,
  stageExpireReasonLabel,
  stageIntentLabel,
  stageSelectionKindLabel,
  stageStatusLabel,
  stageStatusVariant,
  type StageSelectionErrorInfo,
  type StageSelectionErrorKind,
} from './stageSelectionUi'

type SelectionFilter = 'pending' | 'all'

type PendingAction = 'claim' | 'consume' | 'discard' | null

type LastAttempt =
  | { kind: 'claim'; receiptId: string }
  | { kind: 'consume'; receiptId: string; retention: StagedSelectionRetention }
  | { kind: 'discard'; receiptId: string }

type StageResult =
  | {
      kind: 'consumed'
      evidenceId: string | null
      retention: StagedSelectionRetention
    }
  | { kind: 'discarded' }

const ERROR_TITLE_KEY: Record<StageSelectionErrorKind, string> = {
  offline: 'selections.errors.offline.title',
  network: 'selections.errors.network.title',
  'session-expired': 'selections.errors.sessionExpired.title',
  'session-unavailable': 'selections.errors.sessionUnavailable.title',
  'wrong-profile': 'selections.errors.wrongProfile.title',
  forbidden: 'selections.errors.forbidden.title',
  'not-found': 'selections.errors.notFound.title',
  expired: 'selections.errors.expired.title',
  unavailable: 'selections.errors.unavailable.title',
  revoked: 'selections.errors.revoked.title',
  'already-claimed': 'selections.errors.alreadyClaimed.title',
  conflict: 'selections.errors.conflict.title',
  'feature-disabled': 'selections.errors.featureDisabled.title',
  'store-unavailable': 'selections.errors.storeUnavailable.title',
  'restart-required': 'selections.errors.restartRequired.title',
  'platform-unsupported': 'selections.errors.platformUnsupported.title',
  'rate-limited': 'selections.errors.rateLimited.title',
  validation: 'selections.errors.validation.title',
  error: 'selections.errors.generic.title',
}

const ERROR_BODY_KEY: Record<StageSelectionErrorKind, string> = {
  offline: 'selections.errors.offline.body',
  network: 'selections.errors.network.body',
  'session-expired': 'selections.errors.sessionExpired.body',
  'session-unavailable': 'selections.errors.sessionUnavailable.body',
  'wrong-profile': 'selections.errors.wrongProfile.body',
  forbidden: 'selections.errors.forbidden.body',
  'not-found': 'selections.errors.notFound.body',
  expired: 'selections.errors.expired.body',
  unavailable: 'selections.errors.unavailable.body',
  revoked: 'selections.errors.revoked.body',
  'already-claimed': 'selections.errors.alreadyClaimed.body',
  conflict: 'selections.errors.conflict.body',
  'feature-disabled': 'selections.errors.featureDisabled.body',
  'store-unavailable': 'selections.errors.storeUnavailable.body',
  'restart-required': 'selections.errors.restartRequired.body',
  'platform-unsupported': 'selections.errors.platformUnsupported.body',
  'rate-limited': 'selections.errors.rateLimited.body',
  validation: 'selections.errors.validation.body',
  error: 'selections.errors.generic.body',
}

function StageErrorPanel({
  info,
  onRetry,
  onBack,
  testId,
  panelRef,
}: {
  info: StageSelectionErrorInfo
  onRetry?: () => void
  onBack?: () => void
  testId: string
  panelRef?: Ref<HTMLDivElement>
}) {
  const { t } = useTranslation()
  const retryable = isRetriableStageSelectionError(info.kind)
  return (
    <div
      ref={panelRef}
      tabIndex={-1}
      role="alert"
      data-testid={`${testId}-${info.kind}`}
      className="border-border bg-surface focus-visible:outline-ring flex flex-col gap-2 rounded-lg border p-3 text-sm focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      <div className="flex items-start gap-2">
        <TriangleAlert className="text-warning mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="min-w-0 space-y-1">
          <p className="font-medium">{t(ERROR_TITLE_KEY[info.kind])}</p>
          <p className="text-muted-foreground text-xs">
            {t(ERROR_BODY_KEY[info.kind])}
          </p>
          {info.requestId ? (
            <p className="text-muted-foreground text-xs">
              {t('selections.errors.requestId')}:{' '}
              <code dir="ltr" className="font-mono">
                <bdi>{info.requestId}</bdi>
              </code>
            </p>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {onRetry && retryable ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            onClick={onRetry}
          >
            <RefreshCw className="size-3.5" aria-hidden />
            {t('selections.retry')}
          </Button>
        ) : null}
        {onBack ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            onClick={onBack}
          >
            {t('selections.backToList')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function CountdownText({
  expiresAt,
  nowMs,
  active,
}: {
  expiresAt: string
  nowMs: number
  active: boolean
}) {
  const { t } = useTranslation()
  if (!active) return null
  const remaining = secondsUntil(expiresAt, nowMs)
  const expired = remaining <= 0
  return (
    <span
      role="timer"
      aria-label={t('selections.preview.timeRemainingAria', {
        time: formatCountdown(remaining),
      })}
      className={expired ? 'text-danger font-medium' : 'tabular-nums'}
    >
      {expired
        ? t('selections.status.expired')
        : t('selections.countdown.expiresIn', {
            time: formatCountdown(remaining),
          })}
    </span>
  )
}

function MetaRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-1 gap-y-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0">
        <bdi>{children}</bdi>
      </dd>
    </div>
  )
}

const TERMINAL_ITEM_STATUSES = new Set([
  'consumed',
  'discarded',
  'expired',
  'revoked',
])

function isTerminalItemStatus(status: string): boolean {
  return TERMINAL_ITEM_STATUSES.has(status)
}

function itemStatusAt(item: StagedSelectionItem, nowMs: number): string {
  if (
    (item.status === 'staged' || item.status === 'claimed') &&
    secondsUntil(item.expires_at, nowMs) <= 0
  ) {
    return 'expired'
  }
  return item.status
}

function stageStatusHint(
  item: StagedSelectionItem,
  t: TFunction,
  statusOverride?: string,
): string {
  const status = statusOverride ?? item.status
  if (status === 'staged') return t('selections.state.stagedHint')
  if (status === 'claimed') return t('selections.state.claimedHint')
  if (status === 'consumed') return t('selections.state.consumedHint')
  if (status === 'discarded') return t('selections.state.discardedHint')
  const reason = stageExpireReasonLabel(item.expire_reason, t)
  if (status === 'revoked') {
    return reason
      ? t('selections.state.revokedWithReason', { reason })
      : t('selections.state.revokedBody')
  }
  return reason
    ? t('selections.state.expiredWithReason', { reason })
    : t('selections.state.expiredBody')
}

function ListRow({
  item,
  selected,
  nowMs,
  onSelect,
}: {
  item: StagedSelectionItem
  selected: boolean
  nowMs: number
  onSelect: (id: string) => void
}) {
  const { t } = useTranslation()
  const activeExpiry = item.status === 'staged' || item.status === 'claimed'
  const effectiveStatus = itemStatusAt(item, nowMs)
  return (
    <li>
      <button
        type="button"
        data-testid={`stage-row-${item.id}`}
        aria-current={selected ? 'true' : undefined}
        onClick={() => onSelect(item.id)}
        className={`border-border bg-surface hover:bg-subtle focus-visible:outline-ring flex min-h-20 w-full flex-col gap-1 rounded-lg border p-3 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 ${
          selected ? 'border-primary' : ''
        }`}
      >
        <span className="flex w-full items-center gap-2">
          <FileText className="text-primary size-4 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1 truncate font-medium">
            {stageIntentLabel(item.intent, t)} ·{' '}
            {stageSelectionKindLabel(item.selection_kind, t)}
          </span>
          <Badge
            variant={stageStatusVariant(effectiveStatus)}
            data-testid={`stage-row-status-${item.id}`}
          >
            {stageStatusLabel(effectiveStatus, t)}
          </Badge>
        </span>
        <span className="text-muted-foreground flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
          <span>
            {t('selections.origin.client')}: <bdi>{item.client_id}</bdi>
          </span>
          <span aria-hidden>·</span>
          <span>{clientKindText(item.client_kind, t)}</span>
          {item.has_question ? (
            <>
              <span aria-hidden>·</span>
              <span>{t('selections.origin.hasQuestion')}</span>
            </>
          ) : null}
          {item.suggested_course_id !== null &&
          item.suggested_course_id !== undefined ? (
            <>
              <span aria-hidden>·</span>
              <span>{t('selections.origin.suggested')}</span>
            </>
          ) : null}
        </span>
        <span className="text-muted-foreground flex w-full flex-wrap items-center gap-x-2 text-[11px]">
          <span>
            <bdi>{formatDateTime(item.created_at)}</bdi>
          </span>
          <span aria-hidden>·</span>
          <CountdownText
            expiresAt={item.expires_at}
            nowMs={nowMs}
            active={activeExpiry}
          />
          {!activeExpiry ? (
            <span>
              {stageStatusLabel(effectiveStatus, t)}
              {item.expire_reason ? (
                <>
                  {' · '}
                  {stageExpireReasonLabel(item.expire_reason, t)}
                </>
              ) : null}
            </span>
          ) : null}
        </span>
      </button>
    </li>
  )
}

function ResultPanel({
  result,
  evidenceId,
  clientId,
  onViewEvidence,
  inspectPending,
  inspectError,
  panelRef,
}: {
  result: StageResult
  evidenceId?: string | null
  clientId?: string | null
  onViewEvidence?: () => void
  inspectPending?: boolean
  inspectError?: 'not-found' | 'error' | null
  panelRef?: Ref<HTMLDivElement>
}) {
  const { t } = useTranslation()
  if (result.kind === 'discarded') {
    return (
      <div
        ref={panelRef}
        tabIndex={-1}
        role="status"
        aria-label={t('selections.result.discardedTitle')}
        data-testid="stage-result-discarded"
        className="border-border bg-subtle focus-visible:outline-ring flex items-start gap-2 rounded-md border p-3 text-sm focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2"
      >
        <Check className="text-success mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="space-y-1">
          <p className="font-medium">{t('selections.result.discardedTitle')}</p>
          <p className="text-muted-foreground text-xs">
            {t('selections.result.discardedBody')}
          </p>
        </div>
      </div>
    )
  }
  const id = result.evidenceId ?? evidenceId ?? null
  return (
    <div
      ref={panelRef}
      tabIndex={-1}
      role="status"
      aria-label={t('selections.result.savedTitle')}
      data-testid="stage-result-consumed"
      className="border-border bg-subtle focus-visible:outline-ring space-y-2 rounded-md border p-3 text-sm focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      <div className="flex items-start gap-2">
        <Check className="text-success mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="min-w-0 space-y-1">
          <p className="font-medium">{t('selections.result.savedTitle')}</p>
          <p className="text-muted-foreground text-xs">
            {clientId
              ? t('selections.result.savedBodyClient', { client: clientId })
              : t('selections.result.savedBody')}
          </p>
          {id ? (
            <p className="text-muted-foreground text-xs">
              {t('selections.result.evidenceId')}:{' '}
              <code dir="ltr" className="font-mono break-all">
                <bdi>{id}</bdi>
              </code>
            </p>
          ) : null}
        </div>
      </div>
      {id && onViewEvidence ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            disabled={inspectPending}
            onClick={onViewEvidence}
            data-testid="stage-result-view-evidence"
          >
            {inspectPending ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <Eye className="size-3.5" aria-hidden />
            )}
            {inspectPending
              ? t('selections.result.viewingEvidence')
              : t('selections.result.viewEvidence')}
          </Button>
          {inspectError ? (
            <p role="alert" className="text-warning text-xs">
              {inspectError === 'not-found'
                ? t('selections.result.evidenceUnavailable')
                : t('selections.result.evidenceLoadFailed')}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

function StatusStatePanel({
  kind,
  title,
  body,
  reason,
  onDiscard,
  onRefresh,
  discardDisabled,
  panelRef,
}: {
  kind: 'claimed' | 'consumed' | 'discarded' | 'expired' | 'revoked'
  title: string
  body: string
  reason?: string | null
  onDiscard?: () => void
  onRefresh?: () => void
  discardDisabled?: boolean
  panelRef?: Ref<HTMLDivElement>
}) {
  const { t } = useTranslation()
  return (
    <div
      ref={panelRef}
      tabIndex={-1}
      data-testid={`stage-state-${kind}`}
      className="border-border bg-surface focus-visible:outline-ring space-y-3 rounded-lg border p-4 text-sm focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      <div className="flex items-start gap-2">
        {kind === 'claimed' || kind === 'expired' || kind === 'revoked' ? (
          <ShieldAlert className="text-warning mt-0.5 size-4 shrink-0" aria-hidden />
        ) : (
          <Check className="text-success mt-0.5 size-4 shrink-0" aria-hidden />
        )}
        <div className="min-w-0 space-y-1">
          <h3 className="font-medium">{title}</h3>
          <p className="text-muted-foreground text-xs">{body}</p>
          {reason ? (
            <p className="text-muted-foreground text-xs">{reason}</p>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {onDiscard ? (
          <Button
            type="button"
            size="sm"
            variant="destructive"
            className="min-h-11"
            disabled={discardDisabled}
            onClick={onDiscard}
            data-testid="stage-state-discard"
          >
            <X className="size-3.5" aria-hidden />
            {t('selections.discard')}
          </Button>
        ) : null}
        {onRefresh ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            onClick={onRefresh}
          >
            <RefreshCw className="size-3.5" aria-hidden />
            {t('selections.refresh')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function SelectionMetadata({
  item,
  nowMs,
}: {
  item: StagedSelectionItem
  nowMs: number
}) {
  const { t } = useTranslation()
  const activeExpiry = item.status === 'staged' || item.status === 'claimed'
  return (
    <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
      <MetaRow label={t('selections.origin.client')}>
        <bdi>{item.client_id}</bdi>
      </MetaRow>
      <MetaRow label={t('selections.origin.clientKind')}>
        {clientKindText(item.client_kind, t)}
      </MetaRow>
      <MetaRow label={t('selections.origin.createdVia')}>
        {createdViaLabel(item.created_via, t)}
      </MetaRow>
      <MetaRow label={t('selections.origin.intent')}>
        {stageIntentLabel(item.intent, t)}
      </MetaRow>
      <MetaRow label={t('selections.origin.selectionKind')}>
        {stageSelectionKindLabel(item.selection_kind, t)}
      </MetaRow>
      <MetaRow label={t('selections.origin.bytes')}>
        {t('selections.origin.bytesValue', { bytes: item.byte_size })}
      </MetaRow>
      <MetaRow label={t('selections.origin.created')}>
        <time dateTime={item.created_at}>
          {formatDateTime(item.created_at)}
        </time>
      </MetaRow>
      <MetaRow label={t('selections.origin.expires')}>
        {activeExpiry ? (
          <span className="inline-flex flex-wrap gap-1">
            <time dateTime={item.expires_at}>
              {formatDateTime(item.expires_at)}
            </time>
            <CountdownText
              expiresAt={item.expires_at}
              nowMs={nowMs}
              active={activeExpiry}
            />
          </span>
        ) : (
          <time dateTime={item.expires_at}>
            {formatDateTime(item.expires_at)}
          </time>
        )}
      </MetaRow>
      {item.has_question ? (
        <MetaRow label={t('selections.origin.question')}>
          {t('selections.origin.hasQuestion')}
        </MetaRow>
      ) : null}
      {item.claimed_at ? (
        <MetaRow label={t('selections.origin.claimed')}>
          <time dateTime={item.claimed_at}>
            {formatDateTime(item.claimed_at)}
          </time>
        </MetaRow>
      ) : null}
      {item.decided_at ? (
        <MetaRow label={t('selections.origin.decided')}>
          <time dateTime={item.decided_at}>
            {formatDateTime(item.decided_at)}
          </time>
        </MetaRow>
      ) : null}
    </dl>
  )
}

export function StagedSelectionsView({
  selectedId,
  onSelect,
}: {
  selectedId: string | null
  onSelect: (id: string | null) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const listHeadingId = useId()
  const detailHeadingId = useId()
  const filterId = useId()
  const profileKey =
    useSyncExternalStore(subscribeActiveProfile, getActiveProfile, getActiveProfile) ??
    'default'

  const [filter, setFilter] = useState<SelectionFilter>('pending')
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [claimNonces, setClaimNonces] = useState<Record<string, string>>({})
  const [previews, setPreviews] = useState<
    Record<string, StagedSelectionPreview>
  >({})
  const [retentions, setRetentions] = useState<
    Record<string, StagedSelectionRetention>
  >({})
  const [results, setResults] = useState<Record<string, StageResult>>({})
  const [confirm, setConfirm] = useState<StageConfirmRequest | null>(null)
  const [pendingAction, setPendingAction] = useState<PendingAction>(null)
  const [actionError, setActionError] = useState<StageSelectionErrorInfo | null>(
    null,
  )
  const [lastAttempt, setLastAttempt] = useState<LastAttempt | null>(null)
  const [announcement, setAnnouncement] = useState<string | null>(null)
  const [inspectPending, setInspectPending] = useState(false)
  const [inspectError, setInspectError] = useState<
    'not-found' | 'error' | null
  >(null)
  const [inspectedEvidence, setInspectedEvidence] =
    useState<EvidenceOut | null>(null)
  const expiredAnnouncedRef = useRef<Set<string>>(new Set())
  const previewSectionRef = useRef<HTMLElement | null>(null)
  const resultPanelRef = useRef<HTMLDivElement | null>(null)
  const actionErrorPanelRef = useRef<HTMLDivElement | null>(null)
  const statusPanelRef = useRef<HTMLDivElement | null>(null)
  const confirmOriginRef = useRef<HTMLElement | null>(null)
  const confirmSubmittedRef = useRef(false)
  const restoreOriginAfterPendingRef = useRef(false)
  const focusTargetRef = useRef<
    'preview' | 'result' | 'error' | 'status' | null
  >(null)
  const lastProfileRef = useRef(profileKey)

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    if (lastProfileRef.current === profileKey) return
    lastProfileRef.current = profileKey
    setPreviews({})
    setClaimNonces({})
    setRetentions({})
    setResults({})
    setConfirm(null)
    setInspectedEvidence(null)
    setInspectError(null)
    setActionError(null)
    setLastAttempt(null)
    setAnnouncement(null)
    setFilter('pending')
    confirmOriginRef.current = null
    confirmSubmittedRef.current = false
    restoreOriginAfterPendingRef.current = false
    focusTargetRef.current = null
    expiredAnnouncedRef.current.clear()
  }, [profileKey])

  const descriptorQuery = useQuery({
    queryKey: ['mcp-server-descriptor'],
    queryFn: getMcpServerDescriptor,
    retry: false,
  })
  const platformState: 'checking' | 'unavailable' | 'unsupported' | 'ready' =
    descriptorQuery.isPending
      ? 'checking'
      : descriptorQuery.isError
        ? 'unavailable'
        : descriptorQuery.data?.stage_platform_supported === true
          ? 'ready'
          : 'unsupported'
  const platformReady = platformState === 'ready'

  const listKey = ['staged-selections', profileKey, filter] as const
  const listQuery = useInfiniteQuery({
    queryKey: listKey,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) =>
      listStagedSelections(
        {
          status: filter === 'pending' ? 'pending' : 'all',
          limit: 50,
          ...(pageParam !== undefined ? { cursor: pageParam } : {}),
        },
        { signal },
      ),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    enabled: platformReady,
    retry: false,
  })

  const detailKey =
    selectedId === null
      ? null
      : (['staged-selection', profileKey, selectedId] as const)
  const detailQuery = useQuery({
    queryKey: detailKey ?? ['staged-selection', profileKey, 'none'],
    queryFn: async ({ signal }) =>
      getStagedSelection(selectedId as string, { signal }),
    enabled: platformReady && selectedId !== null,
    retry: false,
  })

  useEffect(() => {
    setActionError(null)
    setConfirm(null)
    setInspectedEvidence(null)
    setInspectError(null)
  }, [selectedId])

  const activePreview = selectedId === null ? undefined : previews[selectedId]
  const selectedResult = selectedId === null ? undefined : results[selectedId]
  const selectedItem =
    selectedId !== null && detailQuery.data?.id === selectedId
      ? detailQuery.data
      : null
  const rawRetention: StagedSelectionRetention =
    selectedId === null ? 'excerpt' : (retentions[selectedId] ?? 'excerpt')
  const selectedRetention: StagedSelectionRetention =
    activePreview !== undefined
      ? normalizeRetentionForPreview(activePreview, rawRetention)
      : rawRetention

  const activeExpiry =
    activePreview?.expires_at ?? selectedItem?.expires_at ?? null
  const activeExpiryRelevant =
    activePreview !== undefined ||
    selectedItem?.status === 'staged' ||
    selectedItem?.status === 'claimed'
  const activeExpired =
    activeExpiryRelevant &&
    activeExpiry !== null &&
    secondsUntil(activeExpiry, nowMs) <= 0

  const clearPreviewState = (receiptId: string) => {
    setPreviews((current) => {
      if (!(receiptId in current)) return current
      const next = { ...current }
      delete next[receiptId]
      return next
    })
    setClaimNonces((current) => {
      if (!(receiptId in current)) return current
      const next = { ...current }
      delete next[receiptId]
      return next
    })
  }

  const rememberConfirmOrigin = () => {
    confirmOriginRef.current =
      document.activeElement instanceof HTMLElement &&
      document.activeElement !== document.body
        ? document.activeElement
        : null
  }

  const restoreConfirmOrigin = () => {
    const origin = confirmOriginRef.current
    confirmOriginRef.current = null
    if (origin !== null && document.contains(origin)) {
      origin.focus?.()
    }
  }

  const handleConfirmClosed = () => {
    if (confirmSubmittedRef.current) {
      confirmSubmittedRef.current = false
      restoreOriginAfterPendingRef.current = true
      return
    }
    restoreConfirmOrigin()
  }

  const refreshQueries = async (receiptId: string | null) => {
    const tasks: Promise<unknown>[] = [
      queryClient.invalidateQueries({ queryKey: ['staged-selections'] }),
      queryClient.invalidateQueries({ queryKey: ['notifications'] }),
    ]
    if (receiptId !== null) {
      tasks.push(
        queryClient.invalidateQueries({
          queryKey: ['staged-selection', profileKey, receiptId],
        }),
      )
    }
    await Promise.all(tasks).catch(() => undefined)
  }

  useEffect(() => {
    if (selectedId === null || selectedItem === null) return
    if (!isTerminalItemStatus(selectedItem.status)) return
    if (activePreview !== undefined && focusTargetRef.current === null) {
      focusTargetRef.current = 'status'
      restoreOriginAfterPendingRef.current = false
    }
    clearPreviewState(selectedId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, selectedItem?.status])

  useEffect(() => {
    if (!activeExpired || selectedId === null || activeExpiry === null) return
    if (focusTargetRef.current === null) focusTargetRef.current = 'status'
    restoreOriginAfterPendingRef.current = false
    clearPreviewState(selectedId)
    setRetentions((current) => {
      if (!(selectedId in current)) return current
      const next = { ...current }
      delete next[selectedId]
      return next
    })
    setConfirm(null)
    const key = `${selectedId}:${activeExpiry}`
    if (expiredAnnouncedRef.current.has(key)) return
    expiredAnnouncedRef.current.add(key)
    setAnnouncement(t('selections.announce.expired'))
    void refreshQueries(selectedId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeExpired, activeExpiry, selectedId, t])

  useEffect(() => {
    if (pendingAction !== null) return
    if (!restoreOriginAfterPendingRef.current) return
    restoreOriginAfterPendingRef.current = false
    if (focusTargetRef.current !== null) return
    restoreConfirmOrigin()
  }, [pendingAction])

  useEffect(() => {
    const target = focusTargetRef.current
    if (target === null) return
    if (target === 'preview' && activePreview !== undefined) {
      focusTargetRef.current = null
      previewSectionRef.current?.focus()
    } else if (target === 'result' && selectedResult !== undefined) {
      focusTargetRef.current = null
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      resultPanelRef.current?.focus()
    } else if (target === 'error' && actionErrorPanelRef.current !== null) {
      focusTargetRef.current = null
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      actionErrorPanelRef.current.focus()
    } else if (
      target === 'status' &&
      activePreview === undefined &&
      statusPanelRef.current !== null
    ) {
      focusTargetRef.current = null
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      statusPanelRef.current.focus()
    }
  }, [
    activePreview,
    selectedResult,
    selectedId,
    actionError,
    activeExpired,
    selectedItem?.status,
  ])

  const runClaim = async (receiptId: string) => {
    if (pendingAction !== null) return
    const existingNonce = claimNonces[receiptId]
    const nonce = existingNonce ?? newClaimNonce()
    if (existingNonce === undefined) {
      setClaimNonces((current) => ({ ...current, [receiptId]: nonce }))
    }
    setConfirm(null)
    setActionError(null)
    setLastAttempt({ kind: 'claim', receiptId })
    setPendingAction('claim')
    try {
      const preview = await claimStagedSelection(receiptId, {
        claim_nonce: nonce,
      })
      focusTargetRef.current = 'preview'
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      setPreviews((current) => ({ ...current, [receiptId]: preview }))
      setRetentions((current) => ({
        ...current,
        [receiptId]: normalizeRetentionForPreview(
          preview,
          current[receiptId] ?? defaultRetentionForPreview(preview),
        ),
      }))
      setAnnouncement(t('selections.announce.claimed'))
      await refreshQueries(receiptId)
    } catch (error) {
      const info = classifyStageSelectionError(error)
      focusTargetRef.current = 'error'
      restoreOriginAfterPendingRef.current = false
      setActionError(info)
      if (info.kind === 'already-claimed') {
        setAnnouncement(t('selections.announce.alreadyClaimed'))
      } else if (info.kind === 'conflict') {
        setAnnouncement(t('selections.announce.conflict'))
      } else if (info.kind === 'expired' || info.kind === 'unavailable') {
        setAnnouncement(t('selections.announce.expired'))
      }
      if (!isRetriableStageSelectionError(info.kind)) {
        setClaimNonces((current) => {
          const next = { ...current }
          delete next[receiptId]
          return next
        })
      }
      await refreshQueries(receiptId)
    } finally {
      setPendingAction(null)
    }
  }

  const runConsume = async (
    receiptId: string,
    retention: StagedSelectionRetention,
  ) => {
    if (pendingAction !== null) return
    const nonce = claimNonces[receiptId]
    if (nonce === undefined) {
      setConfirm(null)
      focusTargetRef.current = 'error'
      restoreOriginAfterPendingRef.current = false
      setActionError({
        kind: 'conflict',
        requestId: null,
        code: null,
        message: null,
      })
      setAnnouncement(t('selections.announce.conflict'))
      return
    }
    setConfirm(null)
    setActionError(null)
    setLastAttempt({ kind: 'consume', receiptId, retention })
    setPendingAction('consume')
    try {
      const result = await consumeStagedSelection(receiptId, {
        claim_nonce: nonce,
        retention,
      })
      focusTargetRef.current = 'result'
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      setResults((current) => ({
        ...current,
        [receiptId]: {
          kind: 'consumed',
          evidenceId: result.result_evidence_id ?? null,
          retention:
            (result.retention as StagedSelectionRetention | undefined) ??
            retention,
        },
      }))
      clearPreviewState(receiptId)
      setAnnouncement(t('selections.announce.saved'))
      await refreshQueries(receiptId)
    } catch (error) {
      const info = classifyStageSelectionError(error)
      setActionError(info)
      if (!isRetriableStageSelectionError(info.kind)) {
        clearPreviewState(receiptId)
        setRetentions((current) => {
          if (!(receiptId in current)) return current
          const next = { ...current }
          delete next[receiptId]
          return next
        })
        focusTargetRef.current = 'error'
        restoreOriginAfterPendingRef.current = false
      } else if (confirmOriginRef.current !== null) {
        restoreOriginAfterPendingRef.current = true
      }
      if (info.kind === 'expired' || info.kind === 'unavailable') {
        setAnnouncement(t('selections.announce.expired'))
      } else if (
        info.kind === 'conflict' ||
        info.kind === 'already-claimed' ||
        info.kind === 'revoked'
      ) {
        setAnnouncement(t('selections.announce.conflict'))
      }
      await refreshQueries(receiptId)
    } finally {
      setPendingAction(null)
    }
  }

  const runDiscard = async (receiptId: string) => {
    if (pendingAction !== null) return
    setConfirm(null)
    setActionError(null)
    setLastAttempt({ kind: 'discard', receiptId })
    setPendingAction('discard')
    try {
      await discardStagedSelection(receiptId)
      focusTargetRef.current = 'result'
      confirmOriginRef.current = null
      restoreOriginAfterPendingRef.current = false
      setResults((current) => ({
        ...current,
        [receiptId]: { kind: 'discarded' },
      }))
      clearPreviewState(receiptId)
      setAnnouncement(t('selections.announce.discarded'))
      await refreshQueries(receiptId)
    } catch (error) {
      const info = classifyStageSelectionError(error)
      setActionError(info)
      if (!isRetriableStageSelectionError(info.kind)) {
        clearPreviewState(receiptId)
        setRetentions((current) => {
          if (!(receiptId in current)) return current
          const next = { ...current }
          delete next[receiptId]
          return next
        })
        focusTargetRef.current = 'error'
        restoreOriginAfterPendingRef.current = false
      } else if (confirmOriginRef.current !== null) {
        restoreOriginAfterPendingRef.current = true
      }
      if (
        info.kind === 'conflict' ||
        info.kind === 'already-claimed' ||
        info.kind === 'revoked'
      ) {
        setAnnouncement(t('selections.announce.conflict'))
      } else if (info.kind === 'expired' || info.kind === 'unavailable') {
        setAnnouncement(t('selections.announce.expired'))
      }
      await refreshQueries(receiptId)
    } finally {
      setPendingAction(null)
    }
  }

  const retryLastAttempt = () => {
    if (lastAttempt === null || pendingAction !== null) return
    if (lastAttempt.kind === 'claim') {
      void runClaim(lastAttempt.receiptId)
    } else if (lastAttempt.kind === 'consume') {
      void runConsume(lastAttempt.receiptId, lastAttempt.retention)
    } else {
      void runDiscard(lastAttempt.receiptId)
    }
  }

  const viewEvidence = async (evidenceId: string) => {
    if (inspectPending) return
    setInspectPending(true)
    setInspectError(null)
    try {
      const evidence = await getEvidence(evidenceId)
      setInspectedEvidence(evidence)
    } catch (error) {
      if (
        error instanceof ApiError &&
        (error.status === 404 || error.code === 'evidence_not_found')
      ) {
        setInspectError('not-found')
      } else {
        setInspectError('error')
      }
    } finally {
      setInspectPending(false)
    }
  }

  const requestSave = () => {
    if (selectedId === null || activePreview === undefined) return
    confirmSubmittedRef.current = false
    restoreOriginAfterPendingRef.current = false
    rememberConfirmOrigin()
    setConfirm({
      kind: 'save',
      retention: selectedRetention,
      clientId: activePreview.client.client_id,
    })
  }

  const requestDiscard = () => {
    if (selectedId === null) return
    confirmSubmittedRef.current = false
    restoreOriginAfterPendingRef.current = false
    rememberConfirmOrigin()
    setConfirm({ kind: 'discard' })
  }

  const confirmAction = () => {
    if (confirm === null || pendingAction !== null || selectedId === null) return
    confirmSubmittedRef.current = true
    restoreOriginAfterPendingRef.current = false
    if (confirm.kind === 'save') {
      void runConsume(selectedId, confirm.retention)
    } else {
      void runDiscard(selectedId)
    }
  }

  const listError = listQuery.isError
    ? classifyStageSelectionError(listQuery.error)
    : null
  const detailError =
    selectedId !== null && detailQuery.isError
      ? classifyStageSelectionError(detailQuery.error)
      : null
  const items = listQuery.data?.pages.flatMap((page) => page.items) ?? []
  const busy = pendingAction !== null
  const actionRetryable =
    actionError !== null &&
    isRetriableStageSelectionError(actionError.kind) &&
    lastAttempt !== null &&
    lastAttempt.receiptId === selectedId &&
    (lastAttempt.kind !== 'consume' ||
      claimNonces[lastAttempt.receiptId] !== undefined)

  return (
    <div
      className="mx-auto w-full max-w-6xl space-y-4 p-4 sm:p-6"
      data-testid="selections-page"
    >
      <header className="space-y-1">
        <h1 className="text-xl font-semibold">{t('selections.title')}</h1>
        <p className="text-muted-foreground text-sm">
          {t('selections.subtitle')}
        </p>
      </header>

      <p
        role="status"
        aria-live="polite"
        data-testid="selections-announcer"
        className="sr-only"
      >
        {announcement ?? ''}
      </p>

      {platformState === 'checking' ? (
        <div
          role="status"
          aria-busy="true"
          aria-live="polite"
          data-testid="selections-platform-checking"
          className="border-border bg-surface flex items-center gap-2 rounded-lg border p-4 text-sm"
        >
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {t('selections.descriptor.loading')}
        </div>
      ) : platformState === 'unavailable' ? (
        <div
          role="alert"
          data-testid="selections-platform-unavailable"
          className="border-border bg-surface flex flex-col gap-2 rounded-lg border p-3 text-sm"
        >
          <div className="flex items-start gap-2">
            <TriangleAlert
              className="text-warning mt-0.5 size-4 shrink-0"
              aria-hidden
            />
            <div className="min-w-0 space-y-1">
              <p className="font-medium">
                {t('selections.descriptor.unavailableTitle')}
              </p>
              <p className="text-muted-foreground text-xs">
                {t('selections.descriptor.unavailableBody')}
              </p>
            </div>
          </div>
          <div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="min-h-11"
              disabled={descriptorQuery.isFetching}
              onClick={() => void descriptorQuery.refetch()}
            >
              <RefreshCw className="size-3.5" aria-hidden />
              {t('selections.retry')}
            </Button>
          </div>
        </div>
      ) : platformState === 'unsupported' ? (
        <StageErrorPanel
          info={{
            kind: 'platform-unsupported',
            requestId: null,
            code: null,
            message: null,
          }}
          testId="selections-platform-error"
        />
      ) : (
      <div className="grid gap-4 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <section aria-labelledby={listHeadingId} className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <h2 id={listHeadingId} className="text-sm font-semibold">
              {t('selections.listLabel')}
            </h2>
            <div className="flex items-center gap-1.5">
              <label
                htmlFor={filterId}
                className="text-muted-foreground text-xs"
              >
                {t('selections.filterLabel')}
              </label>
              <select
                id={filterId}
                className="bg-surface border-border focus-visible:outline-ring min-h-11 rounded-md border px-2 text-xs focus-visible:outline-2 focus-visible:outline-offset-2"
                value={filter}
                onChange={(event) =>
                  setFilter(event.target.value as SelectionFilter)
                }
              >
                <option value="pending">{t('selections.filterPending')}</option>
                <option value="all">{t('selections.filterAll')}</option>
              </select>
            </div>
          </div>

          <div
            data-testid="selections-list-panel"
            className="border-border bg-surface min-h-32 rounded-lg border p-3"
          >
            {listQuery.isPending ? (
              <div
                role="status"
                aria-busy="true"
                aria-live="polite"
                data-testid="selections-list-loading"
                className="space-y-2"
              >
                <p className="text-muted-foreground flex items-center gap-2 text-xs">
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                  {t('selections.loading')}
                </p>
                <Skeleton className="h-16 w-full" aria-hidden />
                <Skeleton className="h-16 w-full" aria-hidden />
              </div>
            ) : listError ? (
              <StageErrorPanel
                info={listError}
                testId="selections-list-error"
                onRetry={() => void listQuery.refetch()}
              />
            ) : items.length === 0 ? (
              <div data-testid="selections-empty">
                <EmptyState
                  icon={Inbox}
                  title={
                    filter === 'pending'
                      ? t('selections.emptyPendingTitle')
                      : t('selections.emptyAllTitle')
                  }
                  description={
                    filter === 'pending'
                      ? t('selections.emptyPendingBody')
                      : t('selections.emptyAllBody')
                  }
                />
              </div>
            ) : (
              <>
                <ul className="space-y-2" data-testid="selections-list">
                  {items.map((item) => (
                    <ListRow
                      key={item.id}
                      item={item}
                      selected={item.id === selectedId}
                      nowMs={nowMs}
                      onSelect={(id) => onSelect(id)}
                    />
                  ))}
                </ul>
                {listQuery.isFetchNextPageError ? (
                  <div className="mt-2">
                    <StageErrorPanel
                      info={classifyStageSelectionError(listQuery.error)}
                      testId="selections-load-more-error"
                      onRetry={() => void listQuery.fetchNextPage()}
                    />
                  </div>
                ) : null}
                {listQuery.hasNextPage ? (
                  <div className="mt-3 flex justify-center">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="min-h-11"
                      data-testid="selections-load-more"
                      disabled={listQuery.isFetchingNextPage}
                      onClick={() => void listQuery.fetchNextPage()}
                    >
                      {listQuery.isFetchingNextPage ? (
                        <Loader2
                          className="size-3.5 animate-spin"
                          aria-hidden
                        />
                      ) : null}
                      {listQuery.isFetchingNextPage
                        ? t('selections.loadingMore')
                        : t('selections.loadMore')}
                    </Button>
                  </div>
                ) : null}
              </>
            )}
          </div>
        </section>

        <section aria-labelledby={detailHeadingId} className="min-w-0 space-y-3">
          <h2 id={detailHeadingId} className="text-sm font-semibold">
            {t('selections.detailLabel')}
          </h2>
          {selectedId !== null && actionError ? (
            <StageErrorPanel
              info={actionError}
              testId="selections-action-error"
              onRetry={actionRetryable ? retryLastAttempt : undefined}
              panelRef={actionErrorPanelRef}
            />
          ) : null}
          {selectedId === null ? (
            <div
              data-testid="selection-detail-empty"
              className="border-border bg-surface text-muted-foreground flex min-h-32 items-center gap-2 rounded-lg border p-4 text-sm"
            >
              <ShieldAlert className="size-4 shrink-0" aria-hidden />
              {t('selections.selectPrompt')}
            </div>
          ) : selectedResult !== undefined ? (
            <div className="space-y-3">
              <ResultPanel
                result={selectedResult}
                evidenceId={selectedItem?.result_evidence_id ?? null}
                clientId={selectedItem?.client_id ?? null}
                panelRef={resultPanelRef}
                onViewEvidence={
                  selectedResult.kind === 'consumed'
                    ? () => {
                        const id =
                          selectedResult.evidenceId ??
                          selectedItem?.result_evidence_id ??
                          null
                        if (id) void viewEvidence(id)
                      }
                    : undefined
                }
                inspectPending={inspectPending}
                inspectError={inspectError}
              />
              {selectedItem !== null ? (
                <SelectionMetadata item={selectedItem} nowMs={nowMs} />
              ) : null}
            </div>
          ) : detailError ? (
            <div data-testid="selection-detail-error">
              <StageErrorPanel
                info={detailError}
                testId="selections-detail-error"
                onRetry={
                  detailError.kind === 'not-found'
                    ? undefined
                    : () => void detailQuery.refetch()
                }
                onBack={() => onSelect(null)}
              />
            </div>
          ) : activePreview !== undefined &&
            !(selectedItem !== null && isTerminalItemStatus(selectedItem.status)) ? (
            <div className="space-y-3">
              {activeExpired ? (
                <StatusStatePanel
                  kind="expired"
                  title={t('selections.state.expiredTitle')}
                  body={t('selections.state.expiredBody')}
                  reason={t('selections.state.expiredWithReason', {
                    reason: stageExpireReasonLabel('ttl_expired', t) ?? '',
                  })}
                  panelRef={statusPanelRef}
                  onRefresh={() => {
                    void detailQuery.refetch()
                    void refreshQueries(selectedId)
                  }}
                />
              ) : (
                <StageClaimPreview
                  preview={activePreview}
                  retention={selectedRetention}
                  onRetentionChange={(retention) => {
                    if (selectedId === null) return
                    setRetentions((current) => ({
                      ...current,
                      [selectedId]: normalizeRetentionForPreview(
                        activePreview,
                        retention,
                      ),
                    }))
                  }}
                  onRequestSave={requestSave}
                  onRequestDiscard={requestDiscard}
                  busy={busy}
                  sectionRef={previewSectionRef}
                />
              )}
            </div>
          ) : detailQuery.isPending ? (
            <div
              role="status"
              aria-busy="true"
              aria-live="polite"
              data-testid="selection-detail-loading"
              className="border-border bg-surface min-h-64 space-y-2 rounded-lg border p-4"
            >
              <p className="text-muted-foreground flex items-center gap-2 text-xs">
                <Loader2 className="size-4 animate-spin" aria-hidden />
                {t('selections.loadingDetail')}
              </p>
              <Skeleton className="h-5 w-2/3" aria-hidden />
              <Skeleton className="h-24 w-full" aria-hidden />
            </div>
          ) : selectedItem !== null ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={stageStatusVariant(
                    activeExpired ? 'expired' : selectedItem.status,
                  )}
                >
                  {stageStatusLabel(
                    activeExpired ? 'expired' : selectedItem.status,
                    t,
                  )}
                </Badge>
                <span className="text-muted-foreground text-xs">
                  {stageStatusHint(
                    selectedItem,
                    t,
                    activeExpired ? 'expired' : undefined,
                  )}
                </span>
              </div>
              <SelectionMetadata item={selectedItem} nowMs={nowMs} />
              {activeExpired ? (
                <StatusStatePanel
                  kind="expired"
                  title={t('selections.state.expiredTitle')}
                  body={t('selections.state.expiredBody')}
                  reason={t('selections.state.expiredWithReason', {
                    reason: stageExpireReasonLabel('ttl_expired', t) ?? '',
                  })}
                  panelRef={statusPanelRef}
                  onRefresh={() => void detailQuery.refetch()}
                />
              ) : selectedItem.status === 'staged' ? (
                <div className="border-border flex flex-wrap gap-2 border-t pt-3">
                  <Button
                    type="button"
                    className="min-h-11"
                    disabled={busy || activeExpired}
                    onClick={() => void runClaim(selectedItem.id)}
                    data-testid="stage-claim"
                  >
                    {pendingAction === 'claim' ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden />
                    ) : null}
                    {pendingAction === 'claim'
                      ? t('selections.claiming')
                      : t('selections.claimAndPreview')}
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    className="min-h-11"
                    disabled={busy}
                    onClick={requestDiscard}
                    data-testid="stage-discard"
                  >
                    {t('selections.discard')}
                  </Button>
                </div>
              ) : selectedItem.status === 'claimed' ? (
                <StatusStatePanel
                  kind="claimed"
                  title={t('selections.state.claimedTitle')}
                  body={t('selections.state.claimedBody')}
                  onDiscard={requestDiscard}
                  discardDisabled={busy}
                  onRefresh={() => void detailQuery.refetch()}
                  panelRef={statusPanelRef}
                />
              ) : selectedItem.status === 'consumed' ? (
                <div className="space-y-3">
                  <StatusStatePanel
                    kind="consumed"
                    title={t('selections.state.consumedTitle')}
                    body={t('selections.state.consumedBody')}
                    onRefresh={() => void detailQuery.refetch()}
                    panelRef={statusPanelRef}
                  />
                  <ResultPanel
                    result={{
                      kind: 'consumed',
                      evidenceId: selectedItem.result_evidence_id ?? null,
                      retention: 'excerpt',
                    }}
                    evidenceId={selectedItem.result_evidence_id ?? null}
                    clientId={selectedItem.client_id}
                    onViewEvidence={
                      selectedItem.result_evidence_id
                        ? () =>
                            void viewEvidence(
                              selectedItem.result_evidence_id as string,
                            )
                        : undefined
                    }
                    inspectPending={inspectPending}
                    inspectError={inspectError}
                  />
                </div>
              ) : (
                <StatusStatePanel
                  kind={
                    selectedItem.status === 'discarded'
                      ? 'discarded'
                      : selectedItem.status === 'revoked'
                        ? 'revoked'
                        : 'expired'
                  }
                  title={
                    selectedItem.status === 'discarded'
                      ? t('selections.state.discardedTitle')
                      : selectedItem.status === 'revoked'
                        ? t('selections.state.revokedTitle')
                        : t('selections.state.expiredTitle')
                  }
                  body={stageStatusHint(selectedItem, t)}
                  onRefresh={() => void detailQuery.refetch()}
                  panelRef={statusPanelRef}
                />
              )}
            </div>
          ) : (
            <div
              data-testid="selection-detail-unavailable"
              className="border-border bg-surface text-muted-foreground flex min-h-32 items-center gap-2 rounded-lg border p-4 text-sm"
            >
              <ShieldAlert className="size-4 shrink-0" aria-hidden />
              {t('selections.errors.notFound.body')}
            </div>
          )}
        </section>
      </div>
      )}

      <StageConfirmDialog
        request={confirm}
        pending={busy}
        onCancel={() => {
          if (!busy) setConfirm(null)
        }}
        onConfirm={confirmAction}
        onClosed={handleConfirmClosed}
      />

      {inspectedEvidence !== null ? (
        <EvidenceInspectorDialog
          link={{
            handle: inspectedEvidence.id,
            ordinal: 0,
            evidence: inspectedEvidence,
          }}
          allowMakeCard={false}
          onClose={() => setInspectedEvidence(null)}
        />
      ) : null}
    </div>
  )
}

export function StagedSelectionsPage() {
  const { receipt } = useSearch({ from: '/selections' })
  const navigate = useNavigate()
  const profileKey =
    useSyncExternalStore(subscribeActiveProfile, getActiveProfile, getActiveProfile) ??
    'default'
  const selectedId =
    typeof receipt === 'string' && receipt.trim().length > 0
      ? receipt.trim()
      : null

  const select = (id: string | null) => {
    void navigate({
      to: '/selections',
      search: (prev: Record<string, unknown>) => ({
        ...prev,
        receipt: id ?? undefined,
      }),
      replace: true,
    })
  }

  return (
    <StagedSelectionsView
      key={profileKey}
      selectedId={selectedId}
      onSelect={select}
    />
  )
}
