import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, test } from 'vitest'

import { useConfirm } from './use-confirm'

function Harness({ removeOpener = false }: { removeOpener?: boolean }) {
  const [confirm, element] = useConfirm()
  const [showOpener, setShowOpener] = useState(true)
  return (
    <div>
      {showOpener ? (
        <button
          type="button"
          onClick={() => {
            if (removeOpener) setShowOpener(false)
            void confirm({
              title: 'Confirm?',
              confirmLabel: 'Confirm',
              cancelLabel: 'Cancel',
            })
          }}
        >
          Open confirm
        </button>
      ) : null}
      <main>
        <h1>Fallback main</h1>
      </main>
      {element}
    </div>
  )
}

describe('useConfirm focus restoration', () => {
  test('restores focus to the opener after cancel', async () => {
    render(<Harness />)
    const opener = screen.getByRole('button', { name: 'Open confirm' })
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(opener).toHaveFocus()
  })

  test('falls back to main when the opener is gone', async () => {
    render(<Harness removeOpener />)
    const opener = screen.getByRole('button', { name: 'Open confirm' })
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    expect(
      screen.queryByRole('button', { name: 'Open confirm' }),
    ).not.toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.querySelector('main')).toHaveFocus()
  })
})
