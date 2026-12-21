import type { TFunction } from 'i18next'
import { Loader2 } from 'lucide-react'
import { useEffect, useId, useState, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Modal,
  ModalContent,
  ModalDescription,
  ModalHeader,
  ModalTitle,
} from '@/components/ui/modal'
import type {
  StagedSelectionPreview,
  StagedSelectionRetention,
} from '@/lib/api'
import {
  clientKindText,
  createdViaLabel,
} from '@/features/proposals/proposalUi'

import {
  formatCountdown,
  readPreviewLocatorParts,
  readPreviewSelection,
  secondsUntil,
  stageIntentLabel,
  stageSelectionKindLabel,
} from './stageSelectionUi'

export const STAGE_CONFIRM_DIALOG_CLASS =
  'stage-confirm-dialog [&>button[aria-label]]:inline-flex [&>button[aria-label]]:min-h-11 [&>button[aria-label]]:min-w-11 [&>button[aria-label]]:items-center [&>button[aria-label]]:justify-center'

export function useStageCountdown(expiresAt: string | null | undefined): {
  remainingSeconds: number
  expired: boolean
} {
  const [nowMs, setNowMs] = useState(() => Date.now())
  useEffect(() => {
    setNowMs(Date.now())
    if (expiresAt === null || expiresAt === undefined) return
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [expiresAt])
  const remainingSeconds = secondsUntil(expiresAt, nowMs)
  const expired =
    expiresAt !== null &&
    expiresAt !== undefined &&
    expiresAt.length > 0 &&
    remainingSeconds <= 0
  return { remainingSeconds, expired }
}

export function saveActionLabel(
  retention: StagedSelectionRetention,
  t: TFunction,
): string {
  if (retention === 'reference_only') return t('selections.saveReferenceOnly')
  if (retention === 'redacted') return t('selections.saveRedacted')
  return t('selections.saveExcerpt')
}

function retentionHelpKey(retention: StagedSelectionRetention): string {
  if (retention === 'reference_only') {
    return 'selections.retention.help.reference_only'
  }
  if (retention === 'redacted') return 'selections.retention.help.redacted'
  return 'selections.retention.help.excerpt'
}

export function StageClaimPreview({
  preview,
  retention,
  onRetentionChange,
  onRequestSave,
  onRequestDiscard,
  busy,
  sectionRef,
}: {
  preview: StagedSelectionPreview
  retention: StagedSelectionRetention
  onRetentionChange: (retention: StagedSelectionRetention) => void
  onRequestSave: () => void
  onRequestDiscard: () => void
  busy: boolean
  sectionRef?: Ref<HTMLElement>
}) {
  const { t } = useTranslation()
  const baseId = useId()
  const retentionLegendId = `${baseId}-retention`
  const selection = readPreviewSelection(preview.selection)
  const excerptDisabled =
    selection.redacted || selection.text.trim().length === 0
  const locatorParts = readPreviewLocatorParts(selection.locator)
  const locatorText =
    locatorParts === null
      ? null
      : [
          t('selections.preview.locatorExternal'),
          locatorParts.lineStart !== null &&
          locatorParts.columnStart !== null &&
          locatorParts.lineEnd !== null &&
          locatorParts.columnEnd !== null
            ? t('selections.preview.locatorLines', {
                startLine: locatorParts.lineStart,
                startColumn: locatorParts.columnStart,
                endLine: locatorParts.lineEnd,
                endColumn: locatorParts.columnEnd,
              })
            : null,
          locatorParts.revision === 'snapshot'
            ? t('selections.preview.revisionSnapshot')
            : locatorParts.revision === 'unsaved'
              ? t('selections.preview.revisionUnsaved')
              : null,
          locatorParts.unitId !== null
            ? t('selections.preview.locatorUnit', { unit: locatorParts.unitId })
            : null,
        ]
          .filter((part): part is string => part !== null)
          .join(' · ')
  const { remainingSeconds, expired } = useStageCountdown(preview.expires_at)
  const hasHint =
    (preview.suggested_course_id ?? null) !== null ||
    (preview.suggested_node_id ?? null) !== null
  const clientId = preview.client.client_id

  return (
    <section
      ref={sectionRef}
      tabIndex={-1}
      aria-label={t('selections.preview.title')}
      data-testid="stage-claim-preview"
      className="border-border bg-surface focus-visible:outline-ring space-y-4 rounded-lg border p-4 focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      <div
        role="note"
        data-testid="stage-preview-disclosure"
        className="border-border bg-subtle rounded-md border p-3 text-xs"
      >
        {t('selections.preview.disclosure', { client: clientId })}
      </div>

      {selection.redacted ? (
        <p
          data-testid="stage-preview-redacted"
          className="border-warning/40 bg-warning/10 rounded-md border p-2 text-xs font-medium"
        >
          {t('selections.preview.redactedByClient')}
        </p>
      ) : null}

      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.client')}:
          </dt>
          <dd>
            <bdi>{clientId}</bdi>
          </dd>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.clientKind')}:
          </dt>
          <dd>{clientKindText(preview.client.client_kind, t)}</dd>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.createdVia')}:
          </dt>
          <dd>{createdViaLabel(preview.created_via, t)}</dd>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.intent')}:
          </dt>
          <dd>{stageIntentLabel(preview.intent, t)}</dd>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.selectionKind')}:
          </dt>
          <dd>{stageSelectionKindLabel(selection.kind, t)}</dd>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-1">
          <dt className="text-muted-foreground">
            {t('selections.preview.expires')}:
          </dt>
          <dd>
            <span
              role="timer"
              data-testid="stage-preview-countdown"
              aria-label={t('selections.preview.timeRemainingAria', {
                time: formatCountdown(remainingSeconds),
              })}
              className={expired ? 'text-danger font-medium' : 'tabular-nums'}
            >
              {expired
                ? t('selections.status.expired')
                : formatCountdown(remainingSeconds)}
            </span>
          </dd>
        </div>
      </dl>

      {selection.label !== null ? (
        <div className="space-y-1">
          <h3 className="text-muted-foreground text-xs font-medium">
            {t('selections.preview.label')}
          </h3>
          <p className="text-sm font-medium break-words">
            <bdi>{selection.label}</bdi>
          </p>
        </div>
      ) : null}

      {preview.question !== null && preview.question !== undefined ? (
        <div className="space-y-1">
          <h3 className="text-muted-foreground text-xs font-medium">
            {t('selections.preview.question')}
          </h3>
          <pre
            tabIndex={0}
            aria-label={t('selections.preview.questionScrollLabel')}
            className="bg-subtle border-border focus-visible:outline-ring max-h-40 overflow-y-auto rounded-md border p-2 font-sans text-xs whitespace-pre-wrap break-words focus-visible:outline-2 focus-visible:outline-offset-2"
          >
            {preview.question}
          </pre>
        </div>
      ) : null}

      <div className="space-y-1">
        <h3 className="text-muted-foreground text-xs font-medium">
          {t('selections.preview.selectionText')}
        </h3>
        <pre
          tabIndex={0}
          aria-label={t('selections.preview.selectionScrollLabel')}
          data-testid="stage-selection-text"
          className="bg-subtle border-border focus-visible:outline-ring max-h-64 overflow-y-auto rounded-md border p-3 font-mono text-xs whitespace-pre-wrap break-words focus-visible:outline-2 focus-visible:outline-offset-2"
        >
          {selection.text}
        </pre>
        {selection.language !== null ? (
          <p className="text-muted-foreground text-[11px]">
            {t('selections.preview.language', { language: selection.language })}
          </p>
        ) : null}
      </div>

      <div className="space-y-1" data-testid="stage-preview-locator">
        <h3 className="text-muted-foreground text-xs font-medium">
          {t('selections.preview.locator')}
        </h3>
        <p className="text-xs">
          {locatorText ?? t('selections.preview.noLocator')}
        </p>
        {locatorText !== null ? (
          <p className="text-muted-foreground text-[11px]">
            {t('selections.preview.locatorUnresolved')}
          </p>
        ) : null}
      </div>

      {hasHint ? (
        <div
          data-testid="stage-preview-target-hint"
          className="border-border bg-subtle space-y-1 rounded-md border p-3 text-xs"
        >
          <p className="font-medium">
            {t('selections.preview.targetHint')}
          </p>
          {preview.suggested_course_id !== null &&
          preview.suggested_course_id !== undefined ? (
            <p className="text-muted-foreground">
              {t('selections.preview.suggestedCourse')}:{' '}
              <code dir="ltr" className="font-mono break-all">
                <bdi>{preview.suggested_course_id}</bdi>
              </code>
            </p>
          ) : null}
          {preview.suggested_node_id !== null &&
          preview.suggested_node_id !== undefined ? (
            <p className="text-muted-foreground">
              {t('selections.preview.suggestedNode')}:{' '}
              <code dir="ltr" className="font-mono break-all">
                <bdi>{preview.suggested_node_id}</bdi>
              </code>
            </p>
          ) : null}
        </div>
      ) : null}

      <fieldset
        aria-labelledby={retentionLegendId}
        className="space-y-2"
        disabled={busy || expired}
      >
        <legend id={retentionLegendId} className="text-sm font-medium">
          {t('selections.retention.legend')}
        </legend>
        {(['excerpt', 'reference_only', 'redacted'] as const).map((value) => {
          const inputId = `${baseId}-retention-${value}`
          const helpId = `${baseId}-retention-help-${value}`
          return (
            <div key={value} className="space-y-0.5">
              <label
                htmlFor={inputId}
                className="flex min-h-11 items-center gap-2 text-sm"
              >
                <input
                  id={inputId}
                  type="radio"
                  name={`${baseId}-retention`}
                  value={value}
                  checked={retention === value}
                  onChange={() => onRetentionChange(value)}
                  aria-describedby={helpId}
                  disabled={
                    busy || expired || (value === 'excerpt' && excerptDisabled)
                  }
                />
                <span>{t(`selections.retention.${value}`)}</span>
              </label>
              <p
                id={helpId}
                className="text-muted-foreground ps-6 text-xs"
              >
                {t(retentionHelpKey(value))}
              </p>
            </div>
          )
        })}
      </fieldset>

      {expired ? (
        <p role="status" className="text-warning text-xs">
          {t('selections.preview.expiredHint')}
        </p>
      ) : null}

      <div className="border-border flex flex-wrap gap-2 border-t pt-3">
        <Button
          type="button"
          className="min-h-11"
          disabled={busy || expired || (retention === 'excerpt' && excerptDisabled)}
          onClick={onRequestSave}
          data-testid="stage-save"
        >
          {saveActionLabel(retention, t)}
        </Button>
        <Button
          type="button"
          variant="destructive"
          className="min-h-11"
          disabled={busy}
          onClick={onRequestDiscard}
          data-testid="stage-discard"
        >
          {t('selections.discard')}
        </Button>
      </div>
    </section>
  )
}

export type StageConfirmRequest =
  | {
      kind: 'save'
      retention: StagedSelectionRetention
      clientId: string
    }
  | { kind: 'discard' }

export function StageConfirmDialog({
  request,
  pending,
  onCancel,
  onConfirm,
  onClosed,
}: {
  request: StageConfirmRequest | null
  pending: boolean
  onCancel: () => void
  onConfirm: () => void
  onClosed?: () => void
}) {
  const { t } = useTranslation()
  if (request === null) return null
  const saving = request.kind === 'save'
  const title = saving
    ? t('selections.confirm.saveTitle')
    : t('selections.confirm.discardTitle')
  const description = saving
    ? t('selections.confirm.saveBody', { client: request.clientId })
    : t('selections.confirm.discardBody')
  const confirmLabel = saving
    ? pending
      ? t('selections.saving')
      : saveActionLabel(request.retention, t)
    : pending
      ? t('selections.discarding')
      : t('selections.discard')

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
        className={STAGE_CONFIRM_DIALOG_CLASS}
        data-testid="stage-confirm-dialog"
        aria-busy={pending || undefined}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          onClosed?.()
        }}
      >
        <ModalHeader>
          <ModalTitle className="text-base">{title}</ModalTitle>
          <ModalDescription>{description}</ModalDescription>
        </ModalHeader>
        {saving ? (
          <p className="text-muted-foreground px-6 text-xs">
            {t(retentionHelpKey(request.retention))}
          </p>
        ) : null}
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
            variant={saving ? 'default' : 'destructive'}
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
