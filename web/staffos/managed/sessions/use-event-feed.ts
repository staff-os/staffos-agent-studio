'use client'

import type { ManagedSessionEvent } from '../api'
import { useEffect, useRef, useState } from 'react'
import { replayEvents } from '../api'
import { SessionStreamRefused, streamSessionEvents } from '../sse'

/**
 * [staffos] History then live, for one session.
 *
 * The cursor rule is the one the SDKs settled on and it is the only subtle thing here:
 * **a reconnect resumes from the last seq this feed actually kept, not from the one the server
 * last sent.** They differ exactly when a connection drops mid-frame, which is the case the
 * cursor exists for -- resuming from the server's idea of progress would skip whatever was in
 * flight, and resuming from zero would show it all twice.
 *
 * A status the server *chose* is not retried. A revoked session or a 404 is not something a
 * reconnect fixes, and retrying it five times only delays telling the reader.
 *
 * The stream ends by itself once the session is idle or terminated and everything up to that
 * point has been delivered, so the ended state is a normal outcome rather than a failure.
 *
 * This hook holds no reset path: the caller mounts it under a `key` of the session id, so a
 * different session arrives as a fresh mount with an empty ledger instead of one that briefly
 * shows the previous session's events.
 */

const MAX_RECONNECTS = 5
const RECONNECT_BASE_MS = 500

export type FeedPhase = 'replaying' | 'live' | 'ended' | 'failed'

export type EventFeed = {
  events: ManagedSessionEvent[]
  phase: FeedPhase
  /** Set when `phase` is `failed`; carried so the drawer can say what went wrong. */
  error: unknown
}

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        reject(signal.reason)
      },
      { once: true },
    )
  })

/**
 * @param sessionId the session to follow
 * @param live whether the session is doing something. A finished session is replayed only --
 *   opening a stream on it would connect, be told there is nothing more, and close, which is
 *   a round trip to learn what the list already said.
 */
export const useSessionEventFeed = (sessionId: string, live: boolean): EventFeed => {
  const [events, setEvents] = useState<ManagedSessionEvent[]>([])
  const [phase, setPhase] = useState<FeedPhase>('replaying')
  const [error, setError] = useState<unknown>(null)

  /**
   * The cursor, held in a ref rather than derived from `events` on each reconnect: the reconnect
   * happens inside an async loop that would otherwise close over a stale render's array.
   */
  const cursorRef = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    cursorRef.current = 0

    const advance = (incoming: ManagedSessionEvent[]) => {
      if (incoming.length > 0) cursorRef.current = incoming[incoming.length - 1]!.seq
    }

    const run = async () => {
      let history: ManagedSessionEvent[]
      try {
        history = await replayEvents(sessionId)
      } catch (replayError) {
        if (controller.signal.aborted) return
        setError(replayError)
        setPhase('failed')
        return
      }

      if (controller.signal.aborted) return

      advance(history)
      // Replaces rather than appends: the replay is the whole history up to now, so on a rerun
      // it is the new truth and not something to add to what is already shown.
      setEvents(history)

      if (!live) {
        setPhase('ended')
        return
      }

      setPhase('live')

      for (let attempt = 0; attempt <= MAX_RECONNECTS; attempt += 1) {
        try {
          await streamSessionEvents(sessionId, {
            after: cursorRef.current,
            signal: controller.signal,
            onEvent: (event) => {
              advance([event])
              setEvents((current) => [...current, event])
            },
          })
          // Returned rather than threw: the server closed the stream, which it does when the
          // session has nothing left to say.
          if (!controller.signal.aborted) setPhase('ended')
          return
        } catch (streamError) {
          if (controller.signal.aborted) return

          // An answer, not a failure. No reconnect will change it.
          if (streamError instanceof SessionStreamRefused) {
            setError(streamError)
            setPhase('failed')
            return
          }

          if (attempt === MAX_RECONNECTS) {
            setError(streamError)
            setPhase('failed')
            return
          }

          try {
            await sleep(RECONNECT_BASE_MS * 2 ** attempt, controller.signal)
          } catch {
            return
          }
        }
      }
    }

    void run()

    return () => controller.abort()
  }, [sessionId, live])

  return { events, phase, error }
}
