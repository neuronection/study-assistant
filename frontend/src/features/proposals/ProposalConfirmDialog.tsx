import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Modal,
  ModalContent,
  ModalDescription,
  ModalHeader,
  ModalTitle,
} from '@/components/ui/modal'
import type { StudyProposal } from '@/lib/api'

export type ProposalConfirmRequest = {
  action: 'approve' | 'reject'
  proposal: StudyProposal
}

export const PROPOSAL_DIALOG_CLASS =
  'proposal-dialog [&>button[aria-label]]:inline-flex [&>button[aria-label]]:min-h-11 [&>button[aria-label]]:min-w-11 [&>button[aria-label]]:items-center [&>button[aria-label]]:justify-center'

interface Props {
  request: ProposalConfirmRequest | null
  pending: boolean
  onCancel: () => void
  onConfirm: () => void
}

export function ProposalConfirmDialog({
  request,
  pending,
  onCancel,
  onConfirm,
}: Props) {
  const { t } = useTranslation()
  if (request === null) {
    return null
  }
  const { action, proposal } = request
  const approve = action === 'approve'
  const title = approve
    ? t('proposals.confirm.approveTitle')
    : t('proposals.confirm.rejectTitle')
  const course = proposal.course_title ?? proposal.course_id
  const noteTitle = proposal.preview.title?.trim() || t('proposals.kind.note')
  const description = approve
    ? proposal.kind === 'note'
      ? t('proposals.confirm.approveNoteBody', { title: noteTitle, course })
      : t('proposals.confirm.approveCardBody', { course })
    : t('proposals.confirm.rejectBody')
  const confirmLabel = approve
    ? pending
      ? t('proposals.confirm.approving')
      : t('proposals.approve')
    : pending
      ? t('proposals.confirm.rejecting')
      : t('proposals.reject')

  return (
    <Modal
      open
      onOpenChange={(open) => {
        if (!open && !pending) onCancel()
      }}
    >
      <ModalContent
        size="sm"
        closeLabel={t('common.close')}
        className={PROPOSAL_DIALOG_CLASS}
        data-testid="proposal-confirm-dialog"
        aria-busy={pending || undefined}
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
            disabled={pending}
            onClick={onCancel}
          >
            {t('common.cancel')}
          </Button>
          <Button
            type="button"
            variant={approve ? 'default' : 'destructive'}
            className="min-h-11"
            disabled={pending}
            onClick={onConfirm}
          >
            {pending ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : null}
            {confirmLabel}
          </Button>
        </div>
      </ModalContent>
    </Modal>
  )
}
