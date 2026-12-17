import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Highlighter, Pencil, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { BlockRenderer } from '@/components/blocks/BlockRenderer'
import { extractionPlainText } from '@/components/blocks/plainText'
import type { Block } from '@/components/blocks/types'
import type { DrawingAdapter } from '@/components/editor/MarkdownEditor'
import { LazyMarkdownEditor } from '@/components/editor/LazyMarkdownEditor'
import { ReadAloudButton } from '@/components/read-aloud/ReadAloudButton'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import {
  addMaterialDrawing,
  createMaterialAnchor,
  deleteAnchor,
  deleteMaterialDrawing,
  listMaterialAnchors,
  patchAnchor,
  editExtraction,
  getMaterial,
  reocrMaterialDrawing,
  setMaterialDescription,
  updateMaterialDrawing,
} from '@/lib/api'
import { useDocumentHighlights } from '@/lib/useDocumentHighlights'
import { useDrawingOcrSync } from '@/lib/useDrawingOcrSync'
import { MindmapViewer } from './MindmapViewer'
import { HighlightsPanel } from './HighlightsPanel'
import { SelectionSurface } from './SelectionSurface'
import { isTextMaterial } from './textMaterial'
import { SegmentedControl } from '@/components/motion/SegmentedControl'

type EditTab = 'content' | 'description'

