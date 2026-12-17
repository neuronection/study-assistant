import { MoreHorizontal } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  buildSelectionActions,
  type ActiveSelection,
  type SelectionActionId,
} from './selectionActions'
import { SelectionActionMenu } from './SelectionActionMenu'

function clampToolbar(top: number, left: number) {
  if (typeof window === 'undefined') {
    return { top, left }
  }
  return {
    top: Math.min(Math.max(8, top), Math.max(8, window.innerHeight - 56)),
    left: Math.min(Math.max(8, left), Math.max(8, window.innerWidth - 280)),
  }
}

export function SelectionToolbar({
  capture,
  selection,
  top,
  left,
  canEdit,
  canHighlight,
  onAction,
  onDismiss,
  onRestore,
}: {
  capture?: { top: number; left: number }
  selection: ActiveSelection
  top?: number
  left?: number
  canEdit: boolean
  canHighlight?: boolean
  onAction: (action: SelectionActionId) => void
  onDismiss: () => void
  onRestore: () => void
}) {
  const { t } = useTranslation()
  const [menuOpen, setMenuOpen] = useState(false)
  const buttonRefs = useRef<Array<HTMLButtonElement | null>>([])
  const position = clampToolbar(top ?? capture?.top ?? 0, left ?? capture?.left ?? 0)
  const actions = useMemo(
    () =>
      buildSelectionActions(
        selection,
        {
          canEdit,
          canHighlight,
          quoteBlockedReasonKey: selection.source.quoteBlockedReasonKey ?? null,
        },
        (action) => {
          setMenuOpen(false)
          onAction(action)
        },
      ),
    [selection, canEdit, canHighlight, onAction],
  )
  const primary = actions.find((item) => item.primary) ?? actions[0]
  const overflowItems = actions.filter((item) => item.id !== primary?.id)
  const disabledReason =
    primary !== undefined && !primary.available && primary.reasonKey !== null
      ? t(primary.reasonKey)
      : null
  const PrimaryIcon = primary?.icon

  const focusButton = (index: number) => {
    const buttons = buttonRefs.current.filter(
      (node): node is HTMLButtonElement => node !== null,
    )
    if (buttons.length === 0) {
      return
    }
    const next = (index + buttons.length) % buttons.length
    buttons[next]?.focus()
  }

  return (
    <div
      role="toolbar"
      data-selection-ui=""
      aria-label={t('library.selectionToolbarWithLength', {
        count: selection.text.length,
      })}
      className="bg-surface border-border text-foreground animate-in fade-in fixed z-[60] flex items-center gap-0.5 rounded-md border p-0.5 shadow-[var(--as-shadow-2)] duration-150 motion-reduce:animate-none"
      style={{ top: position.top, left: position.left }}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          setMenuOpen(false)
          onDismiss()
          onRestore()
          return
        }
        const current = buttonRefs.current.findIndex(
          (node) => node === document.activeElement,
        )
        if (event.key === 'ArrowRight') {
          event.preventDefault()
          setMenuOpen(false)
          focusButton(current + 1)
        } else if (event.key === 'ArrowLeft') {
          event.preventDefault()
          setMenuOpen(false)
          focusButton(current - 1)
        } else if (event.key === 'Home') {
          event.preventDefault()
          focusButton(0)
        } else if (event.key === 'End') {
          event.preventDefault()
          focusButton(1)
        }
      }}
    >
      {primary !== undefined && PrimaryIcon !== undefined ? (
        <button
          ref={(node) => {
            buttonRefs.current[0] = node
          }}
          type="button"
          disabled={!primary.available}
          className="focus-visible:outline-ring hover:bg-subtle inline-flex items-center gap-1 rounded px-2 py-1 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 disabled:cursor-not-allowed disabled:opacity-60"
          onClick={() => primary.run()}
        >
          <PrimaryIcon className="size-3.5" aria-hidden />
          {t(primary.labelKey)}
        </button>
      ) : null}
      <button
        ref={(node) => {
          buttonRefs.current[1] = node
        }}
        type="button"
        aria-label={t('library.selectionActions.more')}
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        className="focus-visible:outline-ring hover:bg-subtle inline-flex items-center rounded p-1.5 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-offset-1"
        onClick={() => setMenuOpen((open) => !open)}
      >
        <MoreHorizontal className="size-3.5" aria-hidden />
      </button>
      {disabledReason !== null ? (
        <span className="text-muted-foreground px-1 text-[10px]" role="status">
          {disabledReason}
        </span>
      ) : null}
      {menuOpen ? (
        <SelectionActionMenu
          items={overflowItems}
          top={position.top + 34}
          left={position.left}
          label={t('library.selectionActions.menuLabel')}
          onSelect={(item) => {
            setMenuOpen(false)
            onAction(item.id)
          }}
          onClose={(restore) => {
            setMenuOpen(false)
            if (restore) {
              onDismiss()
              onRestore()
            }
          }}
        />
      ) : null}
    </div>
  )
}
