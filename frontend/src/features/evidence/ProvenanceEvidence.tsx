import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { Skeleton } from '@/components/ui/skeleton'
import { EvidenceChips } from '@/features/chat/selection/EvidenceInspector'
import {
  ApiError,
  getCardEvidence,
  getNoteEvidence,
  type EvidenceLinkOut,
} from '@/lib/api'

function isHidden404(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 404 ||
      error.code === 'note_not_found' ||
      error.code === 'card_not_found' ||
      error.code === 'evidence_not_found')
  )
}

function ProvenanceBody({
  links,
  isLoading,
  isError,
  error,
  onRetry,
  testId,
}: {
  links: EvidenceLinkOut[] | undefined
  isLoading: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  testId: string
}) {
  const { t } = useTranslation()
  if (isLoading) {
    return (
      <div
        className="mt-1 flex items-center gap-1"
        role="status"
        data-testid={`${testId}-loading`}
      >
        <span className="sr-only">{t('chat.evidence.provenanceLoading')}</span>
        <Skeleton className="h-5 w-20 rounded-full" />
        <Skeleton className="h-5 w-14 rounded-full" />
      </div>
    )
  }
  if (isError) {
    if (isHidden404(error)) {
      return null
    }
    if (links === undefined) {
      return (
        <div
          className="text-muted-foreground mt-1 flex flex-wrap items-center gap-1 text-[11px]"
          data-testid={testId}
        >
          <span>{t('chat.evidence.provenanceUnavailable')}</span>
          <button
            type="button"
            className="underline decoration-dotted underline-offset-2"
            onClick={onRetry}
          >
            {t('chat.evidence.retry')}
          </button>
        </div>
      )
    }
  }
  const list = links ?? []
  if (list.length === 0) {
    return null
  }
  return (
    <EvidenceChips
      links={list}
      allowMakeCard={false}
      ariaLabel={t('chat.evidence.provenanceLabel')}
      testId={testId}
    />
  )
}

export function NoteEvidenceChips({ noteId }: { noteId: string }) {
  const query = useQuery({
    queryKey: ['note-evidence', noteId],
    queryFn: ({ signal }) => getNoteEvidence(noteId, { signal }),
    retry: false,
  })
  return (
    <ProvenanceBody
      links={query.data?.links}
      isLoading={query.isLoading}
      isError={query.isError}
      error={query.error}
      onRetry={() => void query.refetch()}
      testId="note-evidence"
    />
  )
}

export function CardEvidenceChips({ cardId }: { cardId: string }) {
  const query = useQuery({
    queryKey: ['card-evidence', cardId],
    queryFn: ({ signal }) => getCardEvidence(cardId, { signal }),
    retry: false,
  })
  return (
    <ProvenanceBody
      links={query.data?.links}
      isLoading={query.isLoading}
      isError={query.isError}
      error={query.error}
      onRetry={() => void query.refetch()}
      testId="card-evidence"
    />
  )
}
