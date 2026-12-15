import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ConfirmationModal } from '@/components/ui/confirmation-modal'
import {
  deletePersona,
  duplicatePersona,
  getPersonaDefault,
  listPersonas,
  setPersonaDefault,
  type Persona,
} from '@/lib/api'

import { PersonaEditor } from './personas/PersonaEditor'
import { PersonaListView } from './personas/PersonaListView'

export interface PersonasTabProps {
  /** undefined = list, null = create, string = edit/view. */
  personaView?: string | null
  onPersonaViewChange?: (view: string | null | undefined) => void
  editorHref?: (persona: Persona) => string | undefined
}

/**
 * Settings → Tools → Personas (plan 87b §11.2): the personal,
 * profile-scoped surface. It is not an admin resource and never shows the
 * instance-only publish/lock controls.
 */
export function PersonasTab({
  personaView,
  onPersonaViewChange,
  editorHref,
}: PersonasTabProps) {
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
  const [pendingDelete, setPendingDelete] = useState<Persona | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyAction, setBusyAction] = useState<{ id: string; action: string } | null>(
    null,
  )
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<string | null>(null)

  const personasQuery = useQuery({ queryKey: ['personas'], queryFn: listPersonas })
  const defaultQuery = useQuery({
    queryKey: ['persona-default', 'user'],
    queryFn: getPersonaDefault,
    staleTime: 30_000,
  })

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['personas'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-default'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-bootstrap'] })
  }

  if (editing !== undefined) {
    return (
      <PersonaEditor
        personaId={editing}
        scope="user"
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

  const makeDefault = async (persona: Persona) => {
    setBusy(true)
    setBusyAction({ id: persona.id, action: 'default' })
    setActionError(null)
    setActionNotice(null)
    try {
      await setPersonaDefault(persona.id)
      invalidate()
      setActionNotice(t('settings.personas.defaultSet', { name: persona.name }))
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
      setBusyAction(null)
    }
  }

  const duplicate = async (persona: Persona) => {
    setBusy(true)
    setBusyAction({ id: persona.id, action: 'duplicate' })
    setActionError(null)
    setActionNotice(null)
    try {
      const copy = await duplicatePersona(persona.id)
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

  const remove = async () => {
    if (pendingDelete === null) return
    setBusy(true)
    setBusyAction({ id: pendingDelete.id, action: 'delete' })
    setActionError(null)
    try {
      await deletePersona(pendingDelete.id)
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

  return (
    <div className="space-y-3">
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
        scope="user"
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
        onDuplicate={(persona) => void duplicate(persona as Persona)}
        onDelete={(persona) => setPendingDelete(persona as Persona)}
        onMakeDefault={(persona) => void makeDefault(persona as Persona)}
        busyAction={(persona) =>
          busyAction?.id === persona.id ? busyAction.action : null
        }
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
        typedEcho={
          pendingDelete !== null
            ? {
                label: t('settings.personas.typeEchoHint', {
                  name: pendingDelete.name,
                }),
                inputLabel: t('settings.personas.typeEchoLabel', {
                  name: pendingDelete.name,
                }),
                placeholder: pendingDelete.name,
                hint: t('settings.personas.typeEchoHint', {
                  name: pendingDelete.name,
                }),
                mismatchLabel: t('settings.personas.typeEchoMismatch'),
                expected: pendingDelete.name,
              }
            : undefined
        }
        onConfirm={() => void remove()}
      />
    </div>
  )
}
