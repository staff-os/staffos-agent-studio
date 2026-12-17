import type { ManagedSessionEvent } from './api'
import { API_PREFIX } from '@/config'

/**
 * [staffos] Reading the session event stream.
 *
 * `EventSource` is not usable here even though this is exactly what it is for: it cannot set
 * `Last-Event-ID` on the first connection, and the resume cursor is the whole point of this
 * stream. The console API authenticates with cookies rather than a bearer header, so `fetch`
 * with `credentials: 'include'` gets the same access without reimplementing auth -- and it also
 * gives an `AbortSignal`, which a drawer that can be closed mid-turn needs.
 *
 * The parser is separate from the transport because the bug this code exists to avoid is a
 * parsing one: chunk boundaries fall wherever TCP puts them, so a frame is routinely split
 * across two reads. Anything that parses each chunk independently loses those events, and loses
 * them only under load -- which is when somebody is watching.
 */

export type SseFrame = { id?: string; event?: string; data: string }

const parseFrame = (raw: string): SseFrame | null => {
  const dataLines: string[] = []
  let id: string | undefined
  let event: string | undefined

  for (const line of raw.split(/\r?\n/)) {
    // A comment line (`: keep-alive`) carries no field and must not be read as data.
    if (line.startsWith(':') || line.trim() === '') continue

    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    // The spec strips exactly one leading space after the colon, not all whitespace.
    const rest = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '')

    if (field === 'data') dataLines.push(rest)
    else if (field === 'id') id = rest
    else if (field === 'event') event = rest
  }

  // Several `data:` lines in one frame join with a newline, per the spec.
  return dataLines.length > 0 ? { id, event, data: dataLines.join('\n') } : null
}

/**
 * A stateful parser: feed it chunks, get back whole frames.
 *
 * Holds the trailing partial frame until the rest of it arrives. `pending` reports what is still
 * held, which is how a caller can tell a stream that ended cleanly from one that was cut
 * mid-frame.
 */
export const createSseParser = () => {
  let buffer = ''

  return {
    push(chunk: string): SseFrame[] {
      buffer += chunk
      const frames: SseFrame[] = []

      // Frames are separated by a blank line. Split on the separator, keep the remainder.
      const parts = buffer.split(/\r?\n\r?\n/)
      buffer = parts.pop() ?? ''

      for (const part of parts) {
        const frame = parseFrame(part)
        if (frame) frames.push(frame)
      }

      return frames
    },
    /** What is still buffered, if anything. A clean stream ends with this empty. */
    pending: () => buffer,
  }
}

/** A frame whose data is not a JSON event is skipped rather than crashing the feed. */
const readEvent = (frame: SseFrame): ManagedSessionEvent | null => {
  try {
    const parsed: unknown = JSON.parse(frame.data)
    if (typeof parsed !== 'object' || parsed === null) return null

    const event = parsed as ManagedSessionEvent

    return typeof event.seq === 'number' ? event : null
  } catch {
    return null
  }
}

/** Raised when the server answered rather than the connection failing. Never worth retrying. */
export class SessionStreamRefused extends Error {
  readonly status: number

  constructor(status: number) {
    super(`the session event stream answered ${status}`)
    this.name = 'SessionStreamRefused'
    this.status = status
  }
}

export type StreamOptions = {
  after: number
  signal: AbortSignal
  onEvent: (event: ManagedSessionEvent) => void
}

/**
 * Open one stream and pump events into `onEvent` until it ends or is aborted.
 *
 * Resolves when the server closes the stream, which it does once the session is idle or
 * terminated *and* everything up to that point has been delivered. Rejects for a transport
 * failure, and throws `SessionStreamRefused` for a status the server chose -- the caller retries
 * the first and not the second.
 */
export const streamSessionEvents = async (
  sessionId: string,
  { after, signal, onEvent }: StreamOptions,
): Promise<void> => {
  // oxlint-disable-next-line no-restricted-globals -- SSE event stream; generated clients only do JSON request/response
  const response = await fetch(
    `${API_PREFIX}/staffos/managed/sessions/${sessionId}/events/stream?after=${after}`,
    {
      credentials: 'include',
      headers: { Accept: 'text/event-stream', 'Last-Event-ID': String(after) },
      signal,
    },
  )

  if (!response.ok) throw new SessionStreamRefused(response.status)
  if (!response.body) return

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parser = createSseParser()

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break

      // `stream: true` so a multi-byte character split across two reads is not mangled.
      for (const frame of parser.push(decoder.decode(value, { stream: true }))) {
        const event = readEvent(frame)
        if (event) onEvent(event)
      }
    }
  } finally {
    reader.releaseLock()
  }
}
