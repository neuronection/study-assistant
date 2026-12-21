import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import i18next from 'i18next'
import { describe, expect, test } from 'vitest'

import en from '@/locales/en.json'

import { initI18n, resolveLocale, setLocale } from './i18n'

function flattenLeaves(value: unknown, prefix: string[] = []): { key: string; text: string }[] {
  if (typeof value === 'string') {
    return [{ key: prefix.join('.'), text: value }]
  }
  if (value && typeof value === 'object') {
    return Object.entries(value).flatMap(([k, v]) => flattenLeaves(v, [...prefix, k]))
  }
  return []
}

describe('en catalog', () => {
  test('English catalog stays a lazy chunk and main awaits initI18n before first render', () => {
    // Regression guard for the bundle budget: importing en.json statically
    // pulls the ~500 kB catalog back into the entry chunk (over 300 kB).
    const i18nSource = readFileSync(
      resolve(process.cwd(), 'src/lib/i18n.ts'),
      'utf8',
    )
    const mainSource = readFileSync(
      resolve(process.cwd(), 'src/main.tsx'),
      'utf8',
    )
    expect(i18nSource).not.toMatch(/^import .*@\/locales\/en\.json/m)
    expect(i18nSource).toMatch(
      /en:\s*\(\)\s*=>\s*import\('@\/locales\/en\.json'\)/,
    )
    expect(mainSource).not.toMatch(/^import .*@\/locales\/en\.json/m)
    expect(mainSource).toMatch(
      /await initI18n\(\)[\s\S]*createRoot\([\s\S]*\.render\(/,
    )
  })

  test('every leaf is a non-empty string', () => {
    const leaves = flattenLeaves(en)
    expect(leaves.length).toBeGreaterThan(0)
    for (const leaf of leaves) {
      expect(leaf.text.trim().length, `empty value for ${leaf.key}`).toBeGreaterThan(0)
    }
  })

  test('i18next resolves keys from the catalog', async () => {
    await initI18n()
    expect(i18next.t('app.name')).toBe('Study Assistant')
    expect(i18next.t('home.backendOnline', { version: '1.0' })).toContain('1.0')
  })

  test('saved locale is picked up and invalid values fall back to en', async () => {
    localStorage.setItem('sa-locale', 'de')
    await initI18n()
    expect(i18next.resolvedLanguage).toBe('de')
    localStorage.setItem('sa-locale', 'xx')
    await initI18n()
    expect(i18next.resolvedLanguage).toBe('en')
    localStorage.removeItem('sa-locale')
    await initI18n()
    expect(i18next.resolvedLanguage).toBe('en')
    expect(document.documentElement.lang).toBe('en')
  })

  test('missing key in current locale falls back to English value, not the key', async () => {
    await initI18n()
    const onlyEnglishKey = ['testProbe', 'onlyEnglish'].join('.')
    const missingKey = ['testProbe', 'missingEverywhere'].join('.')
    i18next.addResourceBundle(
      'en',
      'translation',
      { testProbe: { onlyEnglish: 'English only' } },
      true,
      false,
    )
    try {
      await i18next.changeLanguage('de')
      expect(i18next.t(onlyEnglishKey)).toBe('English only')
      expect(i18next.t(missingKey)).toBe(missingKey)
    } finally {
      i18next.removeResourceBundle('en', 'translation')
      await i18next.changeLanguage('en')
    }
  })

  test('first-visit resolution tries each candidate exactly, then by chain, then by H14', () => {
    expect(resolveLocale(null, ['zh-Hans'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['de-DE', 'zh-Hans'])).toBe('de')
    expect(resolveLocale(null, ['de-DE'])).toBe('de')
    expect(resolveLocale(null, ['xx-YY'])).toBe('en')
    expect(resolveLocale(null, [])).toBe('en')
  })

  test('browser preference order beats a later candidate exact or base match', () => {
    expect(resolveLocale(null, ['de-AT', 'fr'])).toBe('de')
    expect(resolveLocale(null, ['zh-TW', 'en-US'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['ja-JP', 'fr'])).toBe('fr')
  })

  test('shipped codes are case-insensitive and match progressively shorter tags', () => {
    expect(resolveLocale(null, ['zh-hans'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['ZH-HANS'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-Hans-CN'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['de-AT'])).toBe('de')
  })

  test('H14 routes Chinese candidates to the only shipped variant', () => {
    expect(resolveLocale(null, ['zh-TW'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-HK'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-MO'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-Hant'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-CN'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-SG'])).toBe('zh-Hans')
    expect(resolveLocale(null, ['zh-XX'])).toBe('en')
    expect(resolveLocale(null, ['zh'])).toBe('en')
  })

  test('an explicit stored locale always wins over detection', () => {
    expect(resolveLocale('el', ['de', 'zh-Hans'])).toBe('el')
    expect(resolveLocale('zh-TW', ['de'])).toBe('zh-Hans')
    expect(resolveLocale('ZH-HANS-CN', ['de'])).toBe('zh-Hans')
    expect(resolveLocale('zh-CN', ['de'])).toBe('zh-Hans')
    expect(resolveLocale('zh-XX', ['de'])).toBe('en')
    expect(resolveLocale('xx', ['de'])).toBe('en')
  })

  test('setLocale persists, applies instantly and updates html lang', async () => {
    await initI18n()
    await setLocale('de')
    expect(localStorage.getItem('sa-locale')).toBe('de')
    expect(i18next.resolvedLanguage).toBe('de')
    expect(i18next.t('settings.tabs.general')).toBe('Allgemein')
    expect(document.documentElement.lang).toBe('de')
    await setLocale('el')
    expect(document.documentElement.lang).toBe('el')
    expect(i18next.t('settings.tabs.general')).toBe('Γενικά')
    await setLocale('en')
    expect(document.documentElement.lang).toBe('en')
    localStorage.removeItem('sa-locale')
  })
})
