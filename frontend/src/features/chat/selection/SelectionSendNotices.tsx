import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { useStudyChatContext } from '@/features/chat/useStudyChat'
import { selectionErrorKey } from './selectionErrors'

export function SelectionSendNotices() {
  const { t } = useTranslation()
  const chat = useStudyChatContext()
  const [retryingId, setRetryingId] = useState<string | null>(null)
  const [busyById, setBusyById] = useState<Record<string, 'stream' | 'capacity'>>(
    {},
  )
  const retryRecord = async (recordId: string) => {
    if (retryingId !== null) {
      return
    }
    setRetryingId(recordId)
    setBusyById((current) => {
      if (!(recordId in current)) {
        return current
      }
      const next = { ...current }
      delete next[recordId]
      return next
    })
    try {
      const outcome = await chat.retrySelectionSend(recordId)
      if (outcome?.status === 'busy') {
        setBusyById((current) => ({
          ...current,
          [recordId]: outcome.reason === 'capacity' ? 'capacity' : 'stream',
        }))
      }
    } finally {
      setRetryingId((current) => (current === recordId ? null : current))
    }
  }
  const visibleRecords = chat.pendingSelectionSends.filter(
    (record) => !record.composerAlive,
  )
  if (visibleRecords.length === 0 && chat.selectionNotices.length === 0) {
    return null
  }
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-[90] flex w-[min(92vw,26rem)] flex-col gap-2">
      {visibleRecords.map((record) => (
        <div
          key={record.id}
          role={record.status === 'sending' ? 'status' : 'alert'}
          aria-live={record.status === 'sending' ? 'polite' : 'assertive'}
          className="bg-surface border-border pointer-events-auto flex flex-col gap-2 rounded-lg border p-3 text-xs shadow-[var(--as-shadow-3)]"
        >
          {record.status === 'sending' ? (
            <p>{t('chat.selection.sendingTurn')}</p>
          ) : (
            <>
              <p>{t(selectionErrorKey(record.code))}</p>
              {record.retryAfterSeconds !== null ? (
                <p className="text-muted-foreground">
                  {t('chat.selection.retryAfter', {
                    seconds: record.retryAfterSeconds,
                  })}
                </p>
              ) : null}
              {record.requestId !== null ? (
                <details className="text-muted-foreground">
                  <summary>{t('chat.selection.errorDetails')}</summary>
                  <code className="break-all">{record.requestId}</code>
                </details>
              ) : null}
              <div className="flex flex-wrap gap-1">
                <Button
                  size="sm"
                  disabled={retryingId !== null}
                  onClick={() => void retryRecord(record.id)}
                >
                  {t('chat.selection.retrySend')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => chat.abandonSelectionSend(record.id)}
                >
                  {t('chat.selection.abandon')}
                </Button>
                <a
                  href="/chat"
                  className="focus-visible:outline-ring inline-flex items-center rounded px-2 text-xs underline focus-visible:outline-2"
                >
                  {t('chat.selection.openChat')}
                </a>
              </div>
              {busyById[record.id] !== undefined ? (
                <p role="alert" className="text-warning">
                  {busyById[record.id] === 'capacity'
                    ? t('chat.selection.busy.capacity')
                    : t('chat.selection.busy.stream')}
                </p>
              ) : null}
            </>
          )}
        </div>
      ))}
      {chat.selectionNotices.map((notice) => (
        <div
          key={notice.id}
          role="alert"
          className="bg-surface border-border pointer-events-auto flex flex-col gap-1 rounded-lg border p-3 text-xs shadow-[var(--as-shadow-3)]"
        >
          <p>{t(selectionErrorKey(notice.code))}</p>
          {notice.requestId !== null ? (
            <details className="text-muted-foreground">
              <summary>{t('chat.selection.errorDetails')}</summary>
              <code className="break-all">{notice.requestId}</code>
            </details>
          ) : null}
          <div>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => chat.dismissSelectionNotice(notice.id)}
            >
              {t('common.dismiss')}
            </Button>
          </div>
        </div>
      ))}
    </div>
  )
}
