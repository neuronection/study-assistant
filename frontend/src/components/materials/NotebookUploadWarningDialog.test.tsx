import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { NotebookUploadWarningDialog } from './NotebookUploadWarningDialog'

expect.extend(matchers)

function Harness({
  onCancel = vi.fn(),
  onContinue = vi.fn(),
}: {
  onCancel?: () => void
  onContinue?: () => void
}) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen(true)}
        data-testid="open-warning"
      >
        Choose notebook
      </button>
      <NotebookUploadWarningDialog
        open={open}
        notebookNames={['synthetic.ipynb']}
        onCancel={() => {
          onCancel()
          setOpen(false)
        }}
        onContinue={() => {
          onContinue()
          setOpen(false)
        }}
      />
    </div>
  )
}

function openDialog() {
  const cancel = vi.fn()
  const proceed = vi.fn()
  const view = render(<Harness onCancel={cancel} onContinue={proceed} />)
  const trigger = screen.getByTestId('open-warning')
  trigger.focus()
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog', {
    name: 'Upload whole notebook file?',
  })
  return { ...view, trigger, dialog, cancel, proceed }
}

describe('NotebookUploadWarningDialog', () => {
  test('focuses Cancel, traps Tab and restores focus on Escape', () => {
    const { trigger, dialog, cancel, proceed } = openDialog()
    const cancelButton = screen.getByRole('button', { name: 'Cancel upload' })
    const continueButton = screen.getByRole('button', {
      name: 'Upload whole notebook',
    })
    expect(cancelButton).toHaveFocus()
    expect(dialog).toHaveAccessibleDescription(
      /whole notebook file, including cell outputs and attachments/,
    )

    continueButton.focus()
    fireEvent.keyDown(continueButton, { key: 'Tab' })
    expect(cancelButton).toHaveFocus()
    fireEvent.keyDown(cancelButton, { key: 'Tab', shiftKey: true })
    expect(continueButton).toHaveFocus()

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(proceed).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  test('backdrop cancels and restores focus; Continue proceeds and restores focus', () => {
    const first = openDialog()
    fireEvent.mouseDown(first.dialog.parentElement as HTMLElement)
    expect(first.cancel).toHaveBeenCalledTimes(1)
    expect(first.proceed).not.toHaveBeenCalled()
    expect(first.trigger).toHaveFocus()
    first.unmount()

    const second = openDialog()
    fireEvent.click(
      screen.getByRole('button', { name: 'Upload whole notebook' }),
    )
    expect(second.proceed).toHaveBeenCalledTimes(1)
    expect(second.trigger).toHaveFocus()
  })

  test('has no axe violations when open', async () => {
    const { container } = openDialog()
    const results = await axe(container)
    const assertion = expect(results) as unknown as {
      toHaveNoViolations: () => void
    }
    assertion.toHaveNoViolations()
  })
})
