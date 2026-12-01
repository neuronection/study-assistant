import { LANGUAGES, languageDisplayName, localeLabel } from '@neuronection/assistant-ui/languages'

import type { ComboboxOption } from '@/components/ui/combobox'

const RTL_LANGUAGES = new Set(['ar', 'fa', 'he', 'ur'])

export function contentLanguages() {
  return LANGUAGES.filter((language) => !RTL_LANGUAGES.has(language.code))
}

export function contentLanguageOptions(uiLocale: string, group: string): ComboboxOption[] {
  return contentLanguages().flatMap((language) => {
    const label = localeLabel(language.code)
    if (!label) return []
    return [
      {
        value: language.code,
        label: label.label,
        description: languageDisplayName(language.code, uiLocale),
        ariaLabel: label.ariaLabel,
        group,
      },
    ]
  })
}
