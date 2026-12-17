'use client'

import type { Alert, AlertAction, AlertHistoryItem, Severity, SilenceMinutes } from './api'
import {
  AlertDialog,
  AlertDialogBody,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { cn } from '@langgenius/dify-ui/cn'
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@langgenius/dify-ui/menu'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import Link from '@/next/link'
import {
  actOnAlert,
  alertHistoryQueryOptions,
  opsKeys,
  SILENCE_CHOICES,
  stopRun,
  subjectHref,
} from './api'
import { useOpsLabels } from './labels'
import { LoadFailed, Panel } from './panels'

/**
 * [staffos] "Needs attention": what holds right now, what somebody silenced, and the last week.
 *
 * The list is the rules' (`api/staffos/ops/alerts.py`); the state on each row -- since when,
 * taken by whom, silenced until when -- is the alert store's, written by the beat task every two
 * minutes. An alert the page raises before the task has seen it has no state yet and simply
 * shows without one.
 *
 * Acting on an alert sends its fingerprint, not an id: the row may not exist yet. A 409 means the
 * condition cleared between the last poll and the click, which is good news, so it is said as such.
 */

const STRIPE: Record<Severity, string> = {
  critical: 'bg-text-destructive',
  warning: 'bg-text-warning',
  info: 'bg-text-accent',
}

type View = 'current' | 'silenced' | 'history'

const alertHref = (alert: Pick<Alert, 'kind' | 'subject'>): string | null => {
  if (alert.kind === 'budget_stopped') return '/managed-agents/sessions'
  if (!alert.subject) return null
  return subjectHref(alert.subject, alert.kind === 'latency_regression' ? 'overview' : 'logs')
}

const isCleared = (error: unknown) => error instanceof Response && error.status === 409

export function AlertsPanel({
  alerts,
  silenced,
  generatedAt,
  failed,
}: {
  alerts?: Alert[]
  silenced?: Alert[]
  /** When the server evaluated the list; what "for 12 min" counts from. */
  generatedAt?: number
  failed: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const [view, setView] = useState<View>('current')
  const history = useQuery({ ...alertHistoryQueryOptions(), enabled: view === 'history' })

  return (
    <Panel
      title={t(($) => $['staffos.ops.alerts.title'], { ns: 'common' })}
      hint={
        alerts?.length
          ? t(($) => $['staffos.ops.alerts.count'], { ns: 'common', count: alerts.length })
          : undefined
      }
    >
      <SegmentedControl<View> value={view} onValueChange={(value) => setView(value)}>
        <SegmentedControlItem<View> value="current">
          {t(($) => $['staffos.ops.alerts.tab.current'], { ns: 'common' })}
        </SegmentedControlItem>
        <SegmentedControlItem<View> value="silenced">
          {t(($) => $['staffos.ops.alerts.tab.silenced'], {
            ns: 'common',
            count: silenced?.length ?? 0,
          })}
        </SegmentedControlItem>
        <SegmentedControlItem<View> value="history">
          {t(($) => $['staffos.ops.alerts.tab.history'], { ns: 'common' })}
        </SegmentedControlItem>
      </SegmentedControl>
      {failed && !alerts ? <LoadFailed /> : null}
      {view === 'current' ? (
        <AlertList
          alerts={alerts}
          now={generatedAt ?? 0}
          empty={t(($) => $['staffos.ops.alerts.empty'], { ns: 'common' })}
        />
      ) : null}
      {view === 'silenced' ? (
        <AlertList
          alerts={silenced}
          now={generatedAt ?? 0}
          empty={t(($) => $['staffos.ops.alerts.silencedEmpty'], { ns: 'common' })}
        />
      ) : null}
      {view === 'history' ? (
        history.isError ? (
          <LoadFailed />
        ) : (
          <HistoryList items={history.data?.data} />
        )
      ) : null}
    </Panel>
  )
}

function AlertList({ alerts, now, empty }: { alerts?: Alert[]; now: number; empty: string }) {
  if (alerts && alerts.length === 0)
    return <p className="py-4 system-sm-regular text-text-tertiary">{empty}</p>
  return (
    <ul className="flex flex-col">
      {(alerts ?? []).map((alert) => (
        <AlertRow key={alert.fingerprint} alert={alert} now={now} />
      ))}
    </ul>
  )
}

function AlertRow({ alert, now }: { alert: Alert; now: number }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const queryClient = useQueryClient()
  const [stopping, setStopping] = useState(false)
  const href = alertHref(alert)

  const act = useMutation({
    mutationFn: (action: AlertAction) => actOnAlert(alert.fingerprint, action),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: opsKeys.all }),
    onError: (error) => {
      if (isCleared(error)) {
        toast.success(t(($) => $['staffos.ops.alerts.alreadyCleared'], { ns: 'common' }))
        void queryClient.invalidateQueries({ queryKey: opsKeys.all })
        return
      }
      toast.error(t(($) => $['staffos.ops.alerts.actionFailed'], { ns: 'common' }))
    },
  })

  const meta = [labels.severityLabel(alert.severity)]
  if (alert.first_seen_at && now)
    meta.push(
      t(($) => $['staffos.ops.alerts.since'], {
        ns: 'common',
        duration: labels.duration(now - alert.first_seen_at),
      }),
    )
  if (alert.acknowledged_by)
    meta.push(
      t(($) => $['staffos.ops.alerts.acknowledgedBy'], {
        ns: 'common',
        name: alert.acknowledged_by.name,
      }),
    )
  if (alert.silenced_until)
    meta.push(
      t(($) => $['staffos.ops.alerts.silencedUntil'], {
        ns: 'common',
        time: labels.clock(alert.silenced_until, true),
      }),
    )
  const runId = alert.kind === 'stuck_run' ? String(alert.values.run_id ?? '') : ''

  return (
    <li className="grid grid-cols-[3px_1fr_auto] items-center gap-3 border-t border-divider-subtle py-2.5 first:border-t-0">
      <span className={cn('h-full min-h-8 rounded-full', STRIPE[alert.severity])} />
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="system-sm-regular text-text-primary">{labels.alertText(alert)}</span>
        <span className="system-xs-regular text-text-tertiary">{meta.join(' · ')}</span>
      </div>
      <div className="flex items-center gap-1.5">
        {href ? (
          <Link
            href={href}
            className="system-xs-medium whitespace-nowrap text-text-accent hover:underline"
          >
            {t(($) => $['staffos.ops.alerts.view'], { ns: 'common' })}
          </Link>
        ) : null}
        {alert.silenced_until ? (
          <Button
            size="small"
            variant="ghost"
            disabled={act.isPending}
            onClick={() => act.mutate({ action: 'unsilence' })}
          >
            {t(($) => $['staffos.ops.alerts.unsilence'], { ns: 'common' })}
          </Button>
        ) : (
          <>
            {runId ? (
              <Button size="small" variant="ghost" onClick={() => setStopping(true)}>
                {t(($) => $['staffos.ops.stop.button'], { ns: 'common' })}
              </Button>
            ) : null}
            {alert.acknowledged_by ? null : (
              <Button
                size="small"
                variant="ghost"
                disabled={act.isPending}
                onClick={() => act.mutate({ action: 'acknowledge' })}
              >
                {t(($) => $['staffos.ops.alerts.acknowledge'], { ns: 'common' })}
              </Button>
            )}
            <SilenceMenu
              disabled={act.isPending}
              onSilence={(minutes) => act.mutate({ action: 'silence', minutes })}
            />
          </>
        )}
      </div>
      {runId ? (
        <StopRunDialog
          open={stopping}
          onOpenChange={setStopping}
          runId={runId}
          description={labels.alertText(alert)}
        />
      ) : null}
    </li>
  )
}

