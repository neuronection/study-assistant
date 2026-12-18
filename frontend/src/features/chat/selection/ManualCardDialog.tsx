import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { trapDialogTab } from '@/lib/dialogFocus'
import {
  TargetNodeSelect,
} from '@/features/library/TargetNodeSelect'
import {
  createEvidence,
  createFlashcard,
  listCourses,
  type EvidenceOut,
  type EvidenceRetention,
} from '@/lib/api'
import {
  CARD_FIELD_MAX_CHARS,
  DEFAULT_EVIDENCE_LABEL,
  SELECTION_MAX_TEXT_BYTES,
  newClientOperationId,
  sanitizeSelectionLabel,
  utf8ByteLength,
} from '@/lib/selectionLabel'
import {
  toSourceSelectionPayload,
  type SourceSelectionRef,
} from '@/lib/sourceLocator'
import { classifyManualFailure, selectionErrorKey } from './selectionErrors'

export interface ManualCardSource {
  materialId?: string | null
  title?: string | null
  courseId?: string | null
  nodeId?: string | null
  extractionVersion?: number | null
  source?: SourceSelectionRef | null
}

type Phase =
  | 'form'
  | 'creating'
  | 'evidence-failed'
  | 'card-failed'
  | 'ambiguous'
  | 'created'

