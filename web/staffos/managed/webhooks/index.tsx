'use client'

import type { ManagedWebhook } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonContainer, SkeletonRectangle, SkeletonRow } from '@/app/components/base/skeleton'
import { isSurfaceDisabled, managedWebhooksQueryOptions } from '../api'
import { ManagedNotice, ManagedSection } from '../section'
import { WebhookDialog } from './webhook-dialog'
import { WebhookRow } from './webhook-row'

/**
 * [staffos] Outbound webhooks for the Managed Agents API.
 *
 * The counterpart to the token page: a token is how something calls in, a webhook is how this
 * tells it something happened. Both are console-only and admin-gated, and for the webhook that
 * gating is load-bearing rather than tidy -- registering one points a signed feed of a
 * workspace's session activity at a URL of the caller's choosing, so a public-API token that
 * could do it would turn "read this workspace" into "send this workspace anywhere". See
 * `ManagedWebhook` in `api/staffos/managed/models.py`.
 *
 * Same three empty-ish states as the token page, for the same reasons -- see `ManagedNotice`.
 */

function WebhookListSkeleton() {
  const { t } = useTranslation(['app', 'common'])

  return (
    <div
      role="status"
      aria-label={t(($) => $.loading, { ns: 'common' })}
      className="space-y-2 pt-2"
    >
      {Array.from({ length: 3 }, (_, index) => (
        <SkeletonContainer key={index} className="h-10">
          <SkeletonRow>
            <SkeletonRectangle className="h-4 w-1/4 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/3 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
          </SkeletonRow>
        </SkeletonContainer>
      ))}
    </div>
  )
}

export default function ManagedWebhooksPage() {
  const { t } = useTranslation(['app', 'common'])
  const [editing, setEditing] = useState<ManagedWebhook | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  const { data: webhooks, isPending, isError, error } = useQuery(managedWebhooksQueryOptions())

  const disabled = isError && isSurfaceDisabled(error)

  const openCreate = () => {
    setEditing(null)
    setDialogOpen(true)
  }

  const openEdit = (webhook: ManagedWebhook) => {
    setEditing(webhook)
    setDialogOpen(true)
  }

  const columnKeys = ['name', 'url', 'events', 'delivery'] as const
  const columnLabel = {
    name: t(($) => $['staffos.managed.webhooks.column.name'], { ns: 'common' }),
    url: t(($) => $['staffos.managed.webhooks.column.url'], { ns: 'common' }),
    events: t(($) => $['staffos.managed.webhooks.column.events'], { ns: 'common' }),
    delivery: t(($) => $['staffos.managed.webhooks.column.delivery'], { ns: 'common' }),
  }

  return (
    <ManagedSection
      title={t(($) => $['staffos.managed.webhooks.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.managed.webhooks.subtitle'], { ns: 'common' })}
      action={
        disabled ? undefined : (
          <Button variant="primary" className="shrink-0" onClick={openCreate}>
            <span aria-hidden className="i-ri-add-line size-4" />
            {t(($) => $['staffos.managed.webhooks.create'], { ns: 'common' })}
          </Button>
        )
      }
    >
      {isPending && <WebhookListSkeleton />}

      {disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.disabled'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.disabledHint'], { ns: 'common' })}
        />
      )}

      {isError && !disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.webhooks.failed'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.webhooks.failedHint'], { ns: 'common' })}
        />
      )}

      {webhooks?.length === 0 && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.webhooks.empty'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.webhooks.emptyHint'], { ns: 'common' })}
        />
      )}

      {!!webhooks?.length && (
        <div className="overflow-x-auto rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-4">
          <table className="w-full table-fixed">
            <thead>
              <tr className="border-b-[0.5px] border-divider-subtle">
                {columnKeys.map((key) => (
                  <th
                    key={key}
                    scope="col"
                    className={`py-2.5 pe-4 text-start system-xs-medium-uppercase text-text-tertiary ${
                      key === 'url' ? 'w-1/3' : ''
                    }`}
                  >
                    {columnLabel[key]}
                  </th>
                ))}
                <th scope="col" className="w-48" />
              </tr>
            </thead>
            <tbody>
              {webhooks.map((webhook) => (
                <WebhookRow key={webhook.id} webhook={webhook} onEdit={openEdit} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Keyed so switching which row is being edited remounts the form: the fields are
          uncontrolled (`defaultValue`), so a reused instance would keep the previous row's text. */}
      <WebhookDialog
        key={editing?.id ?? 'new'}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        webhook={editing}
      />
    </ManagedSection>
  )
}
