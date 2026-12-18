import { useEffect, useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { restoreDialogFocus, trapDialogTab } from '@/lib/dialogFocus'

export function NotebookUploadWarningDialog({
  open,
  notebookNames,
  onCancel,
  onContinue,
}: {
  open: boolean
  notebookNames: string[]
  onCancel: () => void
  onContinue: () => void
}) {
  const { t } = useTranslation()
  const titleId = useId()
  const descriptionId = useId()
  const detailId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const originRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement &&
      document.activeElement !== document.body
        ? document.activeElement
        : null
    dialogRef.current
      ?.querySelector<HTMLButtonElement>('[data-notebook-warning-cancel]')
      ?.focus()
  }, [open])

  if (!open) {
    return null
  }

  const closeAndRestore = () => {
    const origin = originRef.current
    restoreDialogFocus(origin)
    onCancel()
  }

  return (
    <div
      className="fixed inset-0 z-[90] flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          closeAndRestore()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={`${descriptionId} ${detailId}`}
        data-testid="notebook-upload-warning-dialog"
        className="bg-surface border-border flex max-h-[85vh] w-full max-w-lg flex-col gap-3 overflow-y-auto rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            closeAndRestore()
            return
          }
          if (event.key === 'Tab') {
            trapDialogTab(event, dialogRef.current)
          }
        }}
      >
        <h2 id={titleId} className="text-sm font-semibold">
          {t('library.notebookUploadWarning.title')}
        </h2>
        <p id={descriptionId} className="text-muted-foreground text-xs">
          {t('library.notebookUploadWarning.body')}
        </p>
        <p id={detailId} className="text-warning text-xs">
          {t('library.notebookUploadWarning.noLocalStripping')}
        </p>
        {notebookNames.length > 0 ? (
          <p className="bg-subtle border-border rounded-md border p-2 text-xs break-all">
            {t('library.notebookUploadWarning.files', {
              names: notebookNames.join(', '),
            })}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button
            data-notebook-warning-cancel=""
            type="button"
            variant="ghost"
            size="sm"
            onClick={closeAndRestore}
          >
            {t('library.notebookUploadWarning.cancel')}
          </Button>
          <Button
            type="button"
            size="sm"
            onClick={() => {
              const origin = originRef.current
              restoreDialogFocus(origin)
              onContinue()
            }}
          >
            {t('library.notebookUploadWarning.continue')}
          </Button>
        </div>
      </div>
    </div>
  )
}
