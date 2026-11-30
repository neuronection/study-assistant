import { LANGUAGES, languageDisplayName } from '@neuronection/assistant-ui/languages'

import type { ComboboxOption } from '@/components/ui/combobox'

const RTL_LANGUAGES = new Set(['ar', 'fa', 'he', 'ur'])

export function contentLanguages() {
  return LANGUAGES.filter((language) => !RTL_LANGUAGES.has(language.code))
}

export function contentLanguageOptions(uiLocale: string, group: string): ComboboxOption[] {
  return contentLanguages().map((language) => ({
    value: language.code,
    label: language.flag ? `${language.flag} ${language.nativeName}` : language.nativeName,
    description: languageDisplayName(language.code, uiLocale),
    group,
  }))
}
