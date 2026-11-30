import { describe, expect, test } from 'vitest'

import { MAX_MISSING_RATIO, missingRatio } from './locale-audit'
import { LOCALES, availableLocales } from './locales'
import de from '@/locales/de.json'
import el from '@/locales/el.json'
import en from '@/locales/en.json'
import es from '@/locales/es.json'
import fr from '@/locales/fr.json'
import zhHans from '@/locales/zh-Hans.json'

const catalogsForTest: Record<string, unknown> = { en, el, de, es, fr, 'zh-Hans': zhHans }

const STABLE_CODE_KEYS: Record<string, string[]> = {
  'notifications.kinds': [
    'retrieval_coverage_low',
    'retrieval_reindex_failed',
    'retrieval_reindex_stalled',
    'retrieval_quality_gate',
    'retrieval_query_slo',
    'retrieval_degraded_rate',
    'retrieval_provider_unassigned',
    'retrieval_index_missing',
    'retrieval_budget_exhausted',
    'retrieval_space_drop_pending',
  ],
  'jobs.status': ['queued', 'running', 'failed', 'done', 'cancelled'],
  'jobs.types': [
    'ingest',
    'postprocess',
    'chat_turn',
    'drawing_ocr',
    'image_ocr',
    'genesis',
    'url_import',
    'compose',
    'artifact_render',
    'lecture_transcribe',
    'VECTOR_REINDEX',
    'VECTOR_MAINTENANCE',
    'VECTOR_CUTOVER',
  ],
  'settings.taskDescriptions': [
    'ocr',
    'notes_ocr',
    'description',
    'outline',
    'quizgen',
    'exgen',
    'concepts',
    'tutor',
    'grade',
    'chat',
    'flashcards',
    'embeddings',
    'material_compose',
    'material_translate',
    'editor_transform',
    'transcribe',
    'tts',
  ],
  'settings.calendar.status': ['ok', 'needs-auth', 'needs-secret', 'failing', 'stale', 'disabled'],
  'solve.stepKinds': [
    'normalize',
    'equivalence',
    'factor',
    'solve',
    'substitution',
    'simplify',
    'expand',
    'differentiate',
    'derivative',
    'integrate',
    'antiderivative',
    'evaluate',
    'unsupported',
    'unverified',
  ],
}

function lookup(catalog: unknown, path: string): unknown {
  let node: unknown = catalog
  for (const part of path.split('.')) {
    if (typeof node !== 'object' || node === null) return undefined
    node = (node as Record<string, unknown>)[part]
  }
  return node
}

function solveSteps(catalog: unknown): Record<string, string> {
  const solve = (catalog as { solve?: { stepKinds?: Record<string, string> } }).solve
  return solve?.stepKinds ?? {}
}

describe('locale manifest', () => {
  test('English is always the source and always available', () => {
    expect(LOCALES[0]?.code).toBe('en')
    expect(availableLocales().some((locale) => locale.code === 'en')).toBe(true)
  })

  test('missingRatio is 0 for the source locale and 1 for unknown locales', () => {
    expect(missingRatio('en')).toBe(0)
    expect(missingRatio('xx')).toBe(1)
  })

  test('shipped locales stay above the picker threshold', () => {
    expect(missingRatio('el')).toBeLessThanOrEqual(MAX_MISSING_RATIO)
    expect(missingRatio('de')).toBeLessThanOrEqual(MAX_MISSING_RATIO)
    expect(missingRatio('es')).toBeLessThanOrEqual(MAX_MISSING_RATIO)
    const codes = availableLocales().map((locale) => locale.code)
    expect(codes).toContain('el')
    expect(codes).toContain('de')
    expect(codes).toContain('es')
  })

  test('shipped catalogs have no missing keys', () => {
    for (const code of ['el', 'de', 'es', 'fr', 'zh-Hans']) {
      expect(missingRatio(code), code).toBe(0)
    }
  })

  test('solve step kinds are translated for every operation', () => {
    const operations = Object.keys(solveSteps(en))
    expect(operations.length).toBeGreaterThan(0)
    for (const code of ['el', 'de', 'es', 'fr', 'zh-Hans']) {
      const translated = solveSteps(catalogsForTest[code])
      for (const operation of operations) {
        expect(translated[operation], `${code}.${operation}`).toBeTruthy()
      }
    }
  })

  test('every stable server code has a translated string in each locale', () => {
    for (const [namespace, codes] of Object.entries(STABLE_CODE_KEYS)) {
      for (const code of codes) {
        for (const locale of ['en', 'el', 'de', 'es', 'fr', 'zh-Hans']) {
          const value = lookup(catalogsForTest[locale], `${namespace}.${code}`)
          expect(
            typeof value === 'string' && value.trim().length > 0,
            `${locale}.${namespace}.${code}`
          ).toBe(true)
        }
      }
    }
  })

  test('shipped catalogs stay within their size budgets', () => {
    const sourceSize = JSON.stringify(en).length
    const budgets: Record<string, number> = { de: 1.25, el: 1.75, es: 1.25, fr: 1.3, 'zh-Hans': 1.0 }
    for (const [code, budget] of Object.entries(budgets)) {
      const size = JSON.stringify(catalogsForTest[code]).length
      expect(size / sourceSize, code).toBeLessThanOrEqual(budget)
    }
  })

  test('native names are not translated', () => {
    const el = LOCALES.find((locale) => locale.code === 'el')
    expect(el?.name).toBe('Ελληνικά')
    expect(el?.flag).toBe('🇬🇷')
  })
})
