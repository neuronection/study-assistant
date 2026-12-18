import { useQuery } from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import type { SourceSummaryOut, SourceUnitSummaryOut } from '@/lib/api'
import { buildSourceMapping } from '@/lib/sourceOffsets'

import { CodeSourceView } from './CodeSourceView'
import { SourceSelectionSurface } from './SourceSelectionSurface'
import {
  classifySourceError,
  fetchSourceUnitText,
} from './sourceState'
import { useSelectionStore } from '@/features/library/selectionActions'

function cellTypeKey(unit: SourceUnitSummaryOut): string {
  const raw = (unit.unit_kind ?? unit.kind).replace(/^notebook_/, '')
  if (raw === 'code' || raw === 'markdown' || raw === 'raw') {
    return `source.notebook.cellTypes.${raw}`
  }
  return 'source.notebook.cellTypes.other'
}

export const NOTEBOOK_CELL_FETCH_CONCURRENCY = 4

function NotebookCell({
  materialId,
  materialTitle,
  courseId,
  nodeId,
  noteId,
  summary,
  unit,
  loadEnabled,
  onLoadSettled,
  onRetry,
  onQuoteSelection,
  quotePending,
  onReloadSource,
}: {
  materialId: string
  materialTitle: string
  courseId: string | null
  nodeId: string | null
  noteId: string | null
  summary: SourceSummaryOut
  unit: SourceUnitSummaryOut
  loadEnabled: boolean
  onLoadSettled: (unitKey: string) => void
  onRetry: (unitKey: string) => boolean
  onQuoteSelection?: (text: string) => boolean | Promise<boolean>
  quotePending: boolean
  onReloadSource?: () => void
}) {
  const { t } = useTranslation()
  const headingId = useId()
  const textRef = useRef<HTMLElement | null>(null)
  const retryPendingRef = useRef(false)
  const emptyCell = unit.bytes === 0
  const textQuery = useQuery({
    queryKey: [
      'source-text',
      materialId,
      summary.revision_id,
      unit.unit_key,
    ],
    queryFn: ({ signal }) =>
      fetchSourceUnitText(materialId, summary, unit, { signal }),
    enabled: !emptyCell && loadEnabled,
    retry: false,
  })
  useEffect(() => {
    if (emptyCell || !loadEnabled || textQuery.isFetching) {
      return
    }
    if (textQuery.isSuccess || textQuery.isError) {
      onLoadSettled(unit.unit_key)
    }
  }, [
    emptyCell,
    loadEnabled,
    onLoadSettled,
    textQuery.isError,
    textQuery.isFetching,
    textQuery.isSuccess,
    unit.unit_key,
  ])

  useEffect(() => {
    if (emptyCell || !loadEnabled || !retryPendingRef.current) {
      return
    }
    retryPendingRef.current = false
    void textQuery.refetch()
  }, [emptyCell, loadEnabled, textQuery])

  const retryCell = () => {
    if (onRetry(unit.unit_key)) {
      void textQuery.refetch()
      return
    }
    // Queued behind the concurrency cap: refetch only once a slot promotes
    // this cell to active (loadEnabled becomes true).
    retryPendingRef.current = true
  }
  const text = textQuery.data ?? ''
  const mapping = useMemo(() => buildSourceMapping(text), [text])
  const typeLabel = t(cellTypeKey(unit))
  const regionLabel = t('source.notebook.cellRegionLabel', {
    unitKey: unit.unit_key,
  })
  const formatLabel = t('source.notebook.cellFormat', {
    unitKey: unit.unit_key,
  })

  let body: ReactNode
  if (emptyCell) {
    body = (
      <p
        className="text-muted-foreground text-xs"
        data-testid={`notebook-cell-empty-${unit.unit_key}`}
      >
        {t('source.notebook.emptyCell')}
      </p>
    )
  } else if (textQuery.data === undefined && !textQuery.isError) {
    body = (
      <p
        className="text-muted-foreground text-sm"
        role="status"
        data-testid={`notebook-cell-loading-${unit.unit_key}`}
      >
        {t('source.loadingSlices')}
      </p>
    )
  } else if (textQuery.isError) {
    const errorState = classifySourceError(textQuery.error)
    const messageKey =
      errorState.kind === 'notFound'
        ? 'source.notFound'
        : errorState.kind === 'disabled'
          ? 'source.disabled'
          : errorState.kind === 'offline'
            ? 'source.offline'
            : errorState.kind === 'busy'
              ? 'source.busy'
              : errorState.code === 'invalid_source_range'
                ? 'source.invalidRange'
                : 'source.error'
    body = (
      <div
        role="alert"
        data-testid={`notebook-cell-error-${unit.unit_key}`}
        className="space-y-2"
      >
        <p className="text-muted-foreground text-sm">{t(messageKey)}</p>
        {errorState.retryable ? (
          <Button
            size="sm"
            variant="outline"
            onClick={retryCell}
          >
            {t('source.retry')}
          </Button>
        ) : null}
      </div>
    )
  } else if (!summary.capabilities.selection) {
    body = (
      <div
        role="region"
        aria-label={regionLabel}
        tabIndex={0}
        className="focus-visible:outline-ring rounded-md focus-visible:outline-2 focus-visible:outline-offset-2"
      >
        <CodeSourceView text={text} textRef={textRef} />
      </div>
    )
  } else {
    body = (
      <SourceSelectionSurface
        materialId={materialId}
        materialTitle={materialTitle}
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
        onReloadSource={onReloadSource}
        regionLabel={regionLabel}
        keyboardButtonLabel={t('source.notebook.selectCellKeyboard', {
          unitKey: unit.unit_key,
        })}
      >
        <CodeSourceView text={text} textRef={textRef} />
      </SourceSelectionSurface>
    )
  }

  return (
    <section
      aria-labelledby={headingId}
      data-testid={`notebook-cell-${unit.unit_key}`}
      data-notebook-cell-key={unit.unit_key}
      className="border-border bg-surface space-y-2 rounded-md border p-3"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <h3 id={headingId} className="font-medium">
          {t('source.notebook.cellHeading', {
            unitKey: unit.unit_key,
            cellType: typeLabel,
          })}
        </h3>
        <span
          data-testid={`notebook-cell-type-${unit.unit_key}`}
          className="bg-subtle text-muted-foreground rounded-full px-2 py-0.5 text-[11px]"
        >
          {typeLabel}
        </span>
      </div>
      {body}
    </section>
  )
}

