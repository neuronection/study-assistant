import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { PersonaNotice, PersonaSwitchMode } from './usePersonaSwitcher'

type StripTone = 'neutral' | 'warning' | 'danger'

function StateStrip({
  tone,
  alert = false,
  message,
  children,
}: {
  tone: StripTone
  alert?: boolean
  message: ReactNode
  children?: ReactNode
}) {
  const toneClass =
    tone === 'danger'
      ? 'border-danger bg-danger/10 text-danger'
      : tone === 'warning'
        ? 'border-warning bg-warning/10 text-foreground'
        : 'border-border bg-secondary text-muted-foreground'
  return (
    <div
      role={alert ? 'alert' : 'status'}
      aria-live={alert ? 'assertive' : 'polite'}
      data-testid="persona-status"
      className={`flex min-w-0 flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm ${toneClass}`}
    >
      <p className="min-w-0 flex-1 break-words">
        <bdi>{message}</bdi>
      </p>
      {children}
    </div>
  )
}

function StripAction({
  onClick,
  children,
}: {
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="border-border bg-surface text-foreground hover:bg-secondary shrink-0 rounded-md border px-3 py-1.5 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-2 max-sm:min-h-11"
    >
      {children}
    </button>
  )
}

/**
 * Actionable persona status feedback only. Pending/queued switches are shown
 * by the trigger's pending identity + Pending badge (no duplicate strip);
 * blocked/error/deleted/archived states remain visible with status/alert
 * semantics, focus rings, 44 px phone targets and bidi-isolated names.
 */
export function PersonaStatusStrip({
  mode,
  archivedName,
  notice,
  blockSend,
  onSwitchToDefault,
  onRetry,
  onDismissNotice,
}: {
  mode: PersonaSwitchMode
  archivedName: string | null
  notice: PersonaNotice | null
  blockSend: boolean
  onSwitchToDefault: () => void
  onRetry: () => void
  onDismissNotice: () => void
}) {
  const { t } = useTranslation()

  if (notice !== null) {
    return (
      <StateStrip
        tone={
          notice.tone === 'danger'
            ? 'danger'
            : notice.tone === 'warning'
              ? 'warning'
              : 'neutral'
        }
        alert={notice.tone === 'danger'}
        message={notice.text}
      >
        <StripAction onClick={onDismissNotice}>
          {t('chat.personas.dismiss')}
        </StripAction>
      </StateStrip>
    )
  }

  if (mode === 'blocked-hitl') {
    return (
      <StateStrip
        tone="warning"
        alert
        message={t('chat.personas.blockedHitl')}
      />
    )
  }

  if (mode === 'forbidden') {
    return (
      <StateStrip tone="warning" alert message={t('chat.personas.forbidden')}>
        <StripAction onClick={onSwitchToDefault}>
          {t('chat.personas.switchToDefault')}
        </StripAction>
      </StateStrip>
    )
  }

  if (mode === 'unavailable') {
    return (
      <StateStrip
        tone="warning"
        alert
        message={t('chat.personas.switchUnavailable')}
      >
        <StripAction onClick={onSwitchToDefault}>
          {t('chat.personas.switchToDefault')}
        </StripAction>
      </StateStrip>
    )
  }

  if (mode === 'error') {
    return (
      <StateStrip tone="danger" alert message={t('chat.personas.error.switch')}>
        <StripAction onClick={onRetry}>{t('chat.personas.retry')}</StripAction>
      </StateStrip>
    )
  }

  if (blockSend) {
    return (
      <StateStrip
        tone="warning"
        alert
        message={t('chat.personas.blockedDeleted')}
      />
    )
  }

  if (archivedName !== null) {
    return (
      <StateStrip
        tone="neutral"
        message={t('chat.personas.archivedPinned', { name: archivedName })}
      />
    )
  }

  return null
}
