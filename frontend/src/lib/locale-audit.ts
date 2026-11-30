import de from '@/locales/de.json'
import el from '@/locales/el.json'
import es from '@/locales/es.json'
import fr from '@/locales/fr.json'
import zhHans from '@/locales/zh-Hans.json'
import en from '@/locales/en.json'

export const MAX_MISSING_RATIO = 0.02

const catalogs: Record<string, unknown> = { en, el, de, es, fr, 'zh-Hans': zhHans }

const PLURAL_SUFFIX = /^(.*)_(zero|one|two|few|many|other)$/

/** CLDR plural categories the locale actually uses (zh-Hans: `other` only). */
export function pluralCategories(code: string): Set<string> {
  try {
    return new Set(new Intl.PluralRules(code).resolvedOptions().pluralCategories)
  } catch {
    return new Set(['other'])
  }
}

/** A source key is required only when the target locale uses that plural
 * category, so a `_one` key is not required in zh-Hans. */
export function isKeyRequiredFor(key: string, code: string): boolean {
  const match = PLURAL_SUFFIX.exec(key)
  return match === null || pluralCategories(code).has(match[2])
}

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

const SOURCE_KEYS = new Set(flattenKeys(en))

export function missingRatio(code: string): number {
  if (!SOURCE_KEYS.size) return 0
  const present = new Set(flattenKeys(catalogs[code] ?? {}))
  const required = [...SOURCE_KEYS].filter((key) => isKeyRequiredFor(key, code))
  if (required.length === 0) return 0
  let missing = 0
  for (const key of required) {
    if (!present.has(key)) missing += 1
  }
  return missing / required.length
}
