import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { getSourceSlice, getSourceSummary } from '@/lib/api'
import {
  buildSourceMapping,
  stripLeadingBom,
} from '@/lib/sourceOffsets'

import { CodeSourceView } from './CodeSourceView'
import { SourceSelectionSurface } from './SourceSelectionSurface'
import {
  SOURCE_SLICE_MAX_BYTES,
  classifySourceError,
  sourceRefusalKey,
  sourceSummaryState,
  sourceUnitForView,
} from './sourceState'

export function SourceView({
  materialId,
  materialTitle,
  courseId = null,
  nodeId = null,
  noteId = null,
  onQuoteSelection,
  quotePending = false,
}: {
  materialId: string
  materialTitle?: string
  courseId?: string | null
  nodeId?: string | null
  noteId?: string | null
  onQuoteSelection?: (text: string) => boolean | Promise<boolean>
  quotePending?: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const textRef = useRef<HTMLElement | null>(null)
  const summaryQuery = useQuery({
    queryKey: ['source-summary', materialId],
    queryFn: ({ signal }) => getSourceSummary(materialId, {}, { signal }),
    retry: false,
  })
  const summary = summaryQuery.data
  const summaryState = summary !== undefined ? sourceSummaryState(summary) : null
  const unit =
    summary !== undefined && summaryState?.kind === 'ready'
      ? sourceUnitForView(summary)
      : null
  const codeReady =
    summary !== undefined &&
    summaryState?.kind === 'ready' &&
    summary.format_id === 'code' &&
    unit !== null
  const textQuery = useQuery({
    queryKey: [
      'source-text',
      materialId,
      summary?.revision_id ?? '',
      unit?.unit_key ?? '',
    ],
    queryFn: async ({ signal }) => {
      if (summary === undefined || unit === null) {
        return ''
      }
      const pieces: string[] = []
      let start = 0
      for (let page = 0; page < 64; page += 1) {
        const slice = await getSourceSlice(
          materialId,
          unit.unit_key,
          { start, count: SOURCE_SLICE_MAX_BYTES },
          { signal },
        )
        pieces.push(slice.text)
        if (slice.eof || slice.end_byte <= start) {
          break
        }
        start = slice.end_byte
      }
      return pieces.join('')
    },
    enabled: codeReady,
    retry: false,
  })
  const canonicalText = useMemo(
    () => stripLeadingBom(textQuery.data ?? ''),
    [textQuery.data],
  )
  const mapping = useMemo(
    () => buildSourceMapping(canonicalText),
    [canonicalText],
  )
  const reloadSource = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['source-summary', materialId] })
    void queryClient.invalidateQueries({ queryKey: ['source-text', materialId] })
  }, [materialId, queryClient])

  if (summaryQuery.isLoading) {
    return (
      <p
        className="text-muted-foreground text-sm"
        role="status"
        data-testid="source-state-loading"
      >
        {t('source.loading')}
      </p>
    )
  }
  if (summaryQuery.isError) {
    const errorState = classifySourceError(summaryQuery.error)
    if (errorState.kind === 'notFound') {
      return (
        <div role="alert" data-testid="source-state-not-found">
          <p className="text-muted-foreground text-sm">{t('source.notFound')}</p>
        </div>
      )
    }
    if (errorState.kind === 'disabled') {
      return (
        <div role="alert" data-testid="source-state-disabled">
          <p className="text-muted-foreground text-sm">{t('source.disabled')}</p>
        </div>
      )
    }
    const messageKey =
      errorState.kind === 'offline'
        ? 'source.offline'
        : errorState.kind === 'busy'
          ? 'source.busy'
          : 'source.error'
    return (
      <div role="alert" data-testid="source-state-error">
        <p className="text-muted-foreground text-sm">{t(messageKey)}</p>
        {errorState.retryable ? (
          <Button
            size="sm"
            variant="outline"
            className="mt-2"
            onClick={() => void summaryQuery.refetch()}
          >
            {t('source.retry')}
          </Button>
        ) : null}
      </div>
    )
  }
  if (summary === undefined || summaryState === null) {
    return (
      <p className="text-muted-foreground text-sm" role="status">
        {t('source.loading')}
      </p>
    )
  }
  if (summaryState.kind === 'pending') {
    return (
      <div role="status" data-testid="source-state-pending">
        <p className="text-muted-foreground text-sm">{t('source.pending')}</p>
        <Button
          size="sm"
          variant="outline"
          className="mt-2"
          onClick={() => void summaryQuery.refetch()}
        >
          {t('source.retry')}
        </Button>
      </div>
    )
  }
  if (summaryState.kind === 'refused') {
    return (
      <div
        role="alert"
        className="bg-warning/10 border-warning/40 rounded-md border p-3"
        data-testid="source-state-refused"
      >
        <p className="text-sm font-medium">{t('source.refusedTitle')}</p>
        <p className="text-muted-foreground mt-1 text-xs">
          {t(sourceRefusalKey(summaryState.refusalCode))}
        </p>
      </div>
    )
  }
  if (summaryState.kind === 'unsupported') {
    return (
      <p
        className="text-muted-foreground text-sm"
        role="alert"
        data-testid="source-state-unsupported"
      >
        {t('source.unsupportedFormat')}
      </p>
    )
  }
  if (summary.format_id === 'notebook') {
    return (
      <p
        className="text-muted-foreground text-sm"
        role="status"
        data-testid="source-state-notebook"
      >
        {t('source.notebookUnavailable')}
      </p>
    )
  }
  if (unit === null) {
    return (
      <p
        className="text-muted-foreground text-sm"
        role="status"
        data-testid="source-state-empty"
      >
        {t('source.empty')}
      </p>
    )
  }
  if (textQuery.isLoading) {
    return (
      <p
        className="text-muted-foreground text-sm"
        role="status"
        data-testid="source-state-loading-slices"
      >
        {t('source.loadingSlices')}
      </p>
    )
  }
  if (textQuery.isError) {
    const errorState = classifySourceError(textQuery.error)
    if (errorState.kind === 'notFound') {
      return (
        <div role="alert" data-testid="source-state-not-found">
          <p className="text-muted-foreground text-sm">{t('source.notFound')}</p>
        </div>
      )
    }
    if (errorState.kind === 'disabled') {
      return (
        <div role="alert" data-testid="source-state-disabled">
          <p className="text-muted-foreground text-sm">{t('source.disabled')}</p>
        </div>
      )
    }
    const messageKey =
      errorState.kind === 'offline'
        ? 'source.offline'
        : errorState.kind === 'busy'
          ? 'source.busy'
          : 'source.error'
    return (
      <div role="alert" data-testid="source-state-error">
        <p className="text-muted-foreground text-sm">{t(messageKey)}</p>
        {errorState.retryable ? (
          <Button
            size="sm"
            variant="outline"
            className="mt-2"
            onClick={() => void textQuery.refetch()}
          >
            {t('source.retry')}
          </Button>
        ) : null}
      </div>
    )
  }
  const formatLabel = t('source.formats.code')
  const title = materialTitle ?? materialId
  const viewer = <CodeSourceView text={canonicalText} textRef={textRef} />
  if (!summary.capabilities.selection) {
    return (
      <div
        role="region"
        aria-label={t('source.regionLabel')}
        className="focus-visible:outline-ring rounded-md focus-visible:outline-2 focus-visible:outline-offset-2"
        tabIndex={0}
      >
        {viewer}
      </div>
    )
  }
  return (
    <SourceSelectionSurface
      materialId={materialId}
      materialTitle={title}
      courseId={courseId}
      nodeId={nodeId}
      noteId={noteId}
      revisionId={summary.revision_id}
      revisionKey={summary.revision_key}
      unitKey={unit.unit_key}
      mapping={mapping}
      formatLabel={formatLabel}
      textRef={textRef}
      onQuoteSelection={onQuoteSelection}
      quotePending={quotePending}
      onReloadSource={reloadSource}
    >
      {viewer}
    </SourceSelectionSurface>
  )
}

export default SourceView
