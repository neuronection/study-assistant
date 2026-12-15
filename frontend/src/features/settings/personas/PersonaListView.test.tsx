import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import type { PersonaDetail } from '@/lib/api'

import { PersonaListView } from './PersonaListView'

expect.extend(matchers)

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

function makePersona(
  overrides: Partial<PersonaDetail> & { id: string; name: string },
): PersonaDetail {
  const { id, name, ...rest } = overrides
  return {
    id,
    key: id,
    scope: 'user',
    name,
    description: 'Tightens prose',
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
    tools: [],
    skills: [],
    ...rest,
  }
}

const MINE = makePersona({
  id: 'p-mine',
  key: 'p-mine',
  name: 'My CV editor',
  tags: [{ label: 'Research', icon: '🔎' }],
  avatar: { data_url: 'data:image/png;base64,AAAA' },
})
const SYSTEM = makePersona({
  id: 'p-system',
  key: 'study-tutor',
  name: 'Study tutor',
  scope: 'system',
  status: 'published',
})

function renderList(ui: React.ReactElement) {
  return render(ui)
}

describe('PersonaListView card grid', () => {
  test('cards show avatar/tags and separate read-only rows from editable rows', () => {
    const { container } = renderList(
      <PersonaListView
        scope="user"
        personas={[MINE, SYSTEM]}
        defaultId={MINE.id}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
        onDelete={vi.fn()}
        onDuplicate={vi.fn()}
        onMakeDefault={vi.fn()}
        onCreate={vi.fn()}
      />,
    )
    expect(screen.getByRole('button', { name: 'Edit My CV editor' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'View Study tutor' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete Study tutor' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete My CV editor' })).toBeInTheDocument()
    expect(screen.getAllByText('Research').length).toBeGreaterThan(0)
    expect(container.querySelector('img[src^="data:image/png"]')).toBeInTheDocument()
  })

  test('search, scope, status and tag filters narrow the grid and clear restores', () => {
    const draft = makePersona({
      id: 'p-draft',
      key: 'p-draft',
      name: 'Draft coach',
      scope: 'system',
      status: 'draft',
      tags: [{ label: 'Exam' }],
    })
    const other = makePersona({
      id: 'p-other',
      name: 'Care helper',
      tags: [{ label: 'Care' }],
    })
    renderList(
      <PersonaListView
        scope="user"
        personas={[MINE, SYSTEM, draft, other]}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    const search = screen.getByLabelText('Search personas')

    fireEvent.change(search, { target: { value: 'cv' } })
    expect(screen.getByText('My CV editor')).toBeInTheDocument()
    expect(screen.queryByText('Care helper')).not.toBeInTheDocument()
    fireEvent.change(search, { target: { value: '' } })

    fireEvent.click(screen.getByRole('combobox', { name: 'Scope' }))
    fireEvent.click(screen.getByRole('option', { name: 'Yours' }))
    expect(screen.getByText('My CV editor')).toBeInTheDocument()
    expect(screen.queryByText('Study tutor')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    fireEvent.click(screen.getByRole('combobox', { name: 'Status' }))
    fireEvent.click(screen.getByRole('option', { name: 'Draft' }))
    expect(screen.getByText('Draft coach')).toBeInTheDocument()
    expect(screen.queryByText('My CV editor')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    const tagGroup = screen.getByRole('group', { name: 'Filter by tags' })
    fireEvent.click(within(tagGroup).getByRole('button', { name: 'Care' }))
    expect(screen.getByText('Care helper')).toBeInTheDocument()
    expect(screen.queryByText('My CV editor')).not.toBeInTheDocument()

    fireEvent.change(search, { target: { value: 'zzz' } })
    expect(screen.getByText('No personas match your search.')).toBeInTheDocument()
  })

  test('pagination and per-page controls slice the grid', () => {
    const many = Array.from({ length: 15 }, (_, index) =>
      makePersona({ id: `p-${index}`, name: `Persona ${String(index + 1).padStart(2, '0')}` }),
    )
    renderList(
      <PersonaListView
        scope="user"
        personas={many}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getAllByRole('article')).toHaveLength(12)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    expect(screen.getAllByRole('article')).toHaveLength(3)
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Previous page' }))
    expect(screen.getAllByRole('article')).toHaveLength(12)

    fireEvent.click(screen.getByRole('combobox', { name: 'Per page' }))
    fireEvent.click(screen.getByRole('option', { name: '24' }))
    expect(screen.getAllByRole('article')).toHaveLength(15)
  })

  test('shrinking the filtered set clamps page state and Previous moves one page', () => {
    const many = Array.from({ length: 25 }, (_, index) =>
      makePersona({ id: `p-${index}`, name: `Persona ${String(index + 1).padStart(2, '0')}` }),
    )
    const { rerender } = renderList(
      <PersonaListView
        scope="user"
        personas={many}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    expect(screen.getByText('Page 3 of 3')).toBeInTheDocument()

    // Shrink to two pages while the raw page state was 3.
    rerender(
      <PersonaListView
        scope="user"
        personas={many.slice(0, 13)}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Previous page' }))
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
  })

  test('deep links render safe anchors and draft-pending cards are flagged', () => {
    const pending = makePersona({
      id: 'p-pending',
      key: 'p-pending',
      name: 'Pending update',
      scope: 'system',
      status: 'published',
      draft: {
        revision: 2,
        name: 'Pending update',
        description: '',
        icon: 'sparkles',
        accent: 'neutral',
        avatar: null,
        tags: [],
        copyable: true,
        version_id: 'v-draft',
        updated_at: NOW,
      },
    })
    renderList(
      <PersonaListView
        scope="system"
        personas={[pending]}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
        editorHref={(persona) => `/settings?tab=personas-admin&persona=${persona.id}`}
      />,
    )
    const link = screen.getByRole('link', { name: 'Edit Pending update' })
    expect(link).toHaveAttribute(
      'href',
      '/settings?tab=personas-admin&persona=p-pending',
    )
    expect(screen.getByText('Draft pending')).toBeInTheDocument()
  })

  test('loading and error states use shared busy/alert affordances', () => {
    const { rerender } = renderList(
      <PersonaListView
        scope="user"
        personas={[]}
        loading
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByRole('group', { name: 'Your personas' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    rerender(
      <PersonaListView
        scope="user"
        personas={[]}
        error="Couldn't load personas."
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't load personas.")
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  test('asset avatars/tags render lazy thumb URLs and fall back on error or remote URLs', () => {
    const avatarId = 'a'.repeat(64)
    const tagId = 'b'.repeat(64)
    const avatarThumb = `/api/v1/personas/media/${avatarId}/thumb`
    const tagThumb = `/api/v1/personas/media/${tagId}/thumb`
    const assetPersona = makePersona({
      id: 'p-asset',
      key: 'p-asset',
      name: 'Asset persona',
      avatar: { asset_id: avatarId, url: avatarThumb },
      tags: [{ label: 'Asset tag', asset_id: tagId, url: tagThumb }],
    })
    const remotePersona = makePersona({
      id: 'p-remote',
      key: 'p-remote',
      name: 'Remote persona',
      icon: 'compass',
      avatar: { data_url: 'https://evil.example/avatar.png' },
      tags: [{ label: 'Remote tag', image_url: 'https://evil.example/tag.png' }],
    })
    const { container } = renderList(
      <PersonaListView
        scope="user"
        personas={[assetPersona, remotePersona]}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    const avatarImg = container.querySelector(`img[src="${avatarThumb}"]`)
    const tagImg = container.querySelector(`img[src="${tagThumb}"]`)
    expect(avatarImg).toBeInTheDocument()
    expect(avatarImg).toHaveAttribute('loading', 'lazy')
    expect(tagImg).toBeInTheDocument()
    expect(tagImg).toHaveAttribute('loading', 'lazy')
    expect(container.querySelector('img[src^="https://"]')).not.toBeInTheDocument()
    expect(screen.getAllByText('Remote tag').length).toBeGreaterThan(0)

    fireEvent.error(avatarImg as Element)
    expect(container.querySelector(`img[src="${avatarThumb}"]`)).not.toBeInTheDocument()
    expect(
      container.querySelector('[data-persona-id="p-asset"] [data-as="persona-avatar"] svg'),
    ).toBeInTheDocument()
  })

  test('the grid passes axe on a populated list', async () => {
    const { container } = renderList(
      <PersonaListView
        scope="user"
        personas={[MINE, SYSTEM]}
        defaultId={MINE.id}
        onRetry={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    const results = await axe(container)
    const assertion = expect(results) as unknown as {
      toHaveNoViolations: () => void
    }
    assertion.toHaveNoViolations()
  })
})
