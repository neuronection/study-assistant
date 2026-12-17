import type { KeyboardEvent as ReactKeyboardEvent } from 'react'

const DEFAULT_FOCUSABLE_SELECTOR =
  'button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href], summary, [tabindex]:not([tabindex="-1"])'

export function trapDialogTab(
  event: ReactKeyboardEvent,
  container: HTMLElement | null,
  selector: string = DEFAULT_FOCUSABLE_SELECTOR,
): void {
  const focusables = container?.querySelectorAll<HTMLElement>(selector)
  if (focusables === undefined || focusables.length === 0) {
    return
  }
  const list = Array.from(focusables)
  const first = list[0]
  const last = list[list.length - 1]
  const active = document.activeElement
  if (event.shiftKey && active === first) {
    event.preventDefault()
    last?.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first?.focus()
  }
}

export function focusDialogInitial(
  container: HTMLElement | null,
  selector: string = DEFAULT_FOCUSABLE_SELECTOR,
): void {
  container?.querySelector<HTMLElement>(selector)?.focus()
}

export function restoreDialogFocus(origin: HTMLElement | null): void {
  if (origin !== null && document.contains(origin)) {
    origin.focus?.()
  }
}
