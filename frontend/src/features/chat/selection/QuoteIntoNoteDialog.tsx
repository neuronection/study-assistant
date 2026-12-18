import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { trapDialogTab } from '@/lib/dialogFocus'
import {
  createEvidence,
  createNote,
  linkNoteEvidence,
  type EvidenceRetention,
} from '@/lib/api'
import {
  DEFAULT_EVIDENCE_LABEL,
  SELECTION_MAX_TEXT_BYTES,
  formatSourceQuoteMarkdown,
  newClientOperationId,
  sanitizeSelectionLabel,
  utf8ByteLength,
} from '@/lib/selectionLabel'
import {
  toSourceSelectionPayload,
  type SourceSelectionRef,
} from '@/lib/sourceLocator'
import { classifyManualFailure, selectionErrorKey } from './selectionErrors'

export interface QuoteSource {
  materialId: string | null
  title: string | null
  courseId: string | null
  nodeId?: string | null
  extractionVersion?: number | null
  source?: SourceSelectionRef | null
}

export interface QuoteCloseResult {
  succeeded: boolean
}

type Phase =
  | 'form'
  | 'busy'
  | 'evidence-failed'
  | 'insert-failed'
  | 'inserted'
  | 'note-failed'
  | 'note-ambiguous'
  | 'created'

