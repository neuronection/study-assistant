import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'

import { TranslateMaterialDialog } from './TranslateMaterialDialog'

const translateMaterial = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    translateMaterial: (id: string, body: { language: string }) =>
      translateMaterial(id, body),
  }
})

function renderDialog(props: { open?: boolean; onTranslated?: (language: string) => void } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TranslateMaterialDialog
        materialId="7"
        open={props.open ?? true}
        onClose={() => undefined}
        onTranslated={props.onTranslated ?? (() => undefined)}
      />
    </QueryClientProvider>
  )
}

describe('TranslateMaterialDialog', () => {
  test('offers explicit languages only and sends the chosen tag', async () => {
    translateMaterial.mockReset().mockResolvedValue({ id: '7', language: 'de' })
    const onTranslated = vi.fn()
    renderDialog({ onTranslated })
    fireEvent.click(screen.getByRole('combobox', { name: 'Target language' }))
    expect(await screen.findByRole('option', { name: /deutsch/i })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /automatic/i })).toBeNull()
    fireEvent.click(screen.getByRole('option', { name: /deutsch/i }))
    fireEvent.click(screen.getByRole('button', { name: /^translate$/i }))
    await waitFor(() =>
      expect(translateMaterial).toHaveBeenCalledWith('7', { language: 'de' })
    )
    await waitFor(() => expect(onTranslated).toHaveBeenCalledWith('German'))
  })

  test('shows the backend error and stays open', async () => {
    translateMaterial.mockReset().mockRejectedValue(new Error('no text to translate'))
    renderDialog()
    fireEvent.click(screen.getByRole('button', { name: /^translate$/i }))
    expect(await screen.findByText('no text to translate')).toBeInTheDocument()
  })

  test('renders nothing while closed', () => {
    translateMaterial.mockReset()
    renderDialog({ open: false })
    expect(screen.queryByRole('combobox', { name: 'Target language' })).toBeNull()
  })
})
