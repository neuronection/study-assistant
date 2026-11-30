import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, beforeEach, expect, test, vi } from 'vitest'

import { NoteComposeDialog } from './NoteComposeDialog'

const composeNote = vi.fn()
const getProfilePreferences = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    composeNote: (body: unknown) => composeNote(body),
    getProfilePreferences: () => getProfilePreferences(),
  }
})

function renderDialog(props: { nodeId: string; rootNodeId: string; onSuccess?: (id: string) => void }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <NoteComposeDialog
        courseId="3"
        nodeId={props.nodeId}
        rootNodeId={props.rootNodeId}
        onClose={() => undefined}
        onSuccess={props.onSuccess ?? (() => undefined)}
      />
    </QueryClientProvider>
  )
}

describe('NoteComposeDialog', () => {
  beforeEach(() => {
    getProfilePreferences.mockReset().mockResolvedValue({ ai_language: 'es' })
    composeNote.mockReset().mockResolvedValue({
      id: '42',
      title: 'Limits note',
      course_id: '3',
      node_id: '5',
      body: [{ type: 'text', md: 'A limit is...' }],
      drawings: [],
    })
  })

  test('at a node it composes with subtree scope by default', async () => {
    const onSuccess = vi.fn()
    renderDialog({ nodeId: '5', rootNodeId: '1', onSuccess })
    expect(await screen.findByLabelText('Scope')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('Title (optional)'), {
      target: { value: 'Limits note' },
    })
    fireEvent.change(screen.getByLabelText(/focus on/i), {
      target: { value: 'epsilon-delta definition' },
    })
    fireEvent.click(screen.getByRole('button', { name: /create note/i }))
    await waitFor(() => expect(composeNote).toHaveBeenCalled())
    expect(composeNote).toHaveBeenCalledWith(
      expect.objectContaining({
        course_id: '3',
        node_id: '5',
        scope: 'subtree',
        title: 'Limits note',
        instructions: 'epsilon-delta definition',
      })
    )
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('42'))
  })

  test('a forced content language is sent with the compose request', async () => {
    renderDialog({ nodeId: '5', rootNodeId: '1' })
    const language = await screen.findByRole('combobox', { name: 'Content language' })
    fireEvent.click(language)
    await waitFor(() =>
      expect(screen.getByRole('option', { name: /usar mi idioma|use my default/i })).toBeInTheDocument()
    )
    fireEvent.click(await screen.findByRole('option', { name: /español/i }))
    fireEvent.click(screen.getByRole('button', { name: /create note/i }))
    await waitFor(() => expect(composeNote).toHaveBeenCalled())
    expect(composeNote).toHaveBeenCalledWith(
      expect.objectContaining({ output_language: 'es' })
    )
  })

  test('at the root there is no scope picker and course scope is sent', async () => {
    renderDialog({ nodeId: '1', rootNodeId: '1' })
    expect(screen.queryByLabelText('Scope')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /create note/i }))
    await waitFor(() => expect(composeNote).toHaveBeenCalled())
    expect(composeNote).toHaveBeenCalledWith(
      expect.objectContaining({ node_id: '1', scope: 'course' })
    )
  })

  test('switching scope to this node only is forwarded', async () => {
    renderDialog({ nodeId: '5', rootNodeId: '1' })
    fireEvent.change(await screen.findByLabelText('Scope'), { target: { value: 'node' } })
    fireEvent.click(screen.getByRole('button', { name: /create note/i }))
    await waitFor(() => expect(composeNote).toHaveBeenCalled())
    expect(composeNote).toHaveBeenCalledWith(
      expect.objectContaining({ node_id: '5', scope: 'node' })
    )
  })
})
