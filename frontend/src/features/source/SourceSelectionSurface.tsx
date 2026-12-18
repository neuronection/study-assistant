import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { SelectionComposer } from '@/features/chat/selection/SelectionComposer'
import { ManualCardDialog } from '@/features/chat/selection/ManualCardDialog'
import { QuoteIntoNoteDialog } from '@/features/chat/selection/QuoteIntoNoteDialog'
import type { SelectionComposerSource } from '@/features/chat/selection/useSelectionComposer'
import {
  SOURCE_SELECTION_MAX_BYTES,
  formatCopyReference,
} from '@/lib/selectionLabel'
import {
  selectionRangeFromUtf16,
  type SourceMapping,
  type SourceSelectionRange,
} from '@/lib/sourceOffsets'
import type { SourceSelectionRef } from '@/lib/sourceLocator'
import { SelectionActionMenu } from '@/features/library/SelectionActionMenu'
import { SelectionToolbar } from '@/features/library/SelectionToolbar'
import {
  buildSelectionActions,
  makeActiveSelection,
  registerSelectionActionHandler,
  useSelectionStore,
  type ActiveSelection,
  type SelectionActionId,
} from '@/features/library/selectionActions'
import type { TurnIntent } from '@/lib/api'
import { SourceKeyboardSelectionDialog } from './SourceKeyboardSelectionDialog'

interface SourceCapture {
  selection: ActiveSelection
  top: number
  left: number
}

interface MenuState {
  selection: ActiveSelection
  top: number
  left: number
  origin: 'capture' | 'stored' | 'keyboard'
}

interface DialogSelection {
  selection: ActiveSelection
  source: SelectionComposerSource
  noteId?: string | null
  intent?: TurnIntent
}

function offsetWithin(root: Node, container: Node, offset: number): number | null {
  if (container !== root && !root.contains(container)) {
    return null
  }
  try {
    const probe = document.createRange()
    probe.setStart(root, 0)
    probe.setEnd(container, offset)
    return probe.toString().length
  } catch {
    return null
  }
}

function selectionGeometry(
  container: HTMLElement,
  range: Range,
): { top: number; left: number } {
  if (typeof range.getBoundingClientRect === 'function') {
    const rect = range.getBoundingClientRect()
    if (rect.width > 0 || rect.height > 0 || rect.top !== 0 || rect.left !== 0) {
      return { top: rect.bottom + 6, left: rect.left }
    }
  }
  const hostRect = container.getBoundingClientRect()
  return { top: hostRect.top + 40, left: hostRect.left + 40 }
}

