import type { PersonaMediaValue, PersonaTag } from '@/components/ui/persona-fields'
import type {
  PersonaCreate,
  PersonaDetail,
  PersonaPatch,
  PersonaPublish,
  PersonaToolRule,
} from '@/lib/api'
import { personaAvatarPayload, personaTagsToApi } from '@/lib/personaCatalog'

import {
  buildPersonaPack,
  PERSONA_PACK_VARIABLE_ALLOWLIST,
  type PersonaPack,
  type PersonaPackScope,
} from './personaPack'
import { normalizeActivation, toLocaleInput } from './personaTypes'

export interface PersonaPayloadLocale {
  locale: string
  name: string
  description: string
  language_notes: string
  source?: string
  status?: string
  revision?: number
  reviewed_by?: string | null
  reviewed_at?: string | null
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
          source: row.source,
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

export interface PersonaContractPreviewOptions {
  detail?: PersonaDetail | null
  scope?: PersonaPackScope
  userRef?: string | null
  tenantRef?: string | null
  generationConfig?: Record<string, unknown>
}

/**
 * Build the schema version 1 `persona-pack` preview from the current editor
 * draft. Save/create/update requests still use PersonaCreate / PersonaPatch.
 */
export function buildPersonaContractPreview(
  form: PersonaPayloadForm,
  tools: PersonaToolRule[] = [],
  options: PersonaContractPreviewOptions = {},
): PersonaPack {
  const scope: PersonaPackScope = options.scope ?? 'user'
  return buildPersonaPack({
    draft: {
      name: form.name,
      description: form.description,
      icon: form.icon,
      accent: form.accent,
      avatar: form.avatar,
      tags: form.tags,
      copyable: form.copyable,
      promptTemplate: form.prompt,
      responseLanguage: form.responseLanguage,
      defaultLocale: form.defaultLocale,
      languageNotes: form.languageNotes,
      locales: form.locales,
      skills: form.skills,
      toolRules: tools.map((rule) => ({ tool_key: rule.tool_key, mode: rule.mode })),
    },
    detail: options.detail ?? null,
    scope,
    userRef: options.userRef,
    tenantRef: options.tenantRef,
    generationConfig: options.generationConfig,
  })
}

export { PERSONA_PACK_VARIABLE_ALLOWLIST }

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
