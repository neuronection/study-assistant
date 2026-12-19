import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { aiKeys, listProviders } from '@/lib/api'
import { ProviderSetupConnect } from '@/features/settings/provider-setup/ProviderSetupConnect'

export function ProviderStep({
  hasProvider,
  hasSystemAi,
  onDone,
}: {
  hasProvider: boolean
  hasSystemAi: boolean
  onDone: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const providers = useQuery({
    queryKey: aiKeys.providers('user'),
    queryFn: () => listProviders('user'),
  })
  const configured = (providers.data ?? [])
    .map((provider) => provider.preset_key)
    .filter((key): key is string => Boolean(key))

  const handleConnected = () => {
    void queryClient.invalidateQueries({ queryKey: ['onboarding-state'] })
    onDone()
  }

  return (
    <div className="space-y-3">
      <p className="text-muted-foreground text-sm">{t('onboarding.providerHint')}</p>
      {hasSystemAi ? (
        <p className="border-border bg-subtle rounded-md border px-3 py-2 text-xs">
          {t('onboarding.systemAiAvailable')}
        </p>
      ) : null}
      {hasProvider ? (
        <p className="border-border bg-subtle rounded-md border px-3 py-2 text-xs">
          {t('onboarding.providerAlready')}
        </p>
      ) : null}
      <ProviderSetupConnect
        scope="user"
        showName={false}
        showHosting={false}
        showCountry={false}
        showSteps={false}
        bindDefaults
        configured={configured}
        onConnected={handleConnected}
      />
    </div>
  )
}
