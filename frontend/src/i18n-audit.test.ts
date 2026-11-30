import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'

import de from './locales/de.json'
import el from './locales/el.json'
import es from './locales/es.json'
import fr from './locales/fr.json'
import zhHans from './locales/zh-Hans.json'
import catalog from './locales/en.json'
import { requiredKeysFor } from './lib/locale-audit'

const literals: Record<string, unknown> = catalog

const COVERED_SURFACES = [
  'app',
  'nav',
  'footer',
  'common',
  'theme',
  'courses',
  'library',
  'notes',
  'practice',
  'cards',
  'planner',
  'chat',
  'settings',
  'onboarding',
  'print',
  'studio',
  'quiz',
  'exams',
  'solve',
  'sources',
  'skills',
  'lectures',
  'audio',
] as const

const SHIPPED_LOCALES: Record<string, unknown> = { el, de, es, fr, 'zh-Hans': zhHans }

function resolveKey(path: string): boolean {
  // Some catalogs carry literal dotted keys (`studio.kind.slide_deck` beside
  // `studio.kind`), so match the longest key at each level before descending.
  const segments = path.split('.')
  let current: unknown = literals
  for (let i = 0; i < segments.length; ) {
    if (typeof current !== 'object' || current === null) return false
    const entry = current as Record<string, unknown>
    let matched = false
    for (let end = segments.length; end > i; end -= 1) {
      const key = segments.slice(i, end).join('.')
      if (Object.prototype.hasOwnProperty.call(entry, key)) {
        current = entry[key]
        i = end
        matched = true
        break
      }
    }
    if (!matched) return false
  }
  return current !== undefined
}

function keyExists(key: string): boolean {
  if (resolveKey(key)) {
    return true
  }
  return resolveKey(`${key}_one`) && resolveKey(`${key}_other`)
}

function collectFiles(dir: string): string[] {
  const entries: string[] = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) {
      entries.push(...collectFiles(full))
    } else if (/\.(tsx?)$/.test(name)) {
      entries.push(full)
    }
  }
  return entries
}

const tCallPattern = /\bt\(\s*['"]([a-zA-Z0-9_.]+)['"]/g
const srcRoot = join(__dirname)

describe('translation catalog completeness', () => {
  test('every static t() key exists in en.json', () => {
    const missing: string[] = []
    for (const file of collectFiles(srcRoot)) {
      const source = readFileSync(file, 'utf8')
      for (const match of source.matchAll(tCallPattern)) {
        const key = match[1]
        if (!keyExists(key)) {
          missing.push(`${file.replace(srcRoot, '')}: ${key}`)
        }
      }
    }
    expect(missing.sort()).toEqual([])
  })

  test.each(Object.keys(SHIPPED_LOCALES))(
    'covered surfaces are fully translated in %s',
    (locale) => {
      const target = SHIPPED_LOCALES[locale] as Record<string, unknown>
      const targetKeys = new Set(flatten(target, ''))
      const required = requiredKeysFor(catalog, locale)
      const missing: string[] = []
      for (const key of required) {
        const covered = COVERED_SURFACES.some(
          (surface) => key === surface || key.startsWith(`${surface}.`),
        )
        if (!covered) continue
        if (!targetKeys.has(key)) missing.push(`${locale}: ${key}`)
      }
      expect(missing.sort()).toEqual([])
    },
  )
})

function flatten(value: unknown, prefix: string): string[] {
  if (typeof value === 'string') return prefix ? [prefix] : []
  if (value && typeof value === 'object') {
    return Object.entries(value).flatMap(([key, child]) =>
      flatten(child, prefix ? `${prefix}.${key}` : key),
    )
  }
  return []
}
