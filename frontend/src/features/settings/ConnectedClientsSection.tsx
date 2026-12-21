import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Ban,
  Loader2,
  PlugZap,
  Plus,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import {
  getActiveProfile,
  getMcpServerDescriptor,
  listMcpClientAudit,
  listMcpClients,
  pairMcpClient,
  revokeMcpClient,
  rotateMcpClient,
  type McpAuditEntry,
  type McpBinding,
  type McpPairRequest,
  type McpServerDescriptor,
} from '@/lib/api'
import { getCurrentUser } from '@/lib/auth-session'
import { formatDateTime } from '@/lib/format'
import {
  ConnectedClientConfirmDialog,
  type ConnectedClientConfirmRequest,
} from './ConnectedClientConfirmDialog'
import {
  ConnectedClientSecretDialog,
  type ConnectedClientSecret,
} from './ConnectedClientSecretDialog'
import { ConnectClientDialog } from './ConnectClientDialog'
import { ConnectedClientsErrorPanel } from './ConnectedClientsErrorPanel'
import {
  auditToolLabel,
  bindingLabel,
  bindingStatusKind,
  classifyConnectedClientsError,
  clientKindLabel,
  isRetriableConnectedClientsError,
  scopeLabel,
  type ConnectedClientsErrorInfo,
} from './connectedClients'

function statusPresentation(
  status: McpBinding['status'],
  t: TFunction,
): { label: string; variant: 'success' | 'warning' | 'danger' | 'outline' } {
  switch (bindingStatusKind(status)) {
    case 'active':
      return { label: t('settings.connectedClients.statusActive'), variant: 'success' }
    case 'expired':
      return { label: t('settings.connectedClients.statusExpired'), variant: 'warning' }
    case 'revoked':
      return { label: t('settings.connectedClients.statusRevoked'), variant: 'danger' }
    case 'stale':
      return { label: t('settings.connectedClients.statusStale'), variant: 'warning' }
    default:
      return {
        label: t('settings.connectedClients.statusUnknown', { status }),
        variant: 'outline',
      }
  }
}

function LimitValue({
  ids,
  allLabel,
}: {
  ids: string[] | null
  allLabel: string
}) {
  const { t } = useTranslation()
  if (ids === null) {
    return <span className="text-muted-foreground">{allLabel}</span>
  }
  if (ids.length === 0) {
    return <span className="text-muted-foreground">{t('settings.connectedClients.noneAllowed')}</span>
  }
  const shown = ids.slice(0, 3)
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <code dir="ltr" className="font-mono text-xs break-all">
        <bdi>{shown.join(', ')}</bdi>
      </code>
      {ids.length > 3 ? (
        <span className="text-muted-foreground text-xs">
          {t('settings.connectedClients.limitMore', { count: ids.length - 3 })}
        </span>
      ) : null}
    </span>
  )
}

function MetaRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-1 gap-y-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </div>
  )
}

