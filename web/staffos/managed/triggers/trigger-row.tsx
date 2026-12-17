'use client'

import type { ManagedTrigger } from '../api'
import {
  AlertDialog,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { Switch } from '@langgenius/dify-ui/switch'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import { deleteManagedTrigger, managedTriggersQueryKey, updateManagedTrigger } from '../api'

/**
 * [staffos] One schedule, and how its last firing went.
 *
 * The two columns that matter are "when next" and "what happened last", and they answer
 * different questions: the first is whether the schedule is what you meant, the second is
 * whether the thing it starts actually works. A trigger that fires on time into an agent that
 * errors every run looks healthy by the first column alone.
 *
 * Disabling writes `enabled: false`, which the server turns into a null `next_run_at` -- the
 * switch and the schedule are the same field, so a disabled trigger cannot be picked up by the
 * poller whatever else is wrong with its query.
 */

type TriggerRowProps = {
  trigger: ManagedTrigger
  agentName: (id: string) => string
  onEdit: (trigger: ManagedTrigger) => void
}

export function TriggerRow({ trigger, agentName, onEdit }: TriggerRowProps) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)

  const invalidate = () => queryClient.invalidateQueries({ queryKey: managedTriggersQueryKey })

  const toggleMutation = useMutation({
    mutationFn: (enabled: boolean) => updateManagedTrigger(trigger.id, { enabled }),
    onSuccess: invalidate,
    onError: () =>
      toast.error(t(($) => $['staffos.managed.triggers.enableFailed'], { ns: 'common' })),
  })

  const deleteMutation = useMutation({
    mutationFn: () => deleteManagedTrigger(trigger.id),
    onSuccess: () => {
      setConfirming(false)
      toast.success(t(($) => $['staffos.managed.triggers.deleted'], { ns: 'common' }))
      invalidate()
    },
  })

  const nextLabel = trigger.enabled
    ? trigger.next_run_at
      ? formatTimeFromNow(new Date(trigger.next_run_at).getTime())
      : '—'
    : t(($) => $['staffos.managed.triggers.disabled'], { ns: 'common' })

  /** Three states, because "never fired" is not a failure and must not be shown as one. */
  const lastLabel = trigger.last_error
    ? t(($) => $['staffos.managed.triggers.lastFailed'], { ns: 'common' })
    : trigger.last_run_at
      ? t(($) => $['staffos.managed.triggers.lastOk'], {
          ns: 'common',
          time: formatTimeFromNow(new Date(trigger.last_run_at).getTime()),
        })
      : t(($) => $['staffos.managed.triggers.neverRun'], { ns: 'common' })

  return (
    <>
      <tr className="border-b-[0.5px] border-divider-subtle last:border-b-0">
        <td
          title={trigger.name}
          className="max-w-0 truncate py-3 pe-4 system-sm-medium text-text-secondary"
        >
          {trigger.name}
        </td>
        <td className="max-w-0 truncate py-3 pe-4 system-sm-regular text-text-tertiary">
          {agentName(trigger.agent.id)}
        </td>
        <td
          title={`${trigger.cron_expression} (${trigger.timezone})`}
          className="py-3 pe-4 font-mono text-xs text-text-tertiary"
        >
          {trigger.cron_expression}
          <span className="ms-1 font-sans">{trigger.timezone}</span>
        </td>
        <td
          className={`py-3 pe-4 system-sm-regular ${
            trigger.enabled ? 'text-text-tertiary' : 'text-text-quaternary'
          }`}
        >
          {nextLabel}
        </td>
        <td
          className={`py-3 pe-4 system-sm-regular ${
            trigger.last_error ? 'text-text-destructive-secondary' : 'text-text-tertiary'
          }`}
        >
          {/* The error itself is the next thing you want after being told the last run failed. */}
          <span title={trigger.last_error ?? undefined}>{lastLabel}</span>
        </td>
        <td className="py-3">
          <div className="flex items-center justify-end gap-2">
            <Switch
              checked={trigger.enabled}
              disabled={toggleMutation.isPending}
              onCheckedChange={(next) => toggleMutation.mutate(next)}
              aria-label={t(($) => $['staffos.managed.triggers.enabledLabel'], { ns: 'common' })}
            />
            <Button size="small" onClick={() => onEdit(trigger)}>
              {t(($) => $['staffos.managed.triggers.edit'], { ns: 'common' })}
            </Button>
            <Button size="small" onClick={() => setConfirming(true)}>
              {t(($) => $['staffos.managed.triggers.delete'], { ns: 'common' })}
            </Button>
          </div>
        </td>
      </tr>

      <AlertDialog open={confirming} onOpenChange={(open) => !open && setConfirming(false)}>
        <AlertDialogContent backdropProps={{ forceRender: true }}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['staffos.managed.triggers.deleteTitle'], {
                ns: 'common',
                name: trigger.name,
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['staffos.managed.triggers.deleteHint'], { ns: 'common' })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancelButton>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              disabled={deleteMutation.isPending}
              onClick={() => deleteMutation.mutate()}
            >
              {t(($) => $['staffos.managed.triggers.delete'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
