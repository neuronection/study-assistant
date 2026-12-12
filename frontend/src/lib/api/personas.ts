import type { components } from '@/lib/api-schema'

import { apiFetch, json } from './client'

type Schemas = components['schemas']

export type Persona = Schemas['PersonaOut']
export type PersonaDetail = Schemas['PersonaDetailOut']
export type PersonaBootstrap = Schemas['PersonaBootstrapOut']
export type PersonaDefault = Schemas['PersonaDefaultOut']
export type PersonaToolCatalogEntry = Schemas['PersonaToolCatalogEntryOut']
export type PersonaDuplicate = Schemas['PersonaDuplicateOut']
export type SessionPersona = Schemas['SessionPersonaOut']

/** One round trip for the chat persona switcher (plan 87b §9.1). */
export async function getPersonaBootstrap(
  sessionId?: string | null,
): Promise<PersonaBootstrap> {
  const query =
    sessionId !== undefined && sessionId !== null && sessionId !== ''
      ? `?session_id=${encodeURIComponent(sessionId)}`
      : ''
  const response = await apiFetch(`/api/v1/personas/bootstrap${query}`)
  return json<PersonaBootstrap>(response)
}

export async function getPersonaDefault(): Promise<PersonaDefault> {
  const response = await apiFetch('/api/v1/persona-defaults')
  return json<PersonaDefault>(response)
}

export async function setPersonaDefault(personaId: string): Promise<PersonaDefault> {
  const response = await apiFetch('/api/v1/persona-defaults', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ persona_id: personaId }),
  })
  return json<PersonaDefault>(response)
}

/** Pin one persona to the conversation; applies from the next message. */
export async function switchSessionPersona(
  sessionId: string,
  personaId: string,
  locale?: string | null,
): Promise<SessionPersona> {
  const response = await apiFetch(`/api/v1/chat/sessions/${sessionId}/persona`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      persona_id: personaId,
      ...(locale !== undefined && locale !== null && locale !== '' ? { locale } : {}),
    }),
  })
  return json<SessionPersona>(response)
}

export async function duplicatePersona(
  personaId: string,
  name?: string,
): Promise<PersonaDuplicate> {
  const response = await apiFetch(`/api/v1/personas/${personaId}/duplicate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(name !== undefined ? { name } : {}),
  })
  return json<PersonaDuplicate>(response)
}
