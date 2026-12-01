import { findLocaleOption, localeLabel } from '@neuronection/assistant-ui/languages'

export interface LocaleOption {
  code: string
  name: string
  flag?: string
  label: string
  description: string
  ariaLabel: string
}

export const MAX_MISSING_RATIO = 0.02

export const UI_LOCALE_CODES = ['en', 'el', 'de', 'es', 'fr', 'zh-Hans'] as const

/** Locale registry: which dictionaries ship. Display names, flags and labels
 * come from the shared locale catalog (ADR-0024) — endonyms, no local list.
 * Completeness is enforced by `i18n-audit.test.ts`; the shell must not
 * import the dictionaries themselves (plan 101-D). */
export const LOCALES: LocaleOption[] = UI_LOCALE_CODES.map((code) => {
  const language = findLocaleOption(code)
  const label = localeLabel(code)
  return {
    code,
    name: language?.nativeName ?? code,
    flag: language?.flag,
    label: label?.label ?? code,
    description: label?.description ?? '',
    ariaLabel: label?.ariaLabel ?? code,
  }
})

export function availableLocales(): LocaleOption[] {
  return [...LOCALES]
}