export function QuoteIntoNoteDialog({
  open,
  onClose,
  selectionText,
  source,
  noteId,
  onInsertQuote,
}: {
  open: boolean
  onClose: (result?: QuoteCloseResult) => void
  selectionText: string
  source: QuoteSource
  noteId: string | null
  onInsertQuote?: (text: string) => boolean | Promise<boolean>
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const titleId = useId()
  const retentionId = useId()
  const retentionHelpId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const insertedRef = useRef(false)
  const insertBusyRef = useRef(false)
  const actionBusyRef = useRef(false)
  const successRef = useRef(false)
  const noteIdRef = useRef(noteId)
  noteIdRef.current = noteId
  const [targetNoteId, setTargetNoteId] = useState<string | null>(noteId)
  const [phase, setPhase] = useState<Phase>('form')
  const [retention, setRetention] = useState<EvidenceRetention>('excerpt')
  const [noteTitle, setNoteTitle] = useState('')
  const [evidenceId, setEvidenceId] = useState<string | null>(null)
  const [clientOperationId, setClientOperationId] = useState('')
  const [errorCode, setErrorCode] = useState<string | null>(null)
  const [requestId, setRequestId] = useState<string | null>(null)
  const [linkFailed, setLinkFailed] = useState(false)
  const [linked, setLinked] = useState(false)
  const [createdNoteId, setCreatedNoteId] = useState<string | null>(null)
  const [createdWithoutEvidence, setCreatedWithoutEvidence] = useState(false)
  const [quoteInserted, setQuoteInserted] = useState(false)

  const selectionBytes = utf8ByteLength(selectionText)
  const selectionTooLarge = selectionBytes > SELECTION_MAX_TEXT_BYTES
  const standalone = targetNoteId === null
  const standaloneBlocked = standalone && source.courseId === null

  useEffect(() => {
    if (!open) {
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null
    dialogRef.current
      ?.querySelector<HTMLElement>(
        'input, select, textarea, button:not(:disabled), [href], [tabindex]:not([tabindex="-1"])',
      )
      ?.focus()
    insertedRef.current = false
    insertBusyRef.current = false
    actionBusyRef.current = false
    successRef.current = false
    setTargetNoteId(noteIdRef.current)
    setPhase('form')
    setRetention('excerpt')
    setNoteTitle('')
    setEvidenceId(null)
    setClientOperationId(newClientOperationId('sel-'))
    setErrorCode(null)
    setRequestId(null)
    setLinkFailed(false)
    setLinked(false)
    setCreatedNoteId(null)
    setCreatedWithoutEvidence(false)
    setQuoteInserted(false)
  }, [open])

  const restoreFocus = () => {
    const origin = originRef.current
    if (origin !== null && document.contains(origin)) {
      origin.focus?.()
    }
  }

  const close = () => {
    if (phase === 'busy') {
      return
    }
    restoreFocus()
    onClose({ succeeded: successRef.current })
  }

  if (!open) {
    return null
  }

  const runExclusive = (action: () => void | Promise<void>) => {
    if (actionBusyRef.current) {
      return
    }
    actionBusyRef.current = true
    try {
      const result = action()
      if (result instanceof Promise) {
        void result.then(
          () => {
            actionBusyRef.current = false
          },
          () => {
            actionBusyRef.current = false
          },
        )
      } else {
        actionBusyRef.current = false
      }
    } catch (error) {
      actionBusyRef.current = false
      throw error
    }
  }

  const label = sanitizeSelectionLabel(source.title, DEFAULT_EVIDENCE_LABEL)
  const sourceSelection = source.source ?? null
  const bodyMd = formatSourceQuoteMarkdown(selectionText, {
    title: source.title,
    materialId: source.materialId,
  })

  const markInserted = () => {
    insertedRef.current = true
    successRef.current = true
    setQuoteInserted(true)
  }

  const insertOnce = (): boolean | Promise<boolean> => {
    if (insertedRef.current) {
      return true
    }
    if (insertBusyRef.current) {
      return false
    }
    if (onInsertQuote === undefined) {
      return false
    }
    insertBusyRef.current = true
    try {
      const result = onInsertQuote(selectionText)
      if (
        result !== null &&
        typeof result === 'object' &&
        typeof (result as Promise<boolean>).then === 'function'
      ) {
        return Promise.resolve(result).then(
          (value) => {
            insertBusyRef.current = false
            if (value !== true) {
              return false
            }
            markInserted()
            return true
          },
          () => {
            insertBusyRef.current = false
            return false
          },
        )
      }
      insertBusyRef.current = false
      if (result !== true) {
        return false
      }
      markInserted()
      return true
    } catch {
      insertBusyRef.current = false
      return false
    }
  }

  const ensureEvidence = async (
    failurePhase: Phase = 'evidence-failed',
  ): Promise<string | null> => {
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
              text: selectionText,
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
      setPhase(failurePhase)
      return null
    }
  }

  const linkAndMaybeInsert = async (id: string) => {
    if (targetNoteId === null) {
      return
    }
    try {
      await linkNoteEvidence(targetNoteId, [id])
      setLinked(true)
      setLinkFailed(false)
      setErrorCode(null)
      setRequestId(null)
      void queryClient.invalidateQueries({ queryKey: ['note-evidence', targetNoteId] })
    } catch (error) {
      const failure = classifyManualFailure(error, 'note-evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      setLinkFailed(true)
      setLinked(false)
    }
    const inserted = await insertOnce()
    if (!inserted) {
      setPhase('insert-failed')
      return
    }
    setPhase('inserted')
  }

  const createStandaloneNote = async (evidenceIds: string[] | null) => {
    if (source.courseId === null) {
      return
    }
    setPhase('busy')
    setErrorCode(null)
    setRequestId(null)
    try {
      const created = await createNote({
        title:
          noteTitle.trim().length > 0
            ? noteTitle.trim()
            : t('chat.selection.quote.defaultNoteTitle', {
                title: label,
              }),
        body_md: bodyMd,
        course_id: source.courseId,
        node_id: source.nodeId ?? null,
        ...(evidenceIds !== null ? { evidence_ids: evidenceIds } : {}),
      })
      successRef.current = true
      setCreatedNoteId(created.id)
      setCreatedWithoutEvidence(evidenceIds === null)
      setPhase('created')
      void queryClient.invalidateQueries({ queryKey: ['notes'] })
      if (evidenceIds !== null) {
        void queryClient.invalidateQueries({ queryKey: ['note-evidence', created.id] })
      }
    } catch (error) {
      const failure = classifyManualFailure(error, 'note-evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      if (failure.ambiguous) {
        setPhase('note-ambiguous')
      } else {
        setPhase('note-failed')
      }
    }
  }

  const submit = async () => {
    if (selectionTooLarge || standaloneBlocked) {
      return
    }
    runExclusive(async () => {
      setPhase('busy')
      setErrorCode(null)
      setRequestId(null)
      const id = await ensureEvidence()
      if (id === null) {
        return
      }
      if (targetNoteId !== null) {
        await linkAndMaybeInsert(id)
        return
      }
      await createStandaloneNote([id])
    })
  }

  const retryProvenance = () => {
    runExclusive(async () => {
      const failurePhase: Phase =
        createdNoteId !== null
          ? 'created'
          : quoteInserted
            ? 'inserted'
            : 'evidence-failed'
      setPhase('busy')
      setErrorCode(null)
      setRequestId(null)
      const id = await ensureEvidence(failurePhase)
      if (id === null) {
        return
      }
      if (targetNoteId !== null) {
        if (quoteInserted) {
          await linkOnly(id)
        } else {
          await linkAndMaybeInsert(id)
        }
        return
      }
      if (createdNoteId !== null) {
        try {
          await linkNoteEvidence(createdNoteId, [id])
          setLinked(true)
          setLinkFailed(false)
          setCreatedWithoutEvidence(false)
          setErrorCode(null)
          setRequestId(null)
          setPhase('created')
          void queryClient.invalidateQueries({ queryKey: ['note-evidence', createdNoteId] })
        } catch (error) {
          const failure = classifyManualFailure(error, 'note-evidence')
          setErrorCode(failure.code)
          setRequestId(failure.requestId)
          setLinkFailed(true)
          setPhase('created')
        }
        return
      }
      await createStandaloneNote([id])
    })
  }

  const linkOnly = async (id: string | null) => {
    const target = targetNoteId ?? createdNoteId
    if (target === null || id === null) {
      return
    }
    setErrorCode(null)
    setRequestId(null)
    try {
      await linkNoteEvidence(target, [id])
      setLinked(true)
      setLinkFailed(false)
      void queryClient.invalidateQueries({ queryKey: ['note-evidence', target] })
      if (targetNoteId === null) {
        setCreatedWithoutEvidence(false)
        setPhase('created')
      } else {
        setPhase(quoteInserted ? 'inserted' : 'evidence-failed')
      }
    } catch (error) {
      const failure = classifyManualFailure(error, 'note-evidence')
      setErrorCode(failure.code)
      setRequestId(failure.requestId)
      setLinkFailed(true)
      if (targetNoteId === null) {
        setPhase('created')
      } else {
        setPhase(quoteInserted ? 'inserted' : 'evidence-failed')
      }
    }
  }

  const runInsertAction = (): void | Promise<void> => {
    setPhase('busy')
    const result = insertOnce()
    if (typeof result === 'boolean') {
      setPhase(result ? 'inserted' : 'insert-failed')
      return
    }
    return result.then((inserted) => {
      setPhase(inserted ? 'inserted' : 'insert-failed')
    })
  }

  const retryInsert = () => {
    runExclusive(runInsertAction)
  }

  const insertWithoutEvidence = () => {
    if (targetNoteId === null) {
      return
    }
    runExclusive(runInsertAction)
  }

  const retryCreateNote = () => {
    runExclusive(async () => {
      const id = evidenceId
      await createStandaloneNote(id !== null ? [id] : null)
    })
  }

  const errorText = errorCode !== null ? t(selectionErrorKey(errorCode)) : null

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
        aria-busy={phase === 'busy'}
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
          {targetNoteId !== null
            ? t('chat.selection.quote.titleNote')
            : t('chat.selection.quote.titleStandalone')}
        </h2>
        <div className="bg-subtle border-border rounded-md border p-2">
          <p className="text-muted-foreground mb-1 text-[11px] font-medium">
            {t('chat.selection.pinnedExcerpt')}
          </p>
          <p className="max-h-28 overflow-y-auto text-xs whitespace-pre-wrap break-words">
            {selectionText}
          </p>
        </div>
        {selectionTooLarge ? (
          <p className="text-danger text-xs" role="alert">
            {t('chat.selection.selectionTooLarge', {
              max: SELECTION_MAX_TEXT_BYTES,
            })}
          </p>
        ) : null}
        {standaloneBlocked ? (
          <p className="text-danger text-xs" role="alert">
            {t('chat.selection.quote.courseRequired')}
          </p>
        ) : null}
        {standalone && phase !== 'created' ? (
          <label className="flex flex-col gap-1 text-[11px] font-medium">
            <span>{t('chat.selection.quote.noteTitleLabel')}</span>
            <input
              value={noteTitle}
              disabled={phase === 'busy'}
              placeholder={t('chat.selection.quote.noteTitlePlaceholder')}
              className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
              onChange={(event) => setNoteTitle(event.target.value)}
            />
          </label>
        ) : null}
        {phase === 'form' || phase === 'busy' ? (
          <div className="flex flex-col gap-1">
            <label htmlFor={retentionId} className="text-[11px] font-medium">
              {t('chat.selection.retentionLabel')}
            </label>
            <select
              id={retentionId}
              value={retention}
              aria-describedby={retentionHelpId}
              disabled={phase === 'busy'}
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
        ) : null}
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
        {phase === 'evidence-failed' ? (
          <div role="alert" className="border-warning/40 bg-warning/10 flex flex-col gap-2 rounded-md border p-2 text-xs">
            <p>
              {targetNoteId !== null
                ? t('chat.selection.quote.evidenceFallbackHint')
                : t('chat.selection.quote.noteEvidenceFallbackHint')}
            </p>
            <div className="flex flex-wrap gap-1">
              <Button size="sm" onClick={() => void retryProvenance()}>
                {t('chat.selection.retryProvenance')}
              </Button>
              {targetNoteId !== null ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void insertWithoutEvidence()}
                >
                  {t('chat.selection.quote.insertWithoutEvidence')}
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void runExclusive(() => createStandaloneNote(null))}
                >
                  {t('chat.selection.quote.createNoteWithoutEvidence')}
                </Button>
              )}
            </div>
          </div>
        ) : null}
        {phase === 'insert-failed' ? (
          <div role="alert" className="border-danger/40 bg-danger/10 flex flex-col gap-2 rounded-md border p-2 text-xs">
            <p>{t('chat.selection.quote.insertFailed')}</p>
            <div>
              <Button size="sm" onClick={() => void retryInsert()}>
                {t('chat.selection.quote.retryInsert')}
              </Button>
            </div>
          </div>
        ) : null}
        {phase === 'inserted' ? (
          <div
            role={linkFailed ? 'alert' : 'status'}
            className="border-border bg-subtle flex flex-col gap-2 rounded-md border p-2 text-xs"
          >
            {linked ? (
              <p>{t('chat.selection.quote.insertedLinked')}</p>
            ) : linkFailed ? (
              <>
                <p>{t('chat.selection.quote.linkNotSaved')}</p>
                <div>
                  <Button
                    size="sm"
                    onClick={() => void runExclusive(() => linkOnly(evidenceId))}
                  >
                    {t('chat.selection.quote.retryLink')}
                  </Button>
                </div>
              </>
            ) : (
              <>
                <p>{t('chat.selection.quote.insertedNotSaved')}</p>
                <div>
                  <Button size="sm" onClick={() => void retryProvenance()}>
                    {t('chat.selection.retryProvenance')}
                  </Button>
                </div>
              </>
            )}
          </div>
        ) : null}
        {phase === 'note-ambiguous' ? (
          <div role="alert" className="border-warning/40 bg-warning/10 rounded-md border p-2 text-xs">
            <p>{t('chat.selection.quote.noteAmbiguous')}</p>
            <a href="/notes" className="underline">
              {t('chat.selection.quote.openNotes')}
            </a>
          </div>
        ) : null}
        {phase === 'note-failed' ? (
          <div className="flex flex-wrap gap-1">
            <Button size="sm" onClick={() => void retryCreateNote()}>
              {t('chat.selection.quote.retryCreateNote')}
            </Button>
          </div>
        ) : null}
        {phase === 'created' ? (
          <div
            role={linkFailed ? 'alert' : 'status'}
            className="border-success/40 bg-success/10 flex flex-col gap-2 rounded-md border p-2 text-xs"
          >
            <p>
              {createdWithoutEvidence
                ? t('chat.selection.quote.noteCreatedWithoutEvidence')
                : t('chat.selection.quote.noteCreated')}
            </p>
            {linked ? (
              <p>{t('chat.selection.quote.sourceLinked')}</p>
            ) : linkFailed ? (
              <>
                <p>{t('chat.selection.quote.noteLinkNotSaved')}</p>
                <div>
                  <Button
                    size="sm"
                    onClick={() => void runExclusive(() => linkOnly(evidenceId))}
                  >
                    {t('chat.selection.quote.retryLink')}
                  </Button>
                </div>
              </>
            ) : createdWithoutEvidence ? (
              <div>
                <Button size="sm" onClick={() => void retryProvenance()}>
                  {t('chat.selection.retryProvenance')}
                </Button>
              </div>
            ) : null}
            {createdNoteId !== null ? (
              <a className="underline" href={`/note/${createdNoteId}`}>
                {t('chat.selection.quote.openNote')}
              </a>
            ) : null}
          </div>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            size="sm"
            disabled={phase === 'busy'}
            onClick={close}
          >
            {t('common.close')}
          </Button>
          {phase === 'form' || phase === 'busy' ? (
            <Button
              size="sm"
              disabled={phase === 'busy' || selectionTooLarge || standaloneBlocked}
              onClick={() => void submit()}
            >
              {phase === 'busy'
                ? t('chat.selection.quote.working')
                : targetNoteId !== null
                  ? t('chat.selection.quote.insert')
                  : t('chat.selection.quote.createNote')}
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  )
}
