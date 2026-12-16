import type { PersonaMediaValue, PersonaTag } from '@/components/ui/persona-fields'
import type { PersonaDetail } from '@/lib/api'
import { personaAvatarPayload, personaTagsToApi } from '@/lib/personaCatalog'

import { normalizeActivation } from './personaTypes'

/** Deterministic defaults for the contract's required generation bounds. */
export const PERSONA_PACK_GENERATION_DEFAULTS = {
  temperature: 0.7,
  top_p: 1,
  max_tokens: 2048,
  stop: [] as string[],
} as const

/** Study's server projection of the persona variable allowlist. */
export const PERSONA_PACK_VARIABLE_ALLOWLIST: readonly string[] = [
  'now',
  'today',
  'time',
  'timezone',
  'day_of_week',
  'locale',
  'ui_locale',
  'user.display_name',
  'user.first_name',
  'product.name',
  'product.version',
  'response_language',
  'course.name',
  'course.type',
]

const SLUG_RE = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/
const TOOL_KEY_RE = /^[a-z0-9][a-z0-9._-]{0,127}$/
const LOCALE_RE = /^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$/
const TIMESTAMP_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z$/
const TOKEN_RE =
  /\{\{[ \t\n\r\f\v]*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)[ \t\n\r\f\v]*\}\}/g

export type PersonaPackScope = 'user' | 'system' | 'tenant'

export interface PersonaPackLocaleDraft {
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

export interface PersonaPackDraft {
  name: string
  description: string
  icon: string
  accent: string
  avatar: PersonaMediaValue
  tags: PersonaTag[]
  copyable: boolean
  promptTemplate: string
  responseLanguage: string
  defaultLocale: string
  languageNotes: string
  locales: readonly PersonaPackLocaleDraft[]
  skills: readonly {
    skill_key: string
    skill_version_id?: string | null
    activation: string
    variables?: Record<string, unknown>
    priority?: number
  }[]
  toolRules: readonly { tool_key: string; mode: string }[]
}

export interface BuildPersonaPackOptions {
  draft: PersonaPackDraft
  detail: PersonaDetail | null
  scope: PersonaPackScope
  userRef?: string | null
  tenantRef?: string | null
  generationConfig?: Record<string, unknown>
}

/** Mirrors backend `persona_key_base`, keeping the contract slug floor. */
export function personaKeySlug(value: string): string {
  const ascii = Array.from(value.normalize('NFKD'))
    .filter((char) => {
      const code = char.charCodeAt(0)
      return code >= 0x20 && code <= 0x7e
    })
    .join('')
  let slug = ascii
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 56)
    .replace(/-+$/g, '')
  if (slug.length < 2) slug = slug ? `${slug}-persona` : 'persona'
  return slug
}

const SHA256_K = [
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]

function rotr(value: number, bits: number): number {
  return (value >>> bits) | (value << (32 - bits))
}

/** Pure-JS SHA-256 hex digest (the preview must compute synchronously). */
export function sha256Hex(value: string): string {
  const bytes = new TextEncoder().encode(value)
  const paddedLength = ((bytes.length + 9 + 63) >> 6) << 6
  const data = new Uint8Array(paddedLength)
  data.set(bytes)
  data[bytes.length] = 0x80
  const view = new DataView(data.buffer)
  const bitLength = bytes.length * 8
  view.setUint32(paddedLength - 8, Math.floor(bitLength / 0x100000000))
  view.setUint32(paddedLength - 4, bitLength >>> 0)

  let h0 = 0x6a09e667
  let h1 = 0xbb67ae85
  let h2 = 0x3c6ef372
  let h3 = 0xa54ff53a
  let h4 = 0x510e527f
  let h5 = 0x9b05688c
  let h6 = 0x1f83d9ab
  let h7 = 0x5be0cd19
  const w = new Uint32Array(64)

  for (let offset = 0; offset < paddedLength; offset += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = view.getUint32(offset + i * 4)
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15]!, 7) ^ rotr(w[i - 15]!, 18) ^ (w[i - 15]! >>> 3)
      const s1 = rotr(w[i - 2]!, 17) ^ rotr(w[i - 2]!, 19) ^ (w[i - 2]! >>> 10)
      w[i] = (w[i - 16]! + s0 + w[i - 7]! + s1) >>> 0
    }
    let a = h0
    let b = h1
    let c = h2
    let d = h3
    let e = h4
    let f = h5
    let g = h6
    let h = h7
    for (let i = 0; i < 64; i += 1) {
      const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
      const ch = (e & f) ^ (~e & g)
      const temp1 = (h + s1 + ch + SHA256_K[i]! + w[i]!) >>> 0
      const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (s0 + maj) >>> 0
      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }
    h0 = (h0 + a) >>> 0
    h1 = (h1 + b) >>> 0
    h2 = (h2 + c) >>> 0
    h3 = (h3 + d) >>> 0
    h4 = (h4 + e) >>> 0
    h5 = (h5 + f) >>> 0
    h6 = (h6 + g) >>> 0
    h7 = (h7 + h) >>> 0
  }
  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((part) => part.toString(16).padStart(8, '0'))
    .join('')
}

