import type { components } from '@/lib/api-schema'

import { ApiError, apiFetch, apiUploadJson, expectOk, json } from './client'

type Schemas = components['schemas']

export type Persona = Schemas['PersonaOut']
export type PersonaDetail = Schemas['PersonaDetailOut']
export type PersonaBootstrap = Schemas['PersonaBootstrapOut']
export type PersonaDefault = Schemas['PersonaDefaultOut']
export type PersonaToolCatalogEntry = Schemas['PersonaToolCatalogEntryOut']
export type PersonaToolRule = Schemas['PersonaToolRuleIn']
export type PersonaToolRuleOut = Schemas['PersonaToolRuleOut']
export type PersonaSkillDefault = Schemas['PersonaSkillDefaultIn']
export type PersonaSkillDefaultOut = Schemas['PersonaSkillDefaultOut']
export type PersonaLocale = Schemas['PersonaLocaleIn']
export type PersonaLocaleOut = Schemas['PersonaLocaleOut']
export type PersonaAvatar = Schemas['PersonaAvatar']
export type PersonaTag = Schemas['PersonaTag-Input']
export type PersonaDraft = Schemas['PersonaDraftOut']
export type PersonaDuplicate = Schemas['PersonaDuplicateOut']
export type PersonaVersion = Schemas['PersonaVersionOut']
export type PersonaPreview = Schemas['PersonaPreviewOut']
export type PersonaDiff = Schemas['PersonaDiffOut']
export type SessionPersona = Schemas['SessionPersonaOut']
export type PersonaLocalizeRequest = Schemas['PersonaLocalizeIn']
export type PersonaLocalization = Schemas['PersonaLocalizationOut']
export type PersonaLocalizeResponse = Schemas['PersonaLocalizeOut']
export type PersonaCreate = Schemas['PersonaCreate']
export type PersonaPatch = Schemas['PersonaPatch']
export type PersonaPublish = Schemas['AdminPersonaPublishIn']
export type PersonaPreviewRequest = Schemas['PersonaPreviewIn']
export type PersonaMediaAsset = Schemas['PersonaMediaAssetRead']
export type PersonaMediaKind = 'avatar' | 'tag'

export const PERSONA_MEDIA_UPLOAD_MAX_BYTES = 5 * 1024 * 1024

type JsonBody = Record<string, unknown>

function body(payload: JsonBody | JsonBody[]): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }
}

function putBody(payload: JsonBody | JsonBody[]): RequestInit {
  return { ...body(payload), method: 'PUT' }
}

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

/** Stateless AI metadata localization for a persona (plan 250 / ADR-0087). */
export async function localizePersona(
  payload: PersonaLocalizeRequest,
): Promise<PersonaLocalizeResponse> {
  const response = await apiFetch(
    '/api/v1/personas/localize',
    body(payload as unknown as JsonBody),
  )
  return json<PersonaLocalizeResponse>(response)
}

export async function localizeAdminPersona(
  payload: PersonaLocalizeRequest,
): Promise<PersonaLocalizeResponse> {
  const response = await apiFetch(
    '/api/v1/admin/personas/localize',
    body(payload as unknown as JsonBody),
  )
  return json<PersonaLocalizeResponse>(response)
}

export interface PersonaMediaUploadOptions {
  onProgress?: (percent: number | null) => void
  signal?: AbortSignal
}

export async function uploadPersonaMedia(
  file: File,
  kind: PersonaMediaKind,
  options: PersonaMediaUploadOptions = {},
): Promise<PersonaMediaAsset> {
  if (file.size > PERSONA_MEDIA_UPLOAD_MAX_BYTES) {
    throw new ApiError('persona media exceeds the 5 MiB limit', 413, {
      code: 'payload_too_large',
      message: 'persona media exceeds the 5 MiB limit',
    })
  }
  const form = new FormData()
  form.append('file', file)
  return apiUploadJson<PersonaMediaAsset>(
    `/api/v1/personas/media?kind=${encodeURIComponent(kind)}`,
    form,
    options,
  )
}

// --- user/profile-scoped surface -------------------------------------------