export function NotebookSourceView({
  materialId,
  materialTitle,
  courseId = null,
  nodeId = null,
  noteId = null,
  summary,
  onQuoteSelection,
  quotePending = false,
  onReloadSource,
}: {
  materialId: string
  materialTitle?: string
  courseId?: string | null
  nodeId?: string | null
  noteId?: string | null
  summary: SourceSummaryOut
  onQuoteSelection?: (text: string) => boolean | Promise<boolean>
  quotePending?: boolean
  onReloadSource?: () => void
}) {
  const { t } = useTranslation()
  const title = materialTitle ?? materialId
  const [announcement, setAnnouncement] = useState('')
  const [crossCellNotice, setCrossCellNotice] = useState(false)
  const [activeCells, setActiveCells] = useState<Set<string>>(() => new Set())
  const activeCellsRef = useRef<Set<string>>(new Set())
  const cellQueueRef = useRef<string[]>([])
  const activeSelection = useSelectionStore((state) => state.active)
  const units = useMemo(
    () => [...summary.units].sort((a, b) => a.ordinal - b.ordinal),
    [summary.units],
  )

  useEffect(() => {
    const loadable = units
      .filter((unit) => unit.bytes > 0)
      .map((unit) => unit.unit_key)
    const initial = loadable.slice(0, NOTEBOOK_CELL_FETCH_CONCURRENCY)
    cellQueueRef.current = loadable.slice(NOTEBOOK_CELL_FETCH_CONCURRENCY)
    activeCellsRef.current = new Set(initial)
    setActiveCells(new Set(initial))
  }, [summary.revision_id, units])

  const handleCellSettled = useCallback((unitKey: string) => {
    if (!activeCellsRef.current.has(unitKey)) {
      return
    }
    activeCellsRef.current.delete(unitKey)
    const next = cellQueueRef.current.shift()
    if (next !== undefined) {
      activeCellsRef.current.add(next)
    }
    setActiveCells(new Set(activeCellsRef.current))
  }, [])

  const handleCellRetry = useCallback((unitKey: string): boolean => {
    if (activeCellsRef.current.has(unitKey)) {
      return true
    }
    if (activeCellsRef.current.size >= NOTEBOOK_CELL_FETCH_CONCURRENCY) {
      cellQueueRef.current = [
        unitKey,
        ...cellQueueRef.current.filter((key) => key !== unitKey),
      ]
      return false
    }
    cellQueueRef.current = cellQueueRef.current.filter((key) => key !== unitKey)
    activeCellsRef.current.add(unitKey)
    setActiveCells(new Set(activeCellsRef.current))
    return true
  }, [])

  useEffect(() => {
    setAnnouncement(t('source.notebook.outputsHidden'))
  }, [summary.revision_id, t])

  useEffect(() => {
    if (
      activeSelection !== null &&
      activeSelection.source.materialId === materialId &&
      activeSelection.source.source?.unitKey.startsWith('cell-') === true
    ) {
      setAnnouncement(
        t('source.notebook.cellSelectedAnnouncement', {
          unitKey: activeSelection.source.source.unitKey,
          bytes: activeSelection.byteLength,
        }),
      )
    }
  }, [activeSelection, materialId, t])

  useEffect(() => {
    const cellKeyFor = (node: Node | null): string | null => {
      if (node === null) {
        return null
      }
      const element =
        node.nodeType === Node.ELEMENT_NODE
          ? (node as Element)
          : node.parentElement
      const section = element?.closest('[data-notebook-cell-key]')
      return section?.getAttribute('data-notebook-cell-key') ?? null
    }
    const checkSelection = () => {
      const selection = window.getSelection()
      if (
        selection === null ||
        selection.isCollapsed ||
        selection.rangeCount === 0
      ) {
        setCrossCellNotice(false)
        return
      }
      const range = selection.getRangeAt(0)
      const startKey = cellKeyFor(range.startContainer)
      const endKey = cellKeyFor(range.endContainer)
      if (startKey !== null && endKey !== null && startKey !== endKey) {
        setCrossCellNotice(true)
        useSelectionStore.getState().clearActive()
        return
      }
      setCrossCellNotice(false)
    }
    document.addEventListener('selectionchange', checkSelection)
    document.addEventListener('mouseup', checkSelection)
    document.addEventListener('keyup', checkSelection)
    return () => {
      document.removeEventListener('selectionchange', checkSelection)
      document.removeEventListener('mouseup', checkSelection)
      document.removeEventListener('keyup', checkSelection)
    }
  }, [])

  useEffect(() => {
    setCrossCellNotice(false)
  }, [summary.revision_id])

  return (
    <div className="space-y-3" data-testid="notebook-source-view">
      <div
        className="bg-subtle border-border rounded-md border p-3 text-sm"
        data-testid="outputs-hidden-disclosure"
      >
        {t('source.notebook.outputsHidden')}
      </div>
      <div
        className="sr-only"
        role="status"
        aria-live="polite"
        data-testid="notebook-live-region"
      >
        {announcement}
      </div>
      {crossCellNotice ? (
        <p
          role="alert"
          className="border-warning/40 bg-warning/10 text-warning rounded-md border p-2 text-xs"
          data-testid="notebook-cross-cell-notice"
        >
          {t('source.notebook.crossCellNotice')}
        </p>
      ) : null}
      {units.length === 0 ? (
        <p
          className="text-muted-foreground text-sm"
          role="status"
          data-testid="notebook-empty"
        >
          {t('source.notebook.emptyNotebook')}
        </p>
      ) : (
        <div className="space-y-3" role="list" aria-label={t('source.notebook.cellsLabel')}>
          {units.map((unit) => (
            <div role="listitem" key={unit.unit_key}>
              <NotebookCell
                materialId={materialId}
                materialTitle={title}
                courseId={courseId}
                nodeId={nodeId}
                noteId={noteId}
                summary={summary}
                unit={unit}
                loadEnabled={activeCells.has(unit.unit_key)}
                onLoadSettled={handleCellSettled}
                onRetry={handleCellRetry}
                onQuoteSelection={onQuoteSelection}
                quotePending={quotePending}
                onReloadSource={onReloadSource}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
