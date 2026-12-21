import { Link } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import { Settings } from 'lucide-react'
import { useEffect, useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'

import { TargetNodeSelect } from '@/features/library/TargetNodeSelect'
import type { TurnIntent } from '@/lib/api'
import { trapDialogTab } from '@/lib/dialogFocus'
import { THEORY_MAX_EXCLUDED_CHUNKS } from '@/lib/selectionLabel'
import { formatLocatorSummary } from '@/lib/sourceLocator'
import {
  useSelectionComposer,
  type SelectionComposerSource,
} from './useSelectionComposer'
import { selectionErrorKey } from './selectionErrors'

const INTENTS: TurnIntent[] = ['ask', 'explain', 'quiz', 'theory']

function locatorSummary(
  locator: Record<string, unknown> | null | undefined,
  options: { label?: string | null; filename?: string | null } = {},
  t: TFunction,
): string | null {
  return formatLocatorSummary(
    locator as Parameters<typeof formatLocatorSummary>[0],
    { ...options, t },
  )
}

export function SelectionComposer({
  open,
  selectionText,
  source,
  initialIntent,
  onClose,
  onManualQuote,
  onManualCard,
  onReloadSource,
}: {
  open: boolean
  selectionText: string
  source: SelectionComposerSource
  initialIntent: TurnIntent
  onClose: (sent: boolean) => void
  onManualQuote?: () => void
  onManualCard?: () => void
  onReloadSource?: () => void
}) {
  const { t } = useTranslation()
  const titleId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const questionRef = useRef<HTMLTextAreaElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const composer = useSelectionComposer({
    open,
    selectionText,
    source,
    initialIntent,
    onClose,
  })

  useEffect(() => {
    if (!open) {
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null
    questionRef.current?.focus()
  }, [open])

  if (!open) {
    return null
  }

  const isSending = composer.phase === 'sending'
  const isPreviewing = composer.phase === 'previewing'
  const close = () => {
    if (composer.close() && originRef.current !== null && document.contains(originRef.current)) {
      originRef.current.focus?.()
    }
  }
  const triggerManualFallback = (handler: (() => void) | undefined) => {
    if (handler === undefined) {
      return
    }
    if (composer.prepareManualFallback()) {
      return
    }
    handler()
  }
  const providerSettingsLink = (
    <Link
      to="/settings"
      search={{ tab: 'ai', section: 'providers' }}
      className="text-primary inline-flex items-center gap-1 underline"
    >
      <Settings className="size-3.5" aria-hidden />
      {t('chat.openAiSettings')}
    </Link>
  )
  const preview = composer.preview
  const theory = preview?.theory ?? null
  const passages = theory?.passages ?? []
  const theoryEmpty =
    preview !== null &&
    preview.intent === 'theory' &&
    theory !== null &&
    (theory.retrieval_status === 'empty' ||
      (theory.retrieval_status === 'unavailable') ||
      passages.length === 0)
  const providerUnavailable =
    preview !== null && preview.provider.available !== true
  const manualFallbackNeeded =
    composer.featureDisabled || providerUnavailable || theoryEmpty

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !isSending) {
          close()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={isSending || isPreviewing}
        className="bg-surface border-border flex max-h-[90vh] w-full max-w-2xl flex-col gap-3 overflow-y-auto rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            if (!isSending) {
              close()
            }
            return
          }
          if (event.key === 'Tab') {
            trapDialogTab(event, dialogRef.current)
          }
        }}
      >
        <h2 id={titleId} className="text-sm font-semibold">
          {t('chat.selection.composerTitle')}
        </h2>
        <div className="sr-only" role="status" aria-live="polite">
          {composer.announcement}
          {isSending
            ? ` ${t('chat.selection.announcements.sending')}`
            : composer.phase === 'retryable'
              ? ` ${t('chat.selection.announcements.retryable')}`
              : ''}
        </div>
        <div className="bg-subtle border-border rounded-md border p-2">
          <p className="text-muted-foreground mb-1 text-[11px] font-medium">
            {t('chat.selection.pinnedExcerpt')}
          </p>
          <p className="max-h-32 overflow-y-auto text-xs whitespace-pre-wrap break-words">
            {selectionText}
          </p>
        </div>
        {composer.selectionOversized ? (
          <p className="text-danger text-xs" role="alert">
            {t('chat.selection.selectionTooLarge', {
              max: 65536,
            })}
          </p>
        ) : null}
        {composer.abandonWarning ? (
          <p className="text-warning text-xs" role="alert">
            {t('chat.selection.abandonWarning')}
          </p>
        ) : null}
        <label className="flex flex-col gap-1 text-[11px] font-medium">
          <span>{t('chat.selection.questionLabel')}</span>
          <textarea
            ref={questionRef}
            value={composer.question}
            rows={2}
            maxLength={8000}
            disabled={isSending || composer.featureDisabled}
            placeholder={t('chat.selection.questionPlaceholder')}
            className="bg-surface border-border focus-visible:outline-ring w-full resize-y rounded-md border p-2 text-xs focus-visible:outline-2"
            onChange={(event) => composer.setQuestion(event.target.value)}
          />
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1">
            <span className="text-muted-foreground text-[11px] font-medium">
              {t('chat.selection.intentLabel')}
            </span>
            <div role="group" aria-label={t('chat.selection.intentLabel')} className="flex flex-wrap gap-1">
              {INTENTS.map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={composer.intent === value}
                  disabled={isSending || composer.featureDisabled}
                  className="border-border focus-visible:outline-ring rounded-md border px-2 py-1 text-xs focus-visible:outline-2 aria-pressed:bg-primary/15 aria-pressed:border-primary"
                  onClick={() => composer.setIntent(value)}
                >
                  {t(`chat.selection.intent.${value}`)}
                </button>
              ))}
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-muted-foreground text-[11px] font-medium">
              {t('chat.selection.modeLabel')}
            </span>
            <div role="group" aria-label={t('chat.selection.modeLabel')} className="flex flex-wrap gap-1">
              <button
                type="button"
                aria-pressed={composer.mode === 'fresh'}
                disabled={isSending || composer.featureDisabled}
                className="border-border focus-visible:outline-ring rounded-md border px-2 py-1 text-xs focus-visible:outline-2 aria-pressed:bg-primary/15 aria-pressed:border-primary"
                onClick={() => composer.setMode('fresh')}
              >
                {t('chat.selection.mode.fresh')}
              </button>
              <button
                type="button"
                aria-pressed={composer.mode === 'continue'}
                disabled={
                  isSending || composer.featureDisabled || !composer.continueAvailable
                }
                className="border-border focus-visible:outline-ring rounded-md border px-2 py-1 text-xs focus-visible:outline-2 aria-pressed:bg-primary/15 aria-pressed:border-primary disabled:cursor-not-allowed disabled:opacity-60"
                onClick={() => composer.setMode('continue')}
              >
                {t('chat.selection.mode.continue')}
              </button>
            </div>
            <p className="text-muted-foreground text-[11px]">
              {t(`chat.selection.modeDisclosure.${composer.mode}`)}
            </p>
            {!composer.continueAvailable && composer.continueReasonKey !== null ? (
              <p className="text-muted-foreground text-[11px]" role="status">
                {t(composer.continueReasonKey)}{' '}
                <Link to="/chat" className="underline">
                  {t('chat.selection.continue.openChat')}
                </Link>
              </p>
            ) : null}
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-[11px] font-medium">
            <span>{t('chat.selection.targetCourse')}</span>
            <select
              value={composer.courseId ?? ''}
              disabled={isSending || composer.featureDisabled}
              className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
              onChange={(event) => composer.setCourseId(event.target.value || null)}
            >
              <option value="">{t('chat.selection.chooseCourse')}</option>
              {composer.courses.map((course) => (
                <option key={course.id} value={course.id}>
                  {course.title}
                </option>
              ))}
            </select>
          </label>
          <TargetNodeSelect
            courseId={composer.courseId}
            value={composer.nodeId}
            onChange={composer.setNodeId}
            label={t('chat.selection.targetNode')}
            disabled={isSending || composer.featureDisabled}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={
              isSending ||
              isPreviewing ||
              composer.selectionOversized ||
              composer.courseId === null ||
              composer.featureDisabled ||
              (composer.mode === 'continue' && !composer.continueAvailable)
            }
            onClick={() => void composer.runPreview()}
          >
            {isPreviewing ? <Spinner /> : null}
            {isPreviewing
              ? t('chat.selection.previewing')
              : preview !== null
                ? t('chat.selection.previewAgain')
                : t('chat.selection.preview')}
          </Button>
          <Button
            size="sm"
            disabled={!composer.canSend || isSending}
            onClick={() => void composer.send()}
          >
            {isSending ? <Spinner /> : null}
            {isSending
              ? t('chat.selection.sending')
              : t('chat.selection.approveSend')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={isSending}
            onClick={close}
          >
            {t('common.close')}
          </Button>
        </div>
        {isPreviewing ? (
          <p className="text-muted-foreground text-xs" role="status">
            {t('chat.selection.previewing')}
          </p>
        ) : null}
        {composer.busyError !== null ? (
          <p role="alert" className="text-warning text-xs">
            {composer.busyError === 'retry_capacity'
              ? t('chat.selection.busy.capacity')
              : t('chat.selection.busy.stream')}
          </p>
        ) : null}
        {composer.retryCloseWarning ? (
          <p role="alert" className="text-warning text-xs">
            {t('chat.selection.retryCloseWarning')}
          </p>
        ) : null}
        {composer.phase === 'error' && composer.previewError !== null ? (
          <div role="alert" className="border-danger/40 bg-danger/10 flex flex-col gap-1 rounded-md border p-2 text-xs">
            {composer.previewError.code === 'source_revision_stale' ? (
              <p className="font-semibold">{t('chat.selection.sourceChanged')}</p>
            ) : null}
            <p>{t(selectionErrorKey(composer.previewError.code))}</p>
            {composer.previewError.code === 'source_revision_stale' &&
            onReloadSource !== undefined ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  onReloadSource()
                  close()
                }}
              >
                {t('chat.selection.reloadSource')}
              </Button>
            ) : null}
            {composer.previewError.code === 'provider_unavailable' ? (
              providerSettingsLink
            ) : null}
            {composer.previewError.retryAfterSeconds !== null ? (
              <p className="text-muted-foreground">
                {t('chat.selection.retryAfter', {
                  seconds: composer.previewError.retryAfterSeconds,
                })}
              </p>
            ) : null}
            {composer.previewError.requestId !== null ? (
              <details className="text-muted-foreground">
                <summary>{t('chat.selection.errorDetails')}</summary>
                <code className="break-all">{composer.previewError.requestId}</code>
              </details>
            ) : null}
          </div>
        ) : null}
        {composer.phase === 'error' && composer.sendError !== null ? (
          <div role="alert" className="border-danger/40 bg-danger/10 flex flex-col gap-1 rounded-md border p-2 text-xs">
            {composer.sendError.failure.code === 'source_revision_stale' ? (
              <p className="font-semibold">{t('chat.selection.sourceChanged')}</p>
            ) : null}
            <p>{t(selectionErrorKey(composer.sendError.failure.code))}</p>
            {composer.sendError.failure.code === 'source_revision_stale' &&
            onReloadSource !== undefined ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  onReloadSource()
                  close()
                }}
              >
                {t('chat.selection.reloadSource')}
              </Button>
            ) : null}
            {composer.sendError.failure.code === 'provider_unavailable'
              ? providerSettingsLink
              : null}
            {composer.sendError.failure.requestId !== null ? (
              <details className="text-muted-foreground">
                <summary>{t('chat.selection.errorDetails')}</summary>
                <code className="break-all">{composer.sendError.failure.requestId}</code>
              </details>
            ) : null}
          </div>
        ) : null}
        {composer.phase === 'retryable' && composer.sendError !== null ? (
          <div role="alert" className="border-warning/40 bg-warning/10 flex flex-col gap-2 rounded-md border p-2 text-xs">
            <p>{t(selectionErrorKey(composer.sendError.failure.code))}</p>
            {composer.sendError.failure.retryAfterSeconds !== null ? (
              <p className="text-muted-foreground">
                {t('chat.selection.retryAfter', {
                  seconds: composer.sendError.failure.retryAfterSeconds,
                })}
              </p>
            ) : null}
            {composer.sendError.failure.requestId !== null ? (
              <details className="text-muted-foreground">
                <summary>{t('chat.selection.errorDetails')}</summary>
                <code className="break-all">{composer.sendError.failure.requestId}</code>
              </details>
            ) : null}
            <div className="flex flex-wrap gap-1">
              <Button size="sm" onClick={() => void composer.retrySend()}>
                {t('chat.selection.retrySend')}
              </Button>
              <Button size="sm" variant="ghost" onClick={composer.abandonSend}>
                {t('chat.selection.abandon')}
              </Button>
              {composer.retryKind === 'ambiguous' ? (
                <Link
                  to="/chat"
                  className="focus-visible:outline-ring inline-flex items-center rounded px-2 text-xs underline focus-visible:outline-2"
                >
                  {t('chat.selection.openChat')}
                </Link>
              ) : null}
            </div>
            {composer.sendError.failure.code === 'evidence_unavailable' &&
            composer.sendError.attempts >= 2 ? (
              <div className="flex flex-wrap gap-1">
                {onManualQuote !== undefined ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => triggerManualFallback(onManualQuote)}
                  >
                    {t('chat.selection.manualQuote')}
                  </Button>
                ) : null}
                {onManualCard !== undefined ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => triggerManualFallback(onManualCard)}
                  >
                    {t('chat.selection.manualCard')}
                  </Button>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}
        {preview !== null ? (
          <div className="flex flex-col gap-2 rounded-md border border-border p-3 text-xs">
            <div className="grid gap-1">
              <p>
                {preview.provider.available
                  ? t('chat.selection.provider.available', {
                      label: preview.provider.label ?? preview.provider.provider_key ?? '',
                    })
                  : t('chat.selection.provider.unavailable')}
              </p>
              {!preview.provider.available ? providerSettingsLink : null}
              <p className="text-muted-foreground">
                {t('chat.selection.disclosure.budget', {
                  allocated: preview.budget.prompt_allocated_bytes,
                  max: preview.budget.prompt_aggregate_max_bytes,
                })}
              </p>
              {preview.budget.truncated_selection ? (
                <p className="text-warning">
                  {t('chat.selection.disclosure.selectionTruncated')}
                </p>
              ) : null}
              {preview.budget.prompt_omitted ? (
                <p className="text-warning">
                  {t('chat.selection.disclosure.promptOmitted', {
                    count: preview.budget.prompt_omitted_count,
                  })}
                </p>
              ) : null}
              <p className="text-muted-foreground">
                {t('chat.selection.disclosure.history', {
                  mode: t(`chat.selection.mode.${preview.mode}`),
                  turns: preview.history.inherited_turns,
                  evidence: preview.history.inherited_evidence_count,
                })}
              </p>
              <p className="text-muted-foreground">
                {t('chat.selection.disclosure.retention')}
              </p>
            </div>
            {preview.evidence.source === 'source_selection' ? (
              <div
                className="bg-subtle border-border flex flex-col gap-1 rounded-md border p-2"
                data-testid="source-preview-evidence"
              >
                <p className="text-muted-foreground text-[11px] font-medium">
                  {t('chat.selection.previewServerQuote')}
                </p>
                <p className="font-medium">{preview.evidence.safe_label}</p>
                {(() => {
                  const locator = locatorSummary(
                    preview.evidence.locator,
                    { label: preview.evidence.safe_label },
                    t,
                  )
                  return locator !== null ? (
                    <p className="text-muted-foreground text-[11px]">
                      {t('chat.selection.previewLocator', { locator })}
                    </p>
                  ) : null
                })()}
                {preview.evidence.quote ? (
                  <p className="max-h-32 overflow-y-auto text-xs whitespace-pre-wrap break-words">
                    {preview.evidence.quote}
                  </p>
                ) : null}
              </div>
            ) : null}
            {preview.intent === 'theory' && theory !== null ? (
              <div className="flex flex-col gap-2">
                <h3 className="text-xs font-semibold">
                  {t('chat.selection.theory.usingPassages', {
                    count: passages.length,
                  })}
                </h3>
                {theory.retrieval_status === 'empty' ? (
                  <p role="status">{t('chat.selection.theory.empty')}</p>
                ) : null}
                {theory.retrieval_status === 'unavailable' ? (
                  <p role="alert" className="text-warning">
                    {t('chat.selection.theory.unavailable')}
                  </p>
                ) : null}
                {theory.degraded_reason ? (
                  <p role="status" className="text-warning">
                    {t(
                      `chat.selection.theory.degraded.${theory.degraded_reason}`,
                      { defaultValue: t('chat.selection.theory.degraded.generic') },
                    )}
                  </p>
                ) : null}
                {theory.omitted_due_to_budget > 0 ? (
                  <p role="status" className="text-warning">
                    {t('chat.selection.theory.omitted', {
                      count: theory.omitted_due_to_budget,
                    })}
                  </p>
                ) : null}
                {theory.excluded_count > 0 || composer.excludedChunkIds.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-muted-foreground">
                      {t('chat.selection.theory.excluded', {
                        count: composer.excludedChunkIds.length,
                      })}
                    </p>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={isPreviewing || isSending}
                      onClick={composer.restoreExcluded}
                    >
                      {t('chat.selection.theory.restore')}
                    </Button>
                  </div>
                ) : null}
                {composer.excludedChunkIds.length >= THEORY_MAX_EXCLUDED_CHUNKS ? (
                  <p role="status" className="text-warning">
                    {t('chat.selection.theory.exclusionCap', {
                      max: THEORY_MAX_EXCLUDED_CHUNKS,
                    })}
                  </p>
                ) : null}
                {passages.length > 0 ? (
                  <ul className="flex flex-col gap-2">
                    {passages.map((passage) => {
                      const locator = locatorSummary(
                        passage.locator,
                        { label: passage.safe_label ?? passage.title },
                        t,
                      )
                      const nodes = passage.linked_nodes ?? []
                      const concepts = passage.linked_concepts ?? []
                      const capReached =
                        composer.excludedChunkIds.length >=
                        THEORY_MAX_EXCLUDED_CHUNKS
                      return (
                        <li
                          key={`${passage.handle}-${passage.chunk_id}`}
                          className="bg-subtle border-border rounded-md border p-2"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div className="min-w-0">
                              <p className="font-medium">
                                <span>{passage.handle}</span>
                                <span aria-hidden> · </span>
                                <span>{passage.title}</span>
                              </p>
                              {locator !== null ? (
                                <p className="text-muted-foreground text-[11px]">
                                  {locator}
                                </p>
                              ) : null}
                            </div>
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={capReached || isPreviewing || isSending}
                              onClick={() => composer.removePassage(passage.chunk_id)}
                            >
                              {t('chat.selection.theory.remove', {
                                handle: passage.handle,
                              })}
                            </Button>
                          </div>
                          <p className="mt-1 text-xs whitespace-pre-wrap break-words">
                            {passage.excerpt}
                            {passage.truncated ? (
                              <span className="text-muted-foreground">
                                {' '}
                                {t('chat.evidence.quoteTruncated')}
                              </span>
                            ) : null}
                          </p>
                          <div className="mt-1 flex flex-wrap gap-1">
                            {nodes.map((node) => (
                              <span
                                key={`node-${node.id}`}
                                className="bg-primary/10 text-primary rounded-full px-2 py-0.5 text-[10px]"
                              >
                                {node.title}
                              </span>
                            ))}
                            {concepts.map((concept) => (
                              <span
                                key={`concept-${concept.id}`}
                                className="bg-subtle text-muted-foreground rounded-full px-2 py-0.5 text-[10px]"
                              >
                                {concept.name}
                              </span>
                            ))}
                            {nodes.length === 0 && concepts.length === 0 ? (
                              <span className="text-muted-foreground text-[10px]">
                                {t('chat.selection.theory.noLinkedConcept')}
                              </span>
                            ) : null}
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                ) : null}
                {theory.retrieval_status === 'ok' && passages.length === 0 ? (
                  <p role="status">{t('chat.selection.theory.allOmitted')}</p>
                ) : null}
                {theoryEmpty ? (
                  <div className="flex flex-wrap gap-1">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={isPreviewing || isSending}
                      onClick={() => {
                        composer.setIntent('ask')
                        void composer.runPreview({ intent: 'ask' })
                      }}
                    >
                      {t('chat.selection.theory.askWithoutTheory')}
                    </Button>
                  </div>
                ) : null}
              </div>
            ) : null}
            {!composer.hasApproval && !manualFallbackNeeded ? (
              <p role="status" className="text-warning">
                {t('chat.selection.approvalUnavailable')}
              </p>
            ) : null}
          </div>
        ) : null}
        {manualFallbackNeeded && (onManualQuote !== undefined || onManualCard !== undefined) ? (
          <div className="border-border bg-subtle flex flex-wrap items-center gap-2 rounded-md border p-2 text-xs">
            <p className="min-w-0 flex-1">{t('chat.selection.manualFallback')}</p>
            {onManualQuote !== undefined ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => triggerManualFallback(onManualQuote)}
              >
                {t('chat.selection.manualQuote')}
              </Button>
            ) : null}
            {onManualCard !== undefined ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => triggerManualFallback(onManualCard)}
              >
                {t('chat.selection.manualCard')}
              </Button>
            ) : null}
          </div>
        ) : null}
        {isSending ? (
          <p className="text-muted-foreground text-xs" role="status">
            {t('chat.selection.sending')}
          </p>
        ) : null}
      </div>
    </div>
  )
}
