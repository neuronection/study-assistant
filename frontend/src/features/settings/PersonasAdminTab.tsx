import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Card, CardContent } from '@/components/ui/card'
import { ConfirmationModal } from '@/components/ui/confirmation-modal'
import { SwitchRow } from '@/components/ui/switch-row'
import {
  archiveAdminPersona,
  deleteAdminPersona,
  duplicateAdminPersona,
  getAdminPersonaDefault,
  listAdminPersonas,
  lockAdminPersonaDefault,
  setAdminPersonaDefault,
  type PersonaDetail,
} from '@/lib/api'

import { PersonaEditor } from './personas/PersonaEditor'
import { PersonaListView } from './personas/PersonaListView'

export interface PersonasAdminTabProps {
  /** undefined = list, null = create, string = edit. */
  personaView?: string | null
  onPersonaViewChange?: (view: string | null | undefined) => void
  editorHref?: (persona: PersonaDetail) => string | undefined
}

/**
 * Settings → Instance personas (plan 87b §10.3): admin-only system rows. The
 * tab is filtered out for non-admins in SettingsPage, so a direct
 * `?tab=personas-admin` URL falls back to General and never mounts this
 * component.
 */
export function PersonasAdminTab({
  personaView,
  onPersonaViewChange,
  editorHref,
}: PersonasAdminTabProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const controlled = personaView !== undefined || onPersonaViewChange !== undefined
  const [internalEditing, setInternalEditing] = useState<string | null | undefined>(
    undefined,
  )
  const editing = controlled ? personaView : internalEditing
  const setEditing = (next: string | null | undefined) => {
    if (controlled) {
      onPersonaViewChange?.(next)
    } else {
      setInternalEditing(next)
    }
  }
  const [pendingArchive, setPendingArchive] = useState<PersonaDetail | null>(null)
  const [pendingDelete, setPendingDelete] = useState<PersonaDetail | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyAction, setBusyAction] = useState<{ id: string; action: string } | null>(
    null,
  )
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<string | null>(null)

  const personasQuery = useQuery({
    queryKey: ['admin-personas'],
    queryFn: () => listAdminPersonas(),
  })
  const defaultQuery = useQuery({
    queryKey: ['persona-default', 'system'],
    queryFn: getAdminPersonaDefault,
    staleTime: 30_000,
  })

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['admin-personas'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-default'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-bootstrap'] })
  }

  if (editing !== undefined) {
    return (
      <PersonaEditor
        personaId={editing}
        scope="system"
        onBack={() => setEditing(undefined)}
        onSaved={(_persona, reason) => {
          invalidate()
          if (reason !== 'save' && reason !== 'discard') {
            setEditing(undefined)
          }
        }}
      />
    )
  }

  const makeDefault = async (persona: PersonaDetail) => {
    setBusy(true)
    setBusyAction({ id: persona.id, action: 'default' })
    setActionError(null)
    setActionNotice(null)
    try {
      await setAdminPersonaDefault(persona.id, defaultQuery.data?.locked ?? false)
      invalidate()
      setActionNotice(t('settings.personas.defaultSet', { name: persona.name }))
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
      setBusyAction(null)
    }
  }

  const duplicate = async (persona: PersonaDetail) => {
    setBusy(true)
    setBusyAction({ id: persona.id, action: 'duplicate' })
    setActionError(null)
    setActionNotice(null)
    try {
      const copy = await duplicateAdminPersona(persona.id)
      invalidate()
      const dropped = copy.dropped_tools ?? []
      setActionNotice(
        t('settings.personas.duplicated', {
          name: copy.name,
          tools: dropped.length > 0 ? dropped.join(', ') : '—',
        }),
      )
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
      setBusyAction(null)
    }
  }

  const toggleLock = async (locked: boolean) => {
    setBusy(true)
    setActionError(null)
    try {
      await lockAdminPersonaDefault(locked)
      invalidate()
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
    }
  }

  const archive = async () => {
    if (pendingArchive === null) return
    setBusy(true)
    setBusyAction({ id: pendingArchive.id, action: 'archive' })
    setActionError(null)
    try {
      await archiveAdminPersona(pendingArchive.id)
      invalidate()
      setPendingArchive(null)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
      setPendingArchive(null)
    } finally {
      setBusy(false)
      setBusyAction(null)
    }
  }

  const remove = async () => {
    if (pendingDelete === null) return
    setBusy(true)
    setBusyAction({ id: pendingDelete.id, action: 'delete' })
    setActionError(null)
    try {
      await deleteAdminPersona(pendingDelete.id)
      invalidate()
      setPendingDelete(null)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
      setPendingDelete(null)
    } finally {
      setBusy(false)
      setBusyAction(null)
    }
  }

  const defaultName =
    (personasQuery.data ?? []).find(
      (persona) => persona.id === defaultQuery.data?.persona_id,
    )?.name ?? defaultQuery.data?.persona_id ?? '—'

  const echoFor = (persona: PersonaDetail | null) =>
    persona !== null
      ? {
          label: t('settings.personas.typeEchoHint', { name: persona.name }),
          inputLabel: t('settings.personas.typeEchoLabel', { name: persona.name }),
          placeholder: persona.name,
          hint: t('settings.personas.typeEchoHint', { name: persona.name }),
          mismatchLabel: t('settings.personas.typeEchoMismatch'),
          expected: persona.name,
        }
      : undefined

  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <ShieldCheck className="size-4" aria-hidden />
            <span className="font-medium">{t('settings.personas.defaultTitle')}</span>
            <span className="text-muted-foreground">{defaultName}</span>
          </div>
          <SwitchRow
            label={t('settings.personas.lockDefault')}
            checked={defaultQuery.data?.locked === true}
            onCheckedChange={(checked) => void toggleLock(checked)}
            disabled={busy}
            currentValue={t('settings.personas.lockHint')}
          />
        </CardContent>
      </Card>

      {actionError ? (
        <p role="alert" className="text-danger text-sm">
          {actionError}
        </p>
      ) : null}
      {actionNotice ? (
        <p role="status" className="text-success text-sm">
          {actionNotice}
        </p>
      ) : null}
      <PersonaListView
        scope="system"
        personas={personasQuery.data ?? []}
        defaultId={defaultQuery.data?.persona_id ?? null}
        defaultLocked={defaultQuery.data?.locked === true}
        loading={personasQuery.isLoading}
        error={personasQuery.isError ? t('settings.personas.listError') : null}
        onRetry={() => void personasQuery.refetch()}
        onCreate={() => setEditing(null)}
        onEdit={(persona) => setEditing(persona.id)}
        onView={(persona) => setEditing(persona.id)}
        editorHref={editorHref}
        onDuplicate={(persona) => void duplicate(persona as PersonaDetail)}
        onDelete={(persona) => setPendingDelete(persona as PersonaDetail)}
        onArchive={(persona) => setPendingArchive(persona as PersonaDetail)}
        onPublish={(persona) => setEditing(persona.id)}
        onVersionHistory={(persona) => setEditing(persona.id)}
        onMakeDefault={(persona) => void makeDefault(persona as PersonaDetail)}
        busyAction={(persona) =>
          busyAction?.id === persona.id ? busyAction.action : null
        }
      />
      <div className="text-muted-foreground flex items-center gap-2 text-xs">
        <Lock className="size-3.5" aria-hidden />
        {t('settings.personas.adminScopeHint')}
      </div>

      <ConfirmationModal
        open={pendingArchive !== null}
        onOpenChange={(open) => {
          if (!open) setPendingArchive(null)
        }}
        title={t('settings.personas.archiveTitle')}
        description={t('settings.personas.archiveHint')}
        confirmLabel={t('settings.personas.archive')}
        cancelLabel={t('settings.personas.cancel')}
        destructive
        busy={busy}
        typedEcho={echoFor(pendingArchive)}
        onConfirm={() => void archive()}
      />
      <ConfirmationModal
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null)
        }}
        title={t('settings.personas.deleteTitle')}
        description={t('settings.personas.deleteHintNamed', {
          name: pendingDelete?.name ?? '',
        })}
        confirmLabel={t('settings.personas.delete')}
        cancelLabel={t('settings.personas.cancel')}
        destructive
        busy={busy}
        typedEcho={echoFor(pendingDelete)}
        onConfirm={() => void remove()}
      />
    </div>
  )
}
