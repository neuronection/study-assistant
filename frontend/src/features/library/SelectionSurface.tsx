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
import { useTextSelection } from '@/lib/useTextSelection'
import { formatCopyReference } from '@/lib/selectionLabel'
import { KeyboardSelectionDialog } from './KeyboardSelectionDialog'
import { SelectionActionMenu } from './SelectionActionMenu'
import { SelectionToolbar } from './SelectionToolbar'
import {
  buildSelectionActions,
  makeActiveSelection,
  registerSelectionActionHandler,
  useSelectionStore,
  type ActiveSelection,
  type SelectionActionId,
} from './selectionActions'
import type { TurnIntent } from '@/lib/api'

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

export function SelectionSurface({
  contentRef,
  materialId,
  materialTitle,
  courseId,
  extractionVersion,
  markdown,
  keyboardText,
  scopeNodeId,
  noteId,
  canEdit,
  onStartEditing,
  onQuoteSelection,
  quotePending = false,
  quotePendingReasonKey = 'study.notePendingQuoteReason',
  onHighlight,
  children,
}: {
  contentRef: RefObject<HTMLDivElement | null>
  materialId: string
  materialTitle: string
  courseId: string | null
  extractionVersion: number | null
  markdown: string
  keyboardText?: string
  scopeNodeId?: string | null
  noteId?: string | null
  canEdit: boolean
  onStartEditing: () => void
  onQuoteSelection?: (
    text: string,
  ) => boolean | void | Promise<boolean | void>
  quotePending?: boolean
  quotePendingReasonKey?: string
  onHighlight?: (text: string) => void
  children: ReactNode
}) {
  const { t } = useTranslation()
  const hintId = useId()
  const { capture, clear, dismiss, restoreSelection } = useTextSelection(contentRef)
  const activeStored = useSelectionStore((state) => state.active)
  const setActiveStored = useSelectionStore((state) => state.setActive)
  const clearActive = useSelectionStore((state) => state.clearActive)
  const clearActiveForMaterial = useSelectionStore(
    (state) => state.clearActiveForMaterial,
  )
  const [menu, setMenu] = useState<MenuState | null>(null)
  const [keyboardOpen, setKeyboardOpen] = useState(false)
  const [composer, setComposer] = useState<DialogSelection | null>(null)
  const [quoteDialog, setQuoteDialog] = useState<DialogSelection | null>(null)
  const [cardDialog, setCardDialog] = useState<DialogSelection | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const actionRef = useRef<(action: SelectionActionId, selection: ActiveSelection) => void>(
    () => undefined,
  )

  const quoteBlockedReasonKey = quotePending ? quotePendingReasonKey : null

  const liveSelection = useMemo<ActiveSelection | null>(() => {
    if (capture !== null) {
      return makeActiveSelection(capture.text, {
        materialId,
        title: materialTitle,
        courseId,
        nodeId: scopeNodeId ?? null,
        extractionVersion,
        canEdit,
        canHighlight: onHighlight !== undefined,
        hasOpenNote: noteId !== undefined && noteId !== null && onQuoteSelection !== undefined,
        noteId: noteId ?? null,
        quoteBlockedReasonKey,
      })
    }
    if (activeStored?.source.materialId === materialId) {
      return activeStored
    }
    return null
  }, [
    capture,
    activeStored,
    materialId,
    materialTitle,
    courseId,
    scopeNodeId,
    extractionVersion,
    canEdit,
    onHighlight,
    noteId,
    onQuoteSelection,
    quoteBlockedReasonKey,
  ])

  useEffect(() => {
    if (capture !== null) {
      setActiveStored(
        makeActiveSelection(capture.text, {
          materialId,
          title: materialTitle,
          courseId,
          nodeId: scopeNodeId ?? null,
          extractionVersion,
          canEdit,
          canHighlight: onHighlight !== undefined,
          hasOpenNote: noteId !== undefined && noteId !== null && onQuoteSelection !== undefined,
          noteId: noteId ?? null,
          quoteBlockedReasonKey,
        }),
      )
    } else {
      clearActiveForMaterial(materialId)
    }
  }, [
    capture,
    materialId,
    materialTitle,
    courseId,
    scopeNodeId,
    extractionVersion,
    canEdit,
    onHighlight,
    noteId,
    onQuoteSelection,
    quoteBlockedReasonKey,
    setActiveStored,
    clearActiveForMaterial,
  ])

  const openNoteId =
    noteId !== undefined && noteId !== null && onQuoteSelection !== undefined
      ? noteId
      : null

  useEffect(
    () => () => {
      clearActiveForMaterial(materialId)
    },
    [materialId, clearActiveForMaterial],
  )

  const closeTransient = useCallback(() => {
    setMenu(null)
    clearActive()
  }, [clearActive])

  const finishDialog = useCallback(() => {
    clearActiveForMaterial(materialId)
    restoreSelection()
    contentRef.current?.focus()
  }, [clearActiveForMaterial, contentRef, materialId, restoreSelection])

  const sourceFor = useCallback(
    (selection: ActiveSelection): SelectionComposerSource => ({
      materialId: selection.source.materialId,
      title: selection.source.title,
      courseId: selection.source.courseId,
      nodeId: selection.source.nodeId,
      extractionVersion: selection.source.extractionVersion ?? extractionVersion,
    }),
    [extractionVersion],
  )

  const handleAction = useCallback(
    (action: SelectionActionId, selection: ActiveSelection) => {
      setMenu(null)
      dismiss()
      if (action === 'copyReference') {
        const reference = formatCopyReference({
          title: selection.source.title,
          extractionVersion: selection.source.extractionVersion ?? extractionVersion,
        })
        const clipboard = navigator.clipboard
        if (clipboard !== undefined) {
          void clipboard.writeText(reference).then(
            () => {
              setAnnouncement(t('library.selectionAnnouncements.copiedReference'))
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
      if (action === 'openEditor') {
        clearActive()
        onStartEditing()
        return
      }
      if (action === 'highlight') {
        clearActive()
        onHighlight?.(selection.text)
        clear()
        setAnnouncement(t('library.selectionAnnouncements.highlighted'))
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
        setQuoteDialog({ selection, source: sourceFor(selection), noteId: openNoteId })
        clearActive()
        return
      }
      if (action === 'card') {
        setCardDialog({ selection, source: sourceFor(selection) })
        clearActive()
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
    [
      clear,
      clearActive,
      dismiss,
      extractionVersion,
      onHighlight,
      onStartEditing,
      openNoteId,
      sourceFor,
      t,
    ],
  )

  actionRef.current = handleAction

  useEffect(
    () =>
      registerSelectionActionHandler((action, selection) => {
        actionRef.current(action, selection)
      }, materialId),
    [materialId],
  )

  useEffect(() => {
    if (menu !== null && menu.origin === 'capture' && capture === null) {
      setMenu(null)
      clearActive()
    }
  }, [capture, menu, clearActive])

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

  const useKeyboardSelection = (exact: string) => {
    const selection = makeActiveSelection(exact, {
      materialId,
      title: materialTitle,
      courseId,
      nodeId: scopeNodeId ?? null,
      extractionVersion,
      canEdit,
      canHighlight: onHighlight !== undefined,
      hasOpenNote: noteId !== undefined && noteId !== null && onQuoteSelection !== undefined,
      noteId: noteId ?? null,
      quoteBlockedReasonKey,
    })
    setActiveStored(selection)
    setMenu({
      selection,
      top: Math.max(16, Math.round((window.innerHeight || 600) / 3)),
      left: Math.max(16, Math.round((window.innerWidth || 800) / 4)),
      origin: 'keyboard',
    })
  }

  const menuItems =
    menu !== null
      ? buildSelectionActions(
          menu.selection,
          {
            canEdit: menu.selection.source.canEdit === true,
            canHighlight: onHighlight !== undefined,
            quoteBlockedReasonKey:
              menu.selection.source.quoteBlockedReasonKey ?? null,
          },
          (action) => handleAction(action, menu.selection),
        )
      : []

  return (
    <div className="relative">
      <div className="mb-1 flex justify-end">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={openKeyboard}
          aria-describedby={hintId}
        >
          {t('library.selectWithKeyboard')}
        </Button>
      </div>
      <p id={hintId} className="sr-only">
        {t('library.keyboardSelection.surfaceHint')}
      </p>
      <div
        ref={contentRef}
        tabIndex={0}
        data-selection-surface=""
        role="region"
        aria-label={t('library.selectionSurface')}
        aria-describedby={hintId}
        className="focus-visible:outline-ring rounded-md focus-visible:outline-2 focus-visible:outline-offset-2"
        onKeyDown={onSurfaceKeyDown}
        onContextMenu={onSurfaceContextMenu}
      >
        {children}
      </div>
      <div className="sr-only" role="status" aria-live="polite">
        {announcement}
      </div>
      {capture !== null && liveSelection !== null && menu === null ? (
        <SelectionToolbar
          capture={capture}
          selection={liveSelection}
          canEdit={canEdit}
          canHighlight={onHighlight !== undefined}
          onAction={(action) => handleAction(action, liveSelection)}
          onDismiss={() => {
            dismiss()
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
      <KeyboardSelectionDialog
        open={keyboardOpen}
        text={keyboardText ?? markdown}
        onUseText={useKeyboardSelection}
        onClose={() => {
          setKeyboardOpen(false)
          if (useSelectionStore.getState().active === null) {
            clearActiveForMaterial(materialId)
          }
        }}
      />
      {composer !== null ? (
        <SelectionComposer
          open
          selectionText={composer.selection.text}
          source={composer.source}
          initialIntent={composer.intent ?? 'ask'}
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
            extractionVersion: quoteDialog.source.extractionVersion,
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
            extractionVersion: cardDialog.source.extractionVersion,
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
