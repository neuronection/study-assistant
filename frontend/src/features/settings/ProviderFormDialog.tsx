import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Save } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ProviderForm } from '@/components/ui/provider-form'
import { aiKeys, updateProvider, type AiScope, type Provider } from '@/lib/api'
import { COUNTRIES, countryDisplayName } from '@neuronection/assistant-ui/countries'
import { useCloseFloatings } from '@/lib/ui-overlays'

function ProviderEditForm({
  provider,
  scope,
  onSaved,
  onClose,
}: {
  provider: Provider
  scope: AiScope
  onSaved?: () => void
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const locale = i18n.resolvedLanguage ?? 'en'
  const personal = scope === 'user'
  const queryClient = useQueryClient()
  const [name, setName] = useState(provider.name)
  const [baseUrl, setBaseUrl] = useState(provider.base_url ?? '')
  const [apiKey, setApiKey] = useState('')
  const [enabled, setEnabled] = useState(provider.enabled)
  const [isLocal, setIsLocal] = useState(provider.is_local ?? false)
  const [country, setCountry] = useState(provider.country ?? '')
  const [error, setError] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: () => {
      const trimmedKey = apiKey.trim()
      const keyPatch = trimmedKey ? { api_key: trimmedKey } : {}
      if (personal) {
        return updateProvider(
          provider.id,
          { name: name.trim(), enabled, ...keyPatch },
          scope
        )
      }
      return updateProvider(
        provider.id,
        {
          name: name.trim(),
          base_url: provider.type === 'openai_compatible' ? baseUrl.trim() || null : undefined,
          enabled,
          is_local: isLocal,
          country: country.trim() || null,
          ...keyPatch,
        },
        scope
      )
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: aiKeys.providers(scope) })
      await queryClient.invalidateQueries({ queryKey: aiKeys.models(scope) })
      onSaved?.()
      onClose()
    },
    onError: (err: Error) => setError(err.message),
  })

  return (
    <CardContent className="space-y-3">
      <div className="space-y-1 text-sm">
        <span className="text-muted-foreground">{t('settings.providerType')}</span>
        <p className="bg-subtle text-muted-foreground rounded-md px-3 py-2 text-xs">
          {t(`settings.types.${provider.type}`)}
        </p>
      </div>
      <ProviderForm
        name={name}
        onNameChange={setName}
        baseUrl={baseUrl}
        onBaseUrlChange={setBaseUrl}
        apiKey={apiKey}
        onApiKeyChange={setApiKey}
        nameLabel={t('settings.providerName')}
        baseUrlLabel={t('settings.baseUrl')}
        apiKeyLabel={t('settings.apiKey')}
        apiKeyHelp={t('settings.apiKeyKeepHint')}
        hasStoredKey={Boolean(provider.masked_key)}
        storedKeyLabel={provider.masked_key ?? undefined}
        hideBaseUrl={personal}
        showLocationKind={!personal}
        locationKind={isLocal ? 'local' : 'cloud'}
        onLocationKindChange={(kind) => setIsLocal(kind === 'local')}
        locationLabel={t('settings.hosting')}
        localLabel={t('settings.localKind')}
        cloudLabel={t('settings.cloudKind')}
        showCountry={!personal}
        country={country}
        onCountryChange={setCountry}
        countryLabel={t('settings.country')}
        countryPlaceholder={t('settings.countryPlaceholder')}
        countryOptions={
          personal
            ? undefined
            : COUNTRIES.map((entry) => ({
                value: entry.code,
                label: `${entry.flag} ${countryDisplayName(entry.code, locale)}`,
              }))
        }
      />
      <label className="flex cursor-pointer items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => setEnabled(event.target.checked)}
        />
        {t('settings.providerEnabled')}
      </label>
      {error ? <p className="text-danger text-xs">{error}</p> : null}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={onClose}>
          {t('settings.cancel')}
        </Button>
        <Button
          size="sm"
          disabled={name.trim().length === 0 || save.isPending}
          onClick={() => save.mutate()}
        >
          {save.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Save aria-hidden />}
          {t('settings.save')}
        </Button>
      </div>
    </CardContent>
  )
}

export function ProviderFormDialog({
  provider,
  scope,
  onSaved,
  onClose,
}: {
  provider: Provider
  scope: AiScope
  onSaved?: () => void
  onClose: () => void
}) {
  useCloseFloatings()
  const { t } = useTranslation()
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <Card className="max-h-[90vh] w-full max-w-md overflow-y-auto">
        <CardHeader>
          <CardTitle className="text-base">{t('settings.editProvider')}</CardTitle>
          <CardDescription>
            {scope === 'user'
              ? t('settings.editPersonalProviderHint')
              : t('settings.editProviderHint')}
          </CardDescription>
        </CardHeader>
        <ProviderEditForm
          provider={provider}
          scope={scope}
          onSaved={onSaved}
          onClose={onClose}
        />
      </Card>
    </div>
  )
}