class PyFloat {
  constructor(readonly value: number) {}
}

/** Python `json.dumps` string escaping (`ensure_ascii=True`). */
function pythonJsonString(value: string): string {
  let out = '"'
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index)
    const char = value[index]!
    if (char === '"') out += '\\"'
    else if (char === '\\') out += '\\\\'
    else if (char === '\b') out += '\\b'
    else if (char === '\f') out += '\\f'
    else if (char === '\n') out += '\\n'
    else if (char === '\r') out += '\\r'
    else if (char === '\t') out += '\\t'
    else if (code < 0x20 || code >= 0x7f) {
      out += `\\u${code.toString(16).padStart(4, '0')}`
    } else {
      out += char
    }
  }
  return `${out}"`
}

/**
 * Canonical JSON matching study's backend `_version_content_hash`
 * (`json.dumps(sort_keys=True, separators=(",", ":"))`, default
 * `ensure_ascii=True`).
 */
export function canonicalJson(value: unknown): string {
  if (value === null) return 'null'
  if (value instanceof PyFloat) {
    const numeric = value.value
    return Number.isInteger(numeric) ? `${numeric}.0` : JSON.stringify(numeric)
  }
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return 'null'
    return JSON.stringify(value)
  }
  if (typeof value === 'string') return pythonJsonString(value)
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(',')}]`
  }
  const record = value as Record<string, unknown>
  const keys = Object.keys(record)
    .filter((key) => record[key] !== undefined)
    .sort()
  return `{${keys
    .map((key) => `${pythonJsonString(key)}:${canonicalJson(record[key])}`)
    .join(',')}}`
}

function packTimestamp(value: unknown): string | null {
  if (typeof value !== 'string' || !value) return null
  if (TIMESTAMP_RE.test(value)) return value
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return null
  return parsed.toISOString()
}

function validLocale(value: string): boolean {
  return value.length >= 2 && value.length <= 35 && LOCALE_RE.test(value)
}

function normalizeDefaultLocale(value: string): string {
  const trimmed = value.trim()
  return validLocale(trimmed) ? trimmed : 'en'
}

function normalizeResponseLanguage(value: string): string {
  const trimmed = value.trim()
  if (!trimmed || trimmed.toLowerCase() === 'auto') return 'auto'
  return validLocale(trimmed) ? trimmed : 'auto'
}

function numberInRange(
  value: unknown,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  const numeric =
    typeof value === 'number'
      ? value
      : typeof value === 'string' && value.trim() !== ''
        ? Number(value)
        : Number.NaN
  if (!Number.isFinite(numeric) || numeric < minimum || numeric > maximum) return fallback
  return numeric
}

function sortedBy<T>(rows: T[], key: (row: T) => string): T[] {
  return [...rows].sort((left, right) => {
    const a = key(left)
    const b = key(right)
    return a < b ? -1 : a > b ? 1 : 0
  })
}

/** Derive the contract variables projection from the draft template. */
export function variablesSchemaFromTemplate(template: string): Record<string, unknown> {
  const allowed = new Set(PERSONA_PACK_VARIABLE_ALLOWLIST)
  const names = new Set<string>()
  for (const match of template.matchAll(TOKEN_RE)) {
    const name = match[1] ?? ''
    if (allowed.has(name)) names.add(name)
  }
  return Object.fromEntries(
    [...names]
      .sort()
      .map((name) => [name, { type: 'string', required: false, description: '' }]),
  )
}

function normalizedGeneration(raw: Record<string, unknown>): {
  generation: {
    temperature: number
    top_p: number
    max_tokens: number
    stop: string[]
  }
  hashConfig: Record<string, unknown>
} {
  const stopValues = Array.isArray(raw.stop)
    ? raw.stop
        .filter(
          (item): item is string =>
            typeof item === 'string' && item.length >= 1 && item.length <= 64,
        )
        .slice(0, 4)
    : []
  const temperature = numberInRange(
    raw.temperature,
    PERSONA_PACK_GENERATION_DEFAULTS.temperature,
    0,
    2,
  )
  const topP = numberInRange(raw.top_p, PERSONA_PACK_GENERATION_DEFAULTS.top_p, 0, 1)
  const maxTokens = Math.trunc(
    numberInRange(
      raw.max_tokens,
      PERSONA_PACK_GENERATION_DEFAULTS.max_tokens,
      1,
      65536,
    ),
  )
  const hashConfig: Record<string, unknown> = {}
  if (
    typeof raw.temperature === 'number' &&
    Number.isFinite(raw.temperature) &&
    raw.temperature >= 0 &&
    raw.temperature <= 2
  ) {
    hashConfig.temperature = new PyFloat(raw.temperature)
  }
  if (
    typeof raw.top_p === 'number' &&
    Number.isFinite(raw.top_p) &&
    raw.top_p >= 0 &&
    raw.top_p <= 1
  ) {
    hashConfig.top_p = new PyFloat(raw.top_p)
  }
  if (
    typeof raw.max_tokens === 'number' &&
    Number.isInteger(raw.max_tokens) &&
    raw.max_tokens >= 1 &&
    raw.max_tokens <= 65536
  ) {
    hashConfig.max_tokens = raw.max_tokens
  }
  if (Array.isArray(raw.stop)) hashConfig.stop = stopValues
  return {
    generation: {
      temperature,
      top_p: topP,
      max_tokens: maxTokens,
      stop: stopValues,
    },
    hashConfig,
  }
}

/**
 * Build the schema version 1 `persona-pack` document previewed by the editor.
 *
 * Server-owned fields are deterministic placeholders: unsaved personas get a
 * slug key derived from the name, `scope_ref`/`forked_from`/`created_by` are
 * null, user/tenant refs use the caller/current placeholder, `status` defaults
 * to draft, `template_engine` is the server-assigned `restricted`, omitted
 * generation bounds display contract defaults, study runtime tool keys are
 * deterministically projected to contract-valid lowercase (`CALC` -> `calc`,
 * first wins on a case-fold collision) because the closed vendored schema only
 * accepts lowercase `toolKey`s. `content_hash` uses the same canonical JSON /
 * SHA-256 algorithm and field shape as the backend `_version_content_hash`
 * over the exact displayed contract-projected payload; when tool rules exist
 * the preview hash may therefore differ from the stored runtime version hash
 * until the family contract reconciles study's uppercase runtime tool keys.
 * `variables_schema` is derived from the prompt template for the preview while
 * the backend persists only the submitted schema (the current save payload
 * omits it), so templated prompts can also differ until that is aligned.
 * Save requests still use the separate PersonaCreate / PersonaPatch payloads.
 */
export function buildPersonaPack({
  draft,
  detail,
  scope,
  userRef,
  tenantRef,
  generationConfig,
}: BuildPersonaPackOptions) {
  const packScope: PersonaPackScope =
    detail?.scope === 'system' || detail?.scope === 'user' || detail?.scope === 'tenant'
      ? detail.scope
      : scope
  const status =
    detail?.status === 'draft' ||
    detail?.status === 'published' ||
    detail?.status === 'archived'
      ? detail.status
      : 'draft'
  const name = draft.name.trim()
  const description = draft.description.trim()
  const key = detail?.key && SLUG_RE.test(detail.key) ? detail.key : personaKeySlug(name)
  const defaultLocale = normalizeDefaultLocale(draft.defaultLocale)
  const responseLanguage = normalizeResponseLanguage(draft.responseLanguage)
  const languageNotes = draft.languageNotes
  const templateEngine = 'restricted'
  const promptTemplate = draft.promptTemplate
  const variablesSchema = variablesSchemaFromTemplate(promptTemplate)

  const sourceHash = sha256Hex(
    canonicalJson({
      default_locale: defaultLocale,
      name,
      description,
      language_notes: languageNotes,
    }),
  )

  const localeVariants = sortedBy(
    draft.locales
      .filter((row) => row.name.trim().length > 0)
      .map((row) => {
        const locale = row.locale.trim()
        const localeName = row.name.trim()
        const localeStatus =
          row.status === 'draft' ||
          row.status === 'published' ||
          row.status === 'superseded'
            ? row.status
            : 'draft'
        const source = row.source === 'machine' ? ('machine' as const) : ('authored' as const)
        const revision =
          Number.isInteger(row.revision) && (row.revision ?? 0) >= 1
            ? (row.revision as number)
            : 1
        const reviewedBy =
          typeof row.reviewed_by === 'string' && row.reviewed_by.length > 0
            ? row.reviewed_by
            : null
        return {
          locale,
          revision,
          name: localeName,
          description: row.description,
          language_notes: row.language_notes,
          status: localeStatus,
          source,
          source_hash: sourceHash,
          reviewed_by: reviewedBy,
          reviewed_at: packTimestamp(row.reviewed_at),
        }
      }),
    (row) => row.locale,
  )

  const skillDefaults = sortedBy(
    draft.skills.map((skill) => {
      const activation = normalizeActivation(skill.activation)
      const normalizedActivation = ['always', 'available', 'manual', 'off'].includes(
        activation,
      )
        ? activation
        : 'off'
      const variables = Object.fromEntries(
        Object.entries(skill.variables ?? {}).filter(([, value]) =>
          ['string', 'number', 'boolean'].includes(typeof value),
        ),
      )
      const priority =
        typeof skill.priority === 'number' &&
        Number.isInteger(skill.priority) &&
        skill.priority >= 0 &&
        skill.priority <= 1000
          ? skill.priority
          : 0
      return {
        skill_key: skill.skill_key.trim(),
        skill_version_id:
          typeof skill.skill_version_id === 'string' && skill.skill_version_id.length > 0
            ? skill.skill_version_id
            : null,
        activation: normalizedActivation,
        variables,
        priority,
      }
    }),
    (row) => row.skill_key,
  )

  const toolRuleCandidates = draft.toolRules
    .map((rule) => {
      const original = rule.tool_key.trim()
      return {
        original,
        tool_key: original.toLowerCase(),
        mode: ['inherit', 'allow', 'deny'].includes(rule.mode) ? rule.mode : 'inherit',
      }
    })
    .filter((rule) => TOOL_KEY_RE.test(rule.tool_key))
    .sort((left, right) => {
      if (left.original !== right.original) return left.original < right.original ? -1 : 1
      if (left.mode !== right.mode) return left.mode < right.mode ? -1 : 1
      return 0
    })
  const seenToolKeys = new Set<string>()
  const projectedToolRules: { tool_key: string; mode: string }[] = []
  for (const rule of toolRuleCandidates) {
    if (seenToolKeys.has(rule.tool_key)) continue
    seenToolKeys.add(rule.tool_key)
    projectedToolRules.push({ tool_key: rule.tool_key, mode: rule.mode })
  }
  const toolRules = sortedBy(projectedToolRules, (row) => row.tool_key)

  const rawGeneration =
    generationConfig ??
    detail?.current_version?.generation_config ??
    detail?.latest_version?.generation_config ??
    {}
  const { generation, hashConfig } = normalizedGeneration(rawGeneration)

  const versionHashPayload = {
    default_locale: defaultLocale,
    prompt_template: promptTemplate,
    template_engine: templateEngine,
    variables_schema: variablesSchema,
    response_language: responseLanguage,
    language_notes: languageNotes,
    generation_config: hashConfig,
    tool_rules: toolRules.map((rule) => [rule.tool_key, rule.mode]),
    skill_defaults: skillDefaults,
    locale_variants: localeVariants.map((row) => ({
      locale: row.locale,
      name: row.name,
      description: row.description,
      language_notes: row.language_notes,
      source: row.source,
    })),
  }
  const contentHash = sha256Hex(canonicalJson(versionHashPayload))
  const savedVersion = detail?.current_version?.version ?? detail?.latest_version?.version
  const versionNumber =
    typeof savedVersion === 'number' && Number.isInteger(savedVersion) && savedVersion >= 1
      ? savedVersion
      : 1

  const userReference =
    packScope === 'user'
      ? typeof userRef === 'string' && userRef.length > 0
        ? userRef
        : 'current-user'
      : null
  const tenantReference =
    packScope === 'tenant'
      ? typeof tenantRef === 'string' && tenantRef.length > 0
        ? tenantRef
        : 'current-tenant'
      : null
  const archivedAt = status === 'archived' ? packTimestamp(detail?.updated_at) : null

  return {
    schema_version: 1 as const,
    kind: 'persona-pack' as const,
    persona: {
      key,
      name,
      description,
      icon: draft.icon,
      accent: draft.accent,
      avatar: personaAvatarPayload(draft.avatar),
      tags: personaTagsToApi(draft.tags),
      scope: packScope,
      tenant_ref: tenantReference,
      user_ref: userReference,
      scope_ref: null,
      forked_from: null,
      copyable: draft.copyable,
      status,
      created_by: null,
      archived_at: archivedAt,
      deleted_at: null,
    },
    version: {
      version: versionNumber,
      default_locale: defaultLocale,
      prompt_template: promptTemplate,
      template_engine: templateEngine,
      variables_schema: variablesSchema,
      response_language: responseLanguage,
      language_notes: languageNotes,
      generation,
      tool_rules: toolRules,
      skill_defaults: skillDefaults,
      locale_variants: localeVariants,
      content_hash: contentHash,
      published_at: packTimestamp(detail?.current_version?.published_at),
      change_note: '',
    },
  }
}

export type PersonaPack = ReturnType<typeof buildPersonaPack>
