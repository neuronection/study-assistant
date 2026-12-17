import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, test, vi } from 'vitest'

import { KeyboardSelectionDialog } from './KeyboardSelectionDialog'
import { KEYBOARD_SELECTION_TEXT_MAX_BYTES } from '@/lib/selectionLabel'

function Harness({ text = 'alpha beta gamma', onUse = vi.fn() }: { text?: string; onUse?: (value: string) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        open
      </button>
      <KeyboardSelectionDialog
        open={open}
        text={text}
        onClose={() => setOpen(false)}
        onUseText={onUse}
      />
    </div>
  )
}

describe('KeyboardSelectionDialog', () => {
  test('uses the exact textarea substring and restores focus to the origin', async () => {
    const onUse = vi.fn()
    render(<Harness onUse={onUse} />)
    const opener = screen.getByRole('button', { name: 'open' })
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog', {
      name: 'Select with keyboard',
    })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    const textarea = screen.getByLabelText('Extraction text (read-only)') as HTMLTextAreaElement
    expect(textarea).toHaveAttribute('readonly')
    expect(textarea).toHaveValue('alpha beta gamma')

    textarea.setSelectionRange(6, 10)
    fireEvent.select(textarea)
    expect(screen.getByText('4 selected (4 bytes)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use selected text' }))
    expect(onUse).toHaveBeenCalledWith('beta')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(document.activeElement).toBe(opener))
  })

  test('Escape closes, restores focus and does not use text; Tab stays trapped', async () => {
    const onUse = vi.fn()
    render(<Harness onUse={onUse} />)
    const opener = screen.getByRole('button', { name: 'open' })
    opener.focus()
    fireEvent.click(opener)
    await screen.findByRole('dialog', { name: 'Select with keyboard' })
    const useButton = screen.getByRole('button', { name: 'Use selected text' })
    expect(useButton).toBeDisabled()
    const textarea = screen.getByLabelText('Extraction text (read-only)')
    textarea.focus()
    fireEvent.keyDown(textarea, { key: 'Tab', shiftKey: true })
    const cancel = screen.getByRole('button', { name: 'Cancel' })
    expect(document.activeElement).toBe(cancel)
    fireEvent.keyDown(cancel, { key: 'Tab' })
    expect(document.activeElement).toBe(textarea)

    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
    )
    expect(onUse).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(opener)
  })

  test('bounds very large extractions to 262,144 UTF-8 bytes with an explicit notice', async () => {
    const text = 'a'.repeat(KEYBOARD_SELECTION_TEXT_MAX_BYTES + 50)
    render(<Harness text={text} />)
    fireEvent.click(screen.getByRole('button', { name: 'open' }))
    await screen.findByRole('dialog', { name: 'Select with keyboard' })
    const textarea = screen.getByLabelText('Extraction text (read-only)') as HTMLTextAreaElement
    expect(textarea.value.length).toBe(KEYBOARD_SELECTION_TEXT_MAX_BYTES)
    expect(screen.getByText(/50 bytes omitted/)).toBeInTheDocument()
    expect(screen.queryByTitle(/aaaa/)).not.toBeInTheDocument()
  })

  test('blocks oversized selections with an explicit message', async () => {
    const text = 'x'.repeat(66000)
    render(<Harness text={text} />)
    fireEvent.click(screen.getByRole('button', { name: 'open' }))
    await screen.findByRole('dialog', { name: 'Select with keyboard' })
    const textarea = screen.getByLabelText('Extraction text (read-only)') as HTMLTextAreaElement
    textarea.setSelectionRange(0, text.length)
    fireEvent.select(textarea)
    expect(screen.getByRole('alert')).toHaveTextContent(/65536 bytes/)
    expect(screen.getByRole('button', { name: 'Use selected text' })).toBeDisabled()
  })
})
