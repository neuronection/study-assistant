import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { Combobox, type ComboboxOption } from '@/components/ui/combobox'
import { getProfilePreferences, updateProfilePreferences } from '@/lib/api'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { contentLanguageOptions } from '@/lib/content-language'

export function LanguageSection() {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const preferences = useQuery({
    queryKey: ['profile-preferences'],
    queryFn: getProfilePreferences,
  })
  const save = useMutation({
    mutationFn: (value: string) => updateProfilePreferences({ ai_language: value }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['profile-preferences'] })
    },
  })

  const uiLocale = i18n.resolvedLanguage ?? 'en'
  const autoGroup = t('settings.languageAutoGroup')
  const allGroup = t('settings.languageAllGroup')
  const options: ComboboxOption[] = [
    {
      value: 'auto',
      label: t('settings.languageAuto'),
      description: t('settings.languageAutoDescription'),
      group: autoGroup,
    },
    ...contentLanguageOptions(uiLocale, allGroup),
  ]

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t('settings.contentLanguageTitle')}</CardTitle>
        <CardDescription>{t('settings.contentLanguageDescription')}</CardDescription>
      </CardHeader>
      <CardContent className="max-w-md space-y-2">
        <Combobox
          label={t('settings.contentLanguageLabel')}
          options={options}
          value={preferences.data?.ai_language ?? 'auto'}
          onChange={(value) => save.mutate(value)}
          placeholder={t('settings.contentLanguagePlaceholder')}
          searchPlaceholder={t('settings.languageSearch')}
          searchLabel={t('settings.languageSearch')}
          emptyLabel={t('settings.languageEmpty')}
          disabled={preferences.isLoading || save.isPending}
        />
        <p className="text-muted-foreground text-[11px]">
          {t('settings.contentLanguageHint')}
        </p>
        {save.isError ? (
          <p className="text-danger text-xs">{(save.error as Error).message}</p>
        ) : null}
      </CardContent>
    </Card>
  )
}
