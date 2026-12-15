import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'

import { PersonasTab } from './PersonasTab'

vi.mock('./personas/PersonaEditor', () => ({
  PersonaEditor: ({
    onSaved,
  }: {
    onSaved?: (persona: null, reason?: string) => void
  }) => (
    <div>
      <button type="button" onClick={() => onSaved?.(null, 'save')}>
        simulate save
      </button>
      <button type="button" onClick={() => onSaved?.(null, 'archive')}>
        simulate archive
      </button>
    </div>
  ),
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listPersonas: () => Promise.resolve([]),
    getPersonaDefault: () =>
      Promise.resolve({ scope: 'none', persona_id: null, locked: false }),
  }
})

function renderEditing() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onPersonaViewChange = vi.fn()
  render(
    <QueryClientProvider client={client}>
      <PersonasTab personaView="p-1" onPersonaViewChange={onPersonaViewChange} />
    </QueryClientProvider>,
  )
  return { onPersonaViewChange }
}

describe('personas tab editor navigation', () => {
  test('a save keeps the editor open; lifecycle actions return to the list', () => {
    const { onPersonaViewChange } = renderEditing()
    fireEvent.click(screen.getByRole('button', { name: 'simulate save' }))
    expect(onPersonaViewChange).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'simulate archive' }))
    expect(onPersonaViewChange).toHaveBeenCalledWith(undefined)
  })
})
