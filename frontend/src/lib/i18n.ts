import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'

import en from '@/locales/en.json'
import { storageKeys } from '@/lib/constants'
import { availableLocales } from '@/lib/locales'

type Catalog = { [key: string]: string | Catalog }

const lazyCatalogs: Record<string, () => Promise<Catalog>> = {
  de: () => import('@/locales/de.json').then((module) => module.default as Catalog),
  el: () => import('@/locales/el.json').then((module) => module.default as Catalog),
  es: () => import('@/locales/es.json').then((module) => module.default as Catalog),
  fr: () => import('@/locales/fr.json').then((module) => module.default as Catalog),
  'zh-Hans': () => import('@/locales/zh-Hans.json').then((module) => module.default as Catalog),
}

async function loadCatalog(code: string): Promise<Catalog | null> {
  const loader = lazyCatalogs[code]
  return loader === undefined ? null : loader()
}

function subtagsOf(tag: string): string[] {
  return tag
    .trim()
    .toLowerCase()
    .split('-')
    .filter(Boolean)
}

function shippedLocale(tag: string): string | null {
  const wanted = tag.trim().toLowerCase()
  if (!wanted) return null
  return availableLocales().find((locale) => locale.code.toLowerCase() === wanted)?.code ?? null
}

function shippedChain(tag: string): string | null {
  const subtags = subtagsOf(tag)
  for (let length = subtags.length; length > 0; length -= 1) {
    const match = shippedLocale(subtags.slice(0, length).join('-'))
    if (match) return match
  }
  return null
}

/** H14: `zh-Hant`, TW/HK/MO and mainland Simplified CN/SG all use the
 * only shipped Chinese variant. Any other Chinese tag stays unsupported. */
function h14Fallback(tag: string): string | null {
  const target = shippedLocale('zh-Hans')
  if (!target) return null
  const subtags = subtagsOf(tag)
  if (subtags[0] !== 'zh') return null
  const simplifiedOrTraditional = subtags.some(
    (part) => part === 'hant' || ['tw', 'hk', 'mo', 'cn', 'sg'].includes(part)
  )
  return simplifiedOrTraditional ? target : null
}

export function detectPreferredLocales(): string[] {
  if (typeof navigator === 'undefined') return []
  if (Array.isArray(navigator.languages) && navigator.languages.length > 0) {
    return [...navigator.languages]
  }
  return navigator.language ? [navigator.language] : []
}

/** Candidates are tried in order; each candidate runs exact → BCP-47
 * truncation chain → H14 Chinese routing. The first candidate that resolves
 * wins, so browser preference order dominates a later candidate's exact tag.
 * An explicit stored choice is the single candidate and always wins;
 * an unsupported stored value never silently becomes another locale. */
export function resolveLocale(
  saved: string | null,
  preferred: readonly string[] = detectPreferredLocales()
): string {
  const candidates = saved ? [saved] : preferred
  for (const tag of candidates) {
    const resolved = shippedLocale(tag) ?? shippedChain(tag) ?? h14Fallback(tag)
    if (resolved) return resolved
  }
  return 'en'
}

export function resolveSavedLocale(): string {
  try {
    return resolveLocale(localStorage.getItem(storageKeys.locale))
  } catch {
    return resolveLocale(null)
  }
}

export const initI18n = async () => {
  const locale = resolveSavedLocale()
  const resources: Record<string, { translation: Catalog }> = {
    en: { translation: en as Catalog },
  }
  if (locale !== 'en') {
    const catalog = await loadCatalog(locale)
    if (catalog !== null) {
      resources[locale] = { translation: catalog }
    }
  }
  await i18next.use(initReactI18next).init({
    lng: locale,
    fallbackLng: 'en',
    returnNull: false,
    defaultNS: 'translation',
    resources,
    interpolation: {
      escapeValue: false,
    },
  })
  document.documentElement.lang = i18next.resolvedLanguage ?? 'en'
}

export async function setLocale(code: string): Promise<void> {
  localStorage.setItem(storageKeys.locale, code)
  if (code !== 'en' && !i18next.hasResourceBundle(code, 'translation')) {
    const catalog = await loadCatalog(code)
    if (catalog !== null) {
      i18next.addResourceBundle(code, 'translation', catalog, true, true)
    }
  }
  await i18next.changeLanguage(code)
  document.documentElement.lang = i18next.resolvedLanguage ?? code
}
