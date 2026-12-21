import { useNavigate } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import {
  AlarmClock,
  AlertTriangle,
  CalendarClock,
  FileText,
  Inbox,
  Layers,
  MessagesSquare,
} from 'lucide-react'

import { ErrorBanner } from '@/components/ErrorBanner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { useNotifications } from '@/components/layout/NotificationBell'
import type { PlanEntry } from '@/lib/api'

/**
 * Full-page notifications view (plan 84 / plan 85). The data is the same
 * computed aggregate the bell uses, not a persisted inbox. Opening the page
 * never writes the "seen" marker: only the bell popover marks items seen, and
 * the full page must not silently clear the badge.
 */
export function NotificationsPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { data, isPending, isError, error, refetch } = useNotifications()

  const openAlert = (link: string) => {
    const url = new URL(link, window.location.origin)
    void navigate({
      to: '/settings',
      search: {
        tab: url.searchParams.get('tab') ?? undefined,
        section: url.searchParams.get('section') ?? undefined,
      },
    })
  }

  const empty =
    data !== undefined &&
    data.due_cards === 0 &&
    data.plan_today.length === 0 &&
    data.exams.length === 0 &&
    data.pending_proposals === 0 &&
    (data.pending_staged_selections ?? 0) === 0 &&
    (data.staged_imports?.length ?? 0) === 0 &&
    (data.alerts?.length ?? 0) === 0

  return (
    <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
      <div className="mb-4">
        <h1 className="text-xl font-semibold">{t('notifications.label')}</h1>
        <p className="text-muted-foreground text-sm">{t('notifications.pageHint')}</p>
      </div>

      {isPending ? (
        <div className="space-y-3" aria-busy="true" aria-live="polite">
          <p className="text-muted-foreground text-sm">{t('notifications.loading')}</p>
          <div className="bg-subtle h-16 w-full animate-pulse rounded-lg" />
          <div className="bg-subtle h-16 w-full animate-pulse rounded-lg" />
        </div>
      ) : isError ? (
        <div className="space-y-3">
          <ErrorBanner
            message={error instanceof Error ? error.message : t('notifications.loadError')}
          />
          <Button type="button" variant="outline" size="sm" onClick={() => void refetch()}>
            {t('notifications.retry')}
          </Button>
        </div>
      ) : empty ? (
        <EmptyState icon={Inbox} title={t('notifications.empty')} />
      ) : (
        <div className="space-y-5">
          {data && (data.alerts?.length ?? 0) > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <AlertTriangle className="size-3" aria-hidden /> {t('notifications.alerts')}
              </h2>
              {data.alerts.map((alert) => (
                <button
                  key={alert.id}
                  type="button"
                  onClick={() => openAlert(alert.link)}
                  className="border-border bg-surface hover:bg-subtle flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left text-sm"
                >
                  <AlertTriangle
                    className={
                      alert.severity === 'error'
                        ? 'text-danger mt-0.5 size-4 shrink-0'
                        : alert.severity === 'warning'
                          ? 'text-warning mt-0.5 size-4 shrink-0'
                          : 'text-primary mt-0.5 size-4 shrink-0'
                    }
                    aria-hidden
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">
                      {t(`notifications.kinds.${alert.kind.replaceAll('.', '_')}`, {
                        defaultValue: alert.title,
                      })}
                    </span>
                    {alert.body ? (
                      <span className="text-muted-foreground block text-xs">{alert.body}</span>
                    ) : null}
                  </span>
                </button>
              ))}
            </section>
          ) : null}

          {data && data.due_cards > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <Layers className="size-3" aria-hidden /> {t('notifications.dueNow')}
              </h2>
              <button
                type="button"
                onClick={() => void navigate({ to: '/review' })}
                className="border-border bg-surface hover:bg-subtle flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
              >
                <Layers className="text-primary size-4" aria-hidden />
                <span className="flex-1 font-medium">
                  {t('notifications.dueCards', { count: data.due_cards })}
                </span>
                {data.due_reviews.length > 0 ? (
                  <span className="text-muted-foreground truncate text-xs">
                    {data.due_reviews[0].course_title}
                  </span>
                ) : null}
              </button>
            </section>
          ) : null}

          {data && data.plan_today.length > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <AlarmClock className="size-3" aria-hidden /> {t('notifications.plan')}
              </h2>
              {data.plan_today.map((item: PlanEntry) => (
                <button
                  key={item.item_id}
                  type="button"
                  onClick={() =>
                    void navigate({
                      to: '/courses/$courseId',
                      params: { courseId: String(item.course_id) },
                      search: { tab: 'planner' },
                    })
                  }
                  className="border-border bg-surface hover:bg-subtle flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
                >
                  <span
                    className={item.overdue ? 'bg-danger size-1.5 rounded-full' : 'bg-primary size-1.5 rounded-full'}
                    aria-hidden
                  />
                  <span className={item.overdue ? 'text-danger flex-1 font-medium' : 'flex-1'}>
                    {item.title}
                  </span>
                  <span className="text-muted-foreground hidden text-xs sm:block">
                    {item.course_title}
                  </span>
                </button>
              ))}
            </section>
          ) : null}

          {data && data.pending_proposals > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <MessagesSquare className="size-3" aria-hidden /> {t('notifications.pendingProposals')}
              </h2>
              <p className="px-3 text-sm font-medium">
                {t('notifications.pendingProposalsCount', { count: data.pending_proposals })}
              </p>
              <div className="grid gap-1.5 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => void navigate({ to: '/chat' })}
                  className="border-border bg-surface hover:bg-subtle flex min-h-11 w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
                >
                  <MessagesSquare className="text-primary size-4" aria-hidden />
                  <span className="flex-1 font-medium">
                    {t('notifications.pendingTutorAction')}
                  </span>
                </button>
                <button
                  type="button"
                  data-testid="notifications-client-proposals-link"
                  onClick={() => void navigate({ to: '/proposals' })}
                  className="border-border bg-surface hover:bg-subtle flex min-h-11 w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
                >
                  <FileText className="text-primary size-4" aria-hidden />
                  <span className="flex-1 font-medium">
                    {t('notifications.pendingClientAction')}
                  </span>
                </button>
              </div>
            </section>
          ) : null}

          {data && (data.pending_staged_selections ?? 0) > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <FileText className="size-3" aria-hidden />{' '}
                {t('notifications.stagedSelections')}
              </h2>
              <p className="px-3 text-sm font-medium">
                {t('notifications.stagedSelectionsCount', {
                  count: data.pending_staged_selections,
                })}
              </p>
              <button
                type="button"
                data-testid="notifications-staged-selections-link"
                onClick={() => void navigate({ to: '/selections' })}
                className="border-border bg-surface hover:bg-subtle flex min-h-11 w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
              >
                <FileText className="text-primary size-4" aria-hidden />
                <span className="flex-1 font-medium">
                  {t('notifications.openStagedSelections')}
                </span>
              </button>
            </section>
          ) : null}

          {data && (data.staged_imports?.length ?? 0) > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <Inbox className="size-3" aria-hidden /> {t('notifications.stagedImports')}
              </h2>
              {data.staged_imports.map((entry) => (
                <button
                  key={entry.filename}
                  type="button"
                  onClick={() => void navigate({ to: '/courses' })}
                  className="border-border bg-surface hover:bg-subtle flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm"
                >
                  <Inbox className={entry.ok ? 'text-primary size-4' : 'text-danger size-4'} aria-hidden />
                  <span className="flex-1 truncate">{entry.filename}</span>
                  <span className="text-muted-foreground text-xs">
                    {entry.ok
                      ? t('notifications.stagedImportReady', { count: entry.question_count })
                      : t('notifications.stagedImportInvalid')}
                  </span>
                </button>
              ))}
            </section>
          ) : null}

          {data && data.exams.length > 0 ? (
            <section className="space-y-1.5">
              <h2 className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-semibold">
                <CalendarClock className="size-3" aria-hidden /> {t('notifications.exams')}
              </h2>
              <div className="flex flex-wrap gap-1.5">
                {data.exams.map((exam) => (
                  <Badge
                    key={exam.course_id}
                    variant={exam.days_left <= 7 ? 'danger' : 'secondary'}
                    className="max-w-48 gap-1 truncate"
                  >
                    <CalendarClock className="size-3 shrink-0" aria-hidden />
                    <span className="truncate">{exam.course_title}</span>
                    <span className="tabular-nums">
                      {t('notifications.daysLeft', { days: exam.days_left })}
                    </span>
                  </Badge>
                ))}
              </div>
            </section>
          ) : null}
        </div>
      )}
    </div>
  )
}
