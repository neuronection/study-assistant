import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { SettingsPage } from './SettingsPage'

const getCurrentUser = vi.fn().mockReturnValue({
  id: 'u-admin',
  email: 'ada@example.com',
  full_name: 'Ada Lovelace',
  is_admin: true,
  is_active: true,
})

vi.mock('@/lib/auth-session', () => ({
  getCurrentUser: () => getCurrentUser(),
  setCurrentUser: vi.fn(),
}))

const listSkills = vi.fn()
const listCourseTypes = vi.fn()
const listCourses = vi.fn()
const skillVersions = vi.fn()
const skillResolution = vi.fn()
const contextVars = vi.fn()
const saveSkillVersion = vi.fn()
const exportSkillPack = vi.fn()
const importSkillPackPreview = vi.fn()
const importSkillPackCommit = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listSkills: () => listSkills(),
    listCourseTypes: () => listCourseTypes(),
    listCourses: () => listCourses(),
    skillVersions: (key: string) => skillVersions(key),
    skillResolution: (key: string, courseId?: string | null) => skillResolution(key, courseId),
    contextVars: () => contextVars(),
    saveSkillVersion: (key: string, body: unknown) => saveSkillVersion(key, body),
    exportSkillPack: (keys: string[]) => exportSkillPack(keys),
    importSkillPackPreview: (pack: unknown) => importSkillPackPreview(pack),
    importSkillPackCommit: (pack: unknown, res: Record<string, string>) =>
      importSkillPackCommit(pack, res),
    listProviders: () => Promise.resolve([]),
    listModels: () => Promise.resolve([]),
    listTasks: () => Promise.resolve([]),
    listPresets: () => Promise.resolve({}),
  }
})

async function renderSettings(initial = '/settings?tab=ai&section=skills') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rootRoute = createRootRoute({ component: () => <Outlet /> })
  const settingsRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings',
    validateSearch: (search: Record<string, unknown>) => ({
      tab: typeof search.tab === 'string' ? search.tab : undefined,
      section: typeof search.section === 'string' ? search.section : undefined,
    }),
    component: () => <SettingsPage />,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([settingsRoute]),
    history: createMemoryHistory({ initialEntries: [initial] }),
  })
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
  await screen.findByRole('tab', { name: 'Skills' })
  return result
}

describe('Settings Skills tab', () => {
  beforeEach(() => {
    getCurrentUser.mockReturnValue({
      id: 'u-admin',
      email: 'ada@example.com',
      full_name: 'Ada Lovelace',
      is_admin: true,
      is_active: true,
    })
    listSkills.mockReset()
    listCourseTypes.mockReset()
    listCourses.mockReset()
    skillVersions.mockReset()
    skillResolution.mockReset()
    contextVars.mockReset()
    saveSkillVersion.mockReset()
    exportSkillPack.mockReset()
    importSkillPackPreview.mockReset()
    importSkillPackCommit.mockReset()
    exportSkillPack.mockResolvedValue({ format: 'sa-skills/v1', exported_at: 'now', skills: [] })
    listSkills.mockResolvedValue([
      {
        key: 'tutor.hint',
        task: 'tutor',
        name: 'Tutor hint',
        description: 'Guided hint ladder',
        is_system: true,
      },
    ])
    listCourseTypes.mockResolvedValue([{ id: '1', key: 'math', name: 'Math', description: null }])
    listCourses.mockResolvedValue([])
    skillVersions.mockResolvedValue([
      {
        id: '1',
        scope_type: 'system',
        scope_ref: null,
        version: 1,
        system_template: 'You are a patient tutor.',
        user_template: '',
        contract: { max_words: 100, no_answer_reveal: true },
        is_active: true,
        created_at: '2026-08-19',
      },
    ])
    skillResolution.mockResolvedValue({
      chain: { system: 'v1' },
      active: {
        id: '1',
        scope_type: 'system',
        scope_ref: null,
        version: 1,
        system_template: 'You are a patient tutor.',
        user_template: '',
        contract: { max_words: 100, no_answer_reveal: true },
        is_active: true,
        created_at: '2026-08-19',
      },
    })
    contextVars.mockResolvedValue({ hint_level: { type: 'int', docs: 'level' } })
  })

  test('lists skills and opens the editor', async () => {
    await renderSettings()
    expect(await screen.findByText('Tutor hint')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /edit/i }))
    expect(await screen.findByText(/System template/)).toBeInTheDocument()
    const systemArea = screen.getByLabelText(/System template/) as HTMLTextAreaElement
    await waitFor(() => expect(systemArea.placeholder).toContain('patient tutor'))
  })

  test('non-admin sees only the course scope and no local import/export', async () => {
    getCurrentUser.mockReturnValue({
      id: 'u-plain',
      email: 'grace@example.com',
      full_name: '',
      is_admin: false,
      is_active: true,
    })
    listCourses.mockResolvedValue([
      { id: 'course-1', title: 'Owned course', course_type_id: '1' },
    ])
    await renderSettings()
    fireEvent.click(await screen.findByRole('button', { name: /edit/i }))
    await screen.findByText(/System template/)
    expect(screen.queryByRole('button', { name: /^system/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /course type/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /export pack/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /import pack/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /test run/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /restore/i })).not.toBeInTheDocument()
  })

  test('saving creates a new version with the edited template', async () => {
    saveSkillVersion.mockResolvedValue({ id: '2', version: 2 })
    await renderSettings()
    fireEvent.click(await screen.findByRole('button', { name: /edit/i }))
    const systemArea = (await screen.findByLabelText(/System template/)) as HTMLTextAreaElement
    fireEvent.change(systemArea, { target: { value: 'You are a very Socratic tutor.' } })
    fireEvent.click(screen.getByRole('button', { name: /save new version/i }))
    await waitFor(() =>
      expect(saveSkillVersion).toHaveBeenCalledWith(
        'tutor.hint',
        expect.objectContaining({
          scope_type: 'system',
          system_template: 'You are a very Socratic tutor.',
        })
      )
    )
  })
})

