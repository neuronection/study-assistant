import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'

import { recordFirstActivation } from '@/lib/activation-events'
import {
  BookOpen,
  Bot,
  Check,
  FolderCog,
  FolderUp,
  PartyPopper,
  Sparkles,
  type LucideIcon,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Wizard, type WizardStep } from '@neuronection/assistant-ui'
import { LanguagePicker } from '@/components/LanguagePicker'
import { getOnboardingState } from '@/lib/api'
import { getCurrentUser } from '@/lib/auth-session'
import { useIdentityMode } from '@/lib/use-identity-mode'
import { useOverlayStore } from '@/lib/ui-overlays'

import { CourseStep, type WizardCourse } from './steps/CourseStep'
import { DefaultsStep } from './steps/DefaultsStep'
import { DoneStep } from './steps/DoneStep'
import { FilesStep } from './steps/FilesStep'
import { ModelsStep } from './steps/ModelsStep'
import { ProviderStep } from './steps/ProviderStep'
import { WorkingDirStep } from './steps/WorkingDirStep'
import { useWizardStore } from './wizardStore'
import { storageKeys } from '@/lib/constants'

const DONE_KEY = storageKeys.onboardingDone

const STEPS: { key: string; icon: LucideIcon }[] = [
  { key: 'welcome', icon: Sparkles },
  { key: 'workingDir', icon: FolderCog },
  { key: 'provider', icon: Bot },
  { key: 'models', icon: Check },
  { key: 'defaults', icon: Check },
  { key: 'course', icon: BookOpen },
  { key: 'files', icon: FolderUp },
  { key: 'done', icon: PartyPopper },
]

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(DONE_KEY) === '1'
  } catch {
    return false
  }
}

function markDismissed(): void {
  try {
    window.localStorage.setItem(DONE_KEY, '1')
  } catch {
    // persistence is best-effort; the in-memory dismissal still applies
  }
}

export function OnboardingWizard() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const open = useWizardStore((state) => state.open)
  const closeWizard = useWizardStore((state) => state.closeWizard)
  const closeFloatings = useOverlayStore((state) => state.closeFloatings)
  const { isDesktop, isPending: identityPending } = useIdentityMode()
  const isAdmin = getCurrentUser()?.is_admin ?? false
  const [dismissed, setDismissed] = useState(readDismissed)
  const [course, setCourse] = useState<WizardCourse | null>(null)
  const state = useQuery({
    queryKey: ['onboarding-state'],
    queryFn: getOnboardingState,
    staleTime: Infinity,
    retry: false,
  })

  const fresh = state.data ? !state.data.has_provider && !state.data.has_course : false
  const visible = open || (fresh && !dismissed)

  useEffect(() => {
    if (visible) {
      closeFloatings()
    }
  }, [visible, closeFloatings])

  const finish = (target: 'home' | 'course') => {
    recordFirstActivation('onboarding_step', { step: 'complete', surface: target })
    markDismissed()
    setDismissed(true)
    closeWizard()
    void queryClient.invalidateQueries({ queryKey: ['onboarding-state'] })
    if (target === 'course' && course !== null) {
      void navigate({ to: '/courses/$courseId', params: { courseId: String(course.id) } })
    }
  }

  if (!visible || identityPending) {
    return null
  }

  // Provider/model/default setup is instance-admin config (plan 88a §4.2a).
  // A non-admin sees the "ask your administrator" state instead of a dead
  // end; the first user/admin still runs the full setup.
  const adminOnlySteps = new Set(['provider', 'models', 'defaults'])
  const visibleSteps = STEPS.filter(
    (step) =>
      (step.key !== 'workingDir' || isDesktop) &&
      (isAdmin || !adminOnlySteps.has(step.key))
  )
  const steps: WizardStep[] = visibleSteps.map((step) => ({
    id: step.key,
    icon: step.icon,
    subtitle: t(`onboarding.steps.${step.key}`),
    title: t(`onboarding.${step.key}Title`),
  }))

  return (
    <Wizard
      open={visible}
      onOpenChange={(next) => {
        if (!next) {
          finish('home')
        }
      }}
      title={t('onboarding.title')}
      steps={steps}
      backLabel={t('onboarding.back')}
      skipLabel={t('onboarding.skip')}
      nextLabel={t('onboarding.next')}
      getStartedLabel={t('onboarding.getStarted')}
      closeLabel={t('onboarding.skipAll')}
      renderStep={(ctx) => {
        if (ctx.id === 'welcome') {
          return (
            <div className="space-y-3">
              <p className="text-muted-foreground text-sm">
                {t(isDesktop ? 'onboarding.welcomeBody' : 'onboarding.welcomeBodyServer')}
              </p>
              {!isAdmin ? (
                <div
                  role="status"
                  className="border-border bg-subtle rounded-md border px-3 py-2 text-sm"
                >
                  <p className="font-medium">{t('onboarding.adminRequiredTitle')}</p>
                  <p className="text-muted-foreground">{t('onboarding.adminRequired')}</p>
                </div>
              ) : null}
              <LanguagePicker className="max-w-xs" />
              <ul className="space-y-2">
                {[
                  ...(isDesktop
                    ? [{ icon: FolderCog, label: t('onboarding.welcomeDir') }]
                    : []),
                  ...(isAdmin
                    ? [{ icon: Bot, label: t('onboarding.welcomeAi') }]
                    : []),
                  { icon: BookOpen, label: t('onboarding.welcomeCourse') },
                  { icon: FolderUp, label: t('onboarding.welcomeFiles') },
                ].map((item) => (
                  <li key={item.label} className="border-border flex items-center gap-3 rounded-md border px-3 py-2 text-sm">
                    <item.icon className="text-primary size-4 shrink-0" aria-hidden />
                    {item.label}
                  </li>
                ))}
              </ul>
            </div>
          )
        }
        if (ctx.id === 'workingDir') {
          return <WorkingDirStep />
        }
        if (ctx.id === 'provider') {
          return (
            <ProviderStep hasProvider={state.data?.has_provider === true} onDone={ctx.next} />
          )
        }
        if (ctx.id === 'models') {
          return <ModelsStep />
        }
        if (ctx.id === 'defaults') {
          return <DefaultsStep />
        }
        if (ctx.id === 'course') {
          return <CourseStep course={course} onCourse={setCourse} />
        }
        if (ctx.id === 'files') {
          return <FilesStep course={course} />
        }
        return <DoneStep course={course} onFinish={finish} />
      }}
    />
  )
}
