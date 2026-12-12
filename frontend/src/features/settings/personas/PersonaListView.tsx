import {
  Archive,
  Copy,
  Pencil,
  Plus,
  Sparkles,
  Star,
  Trash2,
  Upload,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  AdminResourceTable,
  type AdminResourceRow,
} from '@/components/ui/admin-resource-table'
import { Button } from '@/components/ui/button'
import { SettingsPageHeader } from '@/components/ui/settings-page-header'
import type { Persona, PersonaDetail } from '@/lib/api'

import { shorten } from './personaTypes'

type PersonaRow = Persona | PersonaDetail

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
  onDuplicate?: (persona: PersonaRow) => void
  onDelete?: (persona: PersonaRow) => void
  onArchive?: (persona: PersonaRow) => void
  onPublish?: (persona: PersonaRow) => void
  onMakeDefault?: (persona: PersonaRow) => void
}

/**
 * Shared list surface for the personal and instance persona pages
 * (plan 87b §11.2). It owns search only; the scope and actions come from the
 * page so the personal surface stays a non-admin surface.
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
  onDuplicate,
  onDelete,
  onArchive,
  onPublish,
  onMakeDefault,
}: PersonaListViewProps) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')

  const admin = scope === 'system'
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    if (needle === '') return personas
    return personas.filter((persona) =>
      [persona.name, persona.description, persona.scope, persona.status]
        .join(' ')
        .toLocaleLowerCase()
        .includes(needle),
    )
  }, [personas, query])

  const columns = [
    { key: 'name', label: t('settings.personas.columns.name'), sortable: true },
    { key: 'scope', label: t('settings.personas.columns.scope') },
    { key: 'status', label: t('settings.personas.columns.status') },
    { key: 'updated', label: t('settings.personas.columns.updated') },
  ]

  const rows: AdminResourceRow[] = filtered.map((persona) => {
    const isDefault = persona.id === defaultId
    return {
      id: persona.id,
      label: persona.name,
      isDefault,
      scope: {
        label:
          persona.scope === 'system'
            ? t('settings.personas.scope.system')
            : t('settings.personas.scope.user'),
        variant: persona.scope === 'system' ? 'secondary' : 'outline',
      },
      status: {
        label: t(`settings.personas.status.${persona.status}`, {
          defaultValue: persona.status,
        }),
        variant:
          persona.status === 'archived'
            ? 'warning'
            : persona.status === 'draft'
              ? 'outline'
              : 'success',
      },
      cells: {
        name: (
          <div className="min-w-0">
            <p className="truncate font-medium" title={persona.name}>
              {persona.name}
            </p>
            {persona.description ? (
              <p className="text-muted-foreground truncate text-xs">
                {shorten(persona.description, 120)}
              </p>
            ) : null}
          </div>
        ),
        scope:
          persona.scope === 'system'
            ? t('settings.personas.scope.system')
            : t('settings.personas.scope.user'),
        status: t(`settings.personas.status.${persona.status}`, {
          defaultValue: persona.status,
        }),
        updated: persona.updated_at.slice(0, 10),
      },
    }
  })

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

      <AdminResourceTable
        caption={
          admin
            ? t('settings.personas.adminTableCaption')
            : t('settings.personas.tableCaption')
        }
        columns={columns}
        rows={rows}
        query={query}
        page={1}
        total={filtered.length}
        onQueryChange={setQuery}
        pageSize={50}
        loading={loading}
        error={error}
        onRetry={onRetry}
        emptyIcon={Sparkles}
        labels={{
          searchLabel: t('settings.personas.searchLabel'),
          searchPlaceholder: t('settings.personas.searchPlaceholder'),
          empty: t('settings.personas.empty'),
          emptyFiltered: t('settings.personas.emptyFiltered'),
          loading: t('settings.personas.loading'),
          retry: t('settings.personas.retry'),
          defaultBadge: t('settings.personas.badgeDefault'),
          actions: t('settings.personas.actions'),
          resultCount: (shown, total) =>
            t('settings.personas.resultCount', { shown, total }),
          previousPage: t('settings.personas.previousPage'),
          nextPage: t('settings.personas.nextPage'),
          page: (page, totalPages) =>
            t('settings.personas.page', { page, totalPages }),
        }}
        rowActions={(row) => {
          const persona = filtered.find((entry) => entry.id === row.id)
          if (persona === undefined) return null
          const isDefault = persona.id === defaultId
          return (
            <div className="flex flex-wrap items-center justify-end gap-1">
              {onMakeDefault && !isDefault ? (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={defaultLocked}
                  title={
                    defaultLocked
                      ? t('settings.personas.defaultLocked')
                      : t('settings.personas.makeDefaultFor', { name: persona.name })
                  }
                  aria-label={t('settings.personas.makeDefaultFor', { name: persona.name })}
                  onClick={() => onMakeDefault(persona)}
                >
                  <Star aria-hidden />
                  {t('settings.personas.makeDefault')}
                </Button>
              ) : null}
              {onPublish && persona.status !== 'archived' ? (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t('settings.personas.publishNamed', { name: persona.name })}
                  onClick={() => onPublish(persona)}
                >
                  <Upload aria-hidden />
                  {t('settings.personas.publish')}
                </Button>
              ) : null}
              <Button
                size="sm"
                variant="ghost"
                aria-label={t('settings.personas.editNamed', { name: persona.name })}
                onClick={() => onEdit(persona)}
              >
                <Pencil aria-hidden />
                {t('settings.personas.edit')}
              </Button>
              {onDuplicate !== undefined && persona.copyable ? (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t('settings.personas.duplicateNamed', { name: persona.name })}
                  onClick={() => onDuplicate(persona)}
                >
                  <Copy aria-hidden />
                  {t('settings.personas.duplicate')}
                </Button>
              ) : null}
              {onArchive && persona.status !== 'archived' ? (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t('settings.personas.archiveNamed', { name: persona.name })}
                  onClick={() => onArchive(persona)}
                >
                  <Archive aria-hidden />
                  {t('settings.personas.archive')}
                </Button>
              ) : null}
              {onDelete ? (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t('settings.personas.deleteNamed', { name: persona.name })}
                  onClick={() => onDelete(persona)}
                >
                  <Trash2 aria-hidden />
                  {t('settings.personas.delete')}
                </Button>
              ) : null}
            </div>
          )
        }}
      />
    </div>
  )
}
