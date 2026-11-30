import { languageDisplayName } from '@neuronection/assistant-ui/languages'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Languages, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ErrorBanner } from '@/components/ErrorBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Combobox } from '@/components/ui/combobox'
import { translateMaterial } from '@/lib/api'
import { contentLanguageOptions, contentLanguages } from '@/lib/content-language'
import { useCloseFloatings } from '@/lib/ui-overlays'

export function TranslateMaterialDialog({
  materialId,
  open,
  onClose,
  onTranslated,
}: {
  materialId: string
  open: boolean
  onClose: () => void
  onTranslated: (language: string) => void
}) {
  useCloseFloatings()
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const uiLocale = i18n.resolvedLanguage ?? 'en'
  const uiBase = uiLocale.split('-')[0]
  const supported = contentLanguages()
  const [language, setLanguage] = useState(() =>
    supported.some((entry) => entry.code === uiBase) ? uiBase : 'es'
  )
  const [error, setError] = useState<string | null>(null)

  const translate = useMutation({
    mutationFn: () => translateMaterial(materialId, { language }),
    onSuccess: async () => {
      setError(null)
      await queryClient.invalidateQueries({ queryKey: ['material', materialId] })
      await queryClient.invalidateQueries({ queryKey: ['materials'] })
      onTranslated(languageDisplayName(language, uiLocale))
    },
    onError: (err: Error) => setError(err.message),
  })

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Languages className="size-4" aria-hidden />
            {t('library.translateTitle')}
          </CardTitle>
          <CardDescription>{t('library.translateHint')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Combobox
            label={t('library.translateLanguage')}
            options={contentLanguageOptions(uiLocale, t('settings.languageAllGroup'))}
            value={language}
            onChange={setLanguage}
            placeholder={t('library.translateLanguage')}
            searchPlaceholder={t('settings.languageSearch')}
            searchLabel={t('settings.languageSearch')}
            emptyLabel={t('settings.languageEmpty')}
            disabled={translate.isPending}
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={onClose} disabled={translate.isPending}>
              {t('common.cancel')}
            </Button>
            <Button size="sm" disabled={translate.isPending} onClick={() => translate.mutate()}>
              {translate.isPending ? (
                <Loader2 className="animate-spin" aria-hidden />
              ) : (
                <Languages aria-hidden />
              )}
              {t('library.translateAction')}
            </Button>
          </div>
          <ErrorBanner message={error} />
        </CardContent>
      </Card>
    </div>
  )
}
