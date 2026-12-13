import { type FormEvent, type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { KeyRound, Loader2, ShieldAlert } from 'lucide-react'

import { Modal, ModalBody, ModalContent, ModalHeader, ModalTitle } from '@/components/ui/modal'
import { requestStepUp } from '@/lib/api/stepUp'
import type { StepUpChallenge } from '@/lib/stepUpChallenge'
import { registerStepUpPresenter } from '@/components/auth/stepUpController'

function actionLabel(t: TFunction, action: string): string {
  switch (action) {
    case 'role_change':
      return t('step_up.actionRoleChange')
    case 'grant_admin':
      return t('step_up.actionGrantAdmin')
    case 'reset_credential':
      return t('step_up.actionResetCredential')
    case 'force_logout':
      return t('step_up.actionForceLogout')
    case 'delete':
      return t('step_up.actionDelete')
    case 'bulk':
      return t('step_up.actionBulk')
    default:
      return action
  }
}

/**
 * Global step-up prompt (plan 89). The fetch interceptor calls the registered
 * presenter when a gated request answers `403 step_up_required`; a successful
 * password proof resolves `true` and the request is replayed once. The proof
 * is a ten-minute window bound to the sign-in family and the action, so
 * cancelling leaves the action untouched.
 */
export function StepUpProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const [challenge, setChallenge] = useState<StepUpChallenge | null>(null)
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const resolver = useRef<((ok: boolean) => void) | null>(null)

  useEffect(() => {
    registerStepUpPresenter(
      (next) =>
        new Promise<boolean>((resolve) => {
          resolver.current = resolve
          setChallenge(next)
          setPassword('')
          setError(null)
          setBusy(false)
        }),
    )
    return () => registerStepUpPresenter(null)
  }, [])

  const settle = useCallback((ok: boolean) => {
    resolver.current?.(ok)
    resolver.current = null
    setChallenge(null)
    setPassword('')
    setError(null)
    setBusy(false)
  }, [])

  if (!challenge) return <>{children}</>

  const unavailable = challenge.code === 'step_up_unavailable'

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || !password) return
    setBusy(true)
    setError(null)
    try {
      await requestStepUp(challenge.action, password)
      settle(true)
    } catch (err) {
      const status = (err as { status?: number })?.status
      if (status === 401) {
        setError(t('step_up.invalid'))
      } else if (status === 423) {
        setError(t('step_up.locked'))
      } else {
        setError(t('step_up.failed'))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {children}
      <Modal
        open
        onOpenChange={(open) => {
          if (!open) settle(false)
        }}
      >
        <ModalContent
          size="sm"
          closeLabel={t('common.close')}
          aria-describedby={undefined}
          data-testid="step-up-modal"
        >
          <ModalHeader>
            <ModalTitle>{t('step_up.title')}</ModalTitle>
          </ModalHeader>
          <ModalBody className="space-y-5">
            <div className="flex items-start gap-3">
              <div className="bg-primary/10 text-primary rounded-lg p-2">
                <ShieldAlert className="size-5" aria-hidden />
              </div>
              <div className="min-w-0">
                <p className="text-foreground text-sm font-semibold">
                  {t('step_up.heading')}
                </p>
                <p className="text-muted-foreground mt-1 text-sm">
                  {t('step_up.description')}
                </p>
                {!unavailable && challenge.action && (
                  <p className="text-muted-foreground mt-1 text-xs">
                    {actionLabel(t, challenge.action)}
                  </p>
                )}
              </div>
            </div>

            {unavailable ? (
              <>
                <p className="border-border bg-subtle text-foreground rounded-lg border px-3 py-2 text-sm">
                  {t('step_up.unavailable')}
                </p>
                <button
                  type="button"
                  onClick={() => settle(false)}
                  className="border-border text-foreground hover:bg-subtle w-full rounded-md border px-4 py-2 text-sm font-semibold"
                >
                  {t('common.close')}
                </button>
              </>
            ) : (
              <form onSubmit={submit} className="space-y-4">
                <div>
                  <label
                    htmlFor="step-up-password"
                    className="text-foreground mb-1 block text-sm font-medium"
                  >
                    {t('step_up.passwordLabel')}
                  </label>
                  <input
                    id="step-up-password"
                    type="password"
                    autoComplete="current-password"
                    autoFocus
                    value={password}
                    onChange={(event) => {
                      setPassword(event.target.value)
                      setError(null)
                    }}
                    className="border-border bg-surface text-foreground w-full rounded-md border px-3 py-2"
                    placeholder="••••••••"
                  />
                </div>

                {error && (
                  <p className="text-danger text-sm" role="alert">
                    {error}
                  </p>
                )}

                <div className="flex flex-col gap-2">
                  <button
                    type="submit"
                    disabled={busy || !password}
                    className="bg-primary text-primary-foreground hover:bg-primary/90 inline-flex w-full items-center justify-center gap-2 rounded-md px-4 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {busy ? (
                      <Loader2 className="size-4 animate-spin" aria-hidden />
                    ) : (
                      <KeyRound className="size-4" aria-hidden />
                    )}
                    {t('step_up.submit')}
                  </button>
                  <button
                    type="button"
                    onClick={() => settle(false)}
                    className="text-muted-foreground hover:text-foreground w-full px-4 py-2 text-sm"
                  >
                    {t('common.cancel')}
                  </button>
                </div>
              </form>
            )}
          </ModalBody>
        </ModalContent>
      </Modal>
    </>
  )
}
