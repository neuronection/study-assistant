import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ErrorBanner } from '@/components/ErrorBanner'
import {
  AccountSessionList,
  type AccountSessionRow,
} from '@/components/ui/account-session-list'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  ApiError,
  apiDetailMessage,
  changeMyPassword,
  deleteMyAccount,
  listMySessions,
  revokeMySession,
  revokeOtherSessions,
} from '@/lib/api'
import { UNAUTHENTICATED_EVENT } from '@/lib/api/client'
import { clearPreScopeFirstEventKeys } from '@/lib/activation-events'
import { purgeLastSessionScope } from '@/lib/audio-offline'
import { setCurrentUser } from '@/lib/auth-session'
import { formatDateTime } from '@/lib/format'
import { clearSessionQueryCache } from '@/lib/query-client'
import { useConfirm } from '@/lib/use-confirm'

const MIN_PASSWORD_LENGTH = 10
const MISSING_SESSION_VALUE = '—'

function sessionDetailText(value: string | null | undefined, maxLength = 160): string {
  if (!value) return MISSING_SESSION_VALUE
  const cleaned = value
    .replace(/\p{Cc}+/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!cleaned) return MISSING_SESSION_VALUE
  return cleaned.length > maxLength
    ? `${cleaned.slice(0, maxLength - 1)}…`
    : cleaned
}

function sessionDateTime(value: string | null | undefined): string {
  if (!value) return MISSING_SESSION_VALUE
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return MISSING_SESSION_VALUE
  return formatDateTime(parsed)
}

function sessionIsExpired(value: string | null | undefined, now: number): boolean {
  if (!value) return false
  const expires = Date.parse(value)
  return Number.isFinite(expires) && expires <= now
}

function errorText(
  err: unknown,
  wrongPassword: string,
  generic: string,
): string {
  if (err instanceof ApiError && err.status === 403) return wrongPassword
  const detail = err instanceof ApiError ? apiDetailMessage(err.detail) : null
  return detail ?? generic
}

/** Account self-service (identity-auth §12, `/api/v1/me`): the caller's
 * sessions with revocation, password change and account deletion. */