export async function listPersonas(): Promise<Persona[]> {
  const response = await apiFetch('/api/v1/personas')
  return json<Persona[]>(response)
}

export async function getPersonaDetail(personaId: string): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/personas/${personaId}`)
  return json<PersonaDetail>(response)
}

export async function createPersona(payload: PersonaCreate): Promise<PersonaDetail> {
  const response = await apiFetch('/api/v1/personas', body(payload as unknown as JsonBody))
  return json<PersonaDetail>(response)
}

export async function updatePersona(
  personaId: string,
  payload: PersonaPatch,
): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/personas/${personaId}`, {
    ...body(payload as unknown as JsonBody),
    method: 'PATCH',
  })
  return json<PersonaDetail>(response)
}

export async function deletePersona(personaId: string): Promise<void> {
  const response = await apiFetch(`/api/v1/personas/${personaId}`, { method: 'DELETE' })
  await expectOk(response)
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

export async function getPersonaLocales(personaId: string): Promise<PersonaLocaleOut[]> {
  const response = await apiFetch(`/api/v1/personas/${personaId}/locales`)
  return json<PersonaLocaleOut[]>(response)
}

export async function putPersonaLocales(
  personaId: string,
  locales: PersonaLocale[],
): Promise<PersonaLocaleOut[]> {
  const response = await apiFetch(
    `/api/v1/personas/${personaId}/locales`,
    putBody(locales as unknown as JsonBody[]),
  )
  return json<PersonaLocaleOut[]>(response)
}

export async function getPersonaToolRules(
  personaId: string,
): Promise<PersonaToolRuleOut[]> {
  const response = await apiFetch(`/api/v1/personas/${personaId}/tools`)
  return json<PersonaToolRuleOut[]>(response)
}

export async function putPersonaToolRules(
  personaId: string,
  rules: PersonaToolRule[],
): Promise<PersonaDetail> {
  const response = await apiFetch(
    `/api/v1/personas/${personaId}/tools`,
    putBody({ rules }),
  )
  return json<PersonaDetail>(response)
}

export async function getPersonaSkills(
  personaId: string,
): Promise<PersonaSkillDefaultOut[]> {
  const response = await apiFetch(`/api/v1/personas/${personaId}/skills`)
  return json<PersonaSkillDefaultOut[]>(response)
}

export async function putPersonaSkills(
  personaId: string,
  skills: PersonaSkillDefault[],
): Promise<PersonaDetail> {
  const response = await apiFetch(
    `/api/v1/personas/${personaId}/skills`,
    putBody({ skills }),
  )
  return json<PersonaDetail>(response)
}

export async function previewPersona(
  personaId: string,
  payload: PersonaPreviewRequest,
): Promise<PersonaPreview> {
  const response = await apiFetch(
    `/api/v1/personas/${personaId}/preview`,
    body(payload as unknown as JsonBody),
  )
  return json<PersonaPreview>(response)
}

export async function previewAdminPersona(
  personaId: string,
  payload: PersonaPreviewRequest,
): Promise<PersonaPreview> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/preview`,
    body(payload as unknown as JsonBody),
  )
  return json<PersonaPreview>(response)
}

export async function listPersonaToolCatalog(): Promise<PersonaToolCatalogEntry[]> {
  const response = await apiFetch('/api/v1/personas/tools')
  return json<PersonaToolCatalogEntry[]>(response)
}

export async function getPersonaDefault(): Promise<PersonaDefault> {
  const response = await apiFetch('/api/v1/personas/default')
  return json<PersonaDefault>(response)
}

export async function setPersonaDefault(personaId: string): Promise<PersonaDefault> {
  const response = await apiFetch('/api/v1/personas/default', {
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
      ...(locale !== undefined && locale !== null && locale !== ''
        ? { locale }
        : {}),
    }),
  })
  return json<SessionPersona>(response)
}

// --- instance/admin surface -------------------------------------------------

export async function listAdminPersonas(status?: string): Promise<PersonaDetail[]> {
  const query = status !== undefined && status !== '' ? `?status=${encodeURIComponent(status)}` : ''
  const response = await apiFetch(`/api/v1/admin/personas${query}`)
  return json<PersonaDetail[]>(response)
}

export async function createAdminPersona(payload: PersonaCreate): Promise<PersonaDetail> {
  const response = await apiFetch(
    '/api/v1/admin/personas',
    body(payload as unknown as JsonBody),
  )
  return json<PersonaDetail>(response)
}

export async function getAdminPersona(personaId: string): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}`)
  return json<PersonaDetail>(response)
}

