import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import {
  Check,
  FileText,
  Inbox,
  Loader2,
  RefreshCw,
  ShieldAlert,
  StickyNote,
  TriangleAlert,
  X,
} from 'lucide-react'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { MarkdownSurface, type MarkdownComponents } from '@/components/ui/chat-markdown'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import { EvidenceChips } from '@/features/chat/selection/EvidenceInspector'
import {
  approveProposal,
  getActiveProfile,
  getProposal,
  listProposals,
  rejectProposal,
  type StudyProposal,
} from '@/lib/api'
import { formatDateTime } from '@/lib/format'
import { sanitizeFailClosedProposals } from '@/lib/evidenceCache'

import {
  ProposalConfirmDialog,
  type ProposalConfirmRequest,
} from './ProposalConfirmDialog'
import {
  cardKindLabel,
  classifyProposalError,
  clientKindText,
  createdViaLabel,
  isRetriableProposalError,
  proposalKindLabel,
  proposalStatusLabel,
  proposalStatusVariant,
  staleReasonLabel,
  type ProposalErrorInfo,
  type ProposalErrorKind,
} from './proposalUi'

type ProposalFilter = 'pending' | 'all'

const ERROR_KEY_BY_KIND: Record<ProposalErrorKind, string> = {
  offline: 'offline',
  network: 'network',
  'session-expired': 'sessionExpired',
  'wrong-profile': 'wrongProfile',
  forbidden: 'forbidden',
  'not-found': 'notFound',
  stale: 'stale',
  expired: 'expired',
  rejected: 'rejected',
  conflict: 'conflict',
  'store-unavailable': 'storeUnavailable',
  validation: 'validation',
  error: 'generic',
}