export function AccountCard() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [confirm, confirmElement] = useConfirm()
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [revokingId, setRevokingId] = useState<string | null>(null)
  const [revokingOthers, setRevokingOthers] = useState(false)
  const [retryingSessions, setRetryingSessions] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [deletePassword, setDeletePassword] = useState('')
  const sessionsHeadingRef = useRef<HTMLHeadingElement>(null)

  const sessions = useQuery({
    queryKey: ['my-sessions'],
    queryFn: listMySessions,
  })

  const now = Date.now()
  const hasActiveOtherSessions = (sessions.data ?? []).some(
    (session) =>
      !session.current &&
      !session.revoked_at &&
      !sessionIsExpired(session.expires_at, now),
  )
  const revokeOthersHintId = 'account-revoke-others-hint'

  const sessionRows: AccountSessionRow[] = (sessions.data ?? []).map((session) => ({
    id: session.id,
    current: session.current,
    label: sessionDetailText(session.client_label),
    details: [
      session.created_at
        ? t('settings.account.sessionCreated', {
            when: sessionDateTime(session.created_at),
          })
        : MISSING_SESSION_VALUE,
      t('settings.account.sessionLastSeen', {
        when: sessionDateTime(session.last_seen_at),
      }),
      t('settings.account.sessionIp', {
        address: sessionDetailText(session.ip, 64),
      }),
      t('settings.account.sessionDevice', {
        device: sessionDetailText(session.user_agent),
      }),
      t('settings.account.sessionExpires', {
        when: sessionDateTime(session.expires_at),
      }),
    ],
    revoked: Boolean(session.revoked_at),
  }))

  const dropToLogin = () => {
    queryClient.clear()
    clearSessionQueryCache()
    void purgeLastSessionScope()
    clearPreScopeFirstEventKeys()
    setCurrentUser(null)
    window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
  }

  const revoke = async (id: string) => {
    const session = (sessions.data ?? []).find((item) => item.id === id)
    if (!session) return
    const ok = await confirm({
      title: t('settings.account.revokeConfirmTitle'),
      description: session.current
        ? t('settings.account.revokeCurrentBody')
        : t('settings.account.revokeConfirmBody'),
      confirmLabel: t('settings.account.revoke'),
      cancelLabel: t('common.cancel'),
    })
    if (!ok) return
    setRevokingId(session.id)
    try {
      await revokeMySession(session.id)
      setError(null)
      setMessage(t('settings.account.revoked'))
      if (session.current) {
        dropToLogin()
        return
      }
      await sessions.refetch()
      sessionsHeadingRef.current?.focus()
    } catch (err) {
      setError(
        errorText(
          err,
          t('settings.account.errorWrongPassword'),
          t('settings.account.errorGeneric'),
        ),
      )
    } finally {
      setRevokingId(null)
    }
  }

  const retrySessions = async () => {
    if (retryingSessions || sessions.isFetching) return
    setRetryingSessions(true)
    try {
      await sessions.refetch()
    } finally {
      setRetryingSessions(false)
    }
  }

  const showSessionsError =
    Boolean(sessions.error) || (retryingSessions && sessions.data === undefined)
  const sessionsBusy = retryingSessions || sessions.isFetching

  const revokeOthers = async () => {
    if (!hasActiveOtherSessions) return
    const ok = await confirm({
      title: t('settings.account.revokeOthersConfirmTitle'),
      description: t('settings.account.revokeOthersConfirmBody'),
      confirmLabel: t('settings.account.revokeOthers'),
      cancelLabel: t('common.cancel'),
    })
    if (!ok) return
    setRevokingOthers(true)
    try {
      const result = await revokeOtherSessions()
      const revoked = typeof result?.revoked === 'number' ? result.revoked : 0
      setError(null)
      setMessage(
        revoked > 0
          ? t('settings.account.revokedOthers')
          : t('settings.account.revokedOthersNone'),
      )
      await sessions.refetch()
      sessionsHeadingRef.current?.focus()
    } catch {
      setMessage(null)
      setError(t('settings.account.revokeOthersError'))
      sessionsHeadingRef.current?.focus()
    } finally {
      setRevokingOthers(false)
    }
  }

  const changePassword = async (event: FormEvent) => {
    event.preventDefault()
    if (newPassword.length < MIN_PASSWORD_LENGTH) return
    try {
      const user = await changeMyPassword(currentPassword, newPassword)
      setCurrentUser(user)
      setError(null)
      setMessage(t('settings.account.passwordChanged'))
      setCurrentPassword('')
      setNewPassword('')
      await sessions.refetch()
    } catch (err) {
      setError(
        errorText(
          err,
          t('settings.account.errorWrongPassword'),
          t('settings.account.errorGeneric'),
        ),
      )
    }
  }

  const deleteAccount = async (event: FormEvent) => {
    event.preventDefault()
    try {
      await deleteMyAccount(deletePassword)
      setError(null)
      dropToLogin()
    } catch (err) {
      setError(
        errorText(
          err,
          t('settings.account.errorWrongPassword'),
          t('settings.account.errorGeneric'),
        ),
      )
    }
  }

  return (
    <Card data-testid="account-card">
      <CardHeader>
        <CardTitle className="text-sm">{t('settings.account.title')}</CardTitle>
        <CardDescription>{t('settings.account.description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <ErrorBanner message={error} />
        {message ? (
          <p role="status" className="text-muted-foreground text-xs">
            {message}
          </p>
        ) : null}

        <section aria-label={t('settings.account.sessionsTitle')} className="space-y-2">
          <div>
            <h3
              ref={sessionsHeadingRef}
              tabIndex={-1}
              className="text-sm font-medium"
            >
              {t('settings.account.sessionsTitle')}
            </h3>
            <p className="text-muted-foreground text-xs">
              {t('settings.account.sessionsDescription')}
            </p>
          </div>
          {showSessionsError ? (
            <div
              role="alert"
              className="border-danger/40 bg-danger/10 flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs"
            >
              <span className="text-danger">{t('settings.account.errorGeneric')}</span>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={sessionsBusy}
                aria-busy={sessionsBusy || undefined}
                onClick={() => void retrySessions()}
              >
                {sessionsBusy
                  ? t('settings.account.sessionsLoading')
                  : t('settings.account.sessionsRetry')}
              </Button>
            </div>
          ) : sessions.isLoading ? (
            <p className="text-muted-foreground text-xs">
              {t('settings.account.sessionsLoading')}
            </p>
          ) : (
            <AccountSessionList
              rows={sessionRows}
              onRevoke={revoke}
              busyId={revokingId ?? undefined}
              labels={{
                current: t('settings.account.sessionCurrent'),
                revoke: t('settings.account.revoke'),
                revoking: t('settings.account.revoking'),
                revoked: t('settings.account.sessionRevoked'),
                empty: t('settings.account.sessionsEmpty'),
              }}
              headerAction={
                <>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={revokingOthers || !hasActiveOtherSessions}
                    aria-busy={revokingOthers || undefined}
                    aria-describedby={
                      hasActiveOtherSessions ? undefined : revokeOthersHintId
                    }
                    onClick={() => void revokeOthers()}
                  >
                    {revokingOthers
                      ? t('settings.account.revokingOthers')
                      : t('settings.account.revokeOthers')}
                  </Button>
                  {!hasActiveOtherSessions ? (
                    <span
                      id={revokeOthersHintId}
                      className="text-muted-foreground text-xs"
                    >
                      {t('settings.account.revokeOthersUnavailable')}
                    </span>
                  ) : null}
                </>
              }
            />
          )}
        </section>

        <section aria-label={t('settings.account.passwordTitle')} className="space-y-2">
          <div>
            <h3 className="text-sm font-medium">{t('settings.account.passwordTitle')}</h3>
            <p className="text-muted-foreground text-xs">
              {t('settings.account.passwordDescription')}
            </p>
          </div>
          <form
            className="max-w-sm space-y-2"
            onSubmit={(event) => void changePassword(event)}
          >
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">
                {t('settings.account.currentPassword')}
              </span>
              <input
                className="bg-app border-border w-full rounded-md border px-3 py-2"
                type="password"
                autoComplete="current-password"
                required
                value={currentPassword}
                onChange={(event) => setCurrentPassword(event.target.value)}
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">
                {t('settings.account.newPassword')}
              </span>
              <input
                className="bg-app border-border w-full rounded-md border px-3 py-2"
                type="password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSWORD_LENGTH}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
              />
            </label>
            <p className="text-muted-foreground text-xs">
              {t('settings.account.newPasswordHint', {
                minLength: MIN_PASSWORD_LENGTH,
              })}
            </p>
            <Button
              type="submit"
              size="sm"
              disabled={newPassword.length < MIN_PASSWORD_LENGTH}
            >
              {t('settings.account.changePassword')}
            </Button>
          </form>
        </section>

        <section aria-label={t('settings.account.deleteTitle')} className="space-y-2">
          <div>
            <h3 className="text-danger text-sm font-medium">
              {t('settings.account.deleteTitle')}
            </h3>
            <p className="text-muted-foreground text-xs">
              {t('settings.account.deleteDescription')}
            </p>
          </div>
          <form
            className="max-w-sm space-y-2"
            onSubmit={(event) => void deleteAccount(event)}
          >
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">
                {t('settings.account.deletePasswordLabel')}
              </span>
              <input
                className="bg-app border-border w-full rounded-md border px-3 py-2"
                type="password"
                autoComplete="current-password"
                required
                value={deletePassword}
                onChange={(event) => setDeletePassword(event.target.value)}
              />
            </label>
            <Button
              type="submit"
              size="sm"
              variant="destructive"
              disabled={deletePassword.length === 0}
            >
              {t('settings.account.deleteAccount')}
            </Button>
          </form>
        </section>
      </CardContent>
      {confirmElement}
    </Card>
  )
}
