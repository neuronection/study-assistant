import { AlertTriangle } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import type {
  ConnectedClientsErrorInfo,
  ConnectedClientsErrorKind,
} from './connectedClients'

export type ConnectedClientsErrorContext = 'load' | 'action' | 'audit' | 'pair'

interface Props {
  info: ConnectedClientsErrorInfo
  context: ConnectedClientsErrorContext
  onRetry?: () => void
}

/** One honest error panel per failed query/action with the request id the
 * server reported. No raw response detail beyond the safe API message is
 * rendered; the caller never passes secrets in. */
export function ConnectedClientsErrorPanel({ info, context, onRetry }: Props) {
  const { t } = useTranslation()
  const copy: Record<
    ConnectedClientsErrorKind,
    { title: string; body: string }
  > = {
    offline: {
      title: t('settings.connectedClients.errors.offlineTitle'),
      body: t('settings.connectedClients.errors.offlineBody'),
    },
    network: {
      title: t('settings.connectedClients.errors.networkTitle'),
      body: t('settings.connectedClients.errors.networkBody'),
    },
    'session-expired': {
      title: t('settings.connectedClients.errors.sessionExpiredTitle'),
      body: t('settings.connectedClients.errors.sessionExpiredBody'),
    },
    'wrong-profile': {
      title: t('settings.connectedClients.errors.wrongProfileTitle'),
      body: t('settings.connectedClients.errors.wrongProfileBody'),
    },
    'admin-disabled': {
      title: t('settings.connectedClients.errors.adminDisabledTitle'),
      body: t('settings.connectedClients.errors.adminDisabledBody'),
    },
    forbidden: {
      title: t('settings.connectedClients.errors.forbiddenTitle'),
      body: t('settings.connectedClients.errors.forbiddenBody'),
    },
    unsupported: {
      title: t('settings.connectedClients.errors.unsupportedTitle'),
      body: t('settings.connectedClients.errors.unsupportedBody'),
    },
    'store-unavailable': {
      title: t('settings.connectedClients.errors.storeUnavailableTitle'),
      body: t('settings.connectedClients.errors.storeUnavailableBody'),
    },
    validation: {
      title: t('settings.connectedClients.errors.validationTitle'),
      body: t('settings.connectedClients.errors.validationBody'),
    },
    error: {
      title:
        context === 'load'
          ? t('settings.connectedClients.loadErrorTitle')
          : context === 'action'
            ? t('settings.connectedClients.actionErrorTitle')
            : context === 'audit'
              ? t('settings.connectedClients.auditErrorTitle')
              : t('settings.connectedClients.pairErrorTitle'),
      body: t('settings.connectedClients.errors.genericBody'),
    },
  }
  const selected = copy[info.kind]
  return (
    <div
      role="alert"
      data-testid={`connected-clients-error-${info.kind}`}
      data-context={context}
      className="border-border bg-subtle flex items-start gap-2 rounded-md border p-3"
    >
      <AlertTriangle className="text-danger mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 space-y-1.5">
        <p className="text-sm font-medium">{selected.title}</p>
        <p className="text-muted-foreground text-xs">{selected.body}</p>
        {info.requestId ? (
          <p className="text-muted-foreground flex flex-wrap items-center gap-1 text-xs">
            <span>{t('settings.connectedClients.requestId')}:</span>
            <code
              dir="ltr"
              data-testid="connected-clients-request-id"
              className="font-mono break-all"
            >
              {info.requestId}
            </code>
          </p>
        ) : null}
        {onRetry ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="min-h-11"
            onClick={onRetry}
          >
            {t('settings.connectedClients.retry')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}