export function ManualCardDialog({
  open,
  onClose,
  selectionText,
  source,
  initialFront,
  initialBack,
  existingEvidence,
}: {
  open: boolean
  onClose: () => void
  selectionText?: string
  source?: ManualCardSource | null
  initialFront?: string
  initialBack?: string
  existingEvidence?: EvidenceOut | null
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const titleId = useId()
  const frontId = useId()
  const backId = useId()
  const frontCounterId = useId()
  const backCounterId = useId()
  const retentionId = useId()
  const retentionHelpId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const sourceCourseId = source?.courseId ?? null
  const [front, setFront] = useState('')
  const [back, setBack] = useState('')
  const [retention, setRetention] = useState<EvidenceRetention>('excerpt')
  const [courseId, setCourseId] = useState<string | null>(sourceCourseId)
  const [nodeId, setNodeId] = useState<string | null>(null)
  const [phase, setPhase] = useState<Phase>('form')
  const [errorCode, setErrorCode] = useState<string | null>(null)
  const [requestId, setRequestId] = useState<string | null>(null)
  const [evidenceId, setEvidenceId] = useState<string | null>(null)
  const [clientOperationId, setClientOperationId] = useState('')
  const [createdWithoutEvidence, setCreatedWithoutEvidence] = useState(false)
  const [provenanceSaved, setProvenanceSaved] = useState(false)
  const [cardCreated, setCardCreated] = useState(false)
  const [provenanceBusy, setProvenanceBusy] = useState(false)
  const actionBusyRef = useRef(false)

  const courses = useQuery({
    queryKey: ['courses'],
    queryFn: listCourses,
    enabled: open,
  })
  const text = selectionText ?? existingEvidence?.quote ?? ''
  const selectionBytes = text.length > 0 ? utf8ByteLength(text) : 0
  const selectionTooLarge = selectionBytes > SELECTION_MAX_TEXT_BYTES
  const frontTooLong = front.length > CARD_FIELD_MAX_CHARS
  const backTooLong = back.length > CARD_FIELD_MAX_CHARS
  const canSubmit =
    phase === 'form' &&
    front.trim().length > 0 &&
    back.trim().length > 0 &&
    !frontTooLong &&
    !backTooLong &&
    !selectionTooLarge &&
    courseId !== null

  const existingEvidenceId = existingEvidence?.id ?? null
  const existingEvidenceQuote = existingEvidence?.quote ?? null
  const existingEvidenceLabel = existingEvidence?.safe_label ?? null
  const sourceNodeId = source?.nodeId ?? null
  const sourceTitle = source?.title ?? null
  const sourceSelection = source?.source ?? null

  useEffect(() => {
    if (!open) {
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null
    setFront(
      initialFront ??
        existingEvidenceQuote ??
        existingEvidenceLabel ??
        (text.length > CARD_FIELD_MAX_CHARS ? text.slice(0, CARD_FIELD_MAX_CHARS) : text),
    )
    setBack(initialBack ?? '')
    setRetention('excerpt')
    setCourseId(sourceCourseId)
    setNodeId(sourceNodeId)
    setPhase('form')
    setErrorCode(null)
    setRequestId(null)
    setEvidenceId(existingEvidenceId)
    setClientOperationId(newClientOperationId('sel-'))
    setCreatedWithoutEvidence(false)
    setProvenanceSaved(false)
    setCardCreated(false)
    setProvenanceBusy(false)
    actionBusyRef.current = false
    dialogRef.current
      ?.querySelector<HTMLElement>(
        'textarea, input, select, button:not(:disabled), [href], [tabindex]:not([tabindex="-1"])',
      )
      ?.focus()
  }, [
    open,
    initialFront,
    initialBack,
    existingEvidenceId,
    existingEvidenceQuote,
    existingEvidenceLabel,
    sourceCourseId,
    sourceNodeId,
    text,
  ])

  useEffect(() => {
    if (!open || courseId !== null || sourceCourseId !== null) {
      return
    }
    const first = courses.data?.[0]?.id ?? null
    if (first !== null) {
      setCourseId(first)
    }
  }, [open, courseId, courses.data, sourceCourseId])

  const restoreFocus = () => {
    const origin = originRef.current
    if (origin !== null && document.contains(origin)) {
      origin.focus?.()
    }
  }

  const close = () => {
    if (phase === 'creating') {
      return
    }
    restoreFocus()
    onClose()
  }

  if (!open) {
    return null
  }

  const label = sanitizeSelectionLabel(
    sourceTitle ?? existingEvidence?.safe_label,
    DEFAULT_EVIDENCE_LABEL,
  )
  const creating = phase === 'creating'

  const finishSuccess = async (cardId: string) => {
    setCardCreated(true)
    setPhase('created')
    await queryClient.invalidateQueries({ queryKey: ['cards'] })
    await queryClient.invalidateQueries({ queryKey: ['cards-due'] })
    await queryClient.invalidateQueries({ queryKey: ['card-evidence', cardId] })
  }

  const createCardCall = async (evidenceIds: string[] | null) => {
    if (courseId === null) {
      return false
    }
    try {
      const created = await createFlashcard({
        kind: 'card_basic',
        front_md: front.trim(),
        back_md: back.trim(),
        course_id: courseId,
        node_id: nodeId,
        ...(evidenceIds !== null ? { evidence_ids: evidenceIds } : {}),
      })
      await finishSuccess(created.id)
      return true
    } catch (error) {
      const failure = classifyManualFailure(error, 'evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      if (failure.ambiguous) {
        setPhase('ambiguous')
      } else {
        setPhase('card-failed')
      }
      return false
    }
  }

  const ensureEvidence = async (): Promise<string | null> => {
    if (existingEvidence !== undefined && existingEvidence !== null) {
      return existingEvidence.id
    }
    if (evidenceId !== null) {
      return evidenceId
    }
    try {
      const created = await createEvidence(
        sourceSelection !== null
          ? {
              source_selection: toSourceSelectionPayload(sourceSelection),
              retention,
              client_operation_id: clientOperationId,
            }
          : {
              text,
              label,
              retention,
              client_operation_id: clientOperationId,
            },
      )
      setEvidenceId(created.id)
      return created.id
    } catch (error) {
      const failure = classifyManualFailure(error, 'evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      setPhase('evidence-failed')
      return null
    }
  }

  const submit = async () => {
    if (!canSubmit || cardCreated || actionBusyRef.current) {
      return
    }
    actionBusyRef.current = true
    setPhase('creating')
    setErrorCode(null)
    setRequestId(null)
    try {
      const id = await ensureEvidence()
      if (id === null) {
        return
      }
      await createCardCall([id])
    } finally {
      actionBusyRef.current = false
    }
  }

  const recreateCard = async () => {
    if (cardCreated || actionBusyRef.current) {
      return
    }
    actionBusyRef.current = true
    setPhase('creating')
    setErrorCode(null)
    setRequestId(null)
    try {
      const id = await ensureEvidence()
      if (id === null) {
        return
      }
      await createCardCall([id])
    } finally {
      actionBusyRef.current = false
    }
  }

  const createWithoutEvidence = async () => {
    if (cardCreated || actionBusyRef.current) {
      return
    }
    actionBusyRef.current = true
    setPhase('creating')
    setErrorCode(null)
    setRequestId(null)
    try {
      const before = evidenceId
      if (before !== null) {
        await createCardCall([before])
        return
      }
      setCreatedWithoutEvidence(true)
      const ok = await createCardCall(null)
      if (!ok) {
        setCreatedWithoutEvidence(false)
      }
    } finally {
      actionBusyRef.current = false
    }
  }

  const retryProvenance = async () => {
    if (provenanceBusy) {
      return
    }
    setProvenanceBusy(true)
    try {
      const created = await createEvidence(
        sourceSelection !== null
          ? {
              source_selection: toSourceSelectionPayload(sourceSelection),
              retention,
              client_operation_id: clientOperationId,
            }
          : {
              text,
              label,
              retention,
              client_operation_id: clientOperationId,
            },
      )
      setEvidenceId(created.id)
      setProvenanceSaved(true)
      setErrorCode(null)
      setRequestId(null)
    } catch (error) {
      const failure = classifyManualFailure(error, 'evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      if (!cardCreated) {
        setPhase('evidence-failed')
      }
    } finally {
      setProvenanceBusy(false)
    }
  }

  const errorText =
    errorCode !== null ? t(selectionErrorKey(errorCode)) : null

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          close()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={phase === 'creating'}
        className="bg-surface border-border flex max-h-[88vh] w-full max-w-lg flex-col gap-3 overflow-y-auto rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            close()
            return
          }
          if (event.key === 'Tab') {
            trapDialogTab(event, dialogRef.current)
          }
        }}
      >
        <h2 id={titleId} className="text-sm font-semibold">
          {t('chat.selection.card.title')}
        </h2>
        {text.length > 0 ? (
          <div className="bg-subtle border-border rounded-md border p-2">
            <p className="text-muted-foreground mb-1 text-[11px] font-medium">
              {t('chat.selection.pinnedExcerpt')}
            </p>
            <p className="max-h-24 overflow-y-auto text-xs whitespace-pre-wrap break-words">
              {text}
            </p>
          </div>
        ) : null}
        {selectionTooLarge ? (
          <p className="text-danger text-xs" role="alert">
            {t('chat.selection.selectionTooLarge', {
              max: SELECTION_MAX_TEXT_BYTES,
            })}
          </p>
        ) : null}
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-[11px] font-medium">
            <span>{t('chat.selection.card.course')}</span>
            <select
              className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
              value={courseId ?? ''}
              disabled={phase === 'creating'}
              onChange={(event) => {
                setCourseId(event.target.value || null)
                setNodeId(null)
              }}
            >
              <option value="">{t('chat.selection.card.chooseCourse')}</option>
              {(courses.data ?? []).map((course) => (
                <option key={course.id} value={course.id}>
                  {course.title}
                </option>
              ))}
            </select>
          </label>
          <TargetNodeSelect
            courseId={courseId}
            value={nodeId}
            onChange={setNodeId}
            label={t('chat.selection.targetNode')}
            disabled={phase === 'creating'}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={frontId} className="text-[11px] font-medium">
            {t('chat.selection.card.front')}
          </label>
          <textarea
            id={frontId}
            value={front}
            rows={3}
            aria-invalid={frontTooLong}
            aria-describedby={frontCounterId}
            disabled={phase === 'creating'}
            className="bg-surface border-border focus-visible:outline-ring w-full resize-y rounded-md border p-2 text-xs focus-visible:outline-2"
            onChange={(event) => setFront(event.target.value)}
          />
          <span
            id={frontCounterId}
            className={frontTooLong ? 'text-danger' : 'text-muted-foreground'}
            aria-live="polite"
          >
            {t('chat.selection.card.counter', {
              count: front.length,
              max: CARD_FIELD_MAX_CHARS,
            })}
          </span>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={backId} className="text-[11px] font-medium">
            {t('chat.selection.card.back')}
          </label>
          <textarea
            id={backId}
            value={back}
            rows={3}
            aria-invalid={backTooLong}
            aria-describedby={backCounterId}
            disabled={phase === 'creating'}
            className="bg-surface border-border focus-visible:outline-ring w-full resize-y rounded-md border p-2 text-xs focus-visible:outline-2"
            onChange={(event) => setBack(event.target.value)}
          />
          <span
            id={backCounterId}
            className={backTooLong ? 'text-danger' : 'text-muted-foreground'}
            aria-live="polite"
          >
            {t('chat.selection.card.counter', {
              count: back.length,
              max: CARD_FIELD_MAX_CHARS,
            })}
          </span>
        </div>
        {frontTooLong || backTooLong ? (
          <p className="text-danger text-xs" role="alert">
            {t('chat.selection.card.tooLong', { max: CARD_FIELD_MAX_CHARS })}
          </p>
        ) : null}
        {existingEvidence === undefined || existingEvidence === null ? (
          <div className="flex flex-col gap-1">
            <label htmlFor={retentionId} className="text-[11px] font-medium">
              {t('chat.selection.retentionLabel')}
            </label>
            <select
              id={retentionId}
              value={retention}
              aria-describedby={retentionHelpId}
              disabled={phase === 'creating' || evidenceId !== null}
              className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
              onChange={(event) =>
                setRetention(event.target.value as EvidenceRetention)
              }
            >
              <option value="excerpt">
                {t('chat.selection.retention.excerpt')}
              </option>
              <option value="reference_only">
                {t('chat.selection.retention.reference_only')}
              </option>
              <option value="redacted">
                {t('chat.selection.retention.redacted')}
              </option>
            </select>
            <span id={retentionHelpId} className="text-muted-foreground text-[11px] font-normal">
              {t(`chat.selection.retentionHelp.${retention}`)}
            </span>
          </div>
        ) : (
          <p className="text-muted-foreground text-xs">
            {t('chat.selection.card.existingEvidenceNote', {
              retention: existingEvidence.retention,
            })}
          </p>
        )}
        {errorText !== null ? (
          <div role="alert" className="text-danger text-xs">
            <p>{errorText}</p>
            {requestId !== null ? (
              <details className="text-muted-foreground">
                <summary>{t('chat.selection.errorDetails')}</summary>
                <code className="break-all">{requestId}</code>
              </details>
            ) : null}
          </div>
        ) : null}
        {phase === 'ambiguous' ? (
          <div role="alert" className="border-warning/40 bg-warning/10 rounded-md border p-2 text-xs">
            <p>{t('chat.selection.card.ambiguous')}</p>
            <a className="underline" href="/review">
              {t('chat.selection.card.openReview')}
            </a>
          </div>
        ) : null}
        {phase === 'created' ? (
          <div role="status" className="border-success/40 bg-success/10 rounded-md border p-2 text-xs">
            <p>
              {createdWithoutEvidence && !provenanceSaved
                ? t('chat.selection.card.createdWithoutEvidence')
                : t('chat.selection.card.created')}
            </p>
            {createdWithoutEvidence && !provenanceSaved ? (
              <Button
                size="sm"
                variant="ghost"
                disabled={provenanceBusy}
                onClick={() => void retryProvenance()}
              >
                {t('chat.selection.card.retryProvenance')}
              </Button>
            ) : null}
            {createdWithoutEvidence && provenanceSaved ? (
              <p className="text-muted-foreground mt-1">
                {t('chat.selection.card.provenanceSavedUnlinked')}
              </p>
            ) : null}
            <a className="underline" href="/review">
              {t('chat.selection.card.openReview')}
            </a>
          </div>
        ) : null}
        {phase === 'evidence-failed' ? (
          <div role="alert" className="border-warning/40 bg-warning/10 flex flex-col gap-2 rounded-md border p-2 text-xs">
            <p>{t('chat.selection.card.evidenceFallbackHint')}</p>
            <div className="flex flex-wrap gap-1">
              <Button size="sm" onClick={() => void submit()}>
                {t('chat.selection.card.retryProvenance')}
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void createWithoutEvidence()}
              >
                {t('chat.selection.card.createWithoutEvidence')}
              </Button>
            </div>
          </div>
        ) : null}
        {phase === 'card-failed' && evidenceId !== null ? (
          <div className="flex flex-wrap gap-1">
            <Button size="sm" onClick={() => void recreateCard()}>
              {t('chat.selection.card.retryCard')}
            </Button>
          </div>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            size="sm"
            disabled={phase === 'creating'}
            onClick={close}
          >
            {t('common.close')}
          </Button>
          {phase === 'form' || phase === 'creating' ? (
            <Button
              size="sm"
              disabled={!canSubmit || creating}
              onClick={() => void submit()}
            >
              {creating
                ? t('chat.selection.card.creating')
                : t('chat.selection.card.create')}
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  )
}
