import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { ApiError, type PersonaDetail, type PersonaToolCatalogEntry } from '@/lib/api'

import { PersonaEditor } from './personas/PersonaEditor'
import { personaPackSchemaErrors } from './personas/personaSchema'

expect.extend(matchers)

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  try {
    window.history.replaceState(null, '', '/')
  } catch {
    void 0
  }
  try {
    Reflect.deleteProperty(navigator, 'clipboard')
  } catch {
    void 0
  }
})

async function acceptCrop() {
  const apply = await screen.findByRole('button', { name: 'Use image' })
  fireEvent.click(apply)
}

function stubCanvasEncoding() {
  class MockImage {
    naturalWidth = 128
    naturalHeight = 128
    width = 128
    height = 128
    onload: (() => void) | null = null
    onerror: (() => void) | null = null

    set src(_value: string) {
      queueMicrotask(() => this.onload?.())
    }
  }
  vi.stubGlobal('Image', MockImage)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue(
    'data:image/webp;base64,AAAA',
  )
}

const getPersonaDetail = vi.fn()
const getAdminPersona = vi.fn()
const listPersonaToolCatalog = vi.fn()
const getPersonaDefault = vi.fn()
const getAdminPersonaDefault = vi.fn()
const getPersonaBootstrap = vi.fn()
const localizePersona = vi.fn()
const localizeAdminPersona = vi.fn()
const updatePersona = vi.fn()
const updateAdminPersona = vi.fn()
const createPersona = vi.fn()
const createAdminPersona = vi.fn()
const previewPersona = vi.fn()
const previewAdminPersona = vi.fn()
const duplicatePersona = vi.fn()
const deletePersona = vi.fn()
const setPersonaDefault = vi.fn()
const getAdminPersonaDiff = vi.fn()
const publishAdminPersona = vi.fn()
const archiveAdminPersona = vi.fn()
const moveAdminPersonaToDraft = vi.fn()
const discardAdminPersonaDraft = vi.fn()
const reviewPersonaLocale = vi.fn()
const reviewAdminPersonaLocale = vi.fn()
const lockAdminPersonaDefault = vi.fn()
const setAdminPersonaDefault = vi.fn()
const restoreAdminPersonaVersion = vi.fn()
const uploadPersonaMedia = vi.fn()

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
    getPersonaBootstrap: (...args: unknown[]) => getPersonaBootstrap(...args),
    localizePersona: (...args: unknown[]) =>
      localizePersona(...(args as [object])),
    localizeAdminPersona: (...args: unknown[]) =>
      localizeAdminPersona(...(args as [object])),
    updatePersona: (...args: unknown[]) => updatePersona(...(args as [string, object])),
    updateAdminPersona: (...args: unknown[]) =>
      updateAdminPersona(...(args as [string, object])),
    createPersona: (...args: unknown[]) => createPersona(...(args as [object])),
    createAdminPersona: (...args: unknown[]) => createAdminPersona(...(args as [object])),
    previewPersona: (...args: unknown[]) => previewPersona(...(args as [string, object])),
    previewAdminPersona: (...args: unknown[]) =>
      previewAdminPersona(...(args as [string, object])),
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
    discardAdminPersonaDraft: (...args: unknown[]) =>
      discardAdminPersonaDraft(...(args as [string])),
    reviewPersonaLocale: (...args: unknown[]) =>
      reviewPersonaLocale(...(args as [string, string])),
    reviewAdminPersonaLocale: (...args: unknown[]) =>
      reviewAdminPersonaLocale(...(args as [string, string])),
    lockAdminPersonaDefault: (...args: unknown[]) =>
      lockAdminPersonaDefault(...(args as [boolean])),
    setAdminPersonaDefault: (...args: unknown[]) =>
      setAdminPersonaDefault(...(args as [string, boolean | undefined])),
    restoreAdminPersonaVersion: (...args: unknown[]) =>
      restoreAdminPersonaVersion(...(args as [string, number])),
    uploadPersonaMedia: (...args: unknown[]) =>
      uploadPersonaMedia(
        ...(args as [File, 'avatar' | 'tag', { onProgress?: (value: number | null) => void }]),
      ),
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
    getPersonaBootstrap.mockResolvedValue({
      enabled: true,
      personas: [],
      default: null,
      pinned: null,
      tool_catalog: [],
      unavailable_tools: [],
      localize_available: false,
      localize_disabled_reason: 'disabled',
    })
    localizePersona.mockResolvedValue({ localizations: [] })
    localizeAdminPersona.mockResolvedValue({ localizations: [] })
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
    previewAdminPersona.mockResolvedValue({
      rendered_persona_layer: 'Draft persona layer.',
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
    discardAdminPersonaDraft.mockResolvedValue(detail({ scope: 'system' }))
    reviewPersonaLocale.mockResolvedValue({
      id: 'l-1',
      locale: 'de',
      revision: 2,
      name: 'Lernhilfe',
      description: '',
      language_notes: '',
      status: 'draft',
      source: 'machine',
      source_hash: 'source-hash',
      reviewed_by: 'u-admin',
      reviewed_at: NOW,
      stale: false,
      content_hash: 'hash',
    })
    reviewAdminPersonaLocale.mockResolvedValue({
      id: 'l-1',
      locale: 'de',
      revision: 2,
      name: 'Lernhilfe',
      description: '',
      language_notes: '',
      status: 'draft',
      source: 'machine',
      source_hash: 'source-hash',
      reviewed_by: 'u-admin',
      reviewed_at: NOW,
      stale: false,
      content_hash: 'hash',
    })
  })

  test('renders the fields, the tool matrix and never the forbidden tools', async () => {
    renderEditor()
    await waitForEditor()

    expect(screen.getByDisplayValue('Study tutor')).toBeInTheDocument()
    expect(screen.getByLabelText('Name')).toHaveAttribute('dir', 'auto')
    expect(screen.getByDisplayValue('Hints over answers')).toBeInTheDocument()
    expect(screen.getByLabelText('Description')).toHaveAttribute('dir', 'auto')
    expect(screen.getByLabelText('Instructions')).toHaveValue('You are a tutor.')
    expect(screen.getByRole('combobox', { name: 'Reply language' })).toHaveTextContent('Auto')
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

  test('toggling one tool preserves untouched inherit rules and never widens policy', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        tools: [
          {
            tool_key: 'CALC',
            mode: 'inherit',
            category: 'agentic',
            requires: [],
            available: true,
            selectable: true,
            reason: null,
          },
          {
            tool_key: 'SEARCH',
            mode: 'deny',
            category: 'external',
            requires: ['search_provider'],
            available: true,
            selectable: true,
            reason: null,
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()

    expect(screen.getByRole('switch', { name: 'Web search' })).toHaveAttribute(
      'aria-checked',
      'false',
    )
    expect(screen.getByRole('switch', { name: 'Calculator' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    fireEvent.click(screen.getByRole('switch', { name: 'Web search' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      tools?: { tool_key: string; mode: string }[]
    }
    expect(payload.tools).toEqual(
      expect.arrayContaining([
        { tool_key: 'CALC', mode: 'inherit' },
        { tool_key: 'SEARCH', mode: 'inherit' },
      ]),
    )
    expect(payload.tools?.some((rule) => rule.mode === 'allow')).toBe(false)
  })

  test('an untouched inherit rule round-trips verbatim when only another tool is denied', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        tools: [
          {
            tool_key: 'CALC',
            mode: 'inherit',
            category: 'agentic',
            requires: [],
            available: true,
            selectable: true,
            reason: null,
          },
          {
            tool_key: 'SEARCH',
            mode: 'inherit',
            category: 'external',
            requires: ['search_provider'],
            available: true,
            selectable: true,
            reason: null,
          },
        ],
      }),
    )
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
        { tool_key: 'CALC', mode: 'inherit' },
        { tool_key: 'SEARCH', mode: 'deny' },
      ]),
    )
    expect(payload.tools?.some((rule) => rule.mode === 'allow')).toBe(false)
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

  test('skills configuration stays hidden in v1 and existing values are preserved', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        skills: [
          {
            skill_key: 'chat.answer',
            activation: 'always',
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

    // Plan 87b S4: study has one chat skill and no runtime consumer, so the
    // dead configuration section is hidden instead of offering unsupported states.
    expect(screen.queryByText('Skill activation')).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'chat.answer' })).not.toBeInTheDocument()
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

  test('manual skill activation round-trips instead of silently becoming off', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        skills: [
          {
            skill_key: 'chat.answer',
            activation: 'manual',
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
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      skills?: { skill_key: string; activation: string }[]
    }
    expect(payload.skills).toEqual([
      expect.objectContaining({ skill_key: 'chat.answer', activation: 'manual' }),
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

  test('an invalid locale code blocks save', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        locales: [
          {
            id: 'l-x',
            locale: 'en--US',
            revision: 1,
            name: 'Invalid',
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
      screen.getByText('A localized variant needs a valid locale code and a name.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  test('contract-valid locale codes outside the six interface locales save (fr-CA)', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        current_version: version({ default_locale: 'fr-CA', response_language: 'fr-CA' }),
        latest_version: version({ default_locale: 'fr-CA', response_language: 'fr-CA' }),
        locales: [
          {
            id: 'l-ca',
            locale: 'fr-CA',
            revision: 1,
            name: 'Tuteur',
            description: 'Doux',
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
    expect(screen.queryByText(/valid locale code/)).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Localized description'), {
      target: { value: 'Plus doux' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as {
      default_locale?: string
      locales?: { locale: string; description: string }[]
    }
    expect(payload.default_locale).toBe('fr-CA')
    expect(payload.locales).toEqual([
      expect.objectContaining({ locale: 'fr-CA', description: 'Plus doux' }),
    ])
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

  test('admin preview uses the admin route so draft/unpublished content renders', async () => {
    renderEditor('system')
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Preview persona layer' }))
    const region = await screen.findByRole('region', { name: 'Persona preview' })
    expect(region).toHaveTextContent('Draft persona layer.')
    expect(previewAdminPersona).toHaveBeenCalledWith(
      'p-1',
      expect.objectContaining({ prompt_template: 'You are a tutor.' }),
    )
    expect(previewPersona).not.toHaveBeenCalled()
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
    fireEvent.change(within(archiveDialog).getByLabelText('Type Study tutor to confirm'), {
      target: { value: 'Study tutor' },
    })
    fireEvent.click(within(archiveDialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(archiveAdminPersona).toHaveBeenCalledWith('p-1'))

    fireEvent.click(screen.getByRole('button', { name: 'Restore version 1' }))
    const restoreDialog = await screen.findByRole('dialog')
    expect(
      within(restoreDialog).getByText(
        'Restoring publishes a new version immediately and discards any pending draft.',
      ),
    ).toBeInTheDocument()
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
    expect(container.querySelector('.max-w-3xl')).toBeInTheDocument()
    expect(container.querySelector('fieldset')).toBeInTheDocument()
  })

  test('exposes the full contract icon and accent vocabularies', async () => {
    renderEditor()
    await waitForEditor()
    const icons = screen.getByRole('radiogroup', { name: 'Icon' })
    expect(within(icons).getAllByRole('radio')).toHaveLength(10)
    const accents = screen.getByRole('radiogroup', { name: 'Accent' })
    expect(within(accents).getAllByRole('radio')).toHaveLength(5)
  })

  test('maps library camelCase avatar/tags to API snake_case and back', async () => {
    const avatarUrl = 'data:image/png;base64,AAAA'
    const tagImage = 'data:image/png;base64,BBBB'
    const apiDetail = detail({
      avatar: { data_url: avatarUrl },
      tags: [
        { label: 'Research', icon: '🔎' },
        { label: 'Care', image_url: tagImage },
      ],
    })
    getPersonaDetail.mockResolvedValueOnce(apiDetail)
    updatePersona.mockResolvedValueOnce({
      ...apiDetail,
      name: 'Study tutor 2',
    })
    renderEditor()
    await waitForEditor()
    expect(screen.getAllByText('Research').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Care').length).toBeGreaterThan(0)

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as Record<string, unknown>
    expect(payload.avatar).toEqual({ data_url: avatarUrl })
    expect(payload.tags).toEqual([
      { label: 'Research', icon: '🔎' },
      { label: 'Care', image_url: tagImage },
    ])
    expect(payload).not.toHaveProperty('avatarUrl')
    expect(JSON.stringify(payload)).not.toContain('imageUrl')
  })

  test('tag editor emits a new tag mapped to the contract payload', async () => {
    renderEditor()
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Add tag' }))
    fireEvent.change(screen.getByLabelText('Label 1'), {
      target: { value: 'Research' },
    })
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as Record<string, unknown>
    expect(payload.tags).toEqual([{ label: 'Research' }])
  })

  test('source language edits default_locale and saves contract locale fields', async () => {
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
    expect(screen.getByLabelText('Localized name')).toHaveAttribute('maxlength', '40')
    expect(screen.getByLabelText('Localized description')).toHaveAttribute('maxlength', '120')
    expect(screen.getByLabelText('Localized language notes')).toHaveAttribute('maxlength', '500')

    fireEvent.click(screen.getByRole('combobox', { name: /English/i }))
    fireEvent.click(await screen.findByRole('option', { name: /German/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as Record<string, unknown>
    expect(payload.default_locale).toBe('de')
    expect(payload.locales).toEqual([
      expect.objectContaining({ locale: 'de', name: 'Lernhilfe' }),
    ])
  })

  test('machine locale provenance exposes review and calls the review endpoint', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        locales: [
          {
            id: 'l-1',
            locale: 'de',
            revision: 1,
            name: 'Lernhilfe',
            description: '',
            language_notes: '',
            status: 'draft',
            source: 'machine',
            source_hash: 'source-hash',
            reviewed_by: null,
            reviewed_at: null,
            stale: false,
            content_hash: 'hash',
          },
        ],
      }),
    )
    renderEditor()
    await waitForEditor()
    expect(screen.getAllByText('AI-generated — review').length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: 'Mark reviewed' }))
    await waitFor(() => expect(reviewPersonaLocale).toHaveBeenCalledWith('p-1', 'de'))
    expect(await screen.findByText('Deutsch reviewed.')).toBeInTheDocument()
  })

  test('admin draft can be discarded and the published baseline is synced', async () => {
    const draft = {
      revision: 2,
      name: 'Study tutor',
      description: '',
      icon: 'sparkles',
      accent: 'neutral',
      avatar: null,
      tags: [],
      copyable: true,
      version_id: 'v-draft',
      updated_at: NOW,
    }
    getAdminPersona.mockResolvedValueOnce(
      detail({ scope: 'system', status: 'published', draft }),
    )
    discardAdminPersonaDraft.mockResolvedValueOnce(
      detail({ scope: 'system', status: 'published' }),
    )
    renderEditor('system')
    await waitForEditor()
    expect(screen.getByText(/unpublished draft changes/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Discard draft' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Discard draft' }))
    await waitFor(() => expect(discardAdminPersonaDraft).toHaveBeenCalledWith('p-1'))
    expect(
      await screen.findByText('Draft discarded. Published version unchanged.'),
    ).toBeInTheDocument()
  })

  test('admin save posts the draft expected revision and syncs the baseline', async () => {
    const draft = {
      revision: 3,
      name: 'Study tutor',
      description: 'Hints over answers',
      icon: 'sparkles',
      accent: 'neutral',
      avatar: null,
      tags: [],
      copyable: true,
      version_id: 'v-draft',
      updated_at: NOW,
    }
    getAdminPersona.mockResolvedValueOnce(
      detail({ scope: 'system', status: 'draft', draft }),
    )
    updateAdminPersona.mockResolvedValueOnce(
      detail({
        scope: 'system',
        status: 'draft',
        name: 'Study tutor 2',
        draft: { ...draft, revision: 4, name: 'Study tutor 2' },
      }),
    )
    renderEditor('system')
    await waitForEditor()
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updateAdminPersona).toHaveBeenCalled())
    const payload = updateAdminPersona.mock.calls[0][1] as Record<string, unknown>
    expect(payload.expected_revision).toBe(3)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled(),
    )
    expect(screen.getByText('Saved')).toBeInTheDocument()
  })

  test('admin version history compares through the diff endpoint', async () => {
    getAdminPersona.mockResolvedValueOnce(
      detail({
        scope: 'system',
        status: 'published',
        versions: [
          version(),
          version({
            id: 'v-2',
            version: 2,
            is_current: false,
            prompt_template: 'You are a tutor.\nNew prompt',
          }),
        ],
      }),
    )
    getAdminPersonaDiff.mockResolvedValueOnce({
      diff_hash: 'diff-hash',
      to_version: 2,
      from_version: 1,
      prompt: '--- v1\n+++ v2\n@@\n-You are a tutor.\n+You are a tutor.\n+New prompt',
      tools: {},
      skills: {},
      content_hash: 'hash',
    })
    const { container } = renderEditor('system')
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Compare version 2' }))
    await waitFor(() => expect(getAdminPersonaDiff).toHaveBeenCalledWith('p-1', 2))
    await waitFor(() =>
      expect(container.querySelector('[data-as="text-diff-view"]')).toBeInTheDocument(),
    )
  })

  test('publish dialog blocks dirty forms with an explanation', async () => {
    renderEditor('system')
    await waitForEditor()
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 3' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('status')).toHaveTextContent(/Publishing blocked/i)
    expect(
      within(dialog).getByRole('button', { name: 'Publish version' }),
    ).toBeDisabled()
  })

  test('publish dialog surfaces stale-hash conflicts', async () => {
    renderEditor('system')
    await waitForEditor()
    publishAdminPersona.mockRejectedValueOnce(
      new ApiError('changed', 409, { code: 'diff_changed' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Change note'), {
      target: { value: 'Tighten the prompt' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Publish version' }))
    expect(
      await within(dialog).findByText(/The draft changed/),
    ).toBeInTheDocument()
  })

  test('system personas opened from the personal scope are read-only', async () => {
    getPersonaDetail.mockResolvedValueOnce(detail({ scope: 'system' }))
    renderEditor('user')
    await waitForEditor()
    expect(screen.getByText(/managed by your instance/i)).toBeInTheDocument()
    expect(screen.getByLabelText('Name')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Duplicate' })).toBeInTheDocument()
    expect(screen.queryByTestId('persona-save-footer')).not.toBeInTheDocument()
  })

  test('identity block shows immutable key/ID, source indicator and read-only model info', async () => {
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        locales: [
          {
            id: 'l-en',
            locale: 'en',
            revision: 1,
            name: 'Study tutor',
            description: 'Source description',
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
    const immutable = screen.getByTestId('persona-immutable-id')
    expect(immutable).toHaveTextContent('study-tutor')
    expect(immutable).toHaveTextContent('p-1')
    expect(screen.queryByLabelText('Key')).not.toBeInTheDocument()
    expect(screen.getByText(/Uses your configured chat model/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open AI settings' })).toHaveAttribute(
      'href',
      '/settings?tab=ai&section=tasks',
    )
    expect(screen.getByTestId('persona-context-badges')).toHaveTextContent('Published')
    expect(screen.getByTestId('persona-context-badges')).toHaveTextContent('Duplicable')

    const descriptionSource = screen.getByTestId('persona-description-source')
    expect(descriptionSource).toHaveTextContent('Custom')
    fireEvent.click(screen.getByRole('button', { name: 'Reset to source' }))
    expect(screen.getByLabelText('Description')).toHaveValue('Source description')
    expect(screen.getByTestId('persona-description-source')).toHaveTextContent('Source')
  })

  test('unsaved prompt changes show a state and compare inline against the saved version', async () => {
    const { container } = renderEditor()
    await waitForEditor()
    fireEvent.change(screen.getByLabelText('Instructions'), {
      target: { value: 'You are a tutor.\nBe concise.' },
    })
    expect(screen.getByText('Unsaved changes in instructions')).toBeInTheDocument()
    const compare = screen.getByRole('button', { name: 'Compare revision' })
    fireEvent.click(compare)
    expect(compare).toHaveAttribute('aria-expanded', 'true')
    const region = screen.getByRole('region', { name: 'Compare revision' })
    expect(region).toHaveTextContent('Be concise.')
    expect(container.querySelector('[data-as="text-diff-view"]')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Hide changes' }))
    expect(screen.queryByRole('region', { name: 'Compare revision' })).not.toBeInTheDocument()
  })

  test('summary rows expose aria-expanded, keyboard toggles, +N overflow and hash deep links', async () => {
    const locale = (code: string) => ({
      id: `l-${code}`,
      locale: code,
      revision: 1,
      name: `Name ${code}`,
      description: '',
      language_notes: '',
      status: 'published' as const,
      source: 'authored' as const,
      content_hash: 'hash',
    })
    getPersonaDetail.mockResolvedValueOnce(
      detail({ locales: [locale('de'), locale('el'), locale('fr')] }),
    )
    renderEditor()
    await waitForEditor()
    const languages = screen.getByRole('button', { name: /Languages & locales/ })
    expect(languages).toHaveAttribute('aria-expanded', 'true')
    expect(languages).toHaveTextContent('de, el +1')

    const toolRules = screen.getByRole('button', { name: /Tool rules/ })
    expect(toolRules).toHaveAttribute('aria-expanded', 'false')
    const user = userEvent.setup()
    toolRules.focus()
    await user.keyboard('{Enter}')
    expect(toolRules).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/Only explicit allow and deny rules/)).toBeInTheDocument()
    expect(toolRules).toHaveAttribute(
      'aria-controls',
      screen.getByText(/Only explicit allow and deny rules/).closest('div')?.id ?? '',
    )
    toolRules.focus()
    await user.keyboard(' ')
    expect(toolRules).toHaveAttribute('aria-expanded', 'false')

    const skills = screen.getByRole('button', { name: /Skills/ })
    expect(screen.queryByText('Skill activation')).not.toBeInTheDocument()
    fireEvent.click(skills)
    expect(screen.getByText(/Skills are not configurable/)).toBeInTheDocument()
    expect(screen.queryByText('Skill activation')).not.toBeInTheDocument()
  })

  test('summary hash deep link opens, exposes ids and scrolls into view', async () => {
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')
    try {
      window.history.replaceState(null, '', '#persona-section-generation')
      renderEditor()
      await waitForEditor()
      const section = document.getElementById('persona-section-generation')
      expect(section).not.toBeNull()
      expect(section).toHaveAttribute('id', 'persona-section-generation')
      expect(screen.getByRole('button', { name: /Generation/ })).toHaveAttribute(
        'aria-expanded',
        'true',
      )
      expect(screen.getByText(/Personas never choose the model/)).toBeInTheDocument()
      await waitFor(() => expect(scrollSpy).toHaveBeenCalledWith({ block: 'start' }))
      expect(scrollSpy.mock.contexts).toContain(section)
    } finally {
      scrollSpy.mockRestore()
    }
  })

  test('hashchange opens and scrolls to the target section', async () => {
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')
    try {
      renderEditor()
      await waitForEditor()
      const skills = screen.getByRole('button', { name: /Skills/ })
      expect(skills).toHaveAttribute('aria-expanded', 'false')
      act(() => {
        window.location.hash = '#persona-section-skills'
        window.dispatchEvent(new HashChangeEvent('hashchange'))
      })
      await waitFor(() => expect(skills).toHaveAttribute('aria-expanded', 'true'))
      await waitFor(() => expect(scrollSpy).toHaveBeenCalled())
      expect(scrollSpy.mock.contexts).toContain(
        document.getElementById('persona-section-skills'),
      )
      act(() => {
        window.history.replaceState(null, '', window.location.pathname)
        window.dispatchEvent(new PopStateEvent('popstate'))
      })
      await waitFor(() => expect(skills).toHaveAttribute('aria-expanded', 'false'))
    } finally {
      scrollSpy.mockRestore()
    }
  })

  test('toggling a section syncs the URL hash without dropping path or search', async () => {
    window.history.replaceState(
      null,
      '',
      '/settings?tab=tools&section=personas&persona=new',
    )
    renderEditor()
    await waitForEditor()
    const toggle = screen.getByRole('button', { name: /Tool rules/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(window.location.pathname).toBe('/settings')
    expect(window.location.search).toBe('?tab=tools&section=personas&persona=new')
    expect(window.location.hash).toBe('#persona-section-tool-rules')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(window.location.pathname).toBe('/settings')
    expect(window.location.search).toBe('?tab=tools&section=personas&persona=new')
    expect(window.location.hash).toBe('')
  })

  test('Preview JSON shows the schema-valid persona-pack and copies with announcement', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    renderEditor()
    await waitForEditor()
    const toggle = screen.getByRole('button', { name: /Preview JSON/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    const region = screen.getByRole('region', { name: 'Persona pack contract preview' })
    const parsed = JSON.parse(region.textContent ?? '{}') as {
      schema_version: number
      kind: string
      persona: Record<string, unknown>
      version: Record<string, unknown>
    }
    expect(personaPackSchemaErrors(parsed)).toEqual([])
    expect(parsed.schema_version).toBe(1)
    expect(parsed.kind).toBe('persona-pack')
    expect(parsed).not.toHaveProperty('prompt_template')
    expect(parsed).not.toHaveProperty('name')
    expect(parsed.persona).toMatchObject({
      key: 'study-tutor',
      name: 'Study tutor',
      description: 'Hints over answers',
      icon: 'sparkles',
      accent: 'neutral',
      scope: 'user',
      tenant_ref: null,
      user_ref: 'current-user',
      scope_ref: null,
      forked_from: null,
      copyable: true,
    })
    for (const forbidden of ['id', 'versions', 'is_default', 'expected_revision', 'secret']) {
      expect(parsed.persona).not.toHaveProperty(forbidden)
      expect(parsed.version).not.toHaveProperty(forbidden)
    }
    expect(parsed.version).toMatchObject({
      version: 1,
      default_locale: 'en',
      prompt_template: 'You are a tutor.',
      template_engine: 'restricted',
      response_language: 'auto',
      language_notes: '',
      tool_rules: [{ tool_key: 'calc', mode: 'allow' }],
      change_note: '',
    })
    expect(parsed.version.content_hash).toMatch(/^[0-9a-f]{64}$/)
    expect(parsed.version.generation).toEqual({
      temperature: 0.7,
      top_p: 1,
      max_tokens: 2048,
      stop: [],
    })
    expect(region.textContent).not.toMatch(/avatarUrl|imageUrl/)

    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(region.textContent))
    expect(await screen.findByText('Preview JSON copied.')).toBeInTheDocument()
  })

  test('sticky footer uses Save & Create on create and explains blocked saves', async () => {
    renderEditor('user', null)
    await waitForEditor()
    const footer = screen.getByTestId('persona-save-footer')
    const save = within(footer).getByRole('button', { name: 'Save & Create' })
    expect(save).toBeDisabled()
    expect(within(footer).getByRole('status')).toHaveTextContent(
      'Complete the highlighted fields before saving.',
    )
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Fresh persona' },
    })
    expect(save).toBeEnabled()
    expect(within(footer).getByRole('status')).toHaveTextContent('Unsaved changes')
    fireEvent.click(save)
    await waitFor(() => expect(createPersona).toHaveBeenCalled())
  })

  test('reset confirms before restoring the saved baseline', async () => {
    renderEditor()
    await waitForEditor()
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Changed name' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Reset changes?')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reset' }))
    await waitFor(() =>
      expect(screen.getByLabelText('Name')).toHaveValue('Study tutor'),
    )
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  test('save conflict disables Save with an explanation and Reload syncs', async () => {
    renderEditor()
    await waitForEditor()
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Changed name' },
    })
    updatePersona.mockRejectedValueOnce(
      new ApiError('changed', 409, { code: 'diff_changed' }),
    )
    getPersonaDetail.mockResolvedValueOnce(detail({ name: 'Server coach' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      (await screen.findAllByText('Changed elsewhere; reload before saving.')).length,
    ).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() =>
      expect(screen.getByLabelText('Name')).toHaveValue('Server coach'),
    )
    expect(screen.queryByRole('button', { name: 'Reload' })).not.toBeInTheDocument()
  })

  test('admin footer carries the Publish action', async () => {
    renderEditor('system')
    await waitForEditor()
    const footer = screen.getByTestId('persona-save-footer')
    expect(within(footer).getByRole('button', { name: 'Publish' })).toBeInTheDocument()
  })

  test('avatar upload returns an asset reference and saves {asset_id,url}', async () => {
    const assetId = 'c'.repeat(64)
    const mediaPath = `/api/v1/personas/media/${assetId}`
    uploadPersonaMedia.mockResolvedValue({
      asset_id: assetId,
      kind: 'avatar',
      url: mediaPath,
      thumb_url: `${mediaPath}/thumb`,
      width: 512,
      height: 512,
      bytes: 1200,
      content_type: 'image/webp',
      sha256: assetId,
    })
    const { container } = renderEditor()
    await waitForEditor()
    const input = container.querySelector(
      '[data-as="persona-avatar-picker"] input[type="file"]',
    ) as HTMLInputElement
    fireEvent.change(input, {
      target: {
        files: [new File(['avatar'], 'avatar.png', { type: 'image/png' })],
      },
    })
    await acceptCrop()
    await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
    expect(uploadPersonaMedia.mock.calls[0][1]).toBe('avatar')
    await waitFor(() =>
      expect(container.querySelector(`img[src="${mediaPath}"]`)).toBeInTheDocument(),
    )
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as { avatar?: unknown }
    expect(payload.avatar).toEqual({ asset_id: assetId, url: mediaPath })
  })

  test('tag logo upload uses the tag kind and remove clears asset refs', async () => {
    const assetId = 'd'.repeat(64)
    const mediaPath = `/api/v1/personas/media/${assetId}`
    uploadPersonaMedia.mockResolvedValue({
      asset_id: assetId,
      kind: 'tag',
      url: mediaPath,
      thumb_url: `${mediaPath}/thumb`,
      width: 128,
      height: 128,
      bytes: 800,
      content_type: 'image/webp',
      sha256: assetId,
    })
    const { container } = renderEditor()
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Add tag' }))
    fireEvent.change(screen.getByLabelText('Label 1'), {
      target: { value: 'Research' },
    })
    const input = container.querySelector(
      '[data-as="persona-tag-row"] input[type="file"]',
    ) as HTMLInputElement
    fireEvent.change(input, {
      target: { files: [new File(['logo'], 'logo.png', { type: 'image/png' })] },
    })
    await acceptCrop()
    await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
    expect(uploadPersonaMedia.mock.calls[0][1]).toBe('tag')
    await waitFor(() =>
      expect(
        container.querySelector(`img[src="${mediaPath}/thumb"]`),
      ).toBeInTheDocument(),
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Remove logo for Research' }),
    )
    await waitFor(() =>
      expect(
        container.querySelector(`img[src="${mediaPath}/thumb"]`),
      ).not.toBeInTheDocument(),
    )
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as { tags?: unknown }
    expect(payload.tags).toEqual([{ label: 'Research' }])
  })

  test('upload failure falls back to the client data_url path and shows the typed error', async () => {
    stubCanvasEncoding()
    uploadPersonaMedia.mockRejectedValueOnce(
      new ApiError('media disabled', 503, {
        code: 'media_upload_disabled',
        message: 'persona media uploads are disabled',
      }),
    )
    const { container } = renderEditor()
    await waitForEditor()
    const input = container.querySelector(
      '[data-as="persona-avatar-picker"] input[type="file"]',
    ) as HTMLInputElement
    fireEvent.change(input, {
      target: {
        files: [new File(['avatar'], 'avatar.png', { type: 'image/png' })],
      },
    })
    await acceptCrop()
    await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
    expect(await screen.findByText(/Uploads are disabled/)).toBeInTheDocument()
    await waitFor(() =>
      expect(
        container.querySelector('img[src="data:image/webp;base64,AAAA"]'),
      ).toBeInTheDocument(),
    )
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Study tutor 2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(updatePersona).toHaveBeenCalled())
    const payload = updatePersona.mock.calls[0][1] as { avatar?: unknown }
    expect(payload.avatar).toEqual({ data_url: 'data:image/webp;base64,AAAA' })
  })

  test.each([
    [
      '413 too large',
      new ApiError('too large', 413, { code: 'payload_too_large' }),
      /5 MiB/,
    ],
    [
      '422 invalid media',
      new ApiError('invalid', 422, { code: 'invalid_media' }),
      /That image could not be uploaded/,
    ],
    [
      '429 rate limited',
      new ApiError('slow', 429, { code: 'media_upload_rate_limited' }),
      /Too many uploads/,
    ],
    [
      '403 forbidden',
      new ApiError('forbidden', 403, { code: 'forbidden' }),
      /Could not upload that image/,
    ],
    [
      '500 server error',
      new ApiError('server', 500, { code: 'other' }),
      /Could not upload that image/,
    ],
    [
      '503 generic code',
      new ApiError('unavailable', 503, { code: 'other' }),
      /Upload is unavailable/,
    ],
    [
      '503 no code',
      new ApiError('unavailable', 503),
      /Upload is unavailable/,
    ],
    ['non-ApiError failure', new Error('network'), /Upload is unavailable/],
  ])(
    'upload error %s surfaces without falling back to a data URL',
    async (_label, error, notice) => {
      stubCanvasEncoding()
      uploadPersonaMedia.mockRejectedValueOnce(error)
      const { container } = renderEditor()
      await waitForEditor()
      const input = container.querySelector(
        '[data-as="persona-avatar-picker"] input[type="file"]',
      ) as HTMLInputElement
      fireEvent.change(input, {
        target: {
          files: [new File(['avatar'], 'avatar.png', { type: 'image/png' })],
        },
      })
      await acceptCrop()
      await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
      expect(await screen.findByText(notice)).toBeInTheDocument()
      await waitFor(() =>
        expect(
          container.querySelector('[data-as="persona-avatar-picker"] img'),
        ).not.toBeInTheDocument(),
      )
      expect(container.innerHTML).not.toContain('data:image/webp;base64,AAAA')
    },
  )

  test('media upload failure 404 still falls back to local data URL encoding', async () => {
    stubCanvasEncoding()
    uploadPersonaMedia.mockRejectedValueOnce(new ApiError('missing', 404))
    const { container } = renderEditor()
    await waitForEditor()
    const input = container.querySelector(
      '[data-as="persona-avatar-picker"] input[type="file"]',
    ) as HTMLInputElement
    fireEvent.change(input, {
      target: {
        files: [new File(['avatar'], 'avatar.png', { type: 'image/png' })],
      },
    })
    await acceptCrop()
    await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
    expect(await screen.findByText(/Upload is unavailable/)).toBeInTheDocument()
    await waitFor(() =>
      expect(
        container.querySelector('img[src="data:image/webp;base64,AAAA"]'),
      ).toBeInTheDocument(),
    )
  })

  test('media_disabled 503 still falls back to local data URL encoding', async () => {
    stubCanvasEncoding()
    uploadPersonaMedia.mockRejectedValueOnce(
      new ApiError('media disabled', 503, {
        code: 'media_disabled',
        message: 'persona media is disabled',
      }),
    )
    const { container } = renderEditor()
    await waitForEditor()
    const input = container.querySelector(
      '[data-as="persona-avatar-picker"] input[type="file"]',
    ) as HTMLInputElement
    fireEvent.change(input, {
      target: {
        files: [new File(['avatar'], 'avatar.png', { type: 'image/png' })],
      },
    })
    await acceptCrop()
    await waitFor(() => expect(uploadPersonaMedia).toHaveBeenCalled())
    expect(await screen.findByText(/Persona media is disabled/)).toBeInTheDocument()
    await waitFor(() =>
      expect(
        container.querySelector('img[src="data:image/webp;base64,AAAA"]'),
      ).toBeInTheDocument(),
    )
  })

  test('oversize images are rejected before upload', async () => {
    const { container } = renderEditor()
    await waitForEditor()
    const input = container.querySelector(
      '[data-as="persona-avatar-picker"] input[type="file"]',
    ) as HTMLInputElement
    const file = new File(['avatar'], 'huge.png', { type: 'image/png' })
    Object.defineProperty(file, 'size', { value: 5 * 1024 * 1024 + 1 })
    fireEvent.change(input, { target: { files: [file] } })
    expect(await screen.findByText('Image too large.')).toBeInTheDocument()
    expect(uploadPersonaMedia).not.toHaveBeenCalled()
  })

  test('asset avatar and tag refs from the detail render at full URLs', async () => {
    const avatarId = 'e'.repeat(64)
    const tagId = 'f'.repeat(64)
    const avatarUrl = `/api/v1/personas/media/${avatarId}`
    const tagUrl = `/api/v1/personas/media/${tagId}`
    getPersonaDetail.mockResolvedValueOnce(
      detail({
        avatar: { asset_id: avatarId, url: avatarUrl },
        tags: [{ label: 'Asset tag', asset_id: tagId, url: tagUrl }],
      }),
    )
    const { container } = renderEditor()
    await waitForEditor()
    expect(container.querySelector(`img[src="${avatarUrl}"]`)).toBeInTheDocument()
    expect(container.querySelector(`img[src="${tagUrl}"]`)).toBeInTheDocument()
  })

  test('AI localization generates machine draft rows without saving or publishing', async () => {
    getPersonaBootstrap.mockResolvedValue({
      enabled: true,
      personas: [],
      default: null,
      pinned: null,
      tool_catalog: [],
      unavailable_tools: [],
      localize_available: true,
      localize_disabled_reason: null,
    })
    getPersonaDetail.mockResolvedValue(
      detail({
        locales: [
          {
            id: 'l-de',
            locale: 'de',
            revision: 1,
            name: 'Bestehend',
            description: '',
            language_notes: '',
            status: 'published',
            source: 'authored',
            source_hash: null,
            reviewed_by: null,
            reviewed_at: null,
            stale: false,
            content_hash: 'h',
          },
        ],
      }),
    )
    localizePersona.mockImplementation(async (payload: unknown) => {
      const body = payload as { target_locales: string[] }
      return {
        localizations: body.target_locales.map((locale) => ({
          locale,
          name: `Name ${locale}`,
          description: `Desc ${locale}`,
          language_notes: `Notes ${locale}`,
          source: 'machine' as const,
        })),
      }
    })
    renderEditor()
    await waitForEditor()
    fireEvent.click(
      screen.getByRole('button', { name: 'Generate from English' }),
    )
    const dialog = await screen.findByRole('dialog')
    // The active existing locale is preselected; switch the target to fr.
    fireEvent.click(
      within(dialog).getByRole('checkbox', { name: /Deutsch \(de\)/ }),
    )
    fireEvent.click(
      within(dialog).getByRole('checkbox', { name: /français \(fr\)/i }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: /^Generate$/ }))
    await waitFor(() => expect(localizePersona).toHaveBeenCalledTimes(1))
    expect(localizePersona).toHaveBeenCalledWith({
      source_locale: 'en',
      source: {
        name: 'Study tutor',
        description: 'Hints over answers',
        language_notes: '',
      },
      target_locales: ['fr'],
      persona_id: 'p-1',
    })
    await waitFor(() =>
      expect(screen.getByTestId('persona-save-footer')).toHaveTextContent(
        'Unsaved changes',
      ),
    )
    expect(updatePersona).not.toHaveBeenCalled()
    expect(publishAdminPersona).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    // Source row stays untouched; the generated row is machine + needs review.
    expect(screen.getByLabelText('Name')).toHaveValue('Study tutor')
    fireEvent.pointerDown(screen.getByRole('button', { name: /^Locale: / }))
    fireEvent.click(await screen.findByRole('menuitemradio', { name: /français/i }))
    expect(screen.getAllByText('AI-generated — review').length).toBeGreaterThan(0)
    expect(screen.getByLabelText('Localized name')).toHaveValue('Name fr')
  })

  test('AI localization disabled state explains flag and unassigned reasons', async () => {
    getPersonaBootstrap.mockResolvedValueOnce({
      enabled: true,
      personas: [],
      default: null,
      pinned: null,
      tool_catalog: [],
      unavailable_tools: [],
      localize_available: false,
      localize_disabled_reason: 'unassigned',
    })
    renderEditor()
    await waitForEditor()
    const button = screen.getByRole('button', { name: 'Generate from English' })
    expect(button).toBeDisabled()
    expect(
      await screen.findByText(/until an administrator assigns a model/),
    ).toBeInTheDocument()
  })

  test('AI localization errors map per locale and retry works', async () => {
    getPersonaBootstrap.mockResolvedValue({
      enabled: true,
      personas: [],
      default: null,
      pinned: null,
      tool_catalog: [],
      unavailable_tools: [],
      localize_available: true,
      localize_disabled_reason: null,
    })
    getPersonaDetail.mockResolvedValue(
      detail({
        locales: [
          {
            id: 'l-fr',
            locale: 'fr',
            revision: 1,
            name: '',
            description: '',
            language_notes: '',
            status: 'draft',
            source: 'authored',
            source_hash: null,
            reviewed_by: null,
            reviewed_at: null,
            stale: false,
            content_hash: 'h',
          },
        ],
      }),
    )
    localizePersona
      .mockRejectedValueOnce(
        new ApiError('rate limited', 429, {
          code: 'localize_rate_limited',
          message: 'slow down',
        }),
      )
      .mockResolvedValueOnce({
        localizations: [
          {
            locale: 'fr',
            name: 'Coach',
            description: '',
            language_notes: '',
            source: 'machine',
          },
        ],
      })
    renderEditor()
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Generate from English' }))
    const dialog = await screen.findByRole('dialog')
    // Active locale fr is preselected.
    expect(
      within(dialog).getByRole('checkbox', { name: /français \(fr\)/i }),
    ).toBeChecked()
    fireEvent.click(within(dialog).getByRole('button', { name: /^Generate$/ }))
    expect(
      await screen.findByText(/Too many requests — wait a minute/),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Generate localization for/ }))
    const retryDialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(retryDialog).getByRole('button', { name: /^Generate$/ }),
    )
    await waitFor(() =>
      expect(screen.getByLabelText('Localized name')).toHaveValue('Coach'),
    )
  })

  test('AI localization requires overwrite confirmation for existing localized rows', async () => {
    getPersonaBootstrap.mockResolvedValue({
      enabled: true,
      personas: [],
      default: null,
      pinned: null,
      tool_catalog: [],
      unavailable_tools: [],
      localize_available: true,
      localize_disabled_reason: null,
    })
    getPersonaDetail.mockResolvedValue(
      detail({
        locales: [
          {
            id: 'l-fr',
            locale: 'fr',
            revision: 1,
            name: 'Existant',
            description: 'Ancien',
            language_notes: '',
            status: 'published',
            source: 'authored',
            source_hash: null,
            reviewed_by: null,
            reviewed_at: null,
            stale: false,
            content_hash: 'h',
          },
        ],
      }),
    )
    localizePersona.mockResolvedValue({
      localizations: [
        {
          locale: 'fr',
          name: 'Nouveau',
          description: '',
          language_notes: '',
          source: 'machine',
        },
      ],
    })
    renderEditor()
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Generate from English' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Will overwrite')).toBeInTheDocument()
    const confirm = within(dialog).getByRole('button', { name: /^Generate$/ })
    expect(confirm).toBeDisabled()
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: /Overwrite the existing localized content/,
      }),
    )
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
    await waitFor(() => expect(localizePersona).toHaveBeenCalled())
  })

  test('publishing unreviewed machine locales requires acknowledgement', async () => {
    getAdminPersona.mockResolvedValue(
      detail({
        scope: 'system',
        status: 'draft',
        locales: [
          {
            id: 'l-fr',
            locale: 'fr',
            revision: 1,
            name: 'Coach',
            description: '',
            language_notes: '',
            status: 'draft',
            source: 'machine',
            source_hash: 'src',
            reviewed_by: null,
            reviewed_at: null,
            stale: false,
            content_hash: 'h',
          },
        ],
      }),
    )
    renderEditor('system')
    await waitForEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText(/unreviewed AI-generated locales/),
    ).toBeInTheDocument()
    fireEvent.change(within(dialog).getByLabelText('Change note'), {
      target: { value: 'Release v2' },
    })
    const publishButton = within(dialog).getByRole('button', {
      name: 'Publish version',
    })
    expect(publishButton).toBeDisabled()
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: /I reviewed the AI-generated locales/,
      }),
    )
    expect(publishButton).toBeEnabled()
    fireEvent.click(publishButton)
    await waitFor(() => expect(publishAdminPersona).toHaveBeenCalled())
  })
})