export function SourceSelectionSurface({
  materialId,
  materialTitle,
  courseId,
  nodeId = null,
  noteId = null,
  revisionId,
  revisionKey,
  unitKey,
  mapping,
  formatLabel,
  textRef,
  onQuoteSelection,
  quotePending = false,
  quotePendingReasonKey = 'study.notePendingQuoteReason',
  onReloadSource,
  regionLabel,
  keyboardButtonLabel,
  children,
}: {
  materialId: string
  materialTitle: string
  courseId: string | null
  nodeId?: string | null
  noteId?: string | null
  revisionId: string
  revisionKey: string
  unitKey: string
  mapping: SourceMapping
  formatLabel: string
  textRef: RefObject<HTMLElement | null>
  onQuoteSelection?: (text: string) => boolean | Promise<boolean>
  quotePending?: boolean
  quotePendingReasonKey?: string
  onReloadSource?: () => void
  regionLabel?: string
  keyboardButtonLabel?: string
  children: ReactNode
}) {
  const { t } = useTranslation()
  const hintId = useId()
  const summaryId = useId()
  const contentRef = useRef<HTMLDivElement>(null)
  const savedRangeRef = useRef<Range | null>(null)
  const savedFocusRef = useRef<HTMLElement | null>(null)
  const disposedRef = useRef(false)
  const scheduledRef = useRef(false)
  const [capture, setCapture] = useState<SourceCapture | null>(null)
  const [menu, setMenu] = useState<MenuState | null>(null)
  const [keyboardOpen, setKeyboardOpen] = useState(false)
  const [composer, setComposer] = useState<DialogSelection | null>(null)
  const [quoteDialog, setQuoteDialog] = useState<DialogSelection | null>(null)
  const [cardDialog, setCardDialog] = useState<DialogSelection | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const [rangeInvalidKey, setRangeInvalidKey] = useState<string | null>(null)
  const activeStored = useSelectionStore((state) => state.active)
  const setActiveStored = useSelectionStore((state) => state.setActive)
  const clearActive = useSelectionStore((state) => state.clearActive)
  const clearUnitSelection = useCallback(() => {
    const stored = useSelectionStore.getState().active
    if (
      stored?.source.materialId === materialId &&
      (stored.source.source?.unitKey ?? null) === unitKey
    ) {
      clearActive()
    }
  }, [clearActive, materialId, unitKey])
  const actionRef = useRef<(action: SelectionActionId, selection: ActiveSelection) => void>(
    () => undefined,
  )
  const menuRef = useRef<MenuState | null>(null)
  menuRef.current = menu

  const quoteBlockedReasonKey = quotePending ? quotePendingReasonKey : null
  const openNoteId =
    noteId !== undefined && noteId !== null && onQuoteSelection !== undefined
      ? noteId
      : null

  const sourceContext = useMemo(
    () => ({
      materialId,
      title: materialTitle,
      courseId,
      nodeId,
      extractionVersion: null,
      canEdit: false,
      canHighlight: false,
      hasOpenNote: openNoteId !== null,
      noteId: noteId ?? null,
      quoteBlockedReasonKey,
    }),
    [
      materialId,
      materialTitle,
      courseId,
      nodeId,
      openNoteId,
      noteId,
      quoteBlockedReasonKey,
    ],
  )

  const buildSelection = useCallback(
    (range: SourceSelectionRange): ActiveSelection => {
      const source: SourceSelectionRef = {
        materialId,
        revisionId,
        revisionKey,
        unitKey,
        startByte: range.startByte,
        endByte: range.endByte,
      }
      return makeActiveSelection(range.text, { ...sourceContext, source })
    },
    [materialId, revisionId, revisionKey, unitKey, sourceContext],
  )

  const readSelection = useCallback((): SourceCapture | null => {
    const container = contentRef.current
    const textElement = textRef.current
    if (container === null || textElement === null) {
      return null
    }
    const selection = window.getSelection()
    if (
      selection === null ||
      selection.isCollapsed ||
      selection.rangeCount === 0
    ) {
      return null
    }
    const range = selection.getRangeAt(0)
    const startOffset = offsetWithin(
      textElement,
      range.startContainer,
      range.startOffset,
    )
    const endOffset = offsetWithin(
      textElement,
      range.endContainer,
      range.endOffset,
    )
    if (startOffset === null || endOffset === null || endOffset <= startOffset) {
      return null
    }
    const mapped = selectionRangeFromUtf16(mapping, startOffset, endOffset)
    if (!mapped.ok) {
      if (mapped.reason === 'empty') {
        return null
      }
      setRangeInvalidKey(
        mapped.reason === 'crlf_boundary' || mapped.reason === 'invalid_boundary'
          ? 'source.invalidRange'
          : 'source.selectionInvalid',
      )
      return null
    }
    setRangeInvalidKey(null)
    savedRangeRef.current = range.cloneRange()
    const active = document.activeElement
    savedFocusRef.current =
      active instanceof HTMLElement &&
      (container.contains(active) || active === container)
        ? active
        : container
    const coords = selectionGeometry(container, range)
    return {
      selection: buildSelection(mapped.range),
      top: coords.top,
      left: coords.left,
    }
  }, [buildSelection, mapping, textRef])

  const captureNow = useCallback(() => {
    if (disposedRef.current) {
      return
    }
    const next = readSelection()
    setCapture(next)
    if (next !== null) {
      setActiveStored(next.selection)
    } else if (menuRef.current === null) {
      const stored = useSelectionStore.getState().active
      if (
        stored?.source.source != null &&
        stored.source.materialId === materialId &&
        stored.source.source.unitKey === unitKey
      ) {
        clearActive()
      }
    }
  }, [clearActive, materialId, readSelection, setActiveStored, unitKey])

  const scheduleCapture = useCallback(() => {
    if (scheduledRef.current || disposedRef.current) {
      return
    }
    scheduledRef.current = true
    queueMicrotask(() => {
      scheduledRef.current = false
      captureNow()
    })
  }, [captureNow])

  useEffect(() => {
    disposedRef.current = false
    const insideSelectionUi = (target: EventTarget | null): boolean => {
      const active =
        target instanceof HTMLElement ? target : document.activeElement
      return (
        active instanceof HTMLElement &&
        active.closest('[data-selection-ui]') !== null
      )
    }
    const onSelectionChange = () => {
      if (
        contentRef.current === null ||
        insideSelectionUi(document.activeElement)
      ) {
        return
      }
      const selection = window.getSelection()
      if (selection === null || selection.isCollapsed) {
        setCapture(null)
        return
      }
      scheduleCapture()
    }
    const onKeyUp = (event: KeyboardEvent) => {
      if (insideSelectionUi(event.target)) {
        return
      }
      scheduleCapture()
    }
    const onMouseUp = (event: MouseEvent) => {
      if (insideSelectionUi(event.target)) {
        return
      }
      captureNow()
    }
    const onFocusIn = (event: FocusEvent) => {
      const container = contentRef.current
      if (
        container !== null &&
        event.target instanceof HTMLElement &&
        (container.contains(event.target) || event.target === container)
      ) {
        savedFocusRef.current = event.target
      }
    }
    document.addEventListener('mouseup', onMouseUp)
    document.addEventListener('keyup', onKeyUp)
    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('focusin', onFocusIn)
    return () => {
      disposedRef.current = true
      document.removeEventListener('mouseup', onMouseUp)
      document.removeEventListener('keyup', onKeyUp)
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('focusin', onFocusIn)
    }
  }, [captureNow, scheduleCapture])

  useEffect(
    () => () => {
      clearUnitSelection()
    },
    [clearUnitSelection],
  )

  const restoreSelection = useCallback(() => {
    const focusTarget = savedFocusRef.current ?? contentRef.current
    if (focusTarget !== null && document.contains(focusTarget)) {
      focusTarget.focus?.()
    }
    const range = savedRangeRef.current
    if (range !== null) {
      const selection = window.getSelection()
      if (selection !== null) {
        selection.removeAllRanges()
        try {
          selection.addRange(range.cloneRange())
        } catch {
          // DOM nodes may have been replaced after a reload
        }
      }
    }
  }, [])

  const finishDialog = useCallback(() => {
    clearUnitSelection()
    restoreSelection()
    contentRef.current?.focus()
  }, [clearUnitSelection, restoreSelection])

  const sourceFor = useCallback(
    (selection: ActiveSelection): SelectionComposerSource => ({
      materialId: selection.source.materialId,
      title: selection.source.title,
      courseId: selection.source.courseId,
      nodeId: selection.source.nodeId,
      extractionVersion: null,
      source: selection.source.source ?? null,
    }),
    [],
  )

  const handleAction = useCallback(
    (action: SelectionActionId, selection: ActiveSelection) => {
      setMenu(null)
      setCapture(null)
      if (selection.oversized && action !== 'copyReference') {
        setAnnouncement(t('library.selectionActions.reason.tooLarge'))
        return
      }
      if (action === 'copyReference') {
        const reference = formatCopyReference({
          title: selection.source.title,
          extractionVersion: null,
        })
        const clipboard = navigator.clipboard
        if (clipboard !== undefined) {
          void clipboard.writeText(reference).then(
            () => {
              setAnnouncement(
                t('library.selectionAnnouncements.copiedReference'),
              )
            },
            () => {
              setAnnouncement(t('library.selectionAnnouncements.copyFailed'))
            },
          )
        } else {
          setAnnouncement(t('library.selectionAnnouncements.copyFailed'))
        }
        clearActive()
        return
      }
      if (action === 'quote') {
        if (
          selection.source.quoteBlockedReasonKey !== undefined &&
          selection.source.quoteBlockedReasonKey !== null
        ) {
          setAnnouncement(t(selection.source.quoteBlockedReasonKey))
          return
        }
        setQuoteDialog({
          selection,
          source: sourceFor(selection),
          noteId: openNoteId,
        })
        clearActive()
        return
      }
      if (action === 'card') {
        setCardDialog({ selection, source: sourceFor(selection) })
        clearActive()
        return
      }
      if (action === 'openEditor' || action === 'highlight') {
        setAnnouncement(t('library.selectionActions.reason.unavailable'))
        return
      }
      const intent: TurnIntent =
        action === 'ask' ||
        action === 'explain' ||
        action === 'quiz' ||
        action === 'theory'
          ? action
          : 'ask'
      setComposer({ selection, source: sourceFor(selection), intent })
      clearActive()
    },
    [clearActive, openNoteId, sourceFor, t],
  )

  actionRef.current = handleAction

  useEffect(
    () =>
      registerSelectionActionHandler(
        (action, selection) => {
          actionRef.current(action, selection)
        },
        materialId,
        unitKey,
      ),
    [materialId, unitKey],
  )

  const liveSelection = useMemo<ActiveSelection | null>(() => {
    if (capture !== null) {
      return capture.selection
    }
    if (
      activeStored?.source.materialId === materialId &&
      (activeStored.source.source?.unitKey ?? null) === unitKey
    ) {
      return activeStored
    }
    return null
  }, [capture, activeStored, materialId, unitKey])

  const openMenuFromSelection = (
    selection: ActiveSelection,
    top: number,
    left: number,
    origin: MenuState['origin'],
  ) => {
    setActiveStored(selection)
    setMenu({ selection, top, left, origin })
  }

  const onSurfaceKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const isMenuKey =
      event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)
    if (!isMenuKey) {
      return
    }
    event.preventDefault()
    if (liveSelection !== null) {
      openMenuFromSelection(
        liveSelection,
        capture?.top ?? 24,
        capture?.left ?? 24,
        capture !== null ? 'capture' : 'stored',
      )
    } else {
      contentRef.current?.focus()
      setKeyboardOpen(true)
    }
  }

  const onSurfaceContextMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    if (liveSelection === null) {
      return
    }
    event.preventDefault()
    openMenuFromSelection(
      liveSelection,
      capture?.top ?? event.clientY,
      capture?.left ?? event.clientX,
      capture !== null ? 'capture' : 'stored',
    )
  }

  const openKeyboard = () => {
    contentRef.current?.focus()
    setKeyboardOpen(true)
  }

  const useKeyboardRange = (startUtf16: number, endUtf16: number) => {
    const mapped = selectionRangeFromUtf16(mapping, startUtf16, endUtf16)
    if (!mapped.ok) {
      setRangeInvalidKey(
        mapped.reason === 'crlf_boundary' || mapped.reason === 'invalid_boundary'
          ? 'source.invalidRange'
          : 'source.selectionInvalid',
      )
      return
    }
    if (mapped.range.oversized) {
      setRangeInvalidKey('source.selectionTooLarge')
      return
    }
    setRangeInvalidKey(null)
    const selection = buildSelection(mapped.range)
    setActiveStored(selection)
    setCapture(null)
    setMenu({
      selection,
      top: Math.max(16, Math.round((window.innerHeight || 600) / 3)),
      left: Math.max(16, Math.round((window.innerWidth || 800) / 4)),
      origin: 'keyboard',
    })
    setAnnouncement(
      t('source.rangeAnnouncement', {
        startLine: mapped.range.lineStart,
        endLine: mapped.range.lastLine,
        bytes: mapped.range.bytes,
      }),
    )
  }

  const menuItems =
    menu !== null
      ? buildSelectionActions(
          menu.selection,
          {
            canEdit: false,
            canHighlight: false,
            quoteBlockedReasonKey:
              menu.selection.source.quoteBlockedReasonKey ?? null,
          },
          (action) => handleAction(action, menu.selection),
        )
      : []

  const closeTransient = useCallback(() => {
    setMenu(null)
    clearActive()
  }, [clearActive])

  return (
    <div className="relative">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground text-xs">{t('source.selectionHelp')}</p>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={openKeyboard}
        >
          {keyboardButtonLabel ?? t('source.keyboardButton')}
        </Button>
      </div>
      <p id={hintId} className="sr-only">
        {t('source.selectionHelp')}
      </p>
      <p id={summaryId} className="sr-only">
        {t('source.summary', {
          format: formatLabel,
          lines: mapping.lineCount,
        })}
      </p>
      <div
        ref={contentRef}
        tabIndex={0}
        data-selection-surface=""
        role="region"
        aria-label={regionLabel ?? t('source.regionLabel')}
        aria-describedby={`${hintId} ${summaryId}`}
        className="focus-visible:outline-ring rounded-md focus-visible:outline-2 focus-visible:outline-offset-2"
        onKeyDown={onSurfaceKeyDown}
        onContextMenu={onSurfaceContextMenu}
      >
        {children}
      </div>
      {rangeInvalidKey !== null ? (
        <p role="alert" className="text-danger mt-1 text-xs">
          {t(rangeInvalidKey, { max: SOURCE_SELECTION_MAX_BYTES })}
        </p>
      ) : null}
      <div className="sr-only" role="status" aria-live="polite">
        {announcement}
      </div>
      {capture !== null && liveSelection !== null && menu === null ? (
        <SelectionToolbar
          capture={{ top: capture.top, left: capture.left }}
          selection={liveSelection}
          canEdit={false}
          canHighlight={false}
          onAction={(action) => handleAction(action, liveSelection)}
          onDismiss={() => {
            setCapture(null)
            clearActive()
          }}
          onRestore={() => {
            restoreSelection()
            contentRef.current?.focus()
          }}
        />
      ) : null}
      {menu !== null ? (
        <SelectionActionMenu
          items={menuItems}
          top={menu.top}
          left={menu.left}
          label={t('library.selectionActions.menuLabel')}
          onSelect={(item) => handleAction(item.id, menu.selection)}
          onClose={(restore) => {
            closeTransient()
            if (restore) {
              restoreSelection()
              contentRef.current?.focus()
            }
          }}
        />
      ) : null}
      <SourceKeyboardSelectionDialog
        open={keyboardOpen}
        mapping={mapping}
        formatLabel={formatLabel}
        onUseRange={useKeyboardRange}
        onClose={() => {
          setKeyboardOpen(false)
          if (useSelectionStore.getState().active === null) {
            clearUnitSelection()
          }
        }}
      />
      {composer !== null ? (
        <SelectionComposer
          open
          selectionText={composer.selection.text}
          source={composer.source}
          initialIntent={composer.intent ?? 'ask'}
          onReloadSource={onReloadSource}
          onClose={(sent) => {
            setComposer(null)
            if (sent) {
              setAnnouncement(t('library.selectionAnnouncements.sent'))
            }
            finishDialog()
          }}
          onManualQuote={() => {
            if (quoteBlockedReasonKey !== null) {
              setAnnouncement(t(quoteBlockedReasonKey))
              return
            }
            const current = composer
            setComposer(null)
            setQuoteDialog({ ...current, noteId: openNoteId })
          }}
          onManualCard={() => {
            const current = composer
            setComposer(null)
            setCardDialog(current)
          }}
        />
      ) : null}
      {quoteDialog !== null ? (
        <QuoteIntoNoteDialog
          open
          selectionText={quoteDialog.selection.text}
          source={{
            materialId: quoteDialog.source.materialId,
            title: quoteDialog.source.title,
            courseId: quoteDialog.source.courseId,
            nodeId: quoteDialog.source.nodeId,
            source: quoteDialog.source.source ?? null,
          }}
          noteId={quoteDialog.noteId ?? null}
          onInsertQuote={onQuoteSelection}
          onClose={(result) => {
            setQuoteDialog(null)
            finishDialog()
            if (result?.succeeded) {
              setAnnouncement(t('library.selectionAnnouncements.quoted'))
            }
          }}
        />
      ) : null}
      {cardDialog !== null ? (
        <ManualCardDialog
          open
          selectionText={cardDialog.selection.text}
          source={{
            materialId: cardDialog.source.materialId,
            title: cardDialog.source.title,
            courseId: cardDialog.source.courseId,
            nodeId: cardDialog.source.nodeId,
            source: cardDialog.source.source ?? null,
          }}
          onClose={() => {
            setCardDialog(null)
            finishDialog()
          }}
        />
      ) : null}
    </div>
  )
}