describe('Settings Skills tab — packs', () => {
  beforeEach(() => {
    listSkills.mockResolvedValue([
      {
        key: 'tutor.hint',
        task: 'tutor',
        name: 'Tutor hint',
        description: 'Guided hint ladder',
        is_system: true,
      },
    ])
    listCourseTypes.mockResolvedValue([{ id: '1', key: 'math', name: 'Math', description: null }])
    listCourses.mockResolvedValue([])
    skillVersions.mockResolvedValue([])
    skillResolution.mockResolvedValue({ chain: { system: 'v1' }, active: null })
    contextVars.mockResolvedValue({})
  })

  test('exports a skill pack from the row action', async () => {
    await renderSettings()
    fireEvent.click(await screen.findByTitle(/export skill pack/i))
    await waitFor(() => expect(exportSkillPack).toHaveBeenCalledWith(['tutor.hint']))
  })

  test('import flow: preview, resolution, commit', async () => {
    const pack = {
      format: 'sa-skills/v1',
      exported_at: 'now',
      skills: [
        {
          task: 'tutor',
          key: 'tutor.hint',
          name: 'Tutor hint',
          description: null,
          is_system: true,
          versions: [
            {
              version: 1,
              system_template: 'You are a patient tutor.',
              user_template: '',
              params: null,
              contract: null,
              is_active: true,
            },
          ],
        },
      ],
    }
    importSkillPackPreview.mockResolvedValue({
      format: 'sa-skills/v1',
      skills: [
        {
          key: 'tutor.hint',
          task: 'tutor',
          name: 'Tutor hint',
          description: null,
          version_count: 1,
          active_version: 1,
          collision: true,
          errors: [],
        },
      ],
    })
    importSkillPackCommit.mockResolvedValue({
      created: [],
      replaced: ['tutor.hint'],
      renamed: [],
      skipped: [],
    })
    await renderSettings()
    fireEvent.click(await screen.findByRole('button', { name: /import pack…/i }))
    const input = await screen.findByLabelText(/pack file/i, { selector: 'input' })
    const file = new File([JSON.stringify(pack)], 'pack.json', {
      type: 'application/json',
    })
    fireEvent.change(input, { target: { files: [file] } })
    expect(await screen.findByText(/already exists here/)).toBeInTheDocument()
    const select = screen.getByLabelText(/resolution for tutor\.hint/i)
    fireEvent.change(select, { target: { value: 'replace' } })
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }))
    await waitFor(() =>
      expect(importSkillPackCommit).toHaveBeenCalledWith(pack, { 'tutor.hint': 'replace' })
    )
    expect(await screen.findByText(/imported 1 skill/i)).toBeInTheDocument()
  })
})
