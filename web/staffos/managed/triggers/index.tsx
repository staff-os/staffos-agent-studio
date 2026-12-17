'use client'

import type { AgentAppPartial } from '@dify/contracts/api/console/agent/types.gen'
import type { ManagedTrigger } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonContainer, SkeletonRectangle, SkeletonRow } from '@/app/components/base/skeleton'
import { consoleQuery } from '@/service/console'
import { isSurfaceDisabled, managedTriggersQueryOptions } from '../api'
import { ManagedNotice, ManagedSection } from '../section'
import { TriggerDialog } from './trigger-dialog'
import { TriggerRow } from './trigger-row'

/**
 * [staffos] Cron triggers: a session created on a schedule, with nobody watching.
 *
 * Every firing creates a *new* session rather than sending another turn into an old one. That is
 * the server's design and it is what makes the page readable: a row is a schedule, and its
 * history is a list of sessions, not one session that has been running since March.
 *
 * Same three empty-ish states as its siblings -- see `ManagedNotice`.
 */

const AGENT_PAGE = { query: { page: 1, limit: 100, sort_by: 'last_modified' } } as const

function TriggerListSkeleton() {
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
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
          </SkeletonRow>
        </SkeletonContainer>
      ))}
    </div>
  )
}

export default function ManagedTriggersPage() {
  const { t } = useTranslation(['app', 'common'])
  const [editing, setEditing] = useState<ManagedTrigger | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)

  const { data: triggers, isPending, isError, error } = useQuery(managedTriggersQueryOptions())
  // Resolved here rather than per row, so a list of twenty triggers is one agent query.
  const { data: agents } = useQuery(
    consoleQuery.agent.get.queryOptions({
      input: AGENT_PAGE,
      select: (response): AgentAppPartial[] => response.data,
    }),
  )

  const disabled = isError && isSurfaceDisabled(error)

  /** Falls back to the id: an agent deleted out from under a trigger still has to render. */
  const agentName = (id: string) => agents?.find((agent) => agent.id === id)?.name ?? id

  const openCreate = () => {
    setEditing(null)
    setDialogOpen(true)
  }

  const openEdit = (trigger: ManagedTrigger) => {
    setEditing(trigger)
    setDialogOpen(true)
  }

  const columnKeys = ['name', 'agent', 'schedule', 'next', 'last'] as const
  const columnLabel = {
    name: t(($) => $['staffos.managed.triggers.column.name'], { ns: 'common' }),
    agent: t(($) => $['staffos.managed.triggers.column.agent'], { ns: 'common' }),
    schedule: t(($) => $['staffos.managed.triggers.column.schedule'], { ns: 'common' }),
    next: t(($) => $['staffos.managed.triggers.column.next'], { ns: 'common' }),
    last: t(($) => $['staffos.managed.triggers.column.last'], { ns: 'common' }),
  }

  return (
    <ManagedSection
      title={t(($) => $['staffos.managed.triggers.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.managed.triggers.subtitle'], { ns: 'common' })}
      action={
        disabled ? undefined : (
          <Button variant="primary" className="shrink-0" onClick={openCreate}>
            <span aria-hidden className="i-ri-add-line size-4" />
            {t(($) => $['staffos.managed.triggers.create'], { ns: 'common' })}
          </Button>
        )
      }
    >
      {isPending && <TriggerListSkeleton />}

      {disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.disabled'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.disabledHint'], { ns: 'common' })}
        />
      )}

      {isError && !disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.triggers.failed'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.triggers.failedHint'], { ns: 'common' })}
        />
      )}

      {triggers?.length === 0 && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.triggers.empty'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.triggers.emptyHint'], { ns: 'common' })}
        />
      )}

      {!!triggers?.length && (
        <div className="overflow-x-auto rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-4">
          <table className="w-full table-fixed">
            <thead>
              <tr className="border-b-[0.5px] border-divider-subtle">
                {columnKeys.map((key) => (
                  <th
                    key={key}
                    scope="col"
                    className={`py-2.5 pe-4 text-start system-xs-medium-uppercase text-text-tertiary ${
                      key === 'name' ? 'w-1/5' : ''
                    }`}
                  >
                    {columnLabel[key]}
                  </th>
                ))}
                <th scope="col" className="w-48" />
              </tr>
            </thead>
            <tbody>
              {triggers.map((trigger) => (
                <TriggerRow
                  key={trigger.id}
                  trigger={trigger}
                  agentName={agentName}
                  onEdit={openEdit}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Keyed so switching rows remounts the form -- several fields seed from the trigger. */}
      <TriggerDialog
        key={editing?.id ?? 'new'}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        trigger={editing}
      />
    </ManagedSection>
  )
}