export function ExtractionView({
  materialId,
  scopeNodeId,
  noteId,
  onQuoteSelection,
  quotePending = false,
}: {
  materialId: string
  scopeNodeId?: string
  noteId?: string | null
  onQuoteSelection?: (
    text: string,
  ) => boolean | void | Promise<boolean | void>
  quotePending?: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [draftDescription, setDraftDescription] = useState('')
  const [editTab, setEditTab] = useState<EditTab>('content')
  const [highlightsOpen, setHighlightsOpen] = useState(false)
  const [highlightError, setHighlightError] = useState<string | null>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const { data, isLoading } = useQuery({
    queryKey: ['material', materialId],
    queryFn: () => getMaterial(materialId),
  })
  const anchorsQuery = useQuery({
    queryKey: ['anchors', materialId],
    queryFn: () => listMaterialAnchors(materialId),
  })
  const anchors = anchorsQuery.data ?? []
  const { jumpTo } = useDocumentHighlights(
    contentRef,
    anchors,
    data?.extraction?.id ?? null
  )
  const createAnchor = useMutation({
    mutationFn: (quote: string) =>
      createMaterialAnchor(materialId, {
        anchor_kind: 'text_range',
        quote,
        color: 'yellow',
        source: 'user',
      }),
    onSuccess: async () => {
      setHighlightError(null)
      await queryClient.invalidateQueries({ queryKey: ['anchors', materialId] })
      setHighlightsOpen(true)
    },
    onError: (error) => {
      setHighlightError(error instanceof Error ? error.message : String(error))
    },
  })
  const editAnchor = useMutation({
    mutationFn: ({
      anchorId,
      body,
    }: {
      anchorId: string
      body: { note_md?: string | null; color?: string }
    }) => patchAnchor(anchorId, body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['anchors', materialId] })
    },
  })
  const removeAnchor = useMutation({
    mutationFn: (anchorId: string) => deleteAnchor(anchorId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['anchors', materialId] })
    },
  })

  const drawingAdapter = useMemo<DrawingAdapter>(
    () => ({
      create: async (strokes, pngBase64, ocr, view) => {
        const updated = await addMaterialDrawing(materialId, strokes, pngBase64, ocr, view)
        const known = new Set((data?.drawings ?? []).map((entry) => entry.id))
        const fresh = updated.drawings.find((entry) => !known.has(entry.id))
        await queryClient.setQueryData(['material', materialId], updated)
        await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
        await queryClient.invalidateQueries({ queryKey: ['materials'] })
        return fresh?.id ?? null
      },
      update: async (drawingId, strokes, pngBase64, ocr, view) => {
        const updated = await updateMaterialDrawing(
          materialId,
          drawingId,
          strokes,
          pngBase64,
          ocr,
          view
        )
        await queryClient.setQueryData(['material', materialId], updated)
        await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
        await queryClient.invalidateQueries({ queryKey: ['materials'] })
      },
      reocr: async (drawingId) => {
        await reocrMaterialDrawing(materialId, drawingId)
        await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
      },
      remove: async (drawingId) => {
        const updated = await deleteMaterialDrawing(materialId, drawingId)
        await queryClient.setQueryData(['material', materialId], updated)
        await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
        await queryClient.invalidateQueries({ queryKey: ['materials'] })
      },
    }),
    [materialId, data, queryClient]
  )
  useDrawingOcrSync(data?.drawings, () => {
    void queryClient.invalidateQueries({ queryKey: ['material', materialId] })
    void queryClient.invalidateQueries({ queryKey: ['materials'] })
  })
  const keyboardText = useMemo(
    () =>
      data?.extraction
        ? extractionPlainText(
            data.extraction.blocks as Block[] | null | undefined,
            data.extraction.markdown,
          )
        : '',
    [data?.extraction],
  )

  const save = useMutation({
    mutationFn: async () => {
      await editExtraction(materialId, draft)
      if (
        data !== undefined &&
        isTextMaterial(data.material) &&
        draftDescription !== (data.material.description ?? '')
      ) {
        await setMaterialDescription(materialId, draftDescription)
      }
    },
    onSuccess: async () => {
      setEditing(false)
      await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
      await queryClient.invalidateQueries({ queryKey: ['materials'] })
    },
  })

  if (isLoading) {
    return <Spinner label={t('library.loading')} />
  }
  if (!data?.extraction) {
    return (
      <p className="text-muted-foreground text-sm">
        {t('library.noExtraction', { status: data?.material.status ?? '' })}
      </p>
    )
  }
  const textMaterial = isTextMaterial(data.material)
  const startEditing = () => {
    setDraft(data.extraction?.markdown ?? '')
    setDraftDescription(data.material.description ?? '')
    setEditTab('content')
    setEditing(true)
  }
  if (editing) {
    const editTabs: EditTab[] = ['content', 'description']
    return (
      <div className="flex min-h-0 flex-1 flex-col space-y-2">
        {textMaterial ? (
          <SegmentedControl
            variant="underline"
            items={editTabs.map((entry) => ({
              value: entry,
              label: t(
                entry === 'content'
                  ? 'library.editTabContent'
                  : 'library.editTabDescription'
              ),
            }))}
            value={editTab}
            onChange={(next) => setEditTab(next as EditTab)}
          />
        ) : null}
        {editTab === 'description' && textMaterial ? (
          <textarea
            aria-label={t('library.descriptionLabel')}
            placeholder={t('library.descriptionPlaceholder')}
            value={draftDescription}
            onChange={(event) => setDraftDescription(event.target.value)}
            rows={6}
            className="bg-surface border-border min-h-24 w-full rounded-md border p-3 text-sm"
          />
        ) : (
          <LazyMarkdownEditor
            ariaLabel={t('library.editMarkdown')}
            value={draft}
            onChange={setDraft}
            drawings={data.drawings}
            drawingAdapter={drawingAdapter}
            aiHelper={{
              courseId: data.material.course_id,
              title: data.material.title,
            }}
          />
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => setEditing(false)}>
            <X aria-hidden />
            {t('library.cancelEdit')}
          </Button>
          <Button
            size="sm"
            disabled={save.isPending || !draft.trim()}
            onClick={() => save.mutate()}
          >
            {save.isPending ? <Spinner /> : null}
            {t('library.saveEdit')}
          </Button>
        </div>
      </div>
    )
  }
  if (data.material.provenance?.kind === 'mindmap') {
    return (
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <p className="text-muted-foreground text-xs">
            {t('library.extractionMeta', {
              version: data.extraction.version,
              extractor: data.extraction.extractor,
            })}
          </p>
          <div className="flex items-center gap-1">
            <ReadAloudButton markdown={data.extraction.markdown} />
            <Button
              variant="ghost"
              size="icon"
              title={t('library.editExtraction')}
              aria-label={t('library.editExtraction')}
              onClick={startEditing}
            >
              <Pencil aria-hidden />
            </Button>
          </div>
        </div>
        <MindmapViewer
          markdown={data.extraction.markdown}
          materialId={materialId}
          materialTitle={data.material.title}
          courseId={data.material.course_id}
          scopeNodeId={scopeNodeId ?? null}
        />
      </div>
    )
  }
  const provenanceAccepted = Boolean(
    (data.material.provenance as { accepted?: boolean } | null | undefined)?.accepted,
  )
  const canEdit = textMaterial || provenanceAccepted

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-muted-foreground text-xs">
          {t('library.extractionMeta', {
            version: data.extraction.version,
            extractor: data.extraction.extractor,
          })}
        </p>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            aria-pressed={highlightsOpen}
            onClick={() => setHighlightsOpen((previous) => !previous)}
          >
            <Highlighter className="size-3.5" aria-hidden />
            {t('library.highlightsTitle')}
            {anchors.length > 0 ? ` (${anchors.length})` : ''}
          </Button>
          <ReadAloudButton markdown={data.extraction.markdown} />
          <Button
            variant="ghost"
            size="icon"
            title={t('library.editExtraction')}
            aria-label={t('library.editExtraction')}
            onClick={startEditing}
          >
            <Pencil aria-hidden />
          </Button>
        </div>
      </div>
      <div>
        {data.index_card?.summary ? (
          <p className="bg-subtle text-muted-foreground rounded-md p-3 text-xs">
            {data.index_card.summary}
          </p>
        ) : null}
        <SelectionSurface
          contentRef={contentRef}
          materialId={materialId}
          materialTitle={data.material.title}
          courseId={data.material.course_id ?? null}
          extractionVersion={data.extraction.version ?? null}
          markdown={data.extraction.markdown}
          keyboardText={keyboardText}
          scopeNodeId={scopeNodeId ?? null}
          noteId={noteId ?? null}
          canEdit={canEdit}
          onStartEditing={startEditing}
          onQuoteSelection={onQuoteSelection}
          quotePending={quotePending}
          onHighlight={(quote) => {
            createAnchor.mutate(quote)
          }}
        >
          <BlockRenderer
            blocks={data.extraction.blocks as Block[]}
            resolveDrawing={(id) => data.drawings.find((entry) => entry.id === id)}
            resolveImage={(id) => data.images.find((entry) => entry.id === id)}
          />
        </SelectionSurface>
      </div>
      {highlightsOpen ? (
        <div className="space-y-2">
          {highlightError !== null ? (
            <p className="text-danger text-xs" role="alert">
              {highlightError}
            </p>
          ) : null}
          <HighlightsPanel
            anchors={anchors}
            busy={editAnchor.isPending || removeAnchor.isPending}
            onPatch={async (anchorId, body) => {
              await editAnchor.mutateAsync({ anchorId, body })
            }}
            onDelete={async (anchorId) => {
              await removeAnchor.mutateAsync(anchorId)
            }}
            onJump={jumpTo}
          />
        </div>
      ) : null}
    </div>
  )
}
