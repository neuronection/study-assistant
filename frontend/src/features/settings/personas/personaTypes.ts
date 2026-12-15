import { findLocaleOption } from '@neuronection/assistant-ui/languages'
import type { TemplateVariable } from '@/components/ui/template-prompt-field'
import type {
  Persona,
  PersonaDetail,
  PersonaLocale,
  PersonaToolCatalogEntry,
  PersonaToolRule,
  PersonaToolRuleOut,
} from '@/lib/api'
import {
  PERSONA_ACCENT_KEYS,
  PERSONA_ICON_KEYS,
} from '@/lib/personaCatalog'

/** Locale registry shipped by the family (plan 87b §11.3). */
export const SUPPORTED_LOCALES = ['en', 'el', 'de', 'es', 'fr', 'zh-Hans'] as const
export type SupportedLocale = (typeof SUPPORTED_LOCALES)[number]

export const PERSONA_ICONS = PERSONA_ICON_KEYS
export const PERSONA_ACCENTS = PERSONA_ACCENT_KEYS

/** Contract locale code ceiling and pattern (persona.schema.json `$defs.locale`). */
export const PERSONA_LOCALE_CODE_MAX = 35
const LOCALE_CODE_PATTERN = /^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$/

export function isValidLocaleCode(value: string): boolean {
  const code = value.trim()
  return code.length >= 2 && code.length <= PERSONA_LOCALE_CODE_MAX && LOCALE_CODE_PATTERN.test(code)
}

/** Study's server projection of the persona allowlist (plan 87b §8.2). */
export const PERSONA_VARIABLES: TemplateVariable[] = [
  { key: 'now', group: 'runtime' },
  { key: 'today', group: 'runtime' },
  { key: 'time', group: 'runtime' },
  { key: 'timezone', group: 'runtime' },
  { key: 'day_of_week', group: 'runtime' },
  { key: 'locale', group: 'runtime' },
  { key: 'ui_locale', group: 'runtime' },
  { key: 'user.display_name', group: 'user' },
  { key: 'user.first_name', group: 'user' },
  { key: 'product.name', group: 'product' },
  { key: 'product.version', group: 'product' },
  { key: 'conversation.title', group: 'conversation' },
  { key: 'response_language', group: 'runtime' },
  { key: 'course.name', group: 'course' },
  { key: 'course.type', group: 'course' },
]

export const PERSONA_TOOL_GROUPS = ['retrieval', 'external', 'agentic', 'action'] as const
export type PersonaToolGroup = (typeof PERSONA_TOOL_GROUPS)[number]

/** Categories the backend reports that the editor groups differently. */
export function toolGroup(category: string): PersonaToolGroup {
  if (category === 'external') return 'external'
  if (category === 'agentic') return 'agentic'
  if (category === 'action') return 'action'
  return 'retrieval'
}

/** Tools study never lets a persona select (plan 87b S4/S9, A30). */
export const NEVER_SELECTABLE_TOOLS = new Set([
  'ask_user',
  'load_skill',
  'tool_search',
  'ASK_USER',
  'LOAD_SKILL',
  'TOOL_SEARCH',
])

export function selectableTools(
  catalog: PersonaToolCatalogEntry[] | undefined,
): PersonaToolCatalogEntry[] {
  return (catalog ?? []).filter(
    (entry) => !entry.always_on && !NEVER_SELECTABLE_TOOLS.has(entry.tool_key),
  )
}

/**
 * The matrix's selected set. A persona with no rules inherits the product
 * defaults, so every available tool is shown on; an untouched matrix still
 * writes no rules.
 */
export function selectedToolKeys(
  catalog: PersonaToolCatalogEntry[],
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
): string[] {
  const entries = selectableTools(catalog)
  if (rules === undefined || rules.length === 0) {
    return entries.filter((entry) => entry.available).map((entry) => entry.tool_key)
  }
  const allowed = new Set(
    rules.filter((rule) => rule.mode !== 'deny').map((rule) => rule.tool_key),
  )
  return entries.filter((entry) => allowed.has(entry.tool_key)).map((entry) => entry.tool_key)
}

/** Convert the matrix selection into server rules, preserving stale keys. */
export function toolRulesForSave(
  catalog: PersonaToolCatalogEntry[],
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
  nextSelected: string[],
): PersonaToolRule[] {
  const entries = selectableTools(catalog)
  const selected = new Set(nextSelected)
  const next: PersonaToolRule[] = []
  for (const entry of entries) {
    next.push({
      tool_key: entry.tool_key,
      mode: selected.has(entry.tool_key) ? 'allow' : 'deny',
    })
  }
  // A key the catalog no longer carries is preserved as-is: never widen, never
  // silently drop the audit trail (plan 87b §7.4).
  const known = new Set(entries.map((entry) => entry.tool_key))
  for (const rule of rules ?? []) {
    if (!known.has(rule.tool_key)) {
      next.push({ tool_key: rule.tool_key, mode: rule.mode })
    }
  }
  return next
}

