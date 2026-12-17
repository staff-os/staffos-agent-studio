'use client'

import type { ManagedSession, ManagedSessionEvent } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import {
  Drawer,
  DrawerBackdrop,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerTitle,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import { isSessionLive } from '../api'
import { useSessionEventFeed } from './use-event-feed'

/**
 * [staffos] One session's event ledger, replayed and then followed.
 *
 * Read-only by design. This section's other four pages configure things; a session is the thing
 * that happened, and the ledger is the record of it -- sending a turn into somebody else's
 * running session from an admin console is a different feature with different questions
 * attached, and it is not this one.
 *
 * Events are rendered as their type plus their payload rather than as chat bubbles. A managed
 * session is not only a conversation: it is tool calls, status transitions and errors, and the
 * reason somebody opens this drawer is usually one of those three rather than the prose.
 */

/** The few types worth colouring. Everything else is ledger noise until it is not. */
const TYPE_STYLES: Record<string, string> = {
  'session.error': 'text-text-destructive-secondary',
  'session.status_running': 'text-util-colors-blue-blue-600',
  'session.status_idle': 'text-util-colors-green-green-600',
  'session.status_terminated': 'text-text-tertiary',
}

/** The keys already shown in the header of a row; the rest is the payload worth printing. */
const HEADER_KEYS = new Set(['id', 'seq', 'type', 'created_at', 'run_id'])

const payloadOf = (event: ManagedSessionEvent) => {
  const rest = Object.fromEntries(Object.entries(event).filter(([key]) => !HEADER_KEYS.has(key)))

  return Object.keys(rest).length > 0 ? JSON.stringify(rest, null, 2) : null
}

/**
 * The feed itself. Mounted under a `key` of the session id so that opening a different session
 * starts from an empty ledger rather than clearing the previous one's events on the way in.
 */
function SessionLedger({ session }: { session: ManagedSession }) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const bottomRef = useRef<HTMLDivElement>(null)

  const { events, phase, error } = useSessionEventFeed(session.id, isSessionLive(session))

  useEffect(() => {
    // Follows the tail while events arrive. Only while live: yanking a reader who opened a
    // finished session to the bottom takes them away from the start they wanted to read.
    if (phase === 'live') bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [events.length, phase])

  const phaseLabel = {
    replaying: t(($) => $['staffos.managed.sessions.feed.replaying'], { ns: 'common' }),
    live: t(($) => $['staffos.managed.sessions.feed.live'], { ns: 'common' }),
    ended: t(($) => $['staffos.managed.sessions.feed.ended'], { ns: 'common' }),
    failed: t(($) => $['staffos.managed.sessions.feed.failed'], { ns: 'common' }),
  }[phase]

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4">
      <p
        className={`mb-3 flex items-center justify-end system-xs-medium ${
          phase === 'failed' ? 'text-text-destructive-secondary' : 'text-text-tertiary'
        }`}
      >
        {phase === 'live' && (
          <span
            aria-hidden
            className="me-1 inline-block size-1.5 animate-pulse rounded-full bg-util-colors-green-green-500"
          />
        )}
        {phaseLabel}
      </p>

      {phase === 'failed' && (
        <p className="mb-3 rounded-lg bg-components-panel-bg-blur p-3 system-sm-regular text-text-destructive-secondary">
          {t(($) => $['staffos.managed.sessions.feed.failedHint'], { ns: 'common' })}
          {error instanceof Error ? ` (${error.message})` : ''}
        </p>
      )}

      {events.length === 0 && phase === 'replaying' && (
        <p className="py-10 text-center system-sm-regular text-text-tertiary">
          {t(($) => $.loading, { ns: 'common' })}
        </p>
      )}

      {events.length === 0 && phase !== 'replaying' && (
        <p className="py-10 text-center system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.managed.sessions.feed.noEvents'], { ns: 'common' })}
        </p>
      )}

      <ol className="flex flex-col gap-2">
        {events.map((event) => {
          const payload = payloadOf(event)

          return (
            <li
              key={event.seq}
              className="rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg p-3"
            >
              <div className="flex items-baseline gap-2">
                {/* Tabular so the cursors line up: a gap in the column is the thing a reader is
                    scanning for when they suspect they missed something. */}
                <span className="font-mono text-xs text-text-quaternary tabular-nums">
                  #{event.seq}
                </span>
                <span
                  className={`system-xs-medium ${TYPE_STYLES[event.type] ?? 'text-text-secondary'}`}
                >
                  {event.type}
                </span>
                {event.created_at && (
                  <span className="ms-auto system-xs-regular text-text-quaternary">
                    {formatTimeFromNow(new Date(event.created_at).getTime())}
                  </span>
                )}
              </div>
              {payload && (
                <pre className="mt-2 max-h-60 overflow-auto font-mono text-xs whitespace-pre-wrap text-text-tertiary">
                  {payload}
                </pre>
              )}
            </li>
          )
        })}
      </ol>
      <div ref={bottomRef} />
    </div>
  )
}

type EventDrawerProps = {
  session: ManagedSession | null
  onOpenChange: (open: boolean) => void
}

export function EventDrawer({ session, onOpenChange }: EventDrawerProps) {
  const { t } = useTranslation(['app', 'common'])

  return (
    <Drawer open={session !== null} modal swipeDirection="right" onOpenChange={onOpenChange}>
      <DrawerPortal>
        <DrawerBackdrop />
        <DrawerViewport>
          <DrawerPopup className="data-[swipe-direction=right]:top-16 data-[swipe-direction=right]:right-2 data-[swipe-direction=right]:bottom-3 data-[swipe-direction=right]:h-auto data-[swipe-direction=right]:w-160 data-[swipe-direction=right]:max-w-[calc(100vw-1rem)] data-[swipe-direction=right]:rounded-xl data-[swipe-direction=right]:border-r-[0.5px] data-[swipe-direction=right]:border-divider-subtle">
            <DrawerContent className="flex min-h-0 flex-1 flex-col p-0 pb-0">
              <div className="flex items-start justify-between gap-4 border-b-[0.5px] border-divider-subtle p-4">
                <div className="min-w-0">
                  <DrawerTitle className="truncate title-md-semi-bold text-text-primary">
                    {session?.title ||
                      t(($) => $['staffos.managed.sessions.untitled'], { ns: 'common' })}
                  </DrawerTitle>
                  <p className="mt-0.5 font-mono text-xs text-text-quaternary">{session?.id}</p>
                </div>
                <Button size="small" className="shrink-0" onClick={() => onOpenChange(false)}>
                  {t(($) => $['operation.close'], { ns: 'common' })}
                </Button>
              </div>

              {session && <SessionLedger key={session.id} session={session} />}
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}
