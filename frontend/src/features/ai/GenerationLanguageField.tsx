import { languageDisplayName } from '@neuronection/assistant-ui/languages'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { Combobox } from '@/components/ui/combobox'
import { getProfilePreferences } from '@/lib/api'
import { contentLanguageOptions } from '@/lib/content-language'

export const DEFAULT_GENERATION_LANGUAGE = 'default'

export function GenerationLanguageField({
  value,
  onChange,
  disabled = false,
}: {
  value: string
  onChange: (value: string) => void
  disabled?: boolean
}) {
  const { t, i18n } = useTranslation()
  const preferences = useQuery({
    queryKey: ['profile-preferences'],
    queryFn: getProfilePreferences,
  })
  const uiLocale = i18n.resolvedLanguage ?? 'en'
  const profileValue = preferences.data?.ai_language ?? 'auto'
  const profileLabel =
    profileValue === 'auto' ? t('settings.languageAuto') : languageDisplayName(profileValue, uiLocale)
  const hint =
    value === DEFAULT_GENERATION_LANGUAGE
      ? t('generate.languageHintDefault', { language: profileLabel })
      : value === 'auto'
        ? t('generate.languageHintAuto')
        : t('generate.languageHintFixed', {
            language: languageDisplayName(value, uiLocale),
          })

  return (
    <div className="flex flex-col gap-1 text-xs">
      <Combobox
        label={t('generate.languageLabel')}
        options={[
          {
            value: DEFAULT_GENERATION_LANGUAGE,
            label: t('generate.languageDefault', { language: profileLabel }),
            group: t('settings.languageAutoGroup'),
          },
          {
            value: 'auto',
            label: t('generate.languageAuto'),
            group: t('settings.languageAutoGroup'),
          },
          ...contentLanguageOptions(uiLocale, t('settings.languageAllGroup')),
        ]}
        value={value}
        onChange={onChange}
        placeholder={t('generate.languageLabel')}
        searchPlaceholder={t('settings.languageSearch')}
        searchLabel={t('settings.languageSearch')}
        emptyLabel={t('settings.languageEmpty')}
        disabled={disabled}
      />
      <span className="text-muted-foreground text-[11px]">{hint}</span>
    </div>
  )
}
