import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { Skeleton } from '@/components/ui/skeleton'
import { EvidenceChips } from '@/features/chat/selection/EvidenceInspector'
import {
  ApiError,
  getCardEvidence,
  getNoteEvidence,
  type EvidenceLinkOut,
} from '@/lib/api'
import { sanitizeFailClosedEvidenceLinks } from '@/lib/evidenceCache'

function isHidden404(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.code === 'note_not_found' ||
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
  const list = links ?? []
  if (isError && isHidden404(error)) {
    return null
  }
  return (
    <>
      {isError ? (
        <div
          role="alert"
          className="text-muted-foreground mt-1 flex flex-wrap items-center gap-1 text-[11px]"
          data-testid={`${testId}-unavailable`}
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
      ) : null}
      <EvidenceChips
        links={list}
        allowMakeCard={false}
        ariaLabel={t('chat.evidence.provenanceLabel')}
        testId={testId}
      />
    </>
  )
}

export function NoteEvidenceChips({ noteId }: { noteId: string }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['note-evidence', noteId],
    queryFn: async ({ signal }) =>
      sanitizeFailClosedEvidenceLinks(
        queryClient,
        await getNoteEvidence(noteId, { signal }),
      ),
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
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['card-evidence', cardId],
    queryFn: async ({ signal }) =>
      sanitizeFailClosedEvidenceLinks(
        queryClient,
        await getCardEvidence(cardId, { signal }),
      ),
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
