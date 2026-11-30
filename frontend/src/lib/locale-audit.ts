import de from '@/locales/de.json'
import el from '@/locales/el.json'
import es from '@/locales/es.json'
import fr from '@/locales/fr.json'
import zhHans from '@/locales/zh-Hans.json'
import en from '@/locales/en.json'

export const MAX_MISSING_RATIO = 0.02

const catalogs: Record<string, unknown> = { en, el, de, es, fr, 'zh-Hans': zhHans }

function flattenKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return []
  const keys: string[] = []
  for (const [key, child] of Object.entries(value)) {
    const path = prefix ? `${prefix}.${key}` : key
    if (typeof child === 'string') {
      if (child.trim() !== '') keys.push(path)
    } else if (typeof child === 'object' && child !== null) {
      keys.push(...flattenKeys(child, path))
    } else {
      keys.push(path)
    }
  }
  return keys
}

const PLURAL_SUFFIX = /^(.*)_(zero|one|two|few|many|other)$/

/** CLDR plural categories the locale actually uses (zh-Hans: `other` only). */
export function pluralCategories(code: string): Set<string> {
  try {
    return new Set(new Intl.PluralRules(code).resolvedOptions().pluralCategories)
  } catch {
    return new Set(['other'])
  }
}

/**
 * Every key the target locale must carry. Source keys are required when the
 * locale uses their plural category; each detected plural family additionally
 * requires every category the locale uses. That is what makes a missing
 * French/Spanish `_many` a gap even though English has no `_many` key, while
 * a `_one` key is still not required in zh-Hans.
 */
export function requiredKeysFor(source: unknown, code: string): string[] {
  const categories = pluralCategories(code)
  const required = new Set<string>()
  const families = new Set<string>()
  for (const key of flattenKeys(source)) {
    const match = PLURAL_SUFFIX.exec(key)
    if (match === null) {
      required.add(key)
      continue
    }
    families.add(match[1])
    if (categories.has(match[2])) required.add(key)
  }
  for (const base of families) {
    for (const category of categories) required.add(`${base}_${category}`)
  }
  return [...required]
}

/** A source key is required only when the target locale uses that plural
 * category, so a `_one` key is not required in zh-Hans. */
export function isKeyRequiredFor(key: string, code: string): boolean {
  const match = PLURAL_SUFFIX.exec(key)
  return match === null || pluralCategories(code).has(match[2])
}

export function computeMissingRatio(source: unknown, target: unknown, code: string): number {
  const required = requiredKeysFor(source, code)
  if (required.length === 0) return 0
  const present = new Set(flattenKeys(target))
  return required.filter((key) => !present.has(key)).length / required.length
}

export function missingRatio(code: string): number {
  return computeMissingRatio(en, catalogs[code] ?? {}, code)
}