export function rulesEqual(
  left: PersonaToolRule[] | PersonaToolRuleOut[] | undefined,
  right: PersonaToolRule[] | PersonaToolRuleOut[] | undefined,
): boolean {
  const normalize = (rules: PersonaToolRule[] | PersonaToolRuleOut[] | undefined) =>
    JSON.stringify(
      [...(rules ?? [])]
        .map((rule) => `${rule.tool_key}:${rule.mode}`)
        .sort(),
    )
  return normalize(left) === normalize(right)
}

export function normalizeActivation(value: string | undefined): 'always' | 'off' {
  return value === 'always' ? 'always' : 'off'
}

export function validActivation(value: string | undefined): boolean {
  return value === 'always' || value === 'off'
}

export interface PromptAnalysis {
  bytes: number
  unknown: string[]
  unsupported: boolean
  invalidEncoding: boolean
  overLimit: boolean
  tooManySubstitutions: boolean
}

const TOKEN_PATTERN = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\}\}/g
const UNSUPPORTED_MARKERS = ['{{', '{%', '{#']

function hasUnsupported(value: string, matches: RegExpMatchArray[]): boolean {
  let last = 0
  for (const match of matches) {
    const start = match.index ?? 0
    if (UNSUPPORTED_MARKERS.some((marker) => value.slice(last, start).includes(marker))) {
      return true
    }
    last = start + match[0].length
  }
  return UNSUPPORTED_MARKERS.some((marker) => value.slice(last).includes(marker))
}

function hasLoneSurrogate(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index)
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1)
      if (index + 1 >= value.length || next < 0xdc00 || next > 0xdfff) return true
      index += 1
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return true
    }
  }
  return false
}

/** Mirrors the library field's parser so save and the counter agree. */
export function analyzePrompt(value: string, maxBytes = 8192): PromptAnalysis {
  const allowed = new Set(PERSONA_VARIABLES.map((variable) => variable.key))
  const matches = Array.from(value.matchAll(TOKEN_PATTERN))
  const unknown = new Set<string>()
  for (const match of matches) {
    const name = match[1] ?? ''
    if (!allowed.has(name)) unknown.add(name)
  }
  const bytes = new TextEncoder().encode(value).length
  return {
    bytes,
    unknown: [...unknown].sort(),
    unsupported: hasUnsupported(value, matches as unknown as RegExpMatchArray[]),
    invalidEncoding: hasLoneSurrogate(value),
    overLimit: bytes > maxBytes,
    tooManySubstitutions: matches.length > 100,
  }
}

export function promptIsValid(analysis: PromptAnalysis): boolean {
  return (
    !analysis.overLimit &&
    !analysis.tooManySubstitutions &&
    !analysis.unsupported &&
    !analysis.invalidEncoding &&
    analysis.unknown.length === 0
  )
}

export function shorten(value: string, length: number): string {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value
}

export function isSupportedLocale(value: string): boolean {
  return (SUPPORTED_LOCALES as readonly string[]).includes(value)
}

export function localeName(code: string): string {
  return findLocaleOption(code)?.nativeName ?? code
}

/** Unsupported stored response-language tags fall back to Auto (UX §4.7). */
export function initialResponseLanguage(value: string | null | undefined): string {
  return value !== undefined && value !== null && isSupportedLocale(value) ? value : 'auto'
}

export function errorCode(detail: unknown): string | null {
  if (detail !== null && typeof detail === 'object' && 'code' in detail) {
    return String((detail as { code: unknown }).code)
  }
  if (typeof detail === 'string') return detail
  return null
}

export function personaSummary(persona: Persona | PersonaDetail): string {
  const version = persona.current_version
  if (version === null || version === undefined) return ''
  return version.prompt_template
}

export function toLocaleInput(row: {
  locale: string
  name: string
  description: string
  language_notes: string
  source?: 'authored' | 'machine'
}): PersonaLocale {
  return {
    locale: row.locale,
    name: row.name,
    description: row.description,
    language_notes: row.language_notes,
    ...(row.source === 'machine' ? { source: 'machine' as const } : {}),
  }
}

export function dirtySnapshot(value: unknown): string {
  return JSON.stringify(value)
}
