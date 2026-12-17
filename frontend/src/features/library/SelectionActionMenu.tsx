import { useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'
import type { SelectionActionItem } from './selectionActions'

function clampPosition(top: number, left: number, height: number) {
  if (typeof window === 'undefined') {
    return { top, left }
  }
  const maxLeft = Math.max(8, window.innerWidth - 260)
  const maxTop = Math.max(8, window.innerHeight - Math.max(height, 160))
  return {
    top: Math.min(Math.max(8, top), maxTop),
    left: Math.min(Math.max(8, left), maxLeft),
  }
}

export function SelectionActionMenu({
  items,
  top,
  left,
  label,
  onSelect,
  onClose,
}: {
  items: SelectionActionItem[]
  top: number
  left: number
  label: string
  onSelect: (item: SelectionActionItem) => void
  onClose: (restoreSelection: boolean) => void
}) {
  const { t } = useTranslation()
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([])
  const menuRef = useRef<HTMLDivElement>(null)
  const position = useMemo(
    () => clampPosition(top, left, items.length * 36 + 16),
    [top, left, items.length],
  )

  useEffect(() => {
    const firstEnabled = items.findIndex((item) => item.available)
    const initial = firstEnabled >= 0 ? firstEnabled : 0
    itemRefs.current[initial]?.focus()
  }, [items])

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (menuRef.current !== null && !menuRef.current.contains(event.target as Node)) {
        onClose(false)
      }
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => document.removeEventListener('mousedown', onPointerDown)
  }, [onClose])

  const moveFocus = (from: number, delta: number) => {
    if (items.length === 0) {
      return
    }
    const next = (from + delta + items.length) % items.length
    itemRefs.current[next]?.focus()
  }

  const focusIndex = () => {
    const active = document.activeElement
    return itemRefs.current.findIndex((node) => node === active)
  }

  return (
    <div
      ref={menuRef}
      role="menu"
      data-selection-ui=""
      aria-label={label}
      className="bg-surface border-border text-foreground fixed z-[70] min-w-56 rounded-md border p-1 shadow-[var(--as-shadow-3)]"
      style={{ top: position.top, left: position.left }}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          onClose(true)
          return
        }
        if (event.key === 'ArrowDown') {
          event.preventDefault()
          event.stopPropagation()
          moveFocus(focusIndex(), 1)
        } else if (event.key === 'ArrowUp') {
          event.preventDefault()
          event.stopPropagation()
          moveFocus(focusIndex(), -1)
        } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault()
          event.stopPropagation()
        } else if (event.key === 'Home') {
          event.preventDefault()
          event.stopPropagation()
          itemRefs.current[0]?.focus()
        } else if (event.key === 'End') {
          event.preventDefault()
          event.stopPropagation()
          itemRefs.current[items.length - 1]?.focus()
        } else if (event.key === 'Tab') {
          event.preventDefault()
          event.stopPropagation()
          onClose(false)
        }
      }}
    >
      {items.map((item, index) => {
        const Icon = item.icon
        const reason = item.reasonKey !== null ? t(item.reasonKey) : null
        return (
          <button
            key={item.id}
            ref={(node) => {
              itemRefs.current[index] = node
            }}
            type="button"
            role="menuitem"
            aria-disabled={!item.available}
            className={cn(
              'focus-visible:outline-ring hover:bg-subtle flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-xs focus-visible:outline-2 focus-visible:outline-offset-[-2px]',
              !item.available && 'text-muted-foreground cursor-not-allowed opacity-70',
            )}
            onKeyDown={(event) => {
              if ((event.key === 'Enter' || event.key === ' ') && item.available) {
                event.preventDefault()
                onSelect(item)
              }
            }}
            onClick={() => {
              if (item.available) {
                onSelect(item)
              }
            }}
          >
            <Icon className="size-3.5 shrink-0" aria-hidden />
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="truncate">{t(item.labelKey)}</span>
              {reason !== null ? (
                <span className="text-muted-foreground truncate text-[10px]">
                  {reason}
                </span>
              ) : null}
            </span>
          </button>
        )
      })}
    </div>
  )
}
