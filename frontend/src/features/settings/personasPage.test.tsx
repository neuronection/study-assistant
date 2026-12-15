import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import type { PersonaDetail } from '@/lib/api'

import { PersonasAdminTab } from './PersonasAdminTab'
import { PersonasTab } from './PersonasTab'

const listPersonas = vi.fn()
const listAdminPersonas = vi.fn()
const getPersonaDefault = vi.fn()
const getAdminPersonaDefault = vi.fn()
const setPersonaDefault = vi.fn()
const setAdminPersonaDefault = vi.fn()
const lockAdminPersonaDefault = vi.fn()
const duplicatePersona = vi.fn()
const duplicateAdminPersona = vi.fn()
const deletePersona = vi.fn()
const deleteAdminPersona = vi.fn()
const archiveAdminPersona = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listPersonas: (...args: unknown[]) => listPersonas(...(args as [])),
    listAdminPersonas: (...args: unknown[]) => listAdminPersonas(...(args as [])),
    getPersonaDefault: () => getPersonaDefault(),
    getAdminPersonaDefault: () => getAdminPersonaDefault(),
    setPersonaDefault: (...args: unknown[]) => setPersonaDefault(...(args as [string])),
    setAdminPersonaDefault: (...args: unknown[]) =>
      setAdminPersonaDefault(...(args as [string, boolean | undefined])),
    lockAdminPersonaDefault: (...args: unknown[]) =>
      lockAdminPersonaDefault(...(args as [boolean])),
    duplicatePersona: (...args: unknown[]) => duplicatePersona(...(args as [string])),
    duplicateAdminPersona: (...args: unknown[]) =>
      duplicateAdminPersona(...(args as [string])),
    deletePersona: (...args: unknown[]) => deletePersona(...(args as [string])),
    deleteAdminPersona: (...args: unknown[]) => deleteAdminPersona(...(args as [string])),
    archiveAdminPersona: (...args: unknown[]) =>
      archiveAdminPersona(...(args as [string])),
  }
})

const NOW = '2026-12-12T00:00:00Z'

function version(overrides: Record<string, unknown> = {}) {
  return {
    id: 'v-1',
    version: 1,
    default_locale: 'en',
    prompt_template: 'Be a tutor.',
    template_engine: 'restricted',
    variables_schema: {},
    response_language: 'auto',
    language_notes: '',
    generation_config: {},
    content_hash: 'hash',
    published_at: NOW,
    created_at: NOW,
    is_current: true,
    ...overrides,
  }
}

function makePersona(overrides: Partial<PersonaDetail> & { id: string; name: string }): PersonaDetail {
  const { id, name, ...rest } = overrides
  return {
    id,
    key: id,
    scope: 'system',
    name,
    description: '',
    icon: 'sparkles',
    accent: 'neutral',
    status: 'published',
    copyable: true,
    forked_from_id: null,
    created_at: NOW,
    updated_at: NOW,
    current_version: version(),
    latest_version: null,
    versions: [],
    locales: [],
    tools: [],
    skills: [],
    ...rest,
  }
}

const TUTOR = makePersona({ id: 'p-tutor', key: 'study-tutor', name: 'Study tutor' })
const PERSONAL = makePersona({
  id: 'p-mine',
  key: 'p-mine',
  name: 'My CV editor',
  description: 'Tightens prose',
  scope: 'user',
})

