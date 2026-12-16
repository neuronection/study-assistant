import { Plus, Sparkles } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Combobox } from '@/components/ui/combobox'
import {
  PersonaCardGrid,
  matchesPersonaQuery,
  personaMatchesTags,
  uniquePersonaTags,
  type PersonaCardGridLabels,
  type PersonaCardItem,
} from '@/components/ui/persona-list'
import { PersonaTagChip } from '@/components/ui/persona-fields'
import { SearchInput } from '@/components/ui/SearchInput'
import { SettingsPageHeader } from '@/components/ui/settings-page-header'
import type { Persona, PersonaDetail } from '@/lib/api'
import {
  asPersonaAccent,
  personaAvatarFields,
  personaIcon,
  personaTagsFromApi,
} from '@/lib/personaCatalog'

import { localeName } from './personaTypes'

type PersonaRow = Persona | PersonaDetail
type ScopeFilter = 'all' | 'user' | 'system'
type StatusFilter = 'all' | 'draft' | 'published' | 'archived'

const PAGE_SIZES = [12, 24, 48] as const

export interface PersonaListViewProps {
  scope: 'user' | 'system'
  personas: PersonaRow[]
  defaultId?: string | null
  defaultLocked?: boolean
  loading?: boolean
  error?: string | null
  onRetry: () => void
  onCreate?: () => void
  onEdit: (persona: PersonaRow) => void
  onView?: (persona: PersonaRow) => void
  editorHref?: (persona: PersonaRow) => string | undefined
  onDuplicate?: (persona: PersonaRow) => void
  onDelete?: (persona: PersonaRow) => void
  onArchive?: (persona: PersonaRow) => void
  onPublish?: (persona: PersonaRow) => void
  onMakeDefault?: (persona: PersonaRow) => void
  onVersionHistory?: (persona: PersonaRow) => void
  busyAction?: (persona: PersonaRow) => string | null
}

function replyLanguageOf(persona: PersonaRow): string | undefined {
  const version = persona.current_version ?? persona.latest_version ?? null
  const language = version?.response_language
  if (language === undefined || language === null || language === 'auto') {
    return undefined
  }
  return localeName(language)
}

function isReadOnlyRow(scope: 'user' | 'system', persona: PersonaRow): boolean {
  return scope === 'user' && persona.scope === 'system'
}

/**
 * Persona settings card grid (plan 246 §2 list UX). Owns filters and paging
 * locally; the page owns loading/error and every mutation so this surface
 * stays non-admin on the personal page.
 */
