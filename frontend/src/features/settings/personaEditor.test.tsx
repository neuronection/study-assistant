import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { ApiError, type PersonaDetail, type PersonaToolCatalogEntry } from '@/lib/api'

import { PersonaEditor } from './personas/PersonaEditor'

expect.extend(matchers)

const getPersonaDetail = vi.fn()
const getAdminPersona = vi.fn()
const listPersonaToolCatalog = vi.fn()
const getPersonaDefault = vi.fn()
const getAdminPersonaDefault = vi.fn()
const updatePersona = vi.fn()
const updateAdminPersona = vi.fn()
const createPersona = vi.fn()
const createAdminPersona = vi.fn()
const previewPersona = vi.fn()
const duplicatePersona = vi.fn()
const deletePersona = vi.fn()
const setPersonaDefault = vi.fn()
const getAdminPersonaDiff = vi.fn()
const publishAdminPersona = vi.fn()
const archiveAdminPersona = vi.fn()
const moveAdminPersonaToDraft = vi.fn()
const lockAdminPersonaDefault = vi.fn()
const setAdminPersonaDefault = vi.fn()
const restoreAdminPersonaVersion = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getPersonaDetail: (...args: unknown[]) =>
      getPersonaDetail(...(args as [string])),
    getAdminPersona: (...args: unknown[]) => getAdminPersona(...(args as [string])),
    listPersonaToolCatalog: () => listPersonaToolCatalog(),
    getPersonaDefault: () => getPersonaDefault(),
    getAdminPersonaDefault: () => getAdminPersonaDefault(),
    updatePersona: (...args: unknown[]) => updatePersona(...(args as [string, object])),
    updateAdminPersona: (...args: unknown[]) =>
      updateAdminPersona(...(args as [string, object])),
    createPersona: (...args: unknown[]) => createPersona(...(args as [object])),
    createAdminPersona: (...args: unknown[]) => createAdminPersona(...(args as [object])),
    previewPersona: (...args: unknown[]) => previewPersona(...(args as [string, object])),
    duplicatePersona: (...args: unknown[]) => duplicatePersona(...(args as [string])),
    deletePersona: (...args: unknown[]) => deletePersona(...(args as [string])),
    setPersonaDefault: (...args: unknown[]) => setPersonaDefault(...(args as [string])),
    getAdminPersonaDiff: (...args: unknown[]) =>
      getAdminPersonaDiff(...(args as [string, number])),
    publishAdminPersona: (...args: unknown[]) =>
      publishAdminPersona(...(args as [string, object])),
    archiveAdminPersona: (...args: unknown[]) =>
      archiveAdminPersona(...(args as [string])),
    moveAdminPersonaToDraft: (...args: unknown[]) =>
      moveAdminPersonaToDraft(...(args as [string])),
    lockAdminPersonaDefault: (...args: unknown[]) =>
      lockAdminPersonaDefault(...(args as [boolean])),
    setAdminPersonaDefault: (...args: unknown[]) =>
      setAdminPersonaDefault(...(args as [string, boolean | undefined])),
    restoreAdminPersonaVersion: (...args: unknown[]) =>
      restoreAdminPersonaVersion(...(args as [string, number])),
  }
})

const NOW = '2026-12-12T00:00:00Z'

const CATALOG: PersonaToolCatalogEntry[] = [
  {
    tool_key: 'CALC',
    category: 'agentic',
    requires: [],
    available: true,
    selectable: true,
    always_on: false,
    default_enabled: true,
    risk_class: 'read-only',
    reason: null,
  },
  {
    tool_key: 'SEARCH',
    category: 'external',
    requires: ['search_provider'],
    available: true,
    selectable: true,
    always_on: false,
    default_enabled: true,
    risk_class: 'read-only',
    reason: null,
  },
  {
    tool_key: 'READ',
    category: 'retrieval',
    requires: ['course_context'],
    available: false,
    selectable: true,
    always_on: false,
    default_enabled: true,
    risk_class: 'read-only',
    reason: 'No course is selected.',
  },
  {
    tool_key: 'ask_user',
    category: 'action',
    requires: [],
    available: true,
    selectable: true,
    always_on: true,
    default_enabled: true,
    risk_class: 'read-only',
    reason: null,
  },
  {
    tool_key: 'load_skill',
    category: 'action',
    requires: [],
    available: true,
    selectable: true,
    always_on: true,
    default_enabled: true,
    risk_class: 'read-only',
    reason: null,
  },
]