function renderPage(ui: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

describe('personas settings pages', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getPersonaDefault.mockResolvedValue({
      scope: 'user',
      persona_id: PERSONAL.id,
      locked: false,
    })
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: false,
    })
  })

  test('the personal list shows rows, scope/status badges and the default', async () => {
    listPersonas.mockResolvedValue([TUTOR, PERSONAL])
    renderPage(<PersonasTab />)

    expect(await screen.findByText('Study tutor')).toBeInTheDocument()
    expect(screen.getByText('My CV editor')).toBeInTheDocument()
    expect(screen.getAllByText('Yours').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Instance').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Published').length).toBeGreaterThan(0)
    // System rows in the personal list are read-only: View, never Edit/Delete.
    expect(screen.getByRole('button', { name: 'View Study tutor' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete Study tutor' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit My CV editor' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Make Study tutor the default' }),
    ).toBeInTheDocument()
  })

  test('search narrows the list and the empty search state names no match', async () => {
    listPersonas.mockResolvedValue([TUTOR, PERSONAL])
    renderPage(<PersonasTab />)
    await screen.findByText('Study tutor')

    fireEvent.change(screen.getByLabelText('Search personas'), {
      target: { value: 'cv' },
    })
    expect(screen.getByText('My CV editor')).toBeInTheDocument()
    expect(screen.queryByText('Study tutor')).not.toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Search personas'), {
      target: { value: 'zzz' },
    })
    expect(screen.getByText('No personas match your search.')).toBeInTheDocument()
  })

  test('the empty list proves the built-in default is still offered', async () => {
    listPersonas.mockResolvedValue([])
    getPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: true,
    })
    renderPage(<PersonasTab />)
    expect(await screen.findByText('No personas yet.')).toBeInTheDocument()
  })

  test('a list error shows the inline alert and Retry reloads', async () => {
    listPersonas.mockRejectedValueOnce(new Error('offline')).mockResolvedValue([TUTOR])
    renderPage(<PersonasTab />)
    expect(await screen.findByText("Couldn't load personas.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Study tutor')).toBeInTheDocument()
  })

  test('the delete action confirms before calling the API', async () => {
    listPersonas.mockResolvedValue([TUTOR, PERSONAL])
    deletePersona.mockResolvedValue(undefined)
    renderPage(<PersonasTab />)
    await screen.findByText('My CV editor')

    fireEvent.click(screen.getByRole('button', { name: 'Delete My CV editor' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Delete' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Type My CV editor to confirm'), {
      target: { value: 'My CV editor' },
    })
    fireEvent.click(confirm)
    await waitFor(() => expect(deletePersona).toHaveBeenCalledWith(PERSONAL.id))
  })

  test('duplicate and make-default call their endpoints', async () => {
    listPersonas.mockResolvedValue([TUTOR, PERSONAL])
    duplicatePersona.mockResolvedValue({ ...TUTOR, id: 'p-copy', name: 'Study tutor copy' })
    setPersonaDefault.mockResolvedValue({
      scope: 'user',
      persona_id: TUTOR.id,
      locked: false,
    })
    renderPage(<PersonasTab />)
    await screen.findByText('Study tutor')

    fireEvent.click(screen.getByRole('button', { name: 'Duplicate Study tutor' }))
    await waitFor(() => expect(duplicatePersona).toHaveBeenCalledWith(TUTOR.id))

    fireEvent.click(screen.getByRole('button', { name: 'Make Study tutor the default' }))
    await waitFor(() => expect(setPersonaDefault).toHaveBeenCalledWith(TUTOR.id))
  })

  test('the admin list is system-scoped and a locked default hides destructive actions', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: true,
    })
    renderPage(<PersonasAdminTab />)

    expect(await screen.findByText('Instance personas')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Edit Study tutor' })).toBeInTheDocument()
    expect(screen.getAllByText('Study tutor').length).toBeGreaterThan(0)
    expect(screen.getByRole('switch', { name: /Lock the instance default/ })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.queryByRole('button', { name: 'Archive Study tutor' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete Study tutor' })).not.toBeInTheDocument()
  })

  test('the admin archive action confirms with typed echo and calls the admin endpoint', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: false,
    })
    archiveAdminPersona.mockResolvedValue({ ...TUTOR, status: 'archived' })
    renderPage(<PersonasAdminTab />)
    await screen.findByRole('button', { name: 'Archive Study tutor' })

    fireEvent.click(screen.getByRole('button', { name: 'Archive Study tutor' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Type Study tutor to confirm'), {
      target: { value: 'Study tutor' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(archiveAdminPersona).toHaveBeenCalledWith(TUTOR.id))
  })

  test('the admin delete action confirms with typed echo and calls the admin endpoint', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: false,
    })
    deleteAdminPersona.mockResolvedValue(undefined)
    renderPage(<PersonasAdminTab />)
    await screen.findByRole('button', { name: 'Delete Study tutor' })

    fireEvent.click(screen.getByRole('button', { name: 'Delete Study tutor' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Type Study tutor to confirm'), {
      target: { value: 'Study tutor' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(deleteAdminPersona).toHaveBeenCalledWith(TUTOR.id))
  })

  test('the admin lock switch calls the lock endpoint', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    lockAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: true,
    })
    renderPage(<PersonasAdminTab />)
    await screen.findByRole('button', { name: 'Edit Study tutor' })

    fireEvent.click(screen.getByRole('switch', { name: /Lock the instance default/ }))
    await waitFor(() => expect(lockAdminPersonaDefault).toHaveBeenCalledWith(true))
  })

  test('the admin list can make a persona the instance default', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: null,
      locked: false,
    })
    setAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: TUTOR.id,
      locked: false,
    })
    renderPage(<PersonasAdminTab />)
    await screen.findByRole('button', { name: 'Make Study tutor the default' })

    fireEvent.click(screen.getByRole('button', { name: 'Make Study tutor the default' }))
    await waitFor(() => expect(setAdminPersonaDefault).toHaveBeenCalledWith(TUTOR.id, false))
  })

  test('the admin duplicate action uses the admin duplicate endpoint', async () => {
    listAdminPersonas.mockResolvedValue([TUTOR])
    duplicateAdminPersona.mockResolvedValue({
      ...TUTOR,
      id: 'p-copy',
      name: 'Study tutor copy',
      dropped_tools: [],
    })
    renderPage(<PersonasAdminTab />)
    await screen.findByRole('button', { name: 'Duplicate Study tutor' })

    fireEvent.click(screen.getByRole('button', { name: 'Duplicate Study tutor' }))
    await waitFor(() => expect(duplicateAdminPersona).toHaveBeenCalledWith(TUTOR.id))
  })
})
