'use client'

import type { ManagedSession } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import {
  archiveManagedSession,
  cancelManagedSession,
  isSessionLive,
  managedSessionsQueryKey,
} from '../api'

/**
 * [staffos] One session row.
 *
 * Cancel stops the running turn; the session goes back to idle rather than dying, which is why
 * it is not behind a confirmation -- it is the interrupt key, not a delete. Archive is offered
 * only once nothing is running, because archiving a session mid-turn would leave a row marked
 * retired that is still producing events.
 */

const STATUS_STYLES: Record<string, string> = {
  running: 'bg-util-colors-blue-blue-50 text-util-colors-blue-blue-600',
  rescheduling: 'bg-util-colors-orange-orange-50 text-util-colors-orange-orange-600',
  idle: 'bg-util-colors-green-green-50 text-util-colors-green-green-600',
  terminated: 'bg-components-badge-bg-dimm text-text-tertiary',
}

type SessionRowProps = {
  session: ManagedSession
  agentName: (id: string) => string
  onOpen: (session: ManagedSession) => void
}

export function SessionRow({ session, agentName, onOpen }: SessionRowProps) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const queryClient = useQueryClient()

  const invalidate = () => queryClient.invalidateQueries({ queryKey: managedSessionsQueryKey })
  const live = isSessionLive(session)
  const archived = session.archived_at !== null

  const cancelMutation = useMutation({
    mutationFn: () => cancelManagedSession(session.id),
    onSuccess: () => {
      toast.success(t(($) => $['staffos.managed.sessions.cancelled'], { ns: 'common' }))
      invalidate()
    },
  })

  const archiveMutation = useMutation({
    mutationFn: () => archiveManagedSession(session.id),
    onSuccess: () => {
      toast.success(t(($) => $['staffos.managed.sessions.archived'], { ns: 'common' }))
      invalidate()
    },
  })

  const statusLabel = {
    idle: t(($) => $['staffos.managed.sessions.status.idle'], { ns: 'common' }),
    running: t(($) => $['staffos.managed.sessions.status.running'], { ns: 'common' }),
    rescheduling: t(($) => $['staffos.managed.sessions.status.rescheduling'], { ns: 'common' }),
    terminated: t(($) => $['staffos.managed.sessions.status.terminated'], { ns: 'common' }),
  }[session.status]

  const title = session.title || t(($) => $['staffos.managed.sessions.untitled'], { ns: 'common' })

  return (
    <tr className="border-b-[0.5px] border-divider-subtle last:border-b-0">
      <td title={title} className="max-w-0 truncate py-3 pe-4 system-sm-medium text-text-secondary">
        {/* The title is the handle onto the ledger, so it is what opens it. */}
        <button
          type="button"
          title={title}
          className="max-w-full truncate text-start hover:text-text-accent"
          onClick={() => onOpen(session)}
        >
          {title}
        </button>
        {archived && (
          <span className="ms-2 rounded-md bg-components-badge-bg-dimm px-1.5 py-0.5 system-2xs-medium-uppercase text-text-tertiary">
            {t(($) => $['staffos.managed.sessions.archivedBadge'], { ns: 'common' })}
          </span>
        )}
      </td>
      <td className="max-w-0 truncate py-3 pe-4 system-sm-regular text-text-tertiary">
        {agentName(session.agent.id)}
      </td>
      <td className="py-3 pe-4">
        {/* Stacked rather than side by side: a stop reason is an identifier that can be as long as
            it likes, and inline it wrapped mid-word next to the badge. */}
        <div className="flex max-w-full flex-col items-start gap-0.5">
          <span
            className={`inline-flex shrink-0 items-center rounded-md px-2 py-0.5 system-2xs-medium-uppercase ${
              STATUS_STYLES[session.status] ?? 'bg-components-badge-bg-dimm text-text-tertiary'
            }`}
          >
            {statusLabel}
          </span>
          {/* Why it stopped is the next question after seeing that it did. */}
          {session.stop_reason && (
            <span
              title={session.stop_reason}
              className="max-w-full truncate system-xs-regular text-text-quaternary"
            >
              {session.stop_reason}
            </span>
          )}
        </div>
      </td>
      <td className="py-3 pe-4 font-mono text-xs text-text-tertiary tabular-nums">
        {session.event_seq}
      </td>
      <td className="py-3 pe-4 system-sm-regular text-text-tertiary">
        {session.updated_at ? formatTimeFromNow(new Date(session.updated_at).getTime()) : '—'}
      </td>
      <td className="py-3">
        <div className="flex items-center justify-end gap-2">
          <Button size="small" onClick={() => onOpen(session)}>
            {t(($) => $['staffos.managed.sessions.view'], { ns: 'common' })}
          </Button>
          {live && (
            <Button
              size="small"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate()}
            >
              {t(($) => $['staffos.managed.sessions.cancel'], { ns: 'common' })}
            </Button>
          )}
          {/* Not while a turn is running: a row marked retired that is still emitting events
              is a worse lie than one that cannot be archived yet. */}
          {!live && !archived && (
            <Button
              size="small"
              disabled={archiveMutation.isPending}
              onClick={() => archiveMutation.mutate()}
            >
              {t(($) => $['staffos.managed.sessions.archive'], { ns: 'common' })}
            </Button>
          )}
        </div>
      </td>
    </tr>
  )
}
