import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { restoreDialogFocus, trapDialogTab } from '@/lib/dialogFocus'
import { SOURCE_SELECTION_MAX_BYTES } from '@/lib/selectionLabel'
import {
  lineRangeToUtf16,
  selectionRangeFromUtf16,
  uniqueSubstringRange,
  type SourceMapping,
  type SourceSelectionRange,
} from '@/lib/sourceOffsets'

type Mode = 'lines' | 'substring'

type SelectionResult =
  | { ok: true; range: SourceSelectionRange }
  | { ok: false; errorKey: string }

export function SourceKeyboardSelectionDialog({
  open,
  mapping,
  formatLabel,
  onClose,
  onUseRange,
}: {
  open: boolean
  mapping: SourceMapping
  formatLabel: string
  onClose: () => void
  onUseRange: (startUtf16: number, endUtf16: number) => void
}) {
  const { t } = useTranslation()
  const titleId = useId()
  const descriptionId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const startLineRef = useRef<HTMLInputElement>(null)
  const originRef = useRef<HTMLElement | null>(null)
  const [mode, setMode] = useState<Mode>('lines')
  const [startLine, setStartLine] = useState('1')
  const [endLine, setEndLine] = useState('1')
  const [substring, setSubstring] = useState('')
  const [touched, setTouched] = useState(false)

  useEffect(() => {
    if (!open) {
      return
    }
    originRef.current =
      document.activeElement instanceof HTMLElement &&
      document.activeElement !== document.body
        ? document.activeElement
        : null
    setMode('lines')
    setStartLine('1')
    setEndLine('1')
    setSubstring('')
    setTouched(false)
    startLineRef.current?.focus()
  }, [open])

  const result = useMemo<SelectionResult | null>(() => {
    if (mode === 'lines') {
      if (!/^\d+$/.test(startLine) || !/^\d+$/.test(endLine)) {
        return { ok: false, errorKey: 'source.keyboard.boundsError' }
      }
      const start = Number(startLine)
      const end = Number(endLine)
      const lineResult = lineRangeToUtf16(mapping, start, end)
      if (!lineResult.ok) {
        if (lineResult.reason === 'bounds') {
          return { ok: false, errorKey: 'source.keyboard.boundsError' }
        }
        if (lineResult.reason === 'order') {
          return { ok: false, errorKey: 'source.keyboard.orderError' }
        }
        return { ok: false, errorKey: 'source.keyboard.emptySelection' }
      }
      const range = selectionRangeFromUtf16(
        mapping,
        lineResult.startUtf16,
        lineResult.endUtf16,
      )
      if (!range.ok) {
        return {
          ok: false,
          errorKey:
            range.reason === 'crlf_boundary' ||
            range.reason === 'invalid_boundary'
              ? 'source.invalidRange'
              : 'source.keyboard.emptySelection',
        }
      }
      if (range.range.oversized) {
        return { ok: false, errorKey: 'source.selectionTooLarge' }
      }
      return { ok: true, range: range.range }
    }
    if (substring.length === 0) {
      return touched
        ? { ok: false, errorKey: 'source.keyboard.emptySelection' }
        : null
    }
    const found = uniqueSubstringRange(mapping, substring)
    if (!found.ok) {
      const key =
        found.reason === 'not_found'
          ? 'source.keyboard.notFoundError'
          : found.reason === 'ambiguous'
            ? 'source.keyboard.notUniqueError'
            : 'source.keyboard.emptySelection'
      return { ok: false, errorKey: key }
    }
    const range = selectionRangeFromUtf16(mapping, found.startUtf16, found.endUtf16)
    if (!range.ok) {
      return {
        ok: false,
        errorKey:
          range.reason === 'crlf_boundary' ||
          range.reason === 'invalid_boundary'
            ? 'source.invalidRange'
            : 'source.keyboard.emptySelection',
      }
    }
    if (range.range.oversized) {
      return { ok: false, errorKey: 'source.selectionTooLarge' }
    }
    return { ok: true, range: range.range }
  }, [endLine, mapping, mode, startLine, substring, touched])

  if (!open) {
    return null
  }

  const closeAndRestore = () => {
    restoreDialogFocus(originRef.current)
    onClose()
  }

  const useSelection = () => {
    if (result === null || !result.ok) {
      return
    }
    const start = result.range.startUtf16
    const end = result.range.endUtf16
    restoreDialogFocus(originRef.current)
    onUseRange(start, end)
    onClose()
  }

  const summary =
    result !== null && result.ok
      ? mode === 'lines'
        ? t('source.keyboard.rangeSummary', {
            startLine: result.range.lineStart,
            endLine: result.range.lastLine,
            bytes: result.range.bytes,
          })
        : t('source.keyboard.substringSummary', {
            line: result.range.lineStart,
            bytes: result.range.bytes,
          })
      : t('source.keyboard.noSelection')

  const errorKey = result !== null && !result.ok ? result.errorKey : null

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
          {t('source.keyboard.title')}
        </h2>
        <p id={descriptionId} className="text-muted-foreground text-xs">
          {t('source.keyboard.description', {
            format: formatLabel,
            lines: mapping.lineCount,
          })}
        </p>
        <div
          role="group"
          aria-label={t('source.keyboard.modeLabel')}
          className="flex flex-wrap gap-1"
        >
          <button
            type="button"
            aria-pressed={mode === 'lines'}
            className="border-border focus-visible:outline-ring rounded-md border px-2 py-1 text-xs focus-visible:outline-2 aria-pressed:bg-primary/15 aria-pressed:border-primary"
            onClick={() => {
              setMode('lines')
              setTouched(false)
              startLineRef.current?.focus()
            }}
          >
            {t('source.keyboard.modeLines')}
          </button>
          <button
            type="button"
            aria-pressed={mode === 'substring'}
            className="border-border focus-visible:outline-ring rounded-md border px-2 py-1 text-xs focus-visible:outline-2 aria-pressed:bg-primary/15 aria-pressed:border-primary"
            onClick={() => {
              setMode('substring')
              setTouched(false)
            }}
          >
            {t('source.keyboard.modeSubstring')}
          </button>
        </div>
        {mode === 'lines' ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-[11px] font-medium">
              <span>{t('source.keyboard.startLine')}</span>
              <input
                ref={startLineRef}
                type="number"
                min={1}
                max={mapping.lineCount}
                value={startLine}
                className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
                onChange={(event) => {
                  setTouched(true)
                  setStartLine(event.target.value)
                }}
              />
            </label>
            <label className="flex flex-col gap-1 text-[11px] font-medium">
              <span>{t('source.keyboard.endLine')}</span>
              <input
                type="number"
                min={1}
                max={mapping.lineCount}
                value={endLine}
                className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
                onChange={(event) => {
                  setTouched(true)
                  setEndLine(event.target.value)
                }}
              />
            </label>
          </div>
        ) : (
          <label className="flex flex-col gap-1 text-[11px] font-medium">
            <span>{t('source.keyboard.substringLabel')}</span>
            <input
              value={substring}
              placeholder={t('source.keyboard.substringPlaceholder')}
              className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2"
              onChange={(event) => {
                setTouched(true)
                setSubstring(event.target.value)
              }}
            />
          </label>
        )}
        {errorKey !== null ? (
          <p role="alert" className="text-danger text-xs">
            {t(errorKey, {
              max:
                errorKey === 'source.selectionTooLarge'
                  ? SOURCE_SELECTION_MAX_BYTES
                  : mapping.lineCount,
            })}
          </p>
        ) : null}
        <p className="text-muted-foreground text-xs" role="status" aria-live="polite">
          {summary}
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={closeAndRestore}>
            {t('source.keyboard.cancel')}
          </Button>
          <Button
            size="sm"
            disabled={result === null || !result.ok}
            onClick={useSelection}
          >
            {t('source.keyboard.useSelection')}
          </Button>
        </div>
      </div>
    </div>
  )
}
