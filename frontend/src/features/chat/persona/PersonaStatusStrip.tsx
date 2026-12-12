import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { PersonaNotice, PersonaSwitchMode } from './usePersonaSwitcher'

function StripShell({
  tone,
  children,
}: {
  tone: 'info' | 'warning' | 'danger'
  children: ReactNode
}) {
  const toneClass =
    tone === 'danger'
      ? 'border-danger/40 bg-danger/10 text-danger'
      : tone === 'warning'
        ? 'border-warning/40 bg-warning/10 text-warning'
        : 'border-border bg-subtle text-muted-foreground'
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="persona-status"
      className={`flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2 py-1.5 text-xs ${toneClass}`}
    >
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
      className="font-medium underline decoration-current/40 underline-offset-2 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2"
    >
      {children}
    </button>
  )
}

export function PersonaStatusStrip({
  mode,
  pendingName,
  queuedName,
  notice,
  archivedName,
  blockSend,
  onUndo,
  onStopAndSwitch,
  onSwitchToDefault,
  onRetry,
  onDismissNotice,
}: {
  mode: PersonaSwitchMode
  pendingName: string | null
  queuedName: string | null
  notice: PersonaNotice | null
  archivedName: string | null
  blockSend: boolean
  onUndo: () => void
  onStopAndSwitch: () => void
  onSwitchToDefault: () => void
  onRetry: () => void
  onDismissNotice: () => void
}) {
  const { t } = useTranslation()

  if (notice !== null) {
    return (
      <StripShell tone={notice.tone}>
        <span className="min-w-0 break-words">{notice.text}</span>
        <StripAction onClick={onDismissNotice}>{t('chat.personas.dismiss')}</StripAction>
      </StripShell>
    )
  }

  if (mode === 'pending' && pendingName !== null) {
    return (
      <StripShell tone="info">
        <span className="min-w-0 break-words">
          {t('chat.personas.pending', { name: pendingName })}
        </span>
        <StripAction onClick={onUndo}>{t('chat.personas.undo')}</StripAction>
      </StripShell>
    )
  }

  if (mode === 'queued' && queuedName !== null) {
    return (
      <StripShell tone="info">
        <span className="min-w-0 break-words">
          {t('chat.personas.queued', { name: queuedName })}
        </span>
        <StripAction onClick={onStopAndSwitch}>{t('chat.personas.stopAndSwitch')}</StripAction>
      </StripShell>
    )
  }

  if (mode === 'blocked-hitl') {
    return (
      <StripShell tone="warning">
        <span className="min-w-0 break-words">{t('chat.personas.blockedHitl')}</span>
      </StripShell>
    )
  }

  if (mode === 'forbidden') {
    return (
      <StripShell tone="danger">
        <span className="min-w-0 break-words">{t('chat.personas.forbidden')}</span>
        <StripAction onClick={onSwitchToDefault}>{t('chat.personas.switchToDefault')}</StripAction>
      </StripShell>
    )
  }

  if (mode === 'unavailable') {
    return (
      <StripShell tone="warning">
        <span className="min-w-0 break-words">{t('chat.personas.switchUnavailable')}</span>
        <StripAction onClick={onSwitchToDefault}>{t('chat.personas.switchToDefault')}</StripAction>
      </StripShell>
    )
  }

  if (mode === 'error') {
    return (
      <StripShell tone="danger">
        <span className="min-w-0 break-words">{t('chat.personas.error.switch')}</span>
        <StripAction onClick={onRetry}>{t('chat.personas.retry')}</StripAction>
      </StripShell>
    )
  }

  if (blockSend) {
    return (
      <StripShell tone="warning">
        <span className="min-w-0 break-words">{t('chat.personas.blockedDeleted')}</span>
      </StripShell>
    )
  }

  if (archivedName !== null) {
    return (
      <StripShell tone="info">
        <span className="min-w-0 break-words">
          {t('chat.personas.archivedPinned', { name: archivedName })}
        </span>
      </StripShell>
    )
  }

  return null
}
