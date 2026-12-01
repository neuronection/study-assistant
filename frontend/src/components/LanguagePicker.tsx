import { localeOptions } from '@neuronection/assistant-ui/languages'
import { useTranslation } from 'react-i18next'

import { Combobox } from '@/components/ui/combobox'
import { setLocale } from '@/lib/i18n'
import { UI_LOCALE_CODES } from '@/lib/locales'

export function LanguagePicker({ className }: { className?: string }) {
  const { t, i18n } = useTranslation()
  const current = i18n.resolvedLanguage ?? 'en'
  const options = localeOptions([...UI_LOCALE_CODES])

  return (
    <Combobox
      className={className}
      label={t('settings.languageLabel')}
      options={options}
      value={current}
      onChange={(next) => void setLocale(next)}
      placeholder={t('settings.languagePlaceholder')}
      searchPlaceholder={t('settings.languageSearch')}
      searchLabel={t('settings.languageSearch')}
      emptyLabel={t('settings.languageEmpty')}
    />
  )
}