const SAFE_MARKDOWN_COMPONENTS: MarkdownComponents = {
  img: ({ alt }) =>
    alt ? <span className="text-muted-foreground">[{alt}]</span> : null,
  a: ({ children }) => (
    <span className="underline decoration-dotted underline-offset-2">
      {children}
    </span>
  ),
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

function ErrorPanel({
  info,
  onRetry,
  onBack,
  testId,
}: {
  info: ProposalErrorInfo
  onRetry?: () => void
  onBack?: () => void
  testId: string
}) {
  const { t } = useTranslation()
  const key = ERROR_KEY_BY_KIND[info.kind]
  const title = t(`proposals.errors.${key}.title`)
  const body = t(`proposals.errors.${key}.body`)
  const retryable = isRetriableProposalError(info.kind)
  return (
    <div
      role="alert"
      data-testid={`${testId}-${info.kind}`}
      className="border-border bg-surface flex flex-col gap-2 rounded-lg border p-3 text-sm"
    >
      <div className="flex items-start gap-2">
        <TriangleAlert className="text-warning mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="min-w-0 space-y-1">
          <p className="font-medium">{title}</p>
          <p className="text-muted-foreground text-xs">{body}</p>
          {info.requestId ? (
            <p className="text-muted-foreground text-xs">
              {t('proposals.errors.requestId')}:{' '}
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
            {t('proposals.retry')}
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
            {t('proposals.backToList')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function rowTitle(proposal: StudyProposal, t: TFunction): string {
  const title = proposal.preview.title?.trim()
  if (title) return title
  const front = proposal.preview.front_md
    ?.split('\n')
    .map((line) => line.replace(/^[#>*\s-]+/, '').trim())
    .find((line) => line.length > 0)
  if (front) return front
  return proposalKindLabel(proposal.kind, t)
}

function ProposalPreviewBlock({ proposal }: { proposal: StudyProposal }) {
  const { t } = useTranslation()
  const preview = proposal.preview
  const markdownLabels = { copy: t('common.copy'), code: t('proposals.code') }
  const tags = preview.tags ?? []

  if (proposal.kind === 'note') {
    return (
      <section
        aria-label={t('proposals.preview')}
        data-testid="proposal-preview-note"
        className="space-y-2"
      >
        <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
          <MetaRow label={t('proposals.noteTitle')}>
            {preview.title?.trim() || t('proposals.kind.note')}
          </MetaRow>
        </dl>
        {tags.length > 0 ? (
          <ul
            aria-label={t('proposals.tags')}
            className="flex flex-wrap gap-1"
          >
            {tags.map((tag) => (
              <li key={tag}>
                <Badge variant="secondary">
                  <span aria-hidden>#</span>
                  <bdi>{tag}</bdi>
                </Badge>
              </li>
            ))}
          </ul>
        ) : null}
        <div
          className="bg-subtle border-border max-h-[70vh] overflow-y-auto rounded-md border p-3"
          data-testid="proposal-note-body-scroll"
        >
          {preview.body_md?.trim() ? (
            <MarkdownSurface
              value={preview.body_md}
              mermaid={false}
              components={SAFE_MARKDOWN_COMPONENTS}
              labels={markdownLabels}
              className="text-sm"
            />
          ) : (
            <p className="text-muted-foreground text-xs">
              {t('proposals.emptyPreview')}
            </p>
          )}
        </div>
        {preview.body_truncated ? (
          <p className="text-warning text-xs">{t('proposals.previewTruncated')}</p>
        ) : null}
      </section>
    )
  }

  return (
    <section
      aria-label={t('proposals.preview')}
      data-testid="proposal-preview-card"
      className="space-y-2"
    >
      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        <MetaRow label={t('proposals.cardKind')}>
          {cardKindLabel(preview.card_kind ?? null, t)}
        </MetaRow>
      </dl>
      <div
        className="bg-subtle border-border max-h-[70vh] space-y-3 overflow-y-auto rounded-md border p-3"
        data-testid="proposal-card-scroll"
      >
        <div className="space-y-1">
          <h4 className="text-muted-foreground text-xs font-medium">
            {t('proposals.front')}
          </h4>
          {preview.front_md?.trim() ? (
            <MarkdownSurface
              value={preview.front_md}
              mermaid={false}
              components={SAFE_MARKDOWN_COMPONENTS}
              labels={markdownLabels}
              className="text-sm"
            />
          ) : (
            <p className="text-muted-foreground text-xs">
              {t('proposals.emptyPreview')}
            </p>
          )}
          {preview.front_truncated ? (
            <p className="text-warning text-xs">
              {t('proposals.previewTruncated')}
            </p>
          ) : null}
        </div>
        <div className="border-border space-y-1 border-t pt-2">
          <h4 className="text-muted-foreground text-xs font-medium">
            {t('proposals.back')}
          </h4>
          {preview.back_md?.trim() ? (
            <MarkdownSurface
              value={preview.back_md}
              mermaid={false}
              components={SAFE_MARKDOWN_COMPONENTS}
              labels={markdownLabels}
              className="text-sm"
            />
          ) : (
            <p className="text-muted-foreground text-xs">
              {t('proposals.emptyPreview')}
            </p>
          )}
          {preview.back_truncated ? (
            <p className="text-warning text-xs">
              {t('proposals.previewTruncated')}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  )
}

function ProposalDetail({
  proposal,
  selectedId,
  notice,
  actionError,
  actionPending,
  onSelect,
  onApprove,
  onReject,
}: {
  proposal: StudyProposal
  selectedId: string
  notice: { kind: 'approved' | 'rejected'; proposal: StudyProposal } | null
  actionError: ProposalErrorInfo | null
  actionPending: boolean
  onSelect: (id: string | null) => void
  onApprove: (proposal: StudyProposal) => void
  onReject: (proposal: StudyProposal) => void
}) {
  const { t } = useTranslation()
  const headingId = useId()
  const origin = `/proposals?proposal=${encodeURIComponent(selectedId)}`
  const course = proposal.course_title ?? proposal.course_id
  const node =
    proposal.node_id !== null && proposal.node_id !== undefined
      ? (proposal.node_title ?? proposal.node_id)
      : t('proposals.courseLevel')
  const pending = proposal.status === 'pending'
  const kindLabel = proposalKindLabel(proposal.kind, t)
  const title =
    proposal.preview.title?.trim() || rowTitle(proposal, t)
  const resultLink =
    proposal.status === 'approved' &&
    proposal.result_id !== null &&
    proposal.result_id !== undefined ? (
      proposal.result_kind === 'note' ? (
        <Link
          to="/note/$noteId"
          params={{ noteId: proposal.result_id }}
          search={{ from: origin }}
          className="text-primary inline-flex min-h-11 items-center gap-1 text-xs font-medium hover:underline"
          data-testid="proposal-result-link"
        >
          {t('proposals.result.openNote')}
        </Link>
      ) : proposal.result_kind === 'card' ? (
        <Link
          to="/review"
          className="text-primary inline-flex min-h-11 items-center gap-1 text-xs font-medium hover:underline"
          data-testid="proposal-result-link"
        >
          {t('proposals.result.openReview')}
        </Link>
      ) : null
    ) : null
  const evidenceLinks = proposal.evidence_links.map((link) => ({
    handle: link.handle,
    ordinal: link.ordinal,
    evidence: link.evidence,
  }))

  return (
    <section
      aria-labelledby={headingId}
      data-testid="proposal-detail"
      className="border-border bg-surface space-y-4 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <p className="text-muted-foreground text-[11px] font-semibold uppercase tracking-wide">
            {kindLabel}
          </p>
          <h2 id={headingId} className="text-base font-semibold break-words">
            <bdi>{title}</bdi>
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={proposalStatusVariant(proposal.status)}>
            {proposalStatusLabel(proposal.status, t)}
          </Badge>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="min-h-11"
            onClick={() => onSelect(null)}
          >
            {t('proposals.closeDetail')}
          </Button>
        </div>
      </div>

      {notice ? (
        <div
          role="status"
          data-testid="proposal-success"
          className="border-border bg-subtle flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm"
        >
          <Check className="text-success size-4 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1">
            {notice.kind === 'rejected'
              ? t('proposals.notices.rejected')
              : notice.proposal.kind === 'note'
                ? t('proposals.notices.approvedNote')
                : t('proposals.notices.approvedCard')}
          </span>
          {notice.kind === 'approved' && resultLink ? resultLink : null}
        </div>
      ) : null}

      {actionError ? (
        <ErrorPanel
          info={actionError}
          testId="proposal-action-error"
        />
      ) : null}

      <p className="text-muted-foreground text-xs">
        {proposal.status === 'pending'
          ? t('proposals.hints.pending', {
              expires: formatDateTime(proposal.expires_at),
            })
          : proposal.status === 'approved'
            ? t('proposals.hints.approved')
            : proposal.status === 'rejected'
              ? t('proposals.hints.rejected')
              : proposal.status === 'expired'
                ? t('proposals.hints.expired')
                : t('proposals.hints.stale')}
        {proposal.stale_reason ? (
          <>
            {' '}
            {t('proposals.reasonLabel')}:{' '}
            {staleReasonLabel(proposal.stale_reason, t)}
          </>
        ) : null}
      </p>

      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        <MetaRow label={t('proposals.origin.client')}>
          {proposal.client_id}
        </MetaRow>
        <MetaRow label={t('proposals.origin.clientKind')}>
          {clientKindText(proposal.client_kind, t)}
        </MetaRow>
        <MetaRow label={t('proposals.origin.createdVia')}>
          {createdViaLabel(proposal.created_via, t)}
        </MetaRow>
        <MetaRow label={t('proposals.origin.course')}>{course}</MetaRow>
        <MetaRow label={t('proposals.origin.node')}>{node}</MetaRow>
        <MetaRow label={t('proposals.origin.created')}>
          <time dateTime={proposal.created_at}>
            {formatDateTime(proposal.created_at)}
          </time>
        </MetaRow>
        <MetaRow label={t('proposals.origin.expires')}>
          <time dateTime={proposal.expires_at}>
            {formatDateTime(proposal.expires_at)}
          </time>
        </MetaRow>
        {proposal.decided_at ? (
          <MetaRow label={t('proposals.origin.decided')}>
            <time dateTime={proposal.decided_at}>
              {formatDateTime(proposal.decided_at)}
            </time>
          </MetaRow>
        ) : null}
      </dl>

      <ProposalPreviewBlock proposal={proposal} />

      <section aria-labelledby={`${headingId}-evidence`} className="space-y-1">
        <h3 id={`${headingId}-evidence`} className="text-sm font-medium">
          {t('proposals.evidenceTitle')}
        </h3>
        {evidenceLinks.length > 0 ? (
          <EvidenceChips
            links={evidenceLinks}
            allowMakeCard={false}
            ariaLabel={t('proposals.evidenceLabel')}
            testId="proposal-evidence"
          />
        ) : (
          <p className="text-muted-foreground text-xs">
            {t('proposals.evidenceEmpty')}
          </p>
        )}
      </section>

      {pending ? (
        <div className="border-border flex flex-wrap gap-2 border-t pt-3">
          <Button
            type="button"
            className="min-h-11"
            disabled={actionPending}
            onClick={() => onApprove(proposal)}
            data-testid="proposal-approve"
          >
            <Check className="size-3.5" aria-hidden />
            {t('proposals.approve')}
          </Button>
          <Button
            type="button"
            variant="outline"
            className="min-h-11"
            disabled={actionPending}
            onClick={() => onReject(proposal)}
            data-testid="proposal-reject"
          >
            <X className="size-3.5" aria-hidden />
            {t('proposals.reject')}
          </Button>
        </div>
      ) : null}
      {resultLink && proposal.status === 'approved' && notice === null ? (
        <div className="border-border flex flex-wrap gap-2 border-t pt-3">
          {resultLink}
        </div>
      ) : null}
    </section>
  )
}

export function ProposalsView({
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
  const [filter, setFilter] = useState<ProposalFilter>('pending')
  const [confirm, setConfirm] = useState<ProposalConfirmRequest | null>(null)
  const [notice, setNotice] = useState<{
    kind: 'approved' | 'rejected'
    proposal: StudyProposal
  } | null>(null)
  const [actionError, setActionError] = useState<ProposalErrorInfo | null>(null)
  const profileKey = getActiveProfile() ?? 'default'

  const listKey = ['study-proposals', profileKey, filter] as const
  const listQuery = useInfiniteQuery({
    queryKey: listKey,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => {
      const data = await listProposals(
        {
          ...(filter === 'pending' ? { status: 'pending' as const } : {}),
          limit: 50,
          ...(pageParam !== undefined ? { cursor: pageParam } : {}),
        },
        { signal },
      )
      return sanitizeFailClosedProposals(queryClient, data)
    },
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    retry: false,
  })

  const detailKey =
    selectedId === null ? null : (['study-proposal', profileKey, selectedId] as const)
  const detailQuery = useQuery({
    queryKey: detailKey ?? ['study-proposal', profileKey, 'none'],
    queryFn: async ({ signal }) =>
      sanitizeFailClosedProposals(
        queryClient,
        await getProposal(selectedId as string, { signal }),
      ),
    enabled: selectedId !== null,
    retry: false,
  })

  useEffect(() => {
    setNotice(null)
    setActionError(null)
    setConfirm(null)
  }, [selectedId])

  const applyResult = (updated: StudyProposal, kind: 'approved' | 'rejected') => {
    const sanitized = sanitizeFailClosedProposals(queryClient, updated)
    queryClient.setQueryData(
      ['study-proposal', profileKey, sanitized.id],
      sanitized,
    )
    setConfirm(null)
    setActionError(null)
    setNotice({ kind, proposal: sanitized })
    void queryClient.invalidateQueries({ queryKey: ['study-proposals'] })
    void queryClient.invalidateQueries({ queryKey: ['notifications'] })
  }

  const applyError = async (
    error: unknown,
    proposalId: string,
  ) => {
    setConfirm(null)
    setNotice(null)
    setActionError(classifyProposalError(error))
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['study-proposals'] }),
      queryClient.invalidateQueries({
        queryKey: ['study-proposal', profileKey, proposalId],
      }),
      queryClient.invalidateQueries({ queryKey: ['notifications'] }),
    ])
  }

  const approve = useMutation({
    mutationFn: (proposalId: string) => approveProposal(proposalId),
    onSuccess: (updated) => applyResult(updated, 'approved'),
    onError: (error, proposalId) => applyError(error, proposalId),
  })
  const reject = useMutation({
    mutationFn: (proposalId: string) => rejectProposal(proposalId),
    onSuccess: (updated) => applyResult(updated, 'rejected'),
    onError: (error, proposalId) => applyError(error, proposalId),
  })
  const actionPending = approve.isPending || reject.isPending

  const openConfirm = (
    action: 'approve' | 'reject',
    proposal: StudyProposal,
  ) => {
    setActionError(null)
    setNotice(null)
    setConfirm({ action, proposal })
  }

  const confirmAction = () => {
    if (confirm === null || actionPending) return
    if (confirm.action === 'approve') {
      approve.mutate(confirm.proposal.id)
    } else {
      reject.mutate(confirm.proposal.id)
    }
  }

  const listError = listQuery.isError
    ? classifyProposalError(listQuery.error)
    : null
  const detailError =
    selectedId !== null && detailQuery.isError
      ? classifyProposalError(detailQuery.error)
      : null
  const proposals = listQuery.data?.pages.flatMap((page) => page.items) ?? []
  const selectedProposal =
    selectedId !== null && detailQuery.data?.id === selectedId
      ? detailQuery.data
      : null

  return (
    <div
      className="mx-auto w-full max-w-6xl space-y-4 p-4 sm:p-6"
      data-testid="proposals-page"
    >
      <header className="space-y-1">
        <h1 className="text-xl font-semibold">{t('proposals.title')}</h1>
        <p className="text-muted-foreground text-sm">{t('proposals.subtitle')}</p>
      </header>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <section
          aria-labelledby={listHeadingId}
          className="min-w-0 space-y-3"
        >
          <div className="flex flex-wrap items-end justify-between gap-2">
            <h2 id={listHeadingId} className="text-sm font-semibold">
              {t('proposals.listLabel')}
            </h2>
            <div className="flex items-center gap-1.5">
              <label htmlFor={filterId} className="text-muted-foreground text-xs">
                {t('proposals.filterLabel')}
              </label>
              <select
                id={filterId}
                className="bg-surface border-border focus-visible:outline-ring min-h-11 rounded-md border px-2 text-xs focus-visible:outline-2 focus-visible:outline-offset-2"
                value={filter}
                onChange={(event) =>
                  setFilter(event.target.value as ProposalFilter)
                }
              >
                <option value="pending">{t('proposals.filterPending')}</option>
                <option value="all">{t('proposals.filterAll')}</option>
              </select>
            </div>
          </div>

          <div
            data-testid="proposals-list-panel"
            className="border-border bg-surface min-h-32 rounded-lg border p-3"
          >
            {listQuery.isPending ? (
              <div
                role="status"
                aria-busy="true"
                aria-live="polite"
                data-testid="proposals-list-loading"
                className="space-y-2"
              >
                <p className="text-muted-foreground flex items-center gap-2 text-xs">
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                  {t('proposals.loading')}
                </p>
                <Skeleton className="h-16 w-full" aria-hidden />
                <Skeleton className="h-16 w-full" aria-hidden />
              </div>
            ) : listError ? (
              <ErrorPanel
                info={listError}
                testId="proposals-list-error"
                onRetry={() => void listQuery.refetch()}
              />
            ) : proposals.length === 0 ? (
              <div data-testid="proposals-empty">
                <EmptyState
                  icon={Inbox}
                  title={
                    filter === 'pending'
                      ? t('proposals.emptyPendingTitle')
                      : t('proposals.emptyAllTitle')
                  }
                  description={
                    filter === 'pending'
                      ? t('proposals.emptyPendingBody')
                      : t('proposals.emptyAllBody')
                  }
                />
              </div>
            ) : (
              <>
                <ul className="space-y-2" data-testid="proposals-list">
                  {proposals.map((proposal) => {
                    const selected = proposal.id === selectedId
                    const Icon = proposal.kind === 'note' ? StickyNote : FileText
                    return (
                      <li key={proposal.id}>
                        <button
                          type="button"
                          data-testid={`proposal-row-${proposal.id}`}
                          aria-current={selected ? 'true' : undefined}
                          onClick={() => onSelect(proposal.id)}
                          className={`border-border bg-surface hover:bg-subtle focus-visible:outline-ring flex min-h-20 w-full flex-col gap-1 rounded-lg border p-3 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 ${
                            selected ? 'border-primary' : ''
                          }`}
                        >
                          <span className="flex w-full items-center gap-2">
                            <Icon
                              className="text-primary size-4 shrink-0"
                              aria-hidden
                            />
                            <span className="min-w-0 flex-1 truncate font-medium">
                              {rowTitle(proposal, t)}
                            </span>
                            <Badge variant={proposalStatusVariant(proposal.status)}>
                              {proposalStatusLabel(proposal.status, t)}
                            </Badge>
                          </span>
                          <span className="text-muted-foreground flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                            <span>{proposalKindLabel(proposal.kind, t)}</span>
                            <span aria-hidden>·</span>
                            <span className="min-w-0 truncate">
                              {proposal.course_title ?? proposal.course_id}
                            </span>
                            <span aria-hidden>·</span>
                            <time dateTime={proposal.created_at}>
                              {formatDateTime(proposal.created_at)}
                            </time>
                          </span>
                        </button>
                      </li>
                    )
                  })}
                </ul>
                {listQuery.isFetchNextPageError ? (
                  <div className="mt-2">
                    <ErrorPanel
                      info={classifyProposalError(listQuery.error)}
                      testId="proposals-load-more-error"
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
                      data-testid="proposals-load-more"
                      disabled={listQuery.isFetchingNextPage}
                      onClick={() => void listQuery.fetchNextPage()}
                    >
                      {listQuery.isFetchingNextPage ? (
                        <Loader2 className="size-3.5 animate-spin" aria-hidden />
                      ) : null}
                      {listQuery.isFetchingNextPage
                        ? t('proposals.loadingMore')
                        : t('proposals.loadMore')}
                    </Button>
                  </div>
                ) : null}
              </>
            )}
          </div>
        </section>

        <section
          aria-labelledby={detailHeadingId}
          className="min-w-0 space-y-3"
        >
          <h2 id={detailHeadingId} className="text-sm font-semibold">
            {t('proposals.detailLabel')}
          </h2>
          {selectedId === null ? (
            <div
              data-testid="proposal-detail-empty"
              className="border-border bg-surface text-muted-foreground flex min-h-32 items-center gap-2 rounded-lg border p-4 text-sm"
            >
              <ShieldAlert className="size-4 shrink-0" aria-hidden />
              {t('proposals.selectPrompt')}
            </div>
          ) : detailError ? (
            <div data-testid="proposal-detail-error">
              <ErrorPanel
                info={detailError}
                testId="proposals-detail-error"
                onRetry={
                  detailError.kind === 'not-found'
                    ? undefined
                    : () => void detailQuery.refetch()
                }
                onBack={() => onSelect(null)}
              />
            </div>
          ) : detailQuery.isPending || selectedProposal === null ? (
            <div
              role="status"
              aria-busy="true"
              aria-live="polite"
              data-testid="proposal-detail-loading"
              className="border-border bg-surface min-h-64 space-y-2 rounded-lg border p-4"
            >
              <p className="text-muted-foreground flex items-center gap-2 text-xs">
                <Loader2 className="size-4 animate-spin" aria-hidden />
                {t('proposals.loadingDetail')}
              </p>
              <Skeleton className="h-5 w-2/3" aria-hidden />
              <Skeleton className="h-24 w-full" aria-hidden />
            </div>
          ) : (
            <ProposalDetail
              proposal={selectedProposal}
              selectedId={selectedId}
              notice={notice}
              actionError={actionError}
              actionPending={actionPending}
              onSelect={onSelect}
              onApprove={(proposal) => openConfirm('approve', proposal)}
              onReject={(proposal) => openConfirm('reject', proposal)}
            />
          )}
        </section>
      </div>

      <ProposalConfirmDialog
        request={confirm}
        pending={actionPending}
        onCancel={() => setConfirm(null)}
        onConfirm={confirmAction}
      />
    </div>
  )
}

export function ProposalsPage() {
  const { proposal } = useSearch({ from: '/proposals' })
  const navigate = useNavigate()
  const selectedId =
    typeof proposal === 'string' && proposal.trim().length > 0
      ? proposal.trim()
      : null

  const select = (id: string | null) => {
    void navigate({
      to: '/proposals',
      search: (prev: Record<string, unknown>) => ({
        ...prev,
        proposal: id ?? undefined,
      }),
      replace: true,
    })
  }

  return <ProposalsView selectedId={selectedId} onSelect={select} />
}
