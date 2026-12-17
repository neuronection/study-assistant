import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from 'react'

import { SELECTION_MAX_TEXT_BYTES, utf8ByteLength } from './selectionLabel'

export interface SelectionCapture {
  text: string
  top: number
  left: number
  range: Range | null
  byteLength: number
  oversized: boolean
}

export interface UseTextSelectionResult {
  capture: SelectionCapture | null
  clear: () => void
  dismiss: () => void
  restoreSelection: () => void
}

function rangeInside(container: HTMLElement, range: Range): boolean {
  const node = range.commonAncestorContainer
  const element =
    node.nodeType === Node.TEXT_NODE ? node.parentElement : (node as Element | null)
  if (element === null || !container.contains(element)) {
    return false
  }
  const start = range.startContainer
  const end = range.endContainer
  if (start !== container && !container.contains(start)) {
    return false
  }
  if (end !== container && !container.contains(end)) {
    return false
  }
  return true
}

function geometry(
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

export function buildSelectionCapture(
  rawText: string,
  rect: { top: number; left: number } = { top: 0, left: 0 },
  range: Range | null = null,
): SelectionCapture | null {
  const text = rawText.trim()
  if (text.length === 0) {
    return null
  }
  const byteLength = utf8ByteLength(text)
  return {
    text,
    top: rect.top,
    left: rect.left,
    range,
    byteLength,
    oversized: byteLength > SELECTION_MAX_TEXT_BYTES,
  }
}

export function useTextSelection(
  containerRef: RefObject<HTMLElement | null>,
): UseTextSelectionResult {
  const [capture, setCapture] = useState<SelectionCapture | null>(null)
  const savedRangeRef = useRef<Range | null>(null)
  const savedFocusRef = useRef<HTMLElement | null>(null)
  const scheduledRef = useRef(false)
  const disposedRef = useRef(false)

  const readSelection = useCallback((): SelectionCapture | null => {
    const container = containerRef.current
    if (container === null) {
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
    if (!rangeInside(container, range)) {
      return null
    }
    const raw = selection.toString()
    const coords = geometry(container, range)
    const next = buildSelectionCapture(raw, coords, range.cloneRange())
    if (next === null) {
      return null
    }
    savedRangeRef.current = range.cloneRange()
    const active = document.activeElement
    if (
      active instanceof HTMLElement &&
      (container.contains(active) || active === container)
    ) {
      savedFocusRef.current = active
    } else {
      savedFocusRef.current = container
    }
    return next
  }, [containerRef])

  const captureNow = useCallback(() => {
    if (disposedRef.current) {
      return
    }
    const next = readSelection()
    if (next === null) {
      setCapture(null)
      return
    }
    setCapture(next)
  }, [readSelection])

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
      return active instanceof HTMLElement && active.closest('[data-selection-ui]') !== null
    }
    const onSelectionChange = () => {
      const container = containerRef.current
      if (container === null) {
        return
      }
      if (insideSelectionUi(document.activeElement)) {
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
      const container = containerRef.current
      const target = event.target
      if (
        container !== null &&
        target instanceof HTMLElement &&
        (container.contains(target) || target === container)
      ) {
        savedFocusRef.current = target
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
  }, [captureNow, scheduleCapture, containerRef])

  const dismiss = useCallback(() => {
    setCapture(null)
  }, [])

  const restoreSelection = useCallback(() => {
    const focusTarget = savedFocusRef.current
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
          // the original nodes may have been replaced during a re-render
        }
      }
    }
  }, [])

  const clear = useCallback(() => {
    window.getSelection()?.removeAllRanges()
    savedRangeRef.current = null
    savedFocusRef.current = null
    setCapture(null)
  }, [])

  return { capture, clear, dismiss, restoreSelection }
}
