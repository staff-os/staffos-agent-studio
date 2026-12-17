'use client'

import type { ManagedWebhook } from '../api'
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
import {
  deleteManagedWebhook,
  DELIVERABLE_EVENTS,
  deliveryState,
  managedWebhooksQueryKey,
  updateManagedWebhook,
} from '../api'

/**
 * [staffos] One webhook endpoint: what it is, how its last delivery went, and the three things
 * that can be done to it.
 *
 * The delivery column is the reason anybody opens this page. A webhook that has been quietly
 * 500ing for a week looks exactly like a working one from the outside, so the row leads with the
 * outcome of the last attempt rather than with the configuration, and distinguishes "has not
 * fired yet" from "fired and failed" -- those ask for waiting and for fixing respectively.
 *
 * Disable is a switch and delete is behind a confirmation, because they are not the same
 * decision: one is reversible and the other voids the signing secret.
 */

const STATE_STYLES = {
  ok: 'text-util-colors-green-green-600',
  failed: 'text-text-destructive-secondary',
  never: 'text-text-tertiary',
  disabled: 'text-text-tertiary',
} as const

type WebhookRowProps = { webhook: ManagedWebhook; onEdit: (webhook: ManagedWebhook) => void }

export function WebhookRow({ webhook, onEdit }: WebhookRowProps) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const queryClient = useQueryClient()
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  const invalidate = () => queryClient.invalidateQueries({ queryKey: managedWebhooksQueryKey })

  const toggleMutation = useMutation({
    mutationFn: (enabled: boolean) => updateManagedWebhook(webhook.id, { enabled }),
    onSuccess: invalidate,
    onError: () =>
      toast.error(t(($) => $['staffos.managed.webhooks.enableFailed'], { ns: 'common' })),
  })

  const deleteMutation = useMutation({
    mutationFn: () => deleteManagedWebhook(webhook.id),
    onSuccess: () => {
      setConfirmingDelete(false)
      toast.success(t(($) => $['staffos.managed.webhooks.deleted'], { ns: 'common' }))
      invalidate()
    },
  })

  /** Empty means every type, and says so -- "0 events" would read as a webhook that never fires. */
  const eventsLabel =
    webhook.event_types.length === 0 || webhook.event_types.length === DELIVERABLE_EVENTS.length
      ? t(($) => $['staffos.managed.webhooks.allEvents'], { ns: 'common' })
      : t(($) => $['staffos.managed.webhooks.eventCount'], {
          ns: 'common',
          total: webhook.event_types.length,
        })

  const state = deliveryState(webhook)
  const when = webhook.last_delivered_at
    ? formatTimeFromNow(new Date(webhook.last_delivered_at).getTime())
    : ''
  const deliveryLabel = {
    never: () => t(($) => $['staffos.managed.webhooks.delivery.never'], { ns: 'common' }),
    disabled: () => t(($) => $['staffos.managed.webhooks.delivery.disabled'], { ns: 'common' }),
    ok: () => t(($) => $['staffos.managed.webhooks.delivery.ok'], { ns: 'common', time: when }),
    failed: () =>
      webhook.last_status === null
        ? t(($) => $['staffos.managed.webhooks.delivery.failedNoStatus'], {
            ns: 'common',
            time: when,
          })
        : t(($) => $['staffos.managed.webhooks.delivery.failed'], {
            ns: 'common',
            status: webhook.last_status,
            time: when,
          }),
  }[state]()

  return (
    <>
      <tr className="border-b-[0.5px] border-divider-subtle last:border-b-0">
        <td
          title={webhook.name}
          className="max-w-0 truncate py-3 pe-4 system-sm-medium text-text-secondary"
        >
          {webhook.name}
        </td>
        {/* Titled as well as truncated: the path is often the only thing telling two rows apart. */}
        <td
          title={webhook.url}
          className="max-w-0 truncate py-3 pe-4 font-mono text-xs text-text-tertiary"
        >
          {webhook.url}
        </td>
        <td className="py-3 pe-4 system-sm-regular text-text-tertiary">{eventsLabel}</td>
        <td className={`py-3 pe-4 system-sm-regular text-balance ${STATE_STYLES[state]}`}>
          {/* The transport error, when there was one, is the next thing you want after "failed". */}
          <span title={webhook.last_error ?? undefined}>{deliveryLabel}</span>
        </td>
        <td className="py-3">
          <div className="flex items-center justify-end gap-2">
            <Switch
              checked={webhook.enabled}
              disabled={toggleMutation.isPending}
              onCheckedChange={(next) => toggleMutation.mutate(next)}
              aria-label={t(($) => $['staffos.managed.webhooks.enabledLabel'], { ns: 'common' })}
            />
            <Button size="small" onClick={() => onEdit(webhook)}>
              {t(($) => $['staffos.managed.webhooks.edit'], { ns: 'common' })}
            </Button>
            <Button size="small" onClick={() => setConfirmingDelete(true)}>
              {t(($) => $['staffos.managed.webhooks.delete'], { ns: 'common' })}
            </Button>
          </div>
        </td>
      </tr>

      <AlertDialog
        open={confirmingDelete}
        onOpenChange={(open) => !open && setConfirmingDelete(false)}
      >
        <AlertDialogContent backdropProps={{ forceRender: true }}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['staffos.managed.webhooks.deleteTitle'], {
                ns: 'common',
                name: webhook.name,
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['staffos.managed.webhooks.deleteHint'], { ns: 'common' })}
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
              {t(($) => $['staffos.managed.webhooks.delete'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
