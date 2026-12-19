import { AlertTriangle, Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Modal,
  ModalContent,
  ModalDescription,
  ModalHeader,
  ModalTitle,
} from '@/components/ui/modal'
import { formatDateTime } from '@/lib/format'
import { CONNECTED_CLIENTS_DIALOG_CLASS } from './connectedClients'

export type ConnectedClientSecret =
  | {
      kind: 'pair'
      code: string
      clientId: string
      clientLabel: string
      clientKind: string
      scopes: string[]
      expiresAt: string
    }
  | {
      kind: 'rotate'
      token: string
      clientId: string
      clientLabel: string
      scopes: string[]
      expiresAt: string
    }

interface Props {
  secret: ConnectedClientSecret | null
  exchangePath: string | null
  onClose: () => void
}

/** One-time reveal of a pairing code or rotated binding token. The value
 * lives only in this dialog's props/state and is dropped from React state on
 * close; it is never written to URLs, storage, logs or the clipboard unless
 * the user presses Copy. */
export function ConnectedClientSecretDialog({ secret, exchangePath, onClose }: Props) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    setCopied(false)
  }, [secret])

  if (secret === null) {
    return null
  }

  const value = secret.kind === 'pair' ? secret.code : secret.token
  const expiresLabel = formatDateTime(secret.expiresAt)
  const title =
    secret.kind === 'pair'
      ? t('settings.connectedClients.pairCodeTitle')
      : t('settings.connectedClients.rotateTokenTitle')
  const description =
    secret.kind === 'pair'
      ? t('settings.connectedClients.pairCodeDescription', {
          client: secret.clientLabel,
          expires: expiresLabel,
        })
      : t('settings.connectedClients.rotateTokenDescription', {
          client: secret.clientLabel,
          expires: expiresLabel,
        })
  const copyLabel =
    secret.kind === 'pair'
      ? t('settings.connectedClients.copyCode')
      : t('settings.connectedClients.copyToken')

  const copy = async () => {
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
        return
      }
      await navigator.clipboard.writeText(value)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <ModalContent
        size="md"
        closeLabel={t('common.close')}
        className={CONNECTED_CLIENTS_DIALOG_CLASS}
        data-testid="connected-client-secret-dialog"
      >
        <ModalHeader>
          <ModalTitle className="text-base">{title}</ModalTitle>
          <ModalDescription>{description}</ModalDescription>
        </ModalHeader>
        <div className="space-y-4 px-6 pb-6">
          <div className="bg-subtle border-border rounded-md border p-3">
            <code
              dir="ltr"
              data-testid="connected-client-secret-value"
              className="block font-mono text-sm break-all select-all"
            >
              {value}
            </code>
          </div>
          <p className="text-warning flex items-start gap-2 text-xs" role="alert">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{t('settings.connectedClients.oneTimeWarning')}</span>
          </p>
          {secret.kind === 'pair' ? (
            <p className="text-muted-foreground text-xs">
              {t('settings.connectedClients.exchangeGuidance', {
                path: exchangePath ?? '/api/v1/me/mcp-clients/exchange',
              })}
            </p>
          ) : null}
          <p className="text-muted-foreground text-xs">
            {t('settings.connectedClients.oneTimeExpires', { when: expiresLabel })}
          </p>
          <div className="flex flex-wrap justify-end gap-2">
            <span className="sr-only" role="status" aria-live="polite">
              {copied ? t('settings.connectedClients.copied') : null}
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="min-h-11"
              onClick={() => void copy()}
            >
              {copied ? (
                <Check className="size-3.5" aria-hidden />
              ) : (
                <Copy className="size-3.5" aria-hidden />
              )}
              {copied ? t('settings.connectedClients.copied') : copyLabel}
            </Button>
            <Button
              type="button"
              size="sm"
              className="min-h-11"
              onClick={onClose}
            >
              {t('settings.connectedClients.done')}
            </Button>
          </div>
        </div>
      </ModalContent>
    </Modal>
  )
}
