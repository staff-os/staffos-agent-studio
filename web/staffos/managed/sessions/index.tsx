'use client'

import type { AgentAppPartial } from '@dify/contracts/api/console/agent/types.gen'
import type { ManagedSession, SessionStatus } from '../api'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { Switch } from '@langgenius/dify-ui/switch'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonContainer, SkeletonRectangle, SkeletonRow } from '@/app/components/base/skeleton'
import { consoleQuery } from '@/service/console'
import { isSurfaceDisabled, managedSessionsQueryOptions, SESSION_STATUSES } from '../api'
import { ManagedNotice, ManagedSection } from '../section'
import { EventDrawer } from './event-drawer'
import { SessionRow } from './session-row'

/**
 * [staffos] Managed sessions, and the ledger behind each one.
 *
 * The only read-only page in this section. The other four say what should happen; this one says
 * what did -- which makes it the page somebody opens when an integration reports that a job
 * "didn't run", and the answer is usually visible in a status and a stop reason without opening
 * anything.
 *
 * The listing is not polled. A session list that refreshes itself every few seconds is a page
 * that cannot be read while work is happening, and the thing worth watching live is one
 * session's events, which the drawer streams properly.
 */

const AGENT_PAGE = { query: { page: 1, limit: 100, sort_by: 'last_modified' } } as const

function SessionListSkeleton() {
  const { t } = useTranslation(['app', 'common'])

  return (
    <div
      role="status"
      aria-label={t(($) => $.loading, { ns: 'common' })}
      className="space-y-2 pt-2"
    >
      {Array.from({ length: 4 }, (_, index) => (
        <SkeletonContainer key={index} className="h-10">
          <SkeletonRow>
            <SkeletonRectangle className="h-4 w-1/3 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
          </SkeletonRow>
        </SkeletonContainer>
      ))}
    </div>
  )
}

export default function ManagedSessionsPage() {
  const { t } = useTranslation(['app', 'common'])
  const [status, setStatus] = useState<SessionStatus | 'all'>('all')
  const [includeArchived, setIncludeArchived] = useState(false)
  const [viewing, setViewing] = useState<ManagedSession | null>(null)

  const {
    data: sessions,
    isPending,
    isError,
    error,
  } = useQuery(managedSessionsQueryOptions({ status, includeArchived }))
  const { data: agents } = useQuery(
    consoleQuery.agent.get.queryOptions({
      input: AGENT_PAGE,
      select: (response): AgentAppPartial[] => response.data,
    }),
  )

  const disabled = isError && isSurfaceDisabled(error)
  const agentName = (id: string) => agents?.find((agent) => agent.id === id)?.name ?? id

  const statusLabel = (value: SessionStatus | 'all') =>
    ({
      all: t(($) => $['staffos.managed.sessions.status.all'], { ns: 'common' }),
      idle: t(($) => $['staffos.managed.sessions.status.idle'], { ns: 'common' }),
      running: t(($) => $['staffos.managed.sessions.status.running'], { ns: 'common' }),
      rescheduling: t(($) => $['staffos.managed.sessions.status.rescheduling'], { ns: 'common' }),
      terminated: t(($) => $['staffos.managed.sessions.status.terminated'], { ns: 'common' }),
    })[value]

  const columnKeys = ['title', 'agent', 'status', 'events', 'updated'] as const
  const columnLabel = {
    title: t(($) => $['staffos.managed.sessions.column.title'], { ns: 'common' }),
    agent: t(($) => $['staffos.managed.sessions.column.agent'], { ns: 'common' }),
    status: t(($) => $['staffos.managed.sessions.column.status'], { ns: 'common' }),
    events: t(($) => $['staffos.managed.sessions.column.events'], { ns: 'common' }),
    updated: t(($) => $['staffos.managed.sessions.column.updated'], { ns: 'common' }),
  }

  return (
    <ManagedSection
      title={t(($) => $['staffos.managed.sessions.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.managed.sessions.subtitle'], { ns: 'common' })}
      action={
        disabled ? undefined : (
          <label className="flex shrink-0 items-center gap-2 system-sm-regular text-text-tertiary">
            <Switch
              checked={includeArchived}
              onCheckedChange={setIncludeArchived}
              aria-label={t(($) => $['staffos.managed.sessions.showArchived'], { ns: 'common' })}
            />
            {t(($) => $['staffos.managed.sessions.showArchived'], { ns: 'common' })}
          </label>
        )
      }
    >
      {/* There is no "new session" button on purpose: a session is created by an integration, a
          trigger or an agent run, and one started by hand from here would belong to nobody. */}
      {!disabled && (
        <SegmentedControl
          value={status}
          onValueChange={(next) => setStatus(next as SessionStatus | 'all')}
        >
          {(['all', ...SESSION_STATUSES] as const).map((value) => (
            <SegmentedControlItem key={value} value={value}>
              {statusLabel(value)}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>
      )}

      {isPending && <SessionListSkeleton />}

      {disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.disabled'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.disabledHint'], { ns: 'common' })}
        />
      )}

      {isError && !disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.sessions.failed'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.sessions.failedHint'], { ns: 'common' })}
        />
      )}

      {sessions?.length === 0 && (
        <ManagedNotice
          title={
            status === 'all'
              ? t(($) => $['staffos.managed.sessions.empty'], { ns: 'common' })
              : t(($) => $['staffos.managed.sessions.noneMatching'], { ns: 'common' })
          }
          hint={
            status === 'all'
              ? t(($) => $['staffos.managed.sessions.emptyHint'], { ns: 'common' })
              : t(($) => $['staffos.managed.sessions.noneMatchingHint'], { ns: 'common' })
          }
        />
      )}

      {!!sessions?.length && (
        <div className="overflow-x-auto rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-4">
          <table className="w-full table-fixed">
            <thead>
              <tr className="border-b-[0.5px] border-divider-subtle">
                {columnKeys.map((key) => (
                  <th
                    key={key}
                    scope="col"
                    className={`py-2.5 pe-4 text-start system-xs-medium-uppercase text-text-tertiary ${
                      key === 'title'
                        ? 'w-1/5'
                        : key === 'status'
                          ? 'w-40'
                          : key === 'events'
                            ? 'w-20'
                            : ''
                    }`}
                  >
                    {columnLabel[key]}
                  </th>
                ))}
                <th scope="col" className="w-44" />
              </tr>
            </thead>
            <tbody>
              {sessions.map((session) => (
                <SessionRow
                  key={session.id}
                  session={session}
                  agentName={agentName}
                  onOpen={setViewing}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <EventDrawer session={viewing} onOpenChange={(open) => !open && setViewing(null)} />
    </ManagedSection>
  )
}
