import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Modal,
  ModalContent,
  ModalDescription,
  ModalHeader,
  ModalTitle,
} from '@/components/ui/modal'
import type { McpBinding } from '@/lib/api'
import {
  bindingLabel,
  CONNECTED_CLIENTS_DIALOG_CLASS,
} from './connectedClients'

export type ConnectedClientConfirmRequest = {
  binding: McpBinding
  action: 'rotate' | 'revoke'
}

interface Props {
  pending: ConnectedClientConfirmRequest | null
  onCancel: () => void
  onConfirm: () => void
}

/** Product-owned rotate/revoke confirmation so the destructive actions use
 * 44px targets and the same modal close hit area as the other connected-client
 * dialogs. */
export function ConnectedClientConfirmDialog({ pending, onCancel, onConfirm }: Props) {
  const { t } = useTranslation()
  if (pending === null) {
    return null
  }
  const client = bindingLabel(pending.binding)
  const rotate = pending.action === 'rotate'
  const title = rotate
    ? t('settings.connectedClients.rotateConfirmTitle')
    : t('settings.connectedClients.revokeConfirmTitle')
  const description = rotate
    ? t('settings.connectedClients.rotateConfirmBody', { client })
    : t('settings.connectedClients.revokeConfirmBody', { client })
  const confirmLabel = rotate
    ? t('settings.connectedClients.rotateConfirmAction')
    : t('settings.connectedClients.revokeConfirmAction')

  return (
    <Modal open onOpenChange={(open) => !open && onCancel()}>
      <ModalContent
        size="sm"
        closeLabel={t('common.close')}
        className={CONNECTED_CLIENTS_DIALOG_CLASS}
        data-testid="connected-client-confirm-dialog"
      >
        <ModalHeader>
          <ModalTitle className="text-base">{title}</ModalTitle>
          <ModalDescription>{description}</ModalDescription>
        </ModalHeader>
        <div className="flex flex-col-reverse gap-2 px-6 pb-6 sm:flex-row sm:justify-end">
          <Button
            type="button"
            variant="outline"
            className="min-h-11"
            onClick={onCancel}
          >
            {t('common.cancel')}
          </Button>
          <Button
            type="button"
            variant={rotate ? 'default' : 'destructive'}
            className="min-h-11"
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </div>
      </ModalContent>
    </Modal>
  )
}
