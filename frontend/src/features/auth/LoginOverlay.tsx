import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { AuthShell } from '@neuronection/assistant-ui/auth-shell'
import { localeOptions, StudyMark } from '@neuronection/assistant-ui'

import { LoginForm } from '@/components/ui/login-form'
import { RegisterForm } from '@/components/ui/register-form'
import { NEURONECTION_URL } from '@/config/funding'
import { setLocale } from '@/lib/i18n'
import { UI_LOCALE_CODES } from '@/lib/locales'
import { apiFetch } from '@/lib/api/client'
import { clearSessionQueryCache } from '@/lib/query-client'
import { useIdentityMode } from '@/lib/use-identity-mode'
import packageJson from '../../../package.json'

type Mode = 'login' | 'register'

export function LoginOverlay({ onSignedIn }: { onSignedIn: () => void }) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const { registrationOpen } = useIdentityMode()
  const [mode, setMode] = useState<Mode>('login')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const canRegister = registrationOpen === true

  useEffect(() => {
    if (!canRegister && mode === 'register') {
      // The instance closed anonymous signup while the form was open (or
      // the caller deep-linked); never leave a dead register form mounted.
      setMode('login')
      setError(null)
    }
  }, [canRegister, mode])

  async function submit(path: Mode, email: string, password: string) {
    setBusy(true)
    setError(null)
    try {
      const response = await apiFetch(`/api/v1/auth/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
      if (response.ok) {
        queryClient.clear()
        clearSessionQueryCache()
        onSignedIn()
        return
      }
      let detail = t('auth.genericError')
      try {
        const body: unknown = await response.json()
        const candidate = (body as { detail?: unknown } | null)?.detail
        if (typeof candidate === 'string' && candidate.length > 0) {
          detail = candidate
        }
      } catch {
        // keep the generic message
      }
      setError(detail)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthShell
      logo={<StudyMark size={28} />}
      appName="Study Assistant"
      tagline={t('auth.signInTitle')}
      homeHref={NEURONECTION_URL}
      homeLabel={t('auth.mainSite')}
      language={i18n.resolvedLanguage ?? 'en'}
      onLanguageChange={(next) => void setLocale(next)}
      languages={localeOptions([...UI_LOCALE_CODES]).map(({ value, label, description, ariaLabel }) => ({
        id: value,
        label,
        description,
        ariaLabel,
      }))}
      version={packageJson.version}
      footerNote={t('auth.footerNote')}
      copyright="© 2026 Neuronection"
    >
      <div className="bg-surface border-border w-full space-y-4 rounded-lg border p-6 shadow-lg">
        <h1 className="text-lg font-semibold text-center">
          {mode === 'login' ? t('auth.signInTitle') : t('auth.registerTitle')}
        </h1>
        {mode === 'login' ? (
          <LoginForm
            loading={busy}
            error={error}
            labels={{
              submit: t('auth.signIn'),
              register: t('auth.switchToRegister'),
            }}
            fields={{
              email: { label: t('auth.emailLabel') },
              password: { label: t('auth.passwordLabel') },
            }}
            onSubmit={(email, password) => submit('login', email, password)}
            onRegister={
              canRegister
                ? () => {
                    setMode('register')
                    setError(null)
                  }
                : undefined
            }
          />
        ) : (
          <RegisterForm
            loading={busy}
            error={error}
            labels={{
              submit: t('auth.register'),
              passwordHint: t('auth.passwordHint'),
              mismatch: t('auth.passwordMismatch'),
              login: t('auth.switchToLogin'),
            }}
            fields={{
              email: { label: t('auth.emailLabel') },
              password: { label: t('auth.passwordLabel') },
              confirmPassword: { label: t('auth.confirmPasswordLabel') },
            }}
            onSubmit={(email, password) => submit('register', email, password)}
            onLogin={() => {
              setMode('login')
              setError(null)
            }}
          />
        )}
      </div>
    </AuthShell>
  )
}
