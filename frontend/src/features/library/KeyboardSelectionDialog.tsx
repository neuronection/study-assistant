import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { restoreDialogFocus, trapDialogTab } from '@/lib/dialogFocus'
import {
  KEYBOARD_SELECTION_TEXT_MAX_BYTES,
  SELECTION_MAX_TEXT_BYTES,
  truncateUtf8Bytes,
  utf8ByteLength,
} from '@/lib/selectionLabel'

export function KeyboardSelectionDialog({
  open,
  text,
  onClose,
  onUseText,
}: {
  open: boolean
  text: string
  onClose: () => void
  onUseText: (text: string) => void
}) {
  const { t } = useTranslation()
  const titleId = useId()
  const descriptionId = useId()
  const textareaId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const [selected, setSelected] = useState('')
  const bounded = useMemo(
    () => truncateUtf8Bytes(text, KEYBOARD_SELECTION_TEXT_MAX_BYTES),
    [text],
  )
  const selectedBytes = useMemo(() => utf8ByteLength(selected), [selected])
  const oversized = selectedBytes > SELECTION_MAX_TEXT_BYTES
  const hasSelection = selected.length > 0

  useEffect(() => {
    if (!open) {
      setSelected('')
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null
    setSelected('')
    textareaRef.current?.focus()
  }, [open])

  const restoreFocus = () => {
    restoreDialogFocus(originRef.current)
  }

  const closeAndRestore = () => {
    setSelected('')
    restoreFocus()
    onClose()
  }

  if (!open) {
    return null
  }

  const readSelection = () => {
    const element = textareaRef.current
    if (element === null) {
      setSelected('')
      return
    }
    const start = element.selectionStart ?? 0
    const end = element.selectionEnd ?? 0
    if (end <= start) {
      setSelected('')
      return
    }
    setSelected(element.value.slice(start, end))
  }

  const useSelected = () => {
    if (!hasSelection || oversized) {
      return
    }
    const exact = selected
    setSelected('')
    restoreFocus()
    onUseText(exact)
    onClose()
  }

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4"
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
        aria-describedby={descriptionId}
        className="bg-surface border-border flex max-h-[85vh] w-full max-w-2xl flex-col gap-3 rounded-lg border p-4 shadow-[var(--as-shadow-3)]"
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
          {t('library.keyboardSelection.title')}
        </h2>
        <p id={descriptionId} className="text-muted-foreground text-xs">
          {t('library.keyboardSelection.hint')}
        </p>
        {bounded.truncated ? (
          <p className="text-warning text-xs" role="status">
            {t('library.keyboardSelection.truncated', {
              omitted: bounded.omittedBytes,
            })}
          </p>
        ) : null}
        <label htmlFor={textareaId} className="sr-only">
          {t('library.keyboardSelection.textLabel')}
        </label>
        <textarea
          ref={textareaRef}
          id={textareaId}
          readOnly
          value={bounded.text}
          rows={14}
          spellCheck={false}
          aria-describedby={descriptionId}
          className="bg-surface border-border focus-visible:outline-ring min-h-[16rem] w-full resize-none rounded-md border p-2 font-mono text-xs focus-visible:outline-2 focus-visible:outline-offset-1"
          onSelect={readSelection}
          onKeyUp={readSelection}
          onMouseUp={readSelection}
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-muted-foreground text-xs" role="status" aria-live="polite">
            {hasSelection
              ? t('library.keyboardSelection.selectedSummary', {
                  count: selected.length,
                  bytes: selectedBytes,
                })
              : t('library.keyboardSelection.noSelection')}
          </p>
          {oversized ? (
            <p className="text-danger text-xs" role="alert">
              {t('library.keyboardSelection.tooLarge', {
                max: SELECTION_MAX_TEXT_BYTES,
              })}
            </p>
          ) : null}
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={closeAndRestore}>
            {t('common.cancel')}
          </Button>
          <Button
            size="sm"
            disabled={!hasSelection || oversized}
            onClick={useSelected}
          >
            {t('library.keyboardSelection.useSelected')}
          </Button>
        </div>
      </div>
    </div>
  )
}
