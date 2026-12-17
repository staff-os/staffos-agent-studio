/**
 * A thin client for the StaffOS Managed Agents API.
 *
 * Thin is the design. This is a transport and a cursor, not a framework: it speaks the HTTP the
 * server already documents and hands back the server's JSON unchanged. The types below describe
 * the fields you will actually reach for and allow the rest through, so a field the server adds
 * is readable today rather than after somebody regenerates a model.
 *
 * No dependencies: `fetch` is built in everywhere this is meant to run (Node 18+, Deno, Bun, the
 * browser), and reading an SSE stream is a few lines over the response body.
 *
 * The interesting part is resuming. Every event carries a `seq` that is dense and total within
 * one session, so following a session is: stream, remember the last `seq`, and reconnect with
 * that number after any interruption. `follow` is that loop.
 */

export type Json = Record<string, unknown>

export type ManagedEvent = {
  id: string
  seq: number
  type: string
  data?: Json | null
  run_id?: string | null
  created_at?: string
} & Json

export type ManagedSession = {
  id: string
  object: 'session'
  status: 'idle' | 'running' | 'rescheduling' | 'terminated'
  stop_reason?: string | null
} & Json

export type Page<T> = { data: T[]; next_cursor?: string | null }

/** A non-2xx response. Branch on `reason`, never on `message`, which is written for people. */
export class ManagedAgentsError extends Error {
  constructor(
    readonly status: number,
    readonly reason: string,
    override readonly message: string,
  ) {
    super(`${status} ${reason}: ${message}`)
    this.name = 'ManagedAgentsError'
  }
}

export type ClientOptions = {
  /** The managed API root, normally `https://<host>/staffos/api/v1/managed`. */
  baseUrl: string
  token: string
  /** Swappable for tests and for runtimes that wrap fetch (proxies, tracing). */
  fetch?: typeof globalThis.fetch
}