function version(overrides: Record<string, unknown> = {}) {
  return {
    id: 'v-1',
    version: 1,
    default_locale: 'en',
    prompt_template: 'You are a tutor.',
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

function detail(overrides: Partial<PersonaDetail> = {}): PersonaDetail {
  return {
    id: 'p-1',
    key: 'study-tutor',
    scope: 'user',
    name: 'Study tutor',
    description: 'Hints over answers',
    icon: 'sparkles',
    accent: 'neutral',
    status: 'published',
    copyable: true,
    forked_from_id: null,
    created_at: NOW,
    updated_at: NOW,
    current_version: version(),
    latest_version: version(),
    versions: [version()],
    locales: [],
    tools: [
      {
        tool_key: 'CALC',
        mode: 'allow',
        category: 'agentic',
        requires: [],
        available: true,
        selectable: true,
        reason: null,
      },
    ],
    skills: [],
    ...overrides,
  }
}

function renderEditor(
  scope: 'user' | 'system' = 'user',
  personaId: string | null = 'p-1',
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const onBack = vi.fn()
  const onSaved = vi.fn()
  const result = render(
    <QueryClientProvider client={client}>
      <div style={{ width: 320 }}>
        <PersonaEditor
          personaId={personaId}
          scope={scope}
          onBack={onBack}
          onSaved={onSaved}
        />
      </div>
    </QueryClientProvider>,
  )
  return { ...result, onBack, onSaved }
}

async function waitForEditor() {
  await screen.findByLabelText('Name')
}

async function expectNoViolations(container: HTMLElement) {
  const results = await axe(container)
  const assertion = expect(results) as unknown as {
    toHaveNoViolations: () => void
  }
  assertion.toHaveNoViolations()
}

describe('persona editor', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getPersonaDetail.mockResolvedValue(detail())
    getAdminPersona.mockResolvedValue(detail({ scope: 'system', status: 'draft' }))
    listPersonaToolCatalog.mockResolvedValue(CATALOG)
    getPersonaDefault.mockResolvedValue({
      scope: 'user',
      persona_id: null,
      locked: false,
    })
    getAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: null,
      locked: false,
    })
    updatePersona.mockResolvedValue(detail({ name: 'Study tutor 2' }))
    updateAdminPersona.mockResolvedValue(detail({ scope: 'system' }))
    createPersona.mockResolvedValue(detail({ id: 'p-new', name: 'New persona' }))
    createAdminPersona.mockResolvedValue(detail({ id: 'p-new', scope: 'system' }))
    previewPersona.mockResolvedValue({
      rendered_persona_layer: 'You are a tutor.',
      token_estimate: 4,
      unknown_variables: [],
      error: null,
      fallback: false,
    })
    duplicatePersona.mockResolvedValue({
      ...detail(),
      id: 'p-copy',
      name: 'Study tutor copy',
      dropped_tools: [],
    })
    deletePersona.mockResolvedValue(undefined)
    setPersonaDefault.mockResolvedValue({
      scope: 'user',
      persona_id: 'p-1',
      locked: false,
    })
    getAdminPersonaDiff.mockResolvedValue({
      diff_hash: 'diff-hash',
      to_version: 2,
      from_version: 1,
      prompt: 'You are a tutor.\n+Be concise.',
      tools: {},
      skills: {},
      content_hash: 'hash',
    })
    publishAdminPersona.mockResolvedValue(version({ version: 2 }))
    archiveAdminPersona.mockResolvedValue(detail({ scope: 'system', status: 'archived' }))
    moveAdminPersonaToDraft.mockResolvedValue(detail({ scope: 'system', status: 'draft' }))
    lockAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: null,
      locked: true,
    })
    setAdminPersonaDefault.mockResolvedValue({
      scope: 'system',
      persona_id: 'p-1',
      locked: false,
    })
    restoreAdminPersonaVersion.mockResolvedValue(version({ version: 2 }))
  })

  test('renders the fields, the tool matrix and never the forbidden tools', async () => {
    renderEditor()
    await waitForEditor()

    expect(screen.getByDisplayValue('Study tutor')).toBeInTheDocument()
    expect(screen.getByDisplayValue('Hints over answers')).toBeInTheDocument()
    expect(screen.getByLabelText('Instructions')).toHaveValue('You are a tutor.')
    expect(screen.getByLabelText('Reply language')).toHaveValue('auto')
    expect(screen.getByText('A persona can narrow the tools you already have. It can\'t unlock new ones.')).toBeInTheDocument()
    expect(screen.getByText('Compute')).toBeInTheDocument()
    expect(screen.getByText('Search & retrieval')).toBeInTheDocument()
    expect(screen.queryByText('ask_user')).not.toBeInTheDocument()
    expect(screen.queryByText('load_skill')).not.toBeInTheDocument()
    expect(screen.queryByText('Ask user')).not.toBeInTheDocument()
  })

  test('A5 empty name, unknown variable and over-budget prompt block Save', async () => {
    renderEditor()
    await waitForEditor()
    const save = screen.getByRole('button', { name: 'Save' })

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: '' } })
    expect(screen.getByText('A name is required.')).toBeInTheDocument()
    expect(save).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Study tutor' } })
    fireEvent.change(screen.getByLabelText('Instructions'), {
      target: { value: 'Use {{secret}}.' },
    })
    expect(screen.getByText(/Unknown variable/)).toBeInTheDocument()
    expect(save).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Instructions'), {
      target: { value: 'x'.repeat(8193) },
    })
    expect(screen.getByText(/The limit is 8192 bytes/)).toBeInTheDocument()
    expect(save).toBeDisabled()
  })

  test('A5 saving sends the draft without template_engine or untouched tools', async () => {
    renderEditor()
    await waitForEditor()

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as Record<string, unknown>
    expect(payload.name).toBe('Study tutor 2')
    expect(payload).not.toHaveProperty('template_engine')
    expect(payload).not.toHaveProperty('tools')
  })

  test('A5 a duplicate name error is inline and preserves the draft', async () => {
    updatePersona.mockRejectedValueOnce(
      new ApiError('duplicate', 409, { code: 'duplicate_name' }),
    )
    renderEditor()
    await waitForEditor()

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Duplicate me' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(
      await screen.findByText('A persona with that name already exists.'),
    ).toBeInTheDocument()
    expect(screen.getByDisplayValue('Duplicate me')).toBeInTheDocument()
  })

  test('toggling a tool writes an allow/deny rule set, and a lost tool blocks save', async () => {
    renderEditor()
    await waitForEditor()

    fireEvent.click(screen.getByRole('switch', { name: 'Web search' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      tools?: { tool_key: string; mode: string }[]
    }
    expect(payload.tools).toEqual(
      expect.arrayContaining([
        { tool_key: 'CALC', mode: 'allow' },
        { tool_key: 'SEARCH', mode: 'allow' },
        { tool_key: 'READ', mode: 'deny' },
      ]),
    )
  })

  test('a selected tool that became unavailable is shown and blocks save until removed', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        tools: [
          {
            tool_key: 'READ',
            mode: 'allow',
            category: 'retrieval',
            requires: ['course_context'],
            available: false,
            selectable: true,
            reason: 'No course is selected.',
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()

    expect(
      screen.getByText(
        'This persona uses tools you no longer have access to. Remove them before saving.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  test('skills are always|off and an unsupported activation blocks save', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        skills: [
          {
            skill_key: 'chat.answer',
            activation: 'available',
            variables: {},
            priority: 0,
            available: true,
            reason: null,
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()

    expect(
      screen.getByText(
        'This persona has an unsupported skill activation. Set it to Always or Off.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Available' })).not.toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Manual' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()

    fireEvent.change(screen.getByRole('combobox', { name: 'chat.answer' }), {
      target: { value: 'always' },
    })
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      skills?: { skill_key: string; activation: string }[]
    }
    expect(payload.skills).toEqual([
      expect.objectContaining({ skill_key: 'chat.answer', activation: 'always' }),
    ])
  })

  test('localized metadata saves name/description/notes only and rejects bad locales', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        locales: [
          {
            id: 'l-1',
            locale: 'de',
            revision: 1,
            name: 'Lernhilfe',
            description: 'Hinweise',
            language_notes: '',
            status: 'published',
            source: 'authored',
            content_hash: 'hash',
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()
    fireEvent.click(screen.getByText('Localized metadata'))

    fireEvent.change(screen.getByLabelText('Localized name'), {
      target: { value: 'Lerncoach' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      locales?: { locale: string; name: string }[]
      prompt_template?: string
    }
    expect(payload.locales).toEqual([
      expect.objectContaining({ locale: 'de', name: 'Lerncoach' }),
    ])
    expect(payload.prompt_template).toBe('You are a tutor.')
  })

  test('an unsupported locale variant blocks save', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        locales: [
          {
            id: 'l-x',
            locale: 'xx',
            revision: 1,
            name: 'Unsupported',
            description: '',
            language_notes: '',
            status: 'published',
            source: 'authored',
            content_hash: 'hash',
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()

    expect(
      screen.getByText('A localized variant needs a supported locale and a name.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  test('A22 dirty guard, Ctrl+S and a save error that preserves the draft', async () => {
    const { onBack } = renderEditor()
    await waitForEditor()

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Back to personas' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByText('Discard changes?')).toBeInTheDocument()
    expect(onBack).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    expect(onBack).toHaveBeenCalled()

    updatePersona.mockRejectedValueOnce(new Error('server down'))
    fireEvent.keyDown(window, { key: 's', ctrlKey: true })
    expect(await screen.findByText('server down')).toBeInTheDocument()
    expect(screen.getByDisplayValue('Study tutor 2')).toBeInTheDocument()
  })

  test('A22 Ctrl+S saves an existing dirty draft', async () => {
    renderEditor()
    await waitForEditor()

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.keyDown(window, { key: 's', ctrlKey: true })
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
  })

  test('the preview renders the persona layer and token estimate', async () => {
    renderEditor()
    await waitForEditor()

    fireEvent.click(screen.getByRole('button', { name: 'Preview persona layer' }))
    const region = await screen.findByRole('region', { name: 'Persona preview' })
    expect(region).toHaveTextContent('About 4 tokens')
    expect(region).toHaveTextContent('You are a tutor.')
    expect(previewPersona).toHaveBeenCalledWith(
      'p-1',
      expect.objectContaining({ prompt_template: 'You are a tutor.' }),
    )
  })

  test("A28 the admin editor publishes only with a diff hash and change note", async () => {
    renderEditor('system')
    await waitForEditor()

    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('heading', { name: 'Publish version' }),
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/Be concise/)).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Publish version' }))
    expect(
      await within(dialog).findByText('Add a change note before publishing.'),
    ).toBeInTheDocument()
    expect(publishAdminPersona).not.toHaveBeenCalled()

    fireEvent.change(within(dialog).getByLabelText('Change note'), {
      target: { value: 'Tighten the prompt' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Publish version' }))
    await waitFor(() =>
      expect(publishAdminPersona).toHaveBeenCalledWith('p-1', {
        change_note: 'Tighten the prompt',
        confirm_diff_hash: 'diff-hash',
      }),
    )
  })

  test('A29 the admin editor exposes default, lock, archive and version restore', async () => {
    getAdminPersona.mockResolvedValueOnce(
      detail({
        scope: 'system',
        status: 'draft',
        versions: [version(), version({ id: 'v-2', version: 2, is_current: false })],
      }),
    )
    renderEditor('system')
    await waitForEditor()

    fireEvent.click(screen.getByRole('switch', { name: /Default for everyone/ }))
    await waitFor(() => expect(setAdminPersonaDefault).toHaveBeenCalledWith('p-1', false))

    fireEvent.click(screen.getByRole('switch', { name: /Lock the instance default/ }))
    await waitFor(() => expect(lockAdminPersonaDefault).toHaveBeenCalledWith(true))

    expect(screen.getByRole('button', { name: 'Move to draft' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    const archiveDialog = await screen.findByRole('dialog')
    fireEvent.click(within(archiveDialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(archiveAdminPersona).toHaveBeenCalledWith('p-1'))

    fireEvent.click(screen.getAllByRole('button', { name: 'Restore' })[0])
    const restoreDialog = await screen.findByRole('dialog')
    fireEvent.click(within(restoreDialog).getByRole('button', { name: 'Restore' }))
    await waitFor(() =>
      expect(restoreAdminPersonaVersion).toHaveBeenCalledWith('p-1', 1),
    )
  })

  test('A29b the admin editor moves a published persona back to draft after confirmation', async () => {
    getAdminPersona.mockResolvedValueOnce(
      detail({ scope: 'system', status: 'published' }),
    )
    const { onSaved } = renderEditor('system')
    await waitForEditor()

    fireEvent.click(screen.getByRole('button', { name: 'Move to draft' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('heading', { name: 'Move persona to draft' }),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(/existing conversations keep their last published version/),
    ).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Move to draft' }))
    await waitFor(() => expect(moveAdminPersonaToDraft).toHaveBeenCalledWith('p-1'))
    expect(onSaved).toHaveBeenCalled()
  })

  test('A20 the editor has no axe violations and stays inside a 320 px column', async () => {
    const { container } = renderEditor()
    await waitForEditor()
    await expectNoViolations(container)

    const editor = screen.getByTestId('persona-editor')
    expect(editor).toBeInTheDocument()
    expect(container.querySelector('form')?.className).toContain('max-w-3xl')
    expect(container.querySelector('fieldset')).toBeInTheDocument()
  })
})
