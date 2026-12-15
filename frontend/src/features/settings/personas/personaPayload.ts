import type { PersonaMediaValue, PersonaTag } from '@/components/ui/persona-fields'
import type {
  PersonaCreate,
  PersonaPatch,
  PersonaPublish,
  PersonaToolRule,
} from '@/lib/api'
import { personaAvatarPayload, personaTagsToApi } from '@/lib/personaCatalog'

import { normalizeActivation, toLocaleInput } from './personaTypes'

export interface PersonaPayloadLocale {
  locale: string
  name: string
  description: string
  language_notes: string
}

export interface PersonaPayloadSkill {
  skill_key: string
  skill_version_id?: string | null
  activation: string
  variables?: Record<string, unknown>
  priority?: number
}

export interface PersonaPayloadForm {
  name: string
  description: string
  icon: string
  accent: string
  avatar: PersonaMediaValue
  tags: PersonaTag[]
  copyable: boolean
  prompt: string
  responseLanguage: string
  defaultLocale: string
  languageNotes: string
  locales: PersonaPayloadLocale[]
  skills: PersonaPayloadSkill[]
}

/** Build the contract-shaped create payload from editor form state. */
export function buildPersonaSavePayload(form: PersonaPayloadForm): PersonaCreate {
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    icon: form.icon,
    accent: form.accent,
    avatar: personaAvatarPayload(form.avatar),
    tags: personaTagsToApi(form.tags),
    copyable: form.copyable,
    prompt_template: form.prompt,
    response_language: form.responseLanguage,
    default_locale: form.defaultLocale,
    language_notes: form.languageNotes,
    locales: form.locales
      .filter((row) => row.name.trim() !== '')
      .map((row) =>
        toLocaleInput({
          locale: row.locale,
          name: row.name.trim(),
          description: row.description,
          language_notes: row.language_notes,
        }),
      ),
    skills: form.skills.map((skill) => ({
      skill_key: skill.skill_key,
      skill_version_id: skill.skill_version_id ?? null,
      activation: normalizeActivation(skill.activation),
      variables: skill.variables ?? {},
      priority: skill.priority ?? 0,
    })),
  }
}

/** Build the contract-shaped PATCH payload (adds rules and CAS revision). */
export function buildPersonaPatchPayload(
  form: PersonaPayloadForm,
  options: { rules?: PersonaToolRule[]; expectedRevision?: number | null },
): PersonaPatch {
  return {
    ...buildPersonaSavePayload(form),
    ...(options.rules !== undefined ? { tools: options.rules } : {}),
    ...(options.expectedRevision !== undefined && options.expectedRevision !== null
      ? { expected_revision: options.expectedRevision }
      : {}),
  }
}

/** Contract fields only, derived from the current editor draft (no internal ids). */
export function buildPersonaContractPreview(
  form: PersonaPayloadForm,
  tools: PersonaToolRule[] = [],
): PersonaCreate {
  return {
    ...buildPersonaSavePayload(form),
    tools: tools.map((rule) => ({ tool_key: rule.tool_key, mode: rule.mode })),
  }
}

export function buildPersonaPublishPayload(
  changeNote: string,
  diffHash: string,
  expectedRevision?: number | null,
): PersonaPublish {
  return {
    change_note: changeNote.trim(),
    confirm_diff_hash: diffHash,
    ...(expectedRevision !== undefined && expectedRevision !== null
      ? { expected_revision: expectedRevision }
      : {}),
  }
}