export class ManagedAgentsClient {
  private readonly baseUrl: string
  private readonly token: string
  private readonly doFetch: typeof globalThis.fetch

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '')
    this.token = options.token
    this.doFetch = options.fetch ?? globalThis.fetch.bind(globalThis)
  }

  // --------------------------------------------------------------- transport

  private async request<T>(
    method: string,
    path: string,
    init: { body?: unknown; params?: Record<string, string | number | undefined> } = {},
  ): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`)
    for (const [key, value] of Object.entries(init.params ?? {}))
      // Omitted rather than sent as "undefined": a parameter the caller did not set should be
      // absent, not present with a string that happens to look like a value.
      if (value !== undefined) url.searchParams.set(key, String(value))

    const response = await this.doFetch(url.toString(), {
      method,
      headers: {
        Authorization: `Bearer ${this.token}`,
        Accept: 'application/json',
        ...(init.body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    })

    const text = await response.text()
    const payload = text ? (JSON.parse(text) as Json) : {}
    if (!response.ok)
      throw new ManagedAgentsError(
        response.status,
        (payload.reason as string) ?? 'http_error',
        (payload.message as string) ?? response.statusText,
      )
    return payload as T
  }

  // ---------------------------------------------------------------- sessions

  /**
   * Create a session, optionally starting it in the same call.
   *
   * `message` is the common case spelled out: it becomes one `user.message` event. Pass
   * `initialEvents` instead when you need the full event vocabulary.
   */
  createSession(
    agentId: string,
    options: {
      message?: string
      environmentId?: string
      title?: string
      metadata?: Json
      budget?: Json
      initialEvents?: Json[]
    } = {},
  ): Promise<ManagedSession> {
    if (options.message !== undefined && options.initialEvents !== undefined)
      throw new Error('pass message or initialEvents, not both')

    const initial =
      options.message === undefined
        ? options.initialEvents
        : [{ type: 'user.message', content: [{ type: 'text', text: options.message }] }]

    return this.request('POST', '/sessions', {
      body: withoutUndefined({
        agent_id: agentId,
        environment_id: options.environmentId,
        title: options.title,
        metadata: options.metadata,
        budget: options.budget,
        initial_events: initial,
      }),
    })
  }

  getSession(sessionId: string): Promise<ManagedSession> {
    return this.request('GET', `/sessions/${sessionId}`)
  }

  listSessions(
    options: { status?: string; after?: string; limit?: number } = {},
  ): Promise<Page<ManagedSession>> {
    return this.request('GET', '/sessions', { params: { ...options } })
  }

  updateSession(sessionId: string, fields: Json): Promise<ManagedSession> {
    return this.request('POST', `/sessions/${sessionId}`, { body: fields })
  }

  /** Send one user message. 409 `session_busy` while a turn is already running. */
  send(sessionId: string, message: string): Promise<{ events: ManagedEvent[] }> {
    return this.sendEvents(sessionId, [
      { type: 'user.message', content: [{ type: 'text', text: message }] },
    ])
  }

  sendEvents(sessionId: string, events: Json[]): Promise<{ events: ManagedEvent[] }> {
    return this.request('POST', `/sessions/${sessionId}/events`, { body: { events } })
  }

  cancel(sessionId: string): Promise<Json> {
    return this.request('POST', `/sessions/${sessionId}/cancel`)
  }

  archive(sessionId: string): Promise<ManagedSession> {
    return this.request('POST', `/sessions/${sessionId}/archive`)
  }

  // ------------------------------------------------------------------ events

  /** One page of history from a cursor. `after: 0` is the beginning. */
  listEvents(
    sessionId: string,
    options: { after?: number; limit?: number } = {},
  ): Promise<Page<ManagedEvent>> {
    return this.request('GET', `/sessions/${sessionId}/events`, {
      params: { after: options.after ?? 0, limit: options.limit ?? 100 },
    })
  }

  /** Every event from a cursor to the present, paging as needed. Ends when the history does. */
  async *replay(sessionId: string, after = 0): AsyncGenerator<ManagedEvent> {
    let cursor = after
    for (;;) {
      const page = await this.listEvents(sessionId, { after: cursor })
      if (!page.data?.length) return
      for (const event of page.data) {
        yield event
        cursor = event.seq
      }
    }
  }

  /**
   * One SSE connection, yielding events until the server closes it.
   *
   * Throws on a dropped connection rather than hiding it -- `follow` is the loop that
   * reconnects, so a caller who wants the simple thing gets it and a caller who needs to know
   * about disconnections still can.
   */
  async *stream(sessionId: string, after = 0, signal?: AbortSignal): AsyncGenerator<ManagedEvent> {
    const response = await this.doFetch(
      `${this.baseUrl}/sessions/${sessionId}/events/stream?after=${after}`,
      {
        headers: { Authorization: `Bearer ${this.token}`, Accept: 'text/event-stream' },
        signal,
      },
    )
    if (!response.ok || !response.body) {
      const text = await response.text().catch(() => '')
      const payload = text ? (JSON.parse(text) as Json) : {}
      throw new ManagedAgentsError(
        response.status,
        (payload.reason as string) ?? 'http_error',
        (payload.message as string) ?? response.statusText,
      )
    }

    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    // Chunks do not arrive on event boundaries, so a partial line has to survive until the rest
    // of it turns up. Splitting each chunk on its own is the classic way to lose an event.
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      buffer += value
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      for (const line of lines)
        // Only the data line matters: id and event repeat what the JSON already carries, and
        // SSE comments (":" keepalives) are not events.
        if (line.startsWith('data:')) yield JSON.parse(line.slice(5).trim()) as ManagedEvent
    }
  }

  /**
   * Follow a session across disconnections, never repeating and never skipping.
   *
   * The cursor is what makes this safe: after an interruption it reconnects with the last `seq`
   * it actually yielded, so a connection that dropped mid-turn resumes where the caller's own
   * processing got to -- not where the server thought it was.
   *
   * Stops when the session reaches a state that produces nothing more.
   */
  async *follow(
    sessionId: string,
    options: {
      after?: number
      reconnectDelayMs?: number
      maxReconnects?: number
      signal?: AbortSignal
    } = {},
  ): AsyncGenerator<ManagedEvent> {
    let cursor = options.after ?? 0
    let attempts = 0
    const delay = options.reconnectDelayMs ?? 1000
    const limit = options.maxReconnects ?? 10

    for (;;) {
      try {
        for await (const event of this.stream(sessionId, cursor, options.signal)) {
          attempts = 0
          cursor = event.seq
          yield event
          if (event.type === 'session.status_idle' || event.type === 'session.status_terminated')
            return
        }
        return
      } catch (error) {
        // An error the server chose to send -- a bad token, a session that is gone -- is not
        // something a retry will fix.
        if (error instanceof ManagedAgentsError) throw error
        if (options.signal?.aborted) return
        attempts += 1
        if (attempts > limit) throw error
        await new Promise((resolve) => setTimeout(resolve, delay * attempts))
      }
    }
  }

  // ------------------------------------------------------------ environments

  createEnvironment(name: string, config?: Json, fields: Json = {}): Promise<Json> {
    return this.request('POST', '/environments', {
      body: withoutUndefined({ name, config, ...fields }),
    })
  }

  getEnvironment(environmentId: string): Promise<Json> {
    return this.request('GET', `/environments/${environmentId}`)
  }

  listEnvironments(options: { after?: string; limit?: number } = {}): Promise<Page<Json>> {
    return this.request('GET', '/environments', { params: { ...options } })
  }

  updateEnvironment(environmentId: string, fields: Json): Promise<Json> {
    return this.request('POST', `/environments/${environmentId}`, { body: fields })
  }

  archiveEnvironment(environmentId: string): Promise<Json> {
    return this.request('POST', `/environments/${environmentId}/archive`)
  }

  // ---------------------------------------------------------------- triggers

  createTrigger(
    name: string,
    agentId: string,
    cronExpression: string,
    events: Json[],
    fields: Json = {},
  ): Promise<Json> {
    return this.request('POST', '/triggers', {
      body: withoutUndefined({
        name,
        agent_id: agentId,
        cron_expression: cronExpression,
        events,
        ...fields,
      }),
    })
  }

  getTrigger(triggerId: string): Promise<Json> {
    return this.request('GET', `/triggers/${triggerId}`)
  }

  listTriggers(options: { after?: string; limit?: number } = {}): Promise<Page<Json>> {
    return this.request('GET', '/triggers', { params: { ...options } })
  }

  updateTrigger(triggerId: string, fields: Json): Promise<Json> {
    return this.request('POST', `/triggers/${triggerId}`, { body: fields })
  }

  deleteTrigger(triggerId: string): Promise<Json> {
    return this.request('DELETE', `/triggers/${triggerId}`)
  }
}

/**
 * Omit unset fields rather than sending nulls.
 *
 * The server reads an explicit null as "clear this" on some resources, so sending one for a
 * field the caller never mentioned would erase it.
 */
function withoutUndefined(fields: Json): Json {
  return Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined))
}