export async function updateAdminPersona(
  personaId: string,
  payload: PersonaPatch,
): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}`, {
    ...body(payload as unknown as JsonBody),
    method: 'PATCH',
  })
  return json<PersonaDetail>(response)
}

export async function publishAdminPersona(
  personaId: string,
  payload: PersonaPublish,
): Promise<PersonaVersion> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/publish`,
    body(payload as unknown as JsonBody),
  )
  return json<PersonaVersion>(response)
}

export async function archiveAdminPersona(personaId: string): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}/archive`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return json<PersonaDetail>(response)
}

export async function deleteAdminPersona(personaId: string): Promise<void> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}`, {
    method: 'DELETE',
  })
  await expectOk(response)
}

export async function duplicateAdminPersona(
  personaId: string,
  name?: string,
): Promise<PersonaDuplicate> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}/duplicate`, {
    ...body(name !== undefined ? { name } : {}),
    method: 'POST',
  })
  return json<PersonaDuplicate>(response)
}

/** Copy the live version into a new draft, clear the pointer and go to draft. */
export async function moveAdminPersonaToDraft(
  personaId: string,
): Promise<PersonaDetail> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}/draft`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return json<PersonaDetail>(response)
}

/** Discard the admin draft without touching the published version. */
export async function discardAdminPersonaDraft(
  personaId: string,
): Promise<PersonaDetail> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/draft/discard`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    },
  )
  return json<PersonaDetail>(response)
}

export async function reviewPersonaLocale(
  personaId: string,
  locale: string,
): Promise<PersonaLocaleOut> {
  const response = await apiFetch(
    `/api/v1/personas/${personaId}/locales/${encodeURIComponent(locale)}/review`,
    { method: 'POST' },
  )
  return json<PersonaLocaleOut>(response)
}

export async function reviewAdminPersonaLocale(
  personaId: string,
  locale: string,
): Promise<PersonaLocaleOut> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/locales/${encodeURIComponent(locale)}/review`,
    { method: 'POST' },
  )
  return json<PersonaLocaleOut>(response)
}

export async function listAdminPersonaVersions(
  personaId: string,
): Promise<PersonaVersion[]> {
  const response = await apiFetch(`/api/v1/admin/personas/${personaId}/versions`)
  return json<PersonaVersion[]>(response)
}

export async function getAdminPersonaDiff(
  personaId: string,
  version: number,
): Promise<PersonaDiff> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/versions/${version}/diff`,
  )
  return json<PersonaDiff>(response)
}

export async function restoreAdminPersonaVersion(
  personaId: string,
  version: number,
): Promise<PersonaVersion> {
  const response = await apiFetch(
    `/api/v1/admin/personas/${personaId}/versions/${version}/restore`,
    { method: 'POST' },
  )
  return json<PersonaVersion>(response)
}

export async function getAdminPersonaDefault(): Promise<PersonaDefault> {
  const response = await apiFetch('/api/v1/admin/personas/default?scope=system')
  return json<PersonaDefault>(response)
}

export async function setAdminPersonaDefault(
  personaId: string,
  locked?: boolean,
): Promise<PersonaDefault> {
  const query = locked === undefined ? '' : `&locked=${locked ? 'true' : 'false'}`
  const response = await apiFetch(
    `/api/v1/admin/personas/default?scope=system${query}`,
    putBody({ persona_id: personaId }),
  )
  return json<PersonaDefault>(response)
}

export async function lockAdminPersonaDefault(locked: boolean): Promise<PersonaDefault> {
  const response = await apiFetch(
    '/api/v1/admin/personas/default/lock',
    putBody({ locked }),
  )
  return json<PersonaDefault>(response)
}
