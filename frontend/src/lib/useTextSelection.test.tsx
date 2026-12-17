import { act, fireEvent, render, waitFor } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, test } from 'vitest'

import { useTextSelection } from './useTextSelection'

interface CaptureProbe {
  text: string
  top: number
  left: number
  range: Range | null
  byteLength: number
  oversized: boolean
}

function Probe({
  onCapture,
  longText,
}: {
  onCapture: (value: CaptureProbe | null) => void
  longText?: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const { capture, clear, dismiss, restoreSelection } = useTextSelection(ref)
  onCapture(capture)
  return (
    <div>
      <div ref={ref} data-testid="inside" tabIndex={0}>
        <p data-testid="line">{longText ?? 'selectable line'}</p>
      </div>
      <p data-testid="outside">outside text</p>
      <button type="button" data-testid="clear-probe" onClick={clear}>
        clear-probe
      </button>
      <button type="button" data-testid="dismiss-probe" onClick={dismiss}>
        dismiss-probe
      </button>
      <button type="button" data-testid="restore-probe" onClick={restoreSelection}>
        restore-probe
      </button>
    </div>
  )
}

function selectElement(testId: string) {
  const target = screen_get(testId)
  const range = document.createRange()
  range.selectNodeContents(target)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

function screen_get(testId: string): HTMLElement {
  const element = document.querySelector(`[data-testid="${testId}"]`)
  if (element === null) {
    throw new Error(`missing ${testId}`)
  }
  return element as HTMLElement
}

describe('useTextSelection (plan 61-D)', () => {
  test('captures a selection inside the container on mouseup', () => {
    let captured: { text: string } | null = null
    render(<Probe onCapture={(value) => (captured = value)} />)
    expect(captured).toBeNull()
    selectElement('line')
    fireEvent.mouseUp(screen_get('inside'))
    expect(captured).not.toBeNull()
    expect(captured!.text).toBe('selectable line')
  })

  test('ignores selections outside the container', () => {
    let captured: { text: string } | null = null
    render(<Probe onCapture={(value) => (captured = value)} />)
    selectElement('outside')
    fireEvent.mouseUp(document.body)
    expect(captured).toBeNull()
  })

  test('collapsed selections capture nothing and clear resets', () => {
    let captured: { text: string } | null = null
    render(<Probe onCapture={(value) => (captured = value)} />)
    window.getSelection()?.removeAllRanges()
    fireEvent.mouseUp(screen_get('inside'))
    expect(captured).toBeNull()

    selectElement('line')
    fireEvent.mouseUp(screen_get('inside'))
    expect(captured).not.toBeNull()
    act(() => {
      fireEvent.click(screen_get('clear-probe'))
    })
    expect(captured).toBeNull()
    expect(window.getSelection()?.rangeCount ?? 0).toBe(0)
  })

  test('selectionchange and keyup capture coalesced keyboard selections with byte length', async () => {
    const state: { current: CaptureProbe | null } = { current: null }
    render(<Probe onCapture={(value) => (state.current = value)} longText="héllo world" />)
    selectElement('line')
    act(() => {
      document.dispatchEvent(new Event('selectionchange'))
    })
    await waitFor(() => expect(state.current?.text).toBe('héllo world'))
    expect(state.current!.byteLength).toBe(12)
    expect(state.current!.oversized).toBe(false)
    expect(state.current!.range).not.toBeNull()

    window.getSelection()?.removeAllRanges()
    fireEvent.keyUp(screen_get('inside'), { key: 'ArrowLeft' })
    await waitFor(() => expect(state.current).toBeNull())
  })

  test('marks selections over 65,536 UTF-8 bytes as oversized', async () => {
    const state: { current: CaptureProbe | null } = { current: null }
    render(
      <Probe
        onCapture={(value) => (state.current = value)}
        longText={'x'.repeat(66000)}
      />,
    )
    selectElement('line')
    fireEvent.mouseUp(screen_get('inside'))
    expect(state.current?.oversized).toBe(true)
    expect(state.current?.byteLength).toBeGreaterThan(65536)
  })

  test('dismiss hides the toolbar without destroying selection; restore re-applies range and focus', () => {
    const state: { current: CaptureProbe | null } = { current: null }
    render(<Probe onCapture={(value) => (state.current = value)} />)
    selectElement('line')
    fireEvent.mouseUp(screen_get('inside'))
    expect(state.current?.text).toBe('selectable line')

    act(() => {
      fireEvent.click(screen_get('dismiss-probe'))
    })
    expect(state.current).toBeNull()
    expect(window.getSelection()?.toString()).toBe('selectable line')

    window.getSelection()?.removeAllRanges()
    act(() => {
      fireEvent.click(screen_get('restore-probe'))
    })
    expect(window.getSelection()?.toString()).toBe('selectable line')

    act(() => {
      fireEvent.click(screen_get('clear-probe'))
    })
    expect(window.getSelection()?.rangeCount ?? 0).toBe(0)
  })
})