function SilenceMenu({
  disabled,
  onSilence,
}: {
  disabled: boolean
  onSilence: (minutes: SilenceMinutes) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  return (
    <Menu modal={false}>
      <MenuTrigger
        disabled={disabled}
        className="inline-flex h-6 items-center rounded-md px-2 system-xs-medium whitespace-nowrap text-components-button-ghost-text hover:bg-components-button-ghost-bg-hover disabled:opacity-50"
      >
        {t(($) => $['staffos.ops.alerts.silence'], { ns: 'common' })}
      </MenuTrigger>
      <MenuContent side="bottom" align="end" sideOffset={4}>
        {SILENCE_CHOICES.map((minutes) => (
          <MenuItem key={minutes} onClick={() => onSilence(minutes)}>
            {labels.silenceLabel(minutes)}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  )
}

/**
 * Stop a stuck run. The signal goes to whichever worker runs it; "force" is for when none does
 * any more -- the worker died -- and only ends the record, which an engine still running would
 * overwrite when it finishes.
 */
function StopRunDialog({
  open,
  onOpenChange,
  runId,
  description,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  runId: string
  description: string
}) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const [force, setForce] = useState(false)
  const stop = useMutation({
    mutationFn: () => stopRun(runId, force),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: opsKeys.all })
      onOpenChange(false)
      if (result.forced) toast.success(t(($) => $['staffos.ops.stop.forced'], { ns: 'common' }))
      else if (result.signalled)
        toast.success(t(($) => $['staffos.ops.stop.signalled'], { ns: 'common' }))
      else if (result.status !== 'running')
        toast.success(t(($) => $['staffos.ops.stop.alreadyFinished'], { ns: 'common' }))
      else toast.warning(t(($) => $['staffos.ops.stop.noEngine'], { ns: 'common' }))
    },
    onError: () => toast.error(t(($) => $['staffos.ops.stop.failed'], { ns: 'common' })),
  })

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent backdropProps={{ forceRender: true }}>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {t(($) => $['staffos.ops.stop.title'], { ns: 'common' })}
          </AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogBody>
          <label className="flex items-start gap-2 system-sm-regular text-text-secondary">
            <Checkbox checked={force} onCheckedChange={setForce} className="mt-0.5" />
            <span>{t(($) => $['staffos.ops.stop.force'], { ns: 'common' })}</span>
          </label>
        </AlertDialogBody>
        <AlertDialogFooter>
          <AlertDialogCancelButton>
            {t(($) => $['operation.cancel'], { ns: 'common' })}
          </AlertDialogCancelButton>
          <AlertDialogConfirmButton loading={stop.isPending} onClick={() => stop.mutate()}>
            {t(($) => $['staffos.ops.stop.confirm'], { ns: 'common' })}
          </AlertDialogConfirmButton>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

function HistoryList({ items }: { items?: AlertHistoryItem[] }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  if (items && items.length === 0)
    return (
      <p className="py-4 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.ops.alerts.historyEmpty'], { ns: 'common' })}
      </p>
    )
  return (
    <ul className="flex flex-col">
      {(items ?? []).map((item) => (
        <li
          key={item.id ?? `${item.fingerprint}-${item.first_seen_at}`}
          className="grid grid-cols-[3px_1fr] items-center gap-3 border-t border-divider-subtle py-2.5 first:border-t-0"
        >
          <span className={cn('h-full min-h-8 rounded-full', STRIPE[item.severity])} />
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="system-sm-regular text-text-primary">{labels.alertText(item)}</span>
            <span className="system-xs-regular text-text-tertiary tabular-nums">
              {[
                item.first_seen_at
                  ? t(($) => $['staffos.ops.alerts.startedAt'], {
                      ns: 'common',
                      time: labels.clock(item.first_seen_at, true),
                    })
                  : null,
                item.resolved_at
                  ? t(($) => $['staffos.ops.alerts.clearedAt'], {
                      ns: 'common',
                      time: labels.clock(item.resolved_at, true),
                    })
                  : t(($) => $['staffos.ops.alerts.ongoing'], { ns: 'common' }),
                item.acknowledged_by
                  ? t(($) => $['staffos.ops.alerts.acknowledgedBy'], {
                      ns: 'common',
                      name: item.acknowledged_by.name,
                    })
                  : null,
                item.notified_at
                  ? t(($) => $['staffos.ops.alerts.mailed'], { ns: 'common' })
                  : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </div>
        </li>
      ))}
    </ul>
  )
}
