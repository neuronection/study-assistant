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

/**
 * Settings → Tools → Personas (plan 87b §11.2): the personal,
 * profile-scoped surface. It is not an admin resource and never shows the
 * instance-only publish/lock controls.
 */
export function PersonasTab() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<string | null | undefined>(undefined)
  const [pendingDelete, setPendingDelete] = useState<Persona | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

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
        onSaved={() => {
          invalidate()
          setEditing(undefined)
        }}
      />
    )
  }

  const makeDefault = async (persona: Persona) => {
    setBusy(true)
    setActionError(null)
    try {
      await setPersonaDefault(persona.id)
      invalidate()
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
    }
  }

  const duplicate = async (persona: Persona) => {
    setBusy(true)
    setActionError(null)
    try {
      await duplicatePersona(persona.id)
      invalidate()
    } catch (error) {
      setActionError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (pendingDelete === null) return
    setBusy(true)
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
    }
  }

  return (
    <div className="space-y-3">
      {actionError ? (
        <p role="alert" className="text-danger text-sm">
          {actionError}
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
        onDuplicate={(persona) => void duplicate(persona)}
        onDelete={(persona) => setPendingDelete(persona)}
        onMakeDefault={(persona) => void makeDefault(persona)}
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
        onConfirm={() => void remove()}
      />
    </div>
  )
}
