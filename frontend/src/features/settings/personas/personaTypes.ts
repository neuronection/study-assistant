import { findLocaleOption } from '@neuronection/assistant-ui/languages'
import type { TemplateVariable } from '@/components/ui/template-prompt-field'
import type {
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

export type PersonaToolGroup = 'retrieval' | 'external' | 'agentic' | 'action'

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

function ruleMap(
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
): Map<string, string> {
  return new Map((rules ?? []).map((rule) => [rule.tool_key, rule.mode]))
}

function allowlistClosed(
  entries: PersonaToolCatalogEntry[],
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
): boolean {
  const map = ruleMap(rules)
  return entries.some((entry) => map.get(entry.tool_key) === 'allow')
}

/**
 * The matrix's effective selected set:
 * - explicit `deny` is off;
 * - explicit `allow` is on and closes the persona allowlist (policy.py drops
 *   `inherit` rules once any allow rule exists);
 * - `inherit` (or no rule) follows the catalog default while the allowlist is
 *   open. An untouched matrix writes no rules.
 */
export function selectedToolKeys(
  catalog: PersonaToolCatalogEntry[],
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
): string[] {
  const entries = selectableTools(catalog)
  const map = ruleMap(rules)
  const closed = allowlistClosed(entries, rules)
  return entries
    .filter((entry) => {
      const mode = map.get(entry.tool_key)
      if (mode === 'deny') return false
      if (mode === 'allow') return true
      if (closed) return false
      return entry.available && entry.default_enabled !== false
    })
    .map((entry) => entry.tool_key)
}

export function toolRuleMode(
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
  toolKey: string,
): 'inherit' | 'allow' | 'deny' {
  const mode = ruleMap(rules).get(toolKey)
  return mode === 'allow' || mode === 'deny' ? mode : 'inherit'
}

/**
 * Apply only explicitly toggled tool keys to the existing rule set.
 *
 * Untouched rules (including `inherit` and stale catalog keys) are preserved
 * verbatim. Turning a tool off writes `deny`; turning one on writes `allow`
 * only when needed (a closed allowlist or a default-disabled tool), otherwise
 * it restores `inherit`/no rule without widening policy.
 */
export function toolRulesForSave(
  catalog: PersonaToolCatalogEntry[],
  rules: PersonaToolRuleOut[] | PersonaToolRule[] | undefined,
  nextSelected: string[],
  initialSelected?: string[],
): PersonaToolRule[] {
  const entries = selectableTools(catalog)
  const existing = ruleMap(rules)
  const before = new Set(initialSelected ?? selectedToolKeys(catalog, rules))
  const next = new Set(nextSelected)
  const closed = allowlistClosed(entries, rules)
  const result: PersonaToolRule[] = (rules ?? []).map((rule) => ({
    tool_key: rule.tool_key,
    mode: rule.mode,
  }))
  const index = new Map(result.map((rule, position) => [rule.tool_key, position]))
  const setMode = (toolKey: string, mode: 'inherit' | 'allow' | 'deny') => {
    const position = index.get(toolKey)
    if (position !== undefined) {
      result[position] = { tool_key: toolKey, mode }
      return
    }
    index.set(toolKey, result.length)
    result.push({ tool_key: toolKey, mode })
  }
  for (const entry of entries) {
    const key = entry.tool_key
    const wasSelected = before.has(key)
    const isSelected = next.has(key)
    if (wasSelected === isSelected) continue
    if (!isSelected) {
      setMode(key, 'deny')
      continue
    }
    const existingMode = existing.get(key)
    if (!closed && existingMode === 'deny' && entry.default_enabled !== false) {
      setMode(key, 'inherit')
    } else {
      setMode(key, 'allow')
    }
  }
  return result
}

export function normalizeActivation(value: string | undefined): string {
  // Study accepts always|manual|off; preserve the stored value verbatim so
  // saving unrelated fields never rewrites a manual activation to off.
  return value === undefined || value === '' ? 'off' : value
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

export function isSupportedLocale(value: string): boolean {
  return (SUPPORTED_LOCALES as readonly string[]).includes(value)
}

export function localeName(code: string): string {
  return findLocaleOption(code)?.nativeName ?? code
}

/** Contract-valid stored tags are preserved; malformed ones fall back to Auto. */
export function initialResponseLanguage(value: string | null | undefined): string {
  if (value === undefined || value === null || value === '' || value === 'auto') {
    return 'auto'
  }
  return isValidLocaleCode(value) ? value : 'auto'
}

export function errorCode(detail: unknown): string | null {
  if (detail !== null && typeof detail === 'object' && 'code' in detail) {
    return String((detail as { code: unknown }).code)
  }
  if (typeof detail === 'string') return detail
  return null
}

export function toLocaleInput(row: {
  locale: string
  name: string
  description: string
  language_notes: string
}): PersonaLocale {
  return {
    locale: row.locale,
    name: row.name,
    description: row.description,
    language_notes: row.language_notes,
  }
}

export function dirtySnapshot(value: unknown): string {
  return JSON.stringify(value)
}
