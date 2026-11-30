import { findLanguage } from '@neuronection/assistant-ui/languages'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { LanguagePicker } from '@/components/LanguagePicker'
import { CheckIndicator } from '@/components/ui/CheckIndicator'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { getProfilePreferences } from '@/lib/api'
import { useReviewNudgeSetting } from '@/lib/review-nudges'
import { useInterfacePrefsStore, type InterfacePrefKey } from '@/lib/interface-prefs'
import { AccountCard } from './AccountCard'
import { SecureConnectionCard } from './SecureConnectionCard'
import { FsrsSettingsCard } from './FsrsSettingsCard'
import { VoiceAudioCard } from './VoiceAudioCard'
import { UsageInsightsCard } from './UsageInsightsCard'
import { DailyBriefCard } from './DailyBriefCard'

const INTERFACE_TOGGLES: { key: InterfacePrefKey; labelKey: string }[] = [
  { key: 'homeContinue', labelKey: 'settings.interfaceHomeContinue' },
  { key: 'paletteRecent', labelKey: 'settings.interfacePaletteRecent' },
  { key: 'courseJumpBackIn', labelKey: 'settings.interfaceCourseJumpBackIn' },
  { key: 'courseCardMeta', labelKey: 'settings.interfaceCourseCardMeta' },
  { key: 'autoSpeak', labelKey: 'settings.interfaceAutoSpeak' },
]

export function GeneralTab() {
  const { t } = useTranslation()
  const { enabled, permission, setEnabled } = useReviewNudgeSetting()
  const { prefs, setPref } = useInterfacePrefsStore()
  const profilePreferences = useQuery({
    queryKey: ['profile-preferences'],
    queryFn: getProfilePreferences,
  })
  const contentLanguage = profilePreferences.data?.ai_language ?? 'auto'
  const contentLanguageLabel =
    contentLanguage === 'auto'
      ? t('settings.languageAuto')
      : (findLanguage(contentLanguage)?.nativeName ?? contentLanguage)

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t('settings.generalTitle')}</CardTitle>
          <CardDescription>{t('settings.generalDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="max-w-sm space-y-2">
          <LanguagePicker />
          <p className="text-muted-foreground text-[11px]">{t('settings.languageHint')}</p>
          <a
            className="text-primary block text-xs underline-offset-2 hover:underline"
            href="/settings?tab=tools&section=language"
          >
            {t('settings.contentLanguageSummary', { language: contentLanguageLabel })}
          </a>
        </CardContent>
      </Card>
      <FsrsSettingsCard />
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t('settings.remindersTitle')}</CardTitle>
          <CardDescription>{t('settings.remindersDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="max-w-sm space-y-2">
          {permission === 'unsupported' ? (
            <p className="text-muted-foreground text-xs">{t('settings.remindersUnsupported')}</p>
          ) : (
            <div className="flex items-center gap-2">
              <CheckIndicator
                checked={enabled}
                label={t('settings.remindersToggle')}
                onToggle={() => setEnabled(!enabled)}
              />
              <span className="text-foreground text-xs">{t('settings.remindersToggle')}</span>
            </div>
          )}
          <p className="text-muted-foreground text-[11px]">
            {permission === 'denied'
              ? t('settings.remindersDenied')
              : t('settings.remindersHint')}
          </p>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t('settings.interfaceTitle')}</CardTitle>
          <CardDescription>{t('settings.interfaceDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="max-w-sm space-y-2">
          {INTERFACE_TOGGLES.map(({ key, labelKey }) => (
            <div key={key} className="flex items-center gap-2">
              <CheckIndicator
                checked={prefs[key]}
                label={t(labelKey)}
                onToggle={() => setPref(key, !prefs[key])}
              />
              <span className="text-foreground text-xs">{t(labelKey)}</span>
            </div>
          ))}
        </CardContent>
      </Card>
      <DailyBriefCard />
      <UsageInsightsCard />
      <VoiceAudioCard />
      <SecureConnectionCard />
      <AccountCard />
    </div>
  )
}