function BindingRow({
  binding,
  busy,
  blocked,
  onRotate,
  onRevoke,
}: {
  binding: McpBinding
  busy: 'rotate' | 'revoke' | null
  blocked: boolean
  onRotate: (binding: McpBinding) => void
  onRevoke: (binding: McpBinding) => void
}) {
  const { t } = useTranslation()
  const label = bindingLabel(binding)
  const status = statusPresentation(binding.status, t)
  const canRotate = binding.status !== 'revoked' && binding.status !== 'stale'
  const canRevoke = binding.status !== 'revoked'
  const actionsDisabled = blocked

  return (
    <article
      data-testid={`connected-client-${binding.id}`}
      className="border-border bg-surface space-y-2 rounded-md border p-3"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="min-w-0 text-sm font-medium break-words">
              <bdi>{label}</bdi>
            </h3>
            <Badge
              variant={status.variant}
              data-testid={`connected-client-status-${binding.id}`}
            >
              {status.label}
            </Badge>
            {binding.legacy_local_only ? ( // # gate-allow: legacy
              <Badge variant="warning">
                {t('settings.connectedClients.localOnlyBadge')}
              </Badge>
            ) : null}
          </div>
          <p className="text-muted-foreground flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
            <span>{clientKindLabel(binding.client_kind, t)}</span>
            <span aria-hidden>·</span>
            <span>
              {t('settings.connectedClients.clientId')}:{' '}
              <code dir="ltr" className="font-mono">
                <bdi>{binding.client_id}</bdi>
              </code>
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            disabled={actionsDisabled || !canRotate}
            aria-label={t('settings.connectedClients.rotateAria', { client: label })}
            onClick={() => onRotate(binding)}
          >
            {busy === 'rotate' ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <RefreshCw className="size-3.5" aria-hidden />
            )}
            {t('settings.connectedClients.rotate')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            disabled={actionsDisabled || !canRevoke}
            aria-label={t('settings.connectedClients.revokeAria', { client: label })}
            onClick={() => onRevoke(binding)}
          >
            {busy === 'revoke' ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <Ban className="size-3.5" aria-hidden />
            )}
            {t('settings.connectedClients.revoke')}
          </Button>
        </div>
      </div>

      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        <MetaRow label={t('settings.connectedClients.profile')}>
          <code dir="ltr" className="font-mono break-all">
            <bdi>{binding.profile_id}</bdi>
          </code>
        </MetaRow>
        <MetaRow label={t('settings.connectedClients.pairScopes')}>
          <span className="inline-flex flex-wrap gap-1">
            {binding.scopes.length === 0 ? (
              <span className="text-muted-foreground">—</span>
            ) : (
              binding.scopes.map((scope) => (
                <Badge key={scope} variant="secondary">
                  <bdi>{scopeLabel(scope, t)}</bdi>
                </Badge>
              ))
            )}
          </span>
        </MetaRow>
        <MetaRow label={t('settings.connectedClients.allowedCourses')}>
          <LimitValue
            ids={binding.allowed_course_ids}
            allLabel={t('settings.connectedClients.allCourses')}
          />
        </MetaRow>
        <MetaRow label={t('settings.connectedClients.allowedNodes')}>
          <LimitValue
            ids={binding.allowed_node_ids}
            allLabel={t('settings.connectedClients.allNodes')}
          />
        </MetaRow>
        <MetaRow label={t('settings.connectedClients.expires')}>
          <time dateTime={binding.expires_at}>
            <bdi>{formatDateTime(binding.expires_at)}</bdi>
          </time>
        </MetaRow>
        <MetaRow label={t('settings.connectedClients.lastUsed')}>
          {binding.last_used_at ? (
            <time dateTime={binding.last_used_at}>
              <bdi>{formatDateTime(binding.last_used_at)}</bdi>
            </time>
          ) : (
            <span className="text-muted-foreground">
              {t('settings.connectedClients.neverUsed')}
            </span>
          )}
        </MetaRow>
      </dl>

      {binding.status === 'expired' || binding.status === 'revoked' || binding.status === 'stale' ? (
        <p className="text-muted-foreground flex items-start gap-1.5 text-xs">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          <span>
            {binding.status === 'expired'
              ? t('settings.connectedClients.expiredHint')
              : binding.status === 'revoked'
                ? t('settings.connectedClients.revokedHint', {
                    reason: binding.revoked_reason || t('settings.connectedClients.revokedDefaultReason'),
                  })
                : t('settings.connectedClients.staleHint')}
          </span>
        </p>
      ) : null}
    </article>
  )
}