export function PersonaListView({
  scope,
  personas,
  defaultId = null,
  defaultLocked = false,
  loading = false,
  error = null,
  onRetry,
  onCreate,
  onEdit,
  onView,
  editorHref,
  onDuplicate,
  onDelete,
  onArchive,
  onPublish,
  onMakeDefault,
  onVersionHistory,
  busyAction,
}: PersonaListViewProps) {
  const { t } = useTranslation()
  const admin = scope === 'system'
  const [query, setQuery] = useState('')
  const [scopeFilter, setScopeFilter] = useState<ScopeFilter>('all')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [selectedTags, setSelectedTags] = useState<string[]>([])
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState<number>(12)

  const cards = useMemo<PersonaCardItem[]>(
    () =>
      personas.map((persona) => {
        const isDefault = persona.id === defaultId || persona.is_default === true
        const draftPending =
          persona.status === 'published' &&
          (persona as PersonaDetail).draft !== undefined &&
          (persona as PersonaDetail).draft !== null
        const statusKey = persona.status === 'draft' ? 'draft' : persona.status
        const statusLabel = draftPending
          ? t('settings.personas.draftPending')
          : t(`settings.personas.status.${statusKey}`, {
              defaultValue: persona.status,
            })
        const statusTone =
          persona.status === 'published' && !draftPending
            ? 'success'
            : persona.status === 'archived' || draftPending
              ? 'warning'
              : 'neutral'
        const readOnly = isReadOnlyRow(scope, persona)
        return {
          id: persona.id,
          name: persona.name,
          description: persona.description || undefined,
          scope: persona.scope === 'user' ? 'user' : 'system',
          icon: personaIcon(persona.icon),
          accent: asPersonaAccent(persona.accent),
          ...personaAvatarFields(persona.avatar),
          tags: personaTagsFromApi(persona.tags),
          isDefault,
          defaultLocked: isDefault && defaultLocked,
          rowLocked: readOnly,
          copyable: persona.copyable,
          archived: persona.status === 'archived',
          unavailable: false,
          replyLanguage: replyLanguageOf(persona),
          statusLabel,
          statusTone,
          meta: t('settings.personas.updatedMeta', {
            date: persona.updated_at.slice(0, 10),
          }),
          busyAction: busyAction?.(persona) ?? null,
        }
      }),
    [defaultId, defaultLocked, scope, t, personas, busyAction],
  )

  const personaById = useMemo(() => {
    const map = new Map<string, PersonaRow>()
    for (const persona of personas) map.set(persona.id, persona)
    return map
  }, [personas])

  const readOnlyNames = useMemo(() => {
    const set = new Set<string>()
    for (const persona of personas) {
      if (isReadOnlyRow(scope, persona)) set.add(persona.name)
    }
    return set
  }, [personas, scope])

  const tagOptions = useMemo(() => uniquePersonaTags(cards), [cards])
  const selectedLower = useMemo(
    () => selectedTags.map((tag) => tag.trim().toLowerCase()).filter(Boolean),
    [selectedTags],
  )
  const needle = query.trim().toLocaleLowerCase()

  const scoped = useMemo(
    () =>
      cards.filter((card) => {
        if (scopeFilter !== 'all' && card.scope !== scopeFilter) return false
        if (statusFilter === 'all') return true
        const raw = personaById.get(card.id)
        return raw?.status === statusFilter
      }),
    [cards, personaById, scopeFilter, statusFilter],
  )

  const filtered = useMemo(
    () =>
      scoped.filter((card) => {
        if (
          needle !== '' &&
          !(
            matchesPersonaQuery(card, needle) ||
            (card.scope === 'user'
              ? t('settings.personas.scope.user')
              : t('settings.personas.scope.system')
            )
              .toLowerCase()
              .includes(needle)
          )
        ) {
          return false
        }
        return personaMatchesTags(card, selectedLower, 'any')
      }),
    [needle, scoped, selectedLower, t],
  )

  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const currentPage = Math.min(page, pageCount)
  useEffect(() => {
    if (page > pageCount) setPage(pageCount)
  }, [page, pageCount])
  const paged = useMemo(
    () => filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [currentPage, filtered, pageSize],
  )

  const hasActiveFilters =
    needle !== '' ||
    scopeFilter !== 'all' ||
    statusFilter !== 'all' ||
    selectedTags.length > 0

  const clearFilters = () => {
    setQuery('')
    setScopeFilter('all')
    setStatusFilter('all')
    setSelectedTags([])
    setPage(1)
  }

  const toggleTag = (label: string) => {
    setPage(1)
    setSelectedTags((current) =>
      current.some((entry) => entry.toLowerCase() === label.toLowerCase())
        ? current.filter((entry) => entry.toLowerCase() !== label.toLowerCase())
        : [...current, label],
    )
  }

  const openRaw = (item: PersonaCardItem) => {
    const raw = personaById.get(item.id)
    if (raw === undefined) return
    if (isReadOnlyRow(scope, raw)) {
      ;(onView ?? onEdit)(raw)
    } else {
      onEdit(raw)
    }
  }

  const labels: Partial<PersonaCardGridLabels> = useMemo(
    () => ({
      gridLabel: admin
        ? t('settings.personas.adminTableCaption')
        : t('settings.personas.tableCaption'),
      loading: t('settings.personas.loading'),
      empty: t('settings.personas.empty'),
      emptyDescription: hasActiveFilters
        ? t('settings.personas.emptyFilteredHint')
        : t('settings.personas.emptyDescription'),
      create: t('settings.personas.new'),
      retry: t('settings.personas.retry'),
      searchLabel: t('settings.personas.searchLabel'),
      searchPlaceholder: t('settings.personas.searchPlaceholder'),
      actionsNamed: (name) => t('settings.personas.actionsNamed', { name }),
      editNamed: (name) => t('settings.personas.editNamed', { name }),
      openNamed: (name) =>
        readOnlyNames.has(name)
          ? t('settings.personas.viewNamed', { name })
          : t('settings.personas.editNamed', { name }),
      viewNamed: (name) => t('settings.personas.viewNamed', { name }),
      duplicateNamed: (name) => t('settings.personas.duplicateNamed', { name }),
      defaultNamed: (name) => t('settings.personas.makeDefaultFor', { name }),
      deleteNamed: (name) => t('settings.personas.deleteNamed', { name }),
      archiveNamed: (name) => t('settings.personas.archiveNamed', { name }),
      publishNamed: (name) => t('settings.personas.publishNamed', { name }),
      historyNamed: (name) => t('settings.personas.historyNamed', { name }),
      scopeLabel: (personaScope) =>
        personaScope === 'user'
          ? t('settings.personas.scope.user')
          : t('settings.personas.scope.system'),
      defaultBadge: t('settings.personas.badgeDefault'),
      archivedBadge: t('settings.personas.status.archived'),
      managedByOrg: t('settings.personas.managedByOrg'),
      rowLocked: t('settings.personas.readOnly'),
      replyLanguage: (language) =>
        t('settings.personas.replyLanguageMeta', { language }),
      secondaryOverflow: (count) =>
        t('settings.personas.moreMarkers', { count }),
    }),
    [admin, hasActiveFilters, readOnlyNames, t],
  )

  const toolbar = (
    <div className="flex min-w-0 flex-col gap-2">
      <SearchInput
        value={query}
        onChange={(value) => {
          setQuery(value)
          setPage(1)
        }}
        placeholder={t('settings.personas.searchPlaceholder')}
        ariaLabel={t('settings.personas.searchLabel')}
        clearLabel={t('settings.personas.clearSearch')}
      />
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-40">
          <Combobox
            label={t('settings.personas.scopeFilter')}
            value={scopeFilter}
            onChange={(value) => {
              setScopeFilter((value || 'all') as ScopeFilter)
              setPage(1)
            }}
            options={[
              { value: 'all', label: t('settings.personas.filterAll') },
              { value: 'user', label: t('settings.personas.scope.user') },
              { value: 'system', label: t('settings.personas.scope.system') },
            ]}
          />
        </div>
        <div className="min-w-40">
          <Combobox
            label={t('settings.personas.statusFilter')}
            value={statusFilter}
            onChange={(value) => {
              setStatusFilter((value || 'all') as StatusFilter)
              setPage(1)
            }}
            options={[
              { value: 'all', label: t('settings.personas.filterAll') },
              { value: 'draft', label: t('settings.personas.status.draft') },
              { value: 'published', label: t('settings.personas.status.published') },
              { value: 'archived', label: t('settings.personas.status.archived') },
            ]}
          />
        </div>
        <div className="w-32">
          <Combobox
            label={t('settings.personas.perPage')}
            value={String(pageSize)}
            onChange={(value) => {
              const next = Number(value)
              setPageSize(PAGE_SIZES.includes(next as (typeof PAGE_SIZES)[number]) ? next : 12)
              setPage(1)
            }}
            options={PAGE_SIZES.map((size) => ({
              value: String(size),
              label: String(size),
            }))}
          />
        </div>
        {hasActiveFilters ? (
          <Button type="button" size="sm" variant="ghost" onClick={clearFilters}>
            {t('settings.personas.clearFilters')}
          </Button>
        ) : null}
      </div>
      {tagOptions.length > 0 ? (
        <div
          role="group"
          aria-label={t('settings.personas.filterByTags')}
          className="flex flex-wrap items-center gap-1.5"
        >
          <span className="text-muted-foreground text-[11px] font-semibold uppercase tracking-wide">
            {t('settings.personas.filterByTags')}
          </span>
          {tagOptions.map((tag) => {
            const selected = selectedLower.includes(tag.label.toLowerCase())
            return (
              <button
                key={tag.label.toLowerCase()}
                type="button"
                aria-pressed={selected}
                onClick={() => toggleTag(tag.label)}
                data-tag={tag.label}
                className="rounded-full focus-visible:outline-2 focus-visible:outline-offset-2 max-sm:min-h-11"
              >
                <bdi>
                  <PersonaTagChip
                    tag={tag}
                    className={
                      selected
                        ? 'border-primary bg-primary/10 text-foreground'
                        : undefined
                    }
                  />
                </bdi>
              </button>
            )
          })}
        </div>
      ) : null}
    </div>
  )

  const footer =
    !loading && error === null && filtered.length > 0 ? (
      <div className="text-muted-foreground flex flex-wrap items-center justify-between gap-2 text-xs">
        <span>
          {t('settings.personas.resultCount', {
            shown: filtered.length,
            total: personas.length,
          })}
        </span>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={currentPage <= 1}
            onClick={() => setPage(Math.max(1, currentPage - 1))}
          >
            {t('settings.personas.previousPage')}
          </Button>
          <span>
            {t('settings.personas.page', {
              page: currentPage,
              totalPages: pageCount,
            })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={currentPage >= pageCount}
            onClick={() => setPage(Math.min(pageCount, currentPage + 1))}
          >
            {t('settings.personas.nextPage')}
          </Button>
        </div>
      </div>
    ) : undefined

  const emptyLabel = hasActiveFilters
    ? t('settings.personas.emptyFiltered')
    : undefined

  return (
    <div className="space-y-4" data-testid={`persona-list-${scope}`}>
      <SettingsPageHeader
        icon={Sparkles}
        title={admin ? t('settings.personas.adminTitle') : t('settings.personas.title')}
        description={
          admin ? t('settings.personas.adminDescription') : t('settings.personas.description')
        }
        scopeLabel={
          admin
            ? t('settings.personas.scope.system')
            : t('settings.personas.scope.user')
        }
        actions={
          onCreate ? (
            <Button size="sm" onClick={onCreate}>
              <Plus aria-hidden />
              {t('settings.personas.new')}
            </Button>
          ) : null
        }
      />

      <PersonaCardGrid
        dir="auto"
        personas={paged}
        onOpen={openRaw}
        hrefFor={(item) => {
          const raw = personaById.get(item.id)
          return raw !== undefined ? editorHref?.(raw) : undefined
        }}
        onCreate={onCreate}
        onRetry={onRetry}
        onDuplicate={
          onDuplicate
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onDuplicate(raw)
              }
            : undefined
        }
        onSetDefault={
          onMakeDefault
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onMakeDefault(raw)
              }
            : undefined
        }
        onDelete={
          onDelete
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onDelete(raw)
              }
            : undefined
        }
        onArchive={
          onArchive
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onArchive(raw)
              }
            : undefined
        }
        onPublish={
          onPublish
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onPublish(raw)
              }
            : undefined
        }
        onVersionHistory={
          onVersionHistory
            ? (item) => {
                const raw = personaById.get(item.id)
                if (raw !== undefined) onVersionHistory(raw)
              }
            : undefined
        }
        busyAction={(item) => item.busyAction ?? null}
        loading={loading}
        error={error}
        emptyLabel={emptyLabel}
        toolbar={toolbar}
        footer={footer}
        searchable={false}
        enableTagFilter={false}
        labels={labels}
      />
    </div>
  )
}
