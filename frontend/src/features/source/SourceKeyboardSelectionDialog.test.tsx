import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, test, vi } from 'vitest'

import { buildSourceMapping } from '@/lib/sourceOffsets'
import { SourceKeyboardSelectionDialog } from './SourceKeyboardSelectionDialog'

function Harness({
  text,
  onUseRange = vi.fn(),
}: {
  text: string
  onUseRange?: (start: number, end: number) => void
}) {
  const [open, setOpen] = useState(false)
  const mapping = buildSourceMapping(text)
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        open
      </button>
      <SourceKeyboardSelectionDialog
        open={open}
        mapping={mapping}
        formatLabel="Code"
        onClose={() => setOpen(false)}
        onUseRange={onUseRange}
      />
    </div>
  )
}

describe('SourceKeyboardSelectionDialog', () => {
  test('selects a line range with bounds, live summary, focus trap and restore', () => {
    const onUseRange = vi.fn()
    render(<Harness text={'first\nsecond\nthird\n'} onUseRange={onUseRange} />)
    const trigger = screen.getByRole('button', { name: 'open' })
    trigger.focus()
    fireEvent.click(trigger)

    const dialog = screen.getByRole('dialog', {
      name: 'Select source with keyboard',
    })
    expect(dialog).toHaveAccessibleDescription(/Code · 4 lines · Read-only/)
    expect(screen.getByLabelText('Start line')).toHaveFocus()

    fireEvent.change(screen.getByLabelText('Start line'), {
      target: { value: '2' },
    })
    fireEvent.change(screen.getByLabelText('End line'), {
      target: { value: '2' },
    })
    expect(screen.getByRole('status')).toHaveTextContent(
      'Lines 2–2 · 6 bytes · Read-only',
    )

    fireEvent.change(screen.getByLabelText('Start line'), {
      target: { value: '0' },
    })
    expect(
      screen.getByText('Enter line numbers between 1 and 4.'),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Use selection' }),
    ).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Start line'), {
      target: { value: '2' },
    })
    fireEvent.change(screen.getByLabelText('End line'), {
      target: { value: '3' },
    })
    const use = screen.getByRole('button', { name: 'Use selection' })
    use.focus()
    fireEvent.keyDown(use, { key: 'Tab' })
    expect(document.activeElement).toBe(
      screen.getByRole('button', { name: 'Line range' }),
    )

    fireEvent.click(use)
    expect(onUseRange).toHaveBeenCalledWith(6, 18)
    expect(
      screen.queryByRole('dialog', { name: 'Select source with keyboard' }),
    ).not.toBeInTheDocument()
    expect(document.activeElement).toBe(trigger)
  })

  test('selects a unique substring and reports ambiguous or missing text', () => {
    const onUseRange = vi.fn()
    render(<Harness text={'alpha beta gamma'} onUseRange={onUseRange} />)
    fireEvent.click(screen.getByRole('button', { name: 'open' }))
    fireEvent.click(screen.getByRole('button', { name: 'Unique substring' }))
    const input = screen.getByLabelText('Text to select')

    fireEvent.change(input, { target: { value: 'a' } })
    expect(
      screen.getByText(
        'That text appears more than once. Enter a longer unique substring.',
      ),
    ).toBeInTheDocument()

    fireEvent.change(input, { target: { value: 'missing' } })
    expect(
      screen.getByText('That text does not appear in this source.'),
    ).toBeInTheDocument()

    fireEvent.change(input, { target: { value: 'beta' } })
    expect(screen.getByRole('status')).toHaveTextContent(
      'Line 1 · 4 bytes · Read-only',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Use selection' }))
    expect(onUseRange).toHaveBeenCalledWith(6, 10)
  })

  test('rejects oversized ranges and invalid UTF-16 boundaries', () => {
    const oversized = render(<Harness text={'x'.repeat(66000)} />)
    fireEvent.click(screen.getByRole('button', { name: 'open' }))
    expect(
      screen.getByText('This selection is too large — the limit is 65536 bytes.'),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Use selection' }),
    ).toBeDisabled()
    oversized.unmount()

    render(<Harness text={'😀x'} />)
    fireEvent.click(screen.getByRole('button', { name: 'open' }))
    fireEvent.click(screen.getByRole('button', { name: 'Unique substring' }))
    fireEvent.change(screen.getByLabelText('Text to select'), {
      target: { value: String.fromCharCode(0xd83d) },
    })
    expect(
      screen.getByText(
        'That selection splits a line break and cannot be saved. Select whole characters.',
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Use selection' }),
    ).toBeDisabled()
  })

  test('Escape closes and restores focus to the opener', () => {
    render(<Harness text="alpha" />)
    const trigger = screen.getByRole('button', { name: 'open' })
    trigger.focus()
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(document.activeElement).toBe(trigger)
  })
})