function AuditTable({
  rows,
  bindings,
}: {
  rows: McpAuditEntry[]
  bindings: McpBinding[]
}) {
  const { t } = useTranslation()
  const labelFor = (bindingId: string | null): string => {
    if (bindingId === null) {
      return t('settings.connectedClients.auditNoBinding')
    }
    const binding = bindings.find((item) => item.id === bindingId)
    return binding
      ? bindingLabel(binding)
      : t('settings.connectedClients.auditUnknownClient')
  }
  const outcome = (raw: string): { label: string; variant: 'success' | 'danger' | 'warning' | 'outline' } => {
    if (raw === 'ok') {
      return { label: t('settings.connectedClients.outcomeOk'), variant: 'success' }
    }
    if (raw === 'denied') {
      return { label: t('settings.connectedClients.outcomeDenied'), variant: 'danger' }
    }
    if (raw === 'error') {
      return { label: t('settings.connectedClients.outcomeError'), variant: 'warning' }
    }
    return { label: raw, variant: 'outline' }
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-start text-xs">
        <caption className="sr-only">
          {t('settings.connectedClients.auditTableLabel')}
        </caption>
        <thead>
          <tr className="border-border border-b">
            <th scope="col" className="py-1.5 pe-2 text-start font-medium">
              {t('settings.connectedClients.auditTool')}
            </th>
            <th scope="col" className="py-1.5 pe-2 text-start font-medium">
              {t('settings.connectedClients.auditClient')}
            </th>
            <th scope="col" className="py-1.5 pe-2 text-start font-medium">
              {t('settings.connectedClients.auditOutcome')}
            </th>
            <th scope="col" className="py-1.5 text-start font-medium">
              {t('settings.connectedClients.auditTime')}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const out = outcome(row.outcome)
            return (
              <tr key={row.id} className="border-border border-b last:border-b-0">
                <td className="py-1.5 pe-2">
                  <code dir="ltr" className="font-mono">
                    <bdi>{auditToolLabel(row.tool, t)}</bdi>
                  </code>
                </td>
                <td className="py-1.5 pe-2">
                  <bdi>{labelFor(row.binding_id)}</bdi>
                </td>
                <td className="py-1.5 pe-2">
                  <Badge variant={out.variant}>
                    <bdi>{out.label}</bdi>
                  </Badge>
                </td>
                <td className="py-1.5">
                  <time dateTime={row.created_at}>
                    <bdi>{formatDateTime(row.created_at)}</bdi>
                  </time>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** Settings → Tools → Connected clients (plan 258 T3.3s / tools.mcp-server).
 * User-scoped local pairing/bindings surface over `/api/v1/me/mcp-clients*`;
 * there is no separate config page and the browser never calls the loopback
 * `exchange` route. Remote MCP stays disabled. */
export function ConnectedClientsSection() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const userId = getCurrentUser()?.id ?? 'anonymous'
  const activeProfileId = getActiveProfile() ?? 'no-profile'
  // User/profile-scoped keys prevent a shared QueryClient from rendering the
  // previous account's client metadata while the next account refetches.
  const bindingsQueryKey = ['mcp-clients', userId, activeProfileId] as const
  const auditQueryKey = ['mcp-client-audit', userId, activeProfileId] as const

  const bindingsQuery = useQuery({
    queryKey: bindingsQueryKey,
    queryFn: listMcpClients,
    retry: false,
  })
  const descriptorQuery = useQuery({
    queryKey: ['mcp-server-descriptor'],
    queryFn: getMcpServerDescriptor,
    retry: false,
  })
  const auditQuery = useQuery({
    queryKey: auditQueryKey,
    queryFn: () => listMcpClientAudit(undefined, 50),
    enabled: bindingsQuery.isSuccess,
    retry: false,
  })

  useEffect(() => {
    return () => {
      // Drop this account/profile's cached metadata on unmount (logout or
      // settings navigation) so it is never retained for another session.
      queryClient.removeQueries({
        queryKey: ['mcp-clients', userId, activeProfileId],
        exact: true,
      })
      queryClient.removeQueries({
        queryKey: ['mcp-client-audit', userId, activeProfileId],
        exact: true,
      })
    }
  }, [queryClient, userId, activeProfileId])

  const [pairOpen, setPairOpen] = useState(false)
  const [pairPending, setPairPending] = useState(false)
  const [pairError, setPairError] = useState<ConnectedClientsErrorInfo | null>(null)
  const [secret, setSecret] = useState<ConnectedClientSecret | null>(null)
  const [actionError, setActionError] = useState<ConnectedClientsErrorInfo | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState<{ id: string; kind: 'rotate' | 'revoke' } | null>(null)
  const [confirmRequest, setConfirmRequest] =
    useState<ConnectedClientConfirmRequest | null>(null)

  const bindings = bindingsQuery.data ?? []
  const descriptor: McpServerDescriptor | null = descriptorQuery.data ?? null
  const remoteCopy = descriptor
    ? descriptor.remote_enabled
      ? t('settings.connectedClients.remoteUnavailable')
      : t('settings.connectedClients.remoteOff')
    : descriptorQuery.isError
      ? t('settings.connectedClients.remoteUnknown')
      : t('settings.connectedClients.remoteChecking')
  const descriptorStatus = descriptor
    ? 'ready'
    : descriptorQuery.isError
      ? 'error'
      : 'loading'
  const listError = bindingsQuery.isError
    ? classifyConnectedClientsError(bindingsQuery.error)
    : null
  const auditError = auditQuery.isError
    ? classifyConnectedClientsError(auditQuery.error)
    : null
  const auditRows = auditQuery.data ?? []
  const refreshing = bindingsQuery.isFetching || auditQuery.isFetching

  const refresh = async () => {
    setActionError(null)
    await Promise.all([
      bindingsQuery.refetch(),
      auditQuery.refetch(),
      descriptorQuery.refetch(),
    ])
  }

  const openPairDialog = () => {
    setPairError(null)
    setActionError(null)
    setNotice(null)
    setPairOpen(true)
  }

  const submitPair = async (request: McpPairRequest) => {
    setPairPending(true)
    setPairError(null)
    try {
      const result = await pairMcpClient(request)
      await queryClient.invalidateQueries({ queryKey: auditQueryKey })
      setPairOpen(false)
      setPairError(null)
      setNotice(null)
      setSecret({
        kind: 'pair',
        code: result.code,
        clientId: result.client_id,
        clientLabel: request.client_label?.trim() || result.client_id,
        clientKind: result.client_kind,
        scopes: result.scopes,
        expiresAt: result.expires_at,
      })
    } catch (error) {
      setPairError(classifyConnectedClientsError(error))
    } finally {
      setPairPending(false)
    }
  }

  const rotateClient = async (binding: McpBinding) => {
    const client = bindingLabel(binding)
    setActionError(null)
    setNotice(null)
    setBusy({ id: binding.id, kind: 'rotate' })
    try {
      const result = await rotateMcpClient(binding.id)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: bindingsQueryKey }),
        queryClient.invalidateQueries({ queryKey: auditQueryKey }),
      ])
      setNotice(t('settings.connectedClients.rotatedNotice', { client }))
      setSecret({
        kind: 'rotate',
        token: result.token,
        clientId: result.client_id,
        clientLabel: client,
        scopes: result.scopes,
        expiresAt: result.expires_at,
      })
    } catch (error) {
      setActionError(classifyConnectedClientsError(error))
    } finally {
      setBusy(null)
    }
  }

  const revokeClient = async (binding: McpBinding) => {
    const client = bindingLabel(binding)
    setActionError(null)
    setNotice(null)
    setBusy({ id: binding.id, kind: 'revoke' })
    try {
      await revokeMcpClient(binding.id)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: bindingsQueryKey }),
        queryClient.invalidateQueries({ queryKey: auditQueryKey }),
      ])
      setNotice(t('settings.connectedClients.revokedNotice', { client }))
    } catch (error) {
      setActionError(classifyConnectedClientsError(error))
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-4" data-testid="connected-clients-section">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <CardTitle className="flex items-center gap-2 text-sm">
                <PlugZap className="size-4 shrink-0" aria-hidden />
                {t('settings.connectedClients.title')}
              </CardTitle>
              <CardDescription>
                {t('settings.connectedClients.description')}
              </CardDescription>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="min-h-11"
                onClick={() => void refresh()}
                disabled={refreshing}
                aria-label={t('settings.connectedClients.refreshAria')}
              >
                <RefreshCw
                  className={`size-3.5 ${refreshing ? 'animate-spin' : ''}`}
                  aria-hidden
                />
                {t('settings.connectedClients.refresh')}
              </Button>
              <Button
                type="button"
                size="sm"
                className="min-h-11"
                onClick={openPairDialog}
              >
                <Plus className="size-3.5" aria-hidden />
                {t('settings.connectedClients.connect')}
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-muted-foreground text-xs">
            {t('settings.connectedClients.disclosure')}
          </p>
          <div
            data-testid="connected-clients-remote-notice"
            className="border-border bg-subtle flex items-start gap-2 rounded-md border p-2 text-xs"
          >
            <ShieldAlert className="text-warning mt-0.5 size-4 shrink-0" aria-hidden />
            <p>{remoteCopy}</p>
          </div>

          {actionError ? (
            <ConnectedClientsErrorPanel info={actionError} context="action" />
          ) : null}
          {notice ? (
            <p role="status" className="text-muted-foreground text-xs">
              {notice}
            </p>
          ) : null}

          <section aria-label={t('settings.connectedClients.clientListLabel')}>
            {bindingsQuery.isPending ? (
              <div
                role="status"
                data-testid="connected-clients-loading"
                className="min-h-28 space-y-2"
              >
                <p className="text-muted-foreground flex items-center gap-2 text-xs">
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                  {t('settings.connectedClients.loading')}
                </p>
                <Skeleton className="h-16 w-full" aria-hidden />
                <Skeleton className="h-16 w-full" aria-hidden />
              </div>
            ) : listError ? (
              <ConnectedClientsErrorPanel
                info={listError}
                context="load"
                onRetry={
                  isRetriableConnectedClientsError(listError.kind)
                    ? () => void bindingsQuery.refetch()
                    : undefined
                }
              />
            ) : bindings.length === 0 ? (
              <div data-testid="connected-clients-empty">
                <EmptyState
                  icon={PlugZap}
                  title={t('settings.connectedClients.emptyTitle')}
                  description={t('settings.connectedClients.emptyBody')}
                  action={
                    <Button
                      type="button"
                      size="sm"
                      className="min-h-11"
                      onClick={openPairDialog}
                    >
                      <Plus className="size-3.5" aria-hidden />
                      {t('settings.connectedClients.connect')}
                    </Button>
                  }
                />
              </div>
            ) : (
              <ul className="space-y-2" data-testid="connected-clients-list">
                {bindings.map((binding) => (
                  <li key={binding.id}>
                    <BindingRow
                      binding={binding}
                      busy={busy?.id === binding.id ? busy.kind : null}
                      blocked={busy !== null}
                      onRotate={(item) =>
                        setConfirmRequest({ binding: item, action: 'rotate' })
                      }
                      onRevoke={(item) =>
                        setConfirmRequest({ binding: item, action: 'revoke' })
                      }
                    />
                  </li>
                ))}
              </ul>
            )}
          </section>
        </CardContent>
      </Card>

      {bindingsQuery.isSuccess ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">
              {t('settings.connectedClients.auditTitle')}
            </CardTitle>
            <CardDescription>
              {t('settings.connectedClients.auditHint')}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {auditQuery.isPending ? (
              <p
                className="text-muted-foreground flex items-center gap-2 text-xs"
                role="status"
              >
                <Loader2 className="size-4 animate-spin" aria-hidden />
                {t('settings.connectedClients.auditLoading')}
              </p>
            ) : auditError ? (
              <ConnectedClientsErrorPanel
                info={auditError}
                context="audit"
                onRetry={
                  isRetriableConnectedClientsError(auditError.kind)
                    ? () => void auditQuery.refetch()
                    : undefined
                }
              />
            ) : auditRows.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                {t('settings.connectedClients.auditEmpty')}
              </p>
            ) : (
              <AuditTable rows={auditRows} bindings={bindings} />
            )}
          </CardContent>
        </Card>
      ) : null}

      {pairOpen ? (
        <ConnectClientDialog
          pending={pairPending}
          error={pairError}
          descriptor={descriptor}
          descriptorStatus={descriptorStatus}
          onClose={() => {
            setPairOpen(false)
            setPairError(null)
          }}
          onSubmit={(request) => void submitPair(request)}
        />
      ) : null}
      <ConnectedClientConfirmDialog
        pending={confirmRequest}
        onCancel={() => setConfirmRequest(null)}
        onConfirm={() => {
          const request = confirmRequest
          setConfirmRequest(null)
          if (request === null) return
          if (request.action === 'rotate') {
            void rotateClient(request.binding)
          } else {
            void revokeClient(request.binding)
          }
        }}
      />
      <ConnectedClientSecretDialog
        secret={secret}
        exchangePath={descriptor?.exchange_path ?? null}
        onClose={() => setSecret(null)}
      />
    </div>
  )
}
