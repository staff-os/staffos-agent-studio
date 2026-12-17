import { queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { del, get, post } from '@/service/base'

/**
 * [staffos] Client for the Managed Agents console endpoints.
 *
 * Same reasoning as `staffos/home/api.ts`: these use `service/base` rather than `consoleQuery`
 * because `packages/contracts/generated` is produced from upstream's OpenAPI schema and
 * enterprise routes are deliberately absent from it. The types below are therefore hand-written
 * and *are* the contract; `api/tests/unit_tests/staffos/managed/` is what holds the server to it.
 *
 * Paths are relative to `API_PREFIX` (`/console/api`), which is the whole reason the enterprise
 * console blueprint is mounted there -- bearer header, 401 refresh and re-login redirect all come
 * for free.
 */

/**
 * One token row. Never carries the secret: the server returns that exactly once, from the create
 * call, and `ManagedToken` in `api/staffos/managed/models.py` only ever stores its SHA-256.
 *
 * `prefix` is the leading characters of the plaintext, kept so a listing can say *which* token a
 * row is without being able to say what it was.
 */
export type ManagedToken = {
  id: string
  object: 'token'
  name: string
  prefix: string
  created_by: string | null
  last_used_at: string | null
  expires_at: string | null
  revoked_at: string | null
  created_at: string | null
}

/** The create response, which is the one place the plaintext exists. */
export type CreatedManagedToken = ManagedToken & { token: string }

export type CreateManagedTokenBody = {
  name: string
  /** Omitted means the token does not expire -- see `token_service.mint` for why that default. */
  expires_in_days?: number
}

type TokenListResponse = { data: ManagedToken[] }

/**
 * The shape every endpoint in this surface answers an error with. `reason` is the stable part
 * clients branch on; `message` is written for people and is free to change.
 */
export type ManagedErrorBody = { reason: string; message: string }

export const managedTokensQueryKey = ['staffos', 'managed', 'tokens'] as const

/**
 * Not cached beyond the mount. The list is short, the page is opened deliberately, and a stale
 * "last used" on a credential page is worth less than nothing -- it is one of the two columns
 * somebody opens this page to check.
 */
export const managedTokensQueryOptions = () =>
  queryOptions({
    queryKey: managedTokensQueryKey,
    // `silent` because this page renders its own answer for every way the call can fail, and
    // `service/base` otherwise raises a toast for any non-401. The 404 is the case that matters:
    // it is not a fault at all, so a red toast saying so would sit next to a panel explaining
    // that the deployment simply does not have the feature, and contradict it.
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<TokenListResponse>('/staffos/managed/tokens'),
    select: (response: TokenListResponse) => response.data,
    staleTime: 0,
    // Same reason: 404 is a state to render, not a failure to retry three times first.
    retry: false,
  })

export const createManagedToken = (body: CreateManagedTokenBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<CreatedManagedToken>('/staffos/managed/tokens', { body })

export const revokeManagedToken = (tokenId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedToken>(`/staffos/managed/tokens/${tokenId}/revoke`)

/**
 * Whether a failure is the surface being switched off rather than something going wrong.
 *
 * `managed_agents_required` answers 404 in that case, deliberately: a deployment without the
 * feature should look like one that never had it. The page renders an explanation instead of an
 * error, which is the "empty-state path" that decision was written against.
 */
export const isSurfaceDisabled = (error: unknown): boolean =>
  typeof error === 'object' &&
  error !== null &&
  'status' in error &&
  (error as { status: unknown }).status === 404

/** A token is live unless somebody stopped it or nobody renewed it. */
export const tokenState = (
  token: ManagedToken,
  now: number = Date.now(),
): 'active' | 'revoked' | 'expired' => {
  if (token.revoked_at) return 'revoked'
  if (token.expires_at && new Date(token.expires_at).getTime() <= now) return 'expired'
  return 'active'
}

// ------------------------------------------------------------------------ webhooks

/**
 * The session transitions this surface delivers, in the order the page lists them, which is the
 * order a session moves through them.
 *
 * Mirrors `DELIVERABLE_EVENTS` in `api/staffos/managed/webhooks.py`. The server refuses a
 * subscription to anything outside that tuple rather than storing it, precisely so a filter that
 * can never match cannot be mistaken for one that simply has not fired yet -- which means this
 * list drifting from the server's is a 400 at creation, not a webhook that silently goes quiet.
 */
export const DELIVERABLE_EVENTS = [
  'session.status_running',
  'session.status_idle',
  'session.status_terminated',
  'session.error',
] as const

export type DeliverableEvent = (typeof DELIVERABLE_EVENTS)[number]

/**
 * One webhook row. Never carries the signing secret.
 *
 * Unlike a token, the secret cannot be stored as a digest -- signing needs the key itself -- so
 * the server holds it and returns it only from the create call. That is also why these endpoints
 * are console-only and admin-gated: see `ManagedWebhook` in `api/staffos/managed/models.py`.
 *
 * `event_types` empty means every deliverable type rather than none. The server stores null for
 * that case, so a webhook subscribed to "everything" keeps meaning everything when a new type is
 * added, instead of freezing to whatever the list was on the day it was created.
 */
export type ManagedWebhook = {
  id: string
  object: 'webhook'
  name: string
  url: string
  event_types: string[]
  enabled: boolean
  last_delivered_at: string | null
  /** The HTTP status of the last attempt. Null until one has been made. */
  last_status: number | null
  last_error: string | null
  created_at: string | null
  updated_at: string | null
}

/** The create response, the one place the signing secret exists. */
export type CreatedManagedWebhook = ManagedWebhook & { secret: string }

export type CreateManagedWebhookBody = {
  name: string
  url: string
  /** Empty means every deliverable type -- see the note on `event_types` above. */
  event_types?: string[]
}

export type UpdateManagedWebhookBody = {
  name?: string
  url?: string
  event_types?: string[]
  enabled?: boolean
}

type WebhookListResponse = { data: ManagedWebhook[] }

export const managedWebhooksQueryKey = ['staffos', 'managed', 'webhooks'] as const

/** Not cached past the mount, for the same reason the token list is not: see above. */
export const managedWebhooksQueryOptions = () =>
  queryOptions({
    queryKey: managedWebhooksQueryKey,
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<WebhookListResponse>('/staffos/managed/webhooks'),
    select: (response: WebhookListResponse) => response.data,
    staleTime: 0,
    retry: false,
  })

export const createManagedWebhook = (body: CreateManagedWebhookBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<CreatedManagedWebhook>('/staffos/managed/webhooks', { body })

export const updateManagedWebhook = (webhookId: string, body: UpdateManagedWebhookBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedWebhook>(`/staffos/managed/webhooks/${webhookId}`, { body })

export const deleteManagedWebhook = (webhookId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  del<{ id: string; deleted: boolean }>(`/staffos/managed/webhooks/${webhookId}`)

/**
 * How the last delivery went, as one of four things a reader can act on.
 *
 * `never` is not a failure -- a webhook registered a minute ago has simply not had anything to
 * say yet -- and keeping it apart from `failed` is the difference between "check your endpoint"
 * and "wait". A recorded status outside 2xx is a failure even when no transport error was
 * captured: the receiver answered, it just refused.
 */
export const deliveryState = (hook: ManagedWebhook): 'never' | 'ok' | 'failed' | 'disabled' => {
  if (!hook.enabled) return 'disabled'
  if (hook.last_delivered_at === null && hook.last_status === null) return 'never'
  if (hook.last_status !== null && hook.last_status >= 200 && hook.last_status < 300) return 'ok'
  return 'failed'
}

// -------------------------------------------------------------------- environments

/**
 * A sandbox declaration, in Claude Managed Agents' vocabulary.
 *
 * Mirrors `EnvironmentSpec` in `api/staffos/managed/environment_spec.py`, which forbids unknown
 * fields -- a typo'd key is refused rather than stored, because an environment that reads as
 * configured and behaves as default is the failure mode hardest to see from outside. The server
 * fills every default in before storing, so a value read back is what will actually be built,
 * never what somebody typed.
 */
export type EnvironmentConfig = {
  type: 'container'
  /** Null means the deployment's default image. Otherwise one of `images` from the policy. */
  image: string | null
  setup_script: string | null
  networking: {
    type: 'unrestricted' | 'limited'
    /** A *declaration*, not a control -- the shared proxy is the only enforcement point. */
    allowed_hosts: string[]
    allow_package_managers: boolean
    allow_mcp_servers: boolean
  }
  /** Absent (null) means "the deployment default", never "unlimited". */
  resources: {
    memory_mb: number | null
    cpus: number | null
    pids_limit: number | null
  }
}

export type ManagedEnvironment = {
  id: string
  object: 'environment'
  name: string
  description: string | null
  config: EnvironmentConfig
  metadata: Record<string, unknown>
  /** Archived stops new sessions; the row stays readable because sessions still name it. */
  archived_at: string | null
  created_at: string | null
  updated_at: string | null
}

/**
 * What this deployment will honour, so the editor can offer a choice instead of free text.
 *
 * Both lists empty means "no policy configured", which is the shipped default and means
 * unrestricted -- not "nothing is allowed". They are always present for exactly that reason:
 * an absent key would be indistinguishable from a deployment that did not answer.
 */
export type ManagedEnvironmentPolicy = {
  object: 'environment_policy'
  images: string[]
  egress_allowed_hosts: string[]
  max_allowed_hosts: number
  max_setup_script_bytes: number
}

export type SaveManagedEnvironmentBody = {
  name?: string
  description?: string | null
  config?: Partial<EnvironmentConfig>
  metadata?: Record<string, unknown>
}

type EnvironmentListResponse = { data: ManagedEnvironment[]; next_cursor: string | null }

export const managedEnvironmentsQueryKey = ['staffos', 'managed', 'environments'] as const
export const managedEnvironmentPolicyQueryKey = [
  'staffos',
  'managed',
  'environment-policy',
] as const

export const managedEnvironmentsQueryOptions = (includeArchived: boolean) =>
  queryOptions({
    queryKey: [...managedEnvironmentsQueryKey, { includeArchived }] as const,
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      get<EnvironmentListResponse>(
        `/staffos/managed/environments${includeArchived ? '?include_archived=true' : ''}`,
        {},
      ),
    select: (response: EnvironmentListResponse) => response.data,
    staleTime: 0,
    retry: false,
  })

/**
 * Cached for the session, unlike the lists: this is one deployment's configuration, and it
 * changes when an operator restarts the API rather than when somebody uses the page.
 */
export const managedEnvironmentPolicyQueryOptions = () =>
  queryOptions({
    queryKey: managedEnvironmentPolicyQueryKey,
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      get<ManagedEnvironmentPolicy>('/staffos/managed/environments/policy'),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  })

export const createManagedEnvironment = (body: SaveManagedEnvironmentBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedEnvironment>('/staffos/managed/environments', { body })

export const updateManagedEnvironment = (environmentId: string, body: SaveManagedEnvironmentBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedEnvironment>(`/staffos/managed/environments/${environmentId}`, { body })

export const archiveManagedEnvironment = (environmentId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedEnvironment>(`/staffos/managed/environments/${environmentId}/archive`)

/**
 * Is `host` reachable under the deployment's egress set?
 *
 * A port of `_covered_by` in `environment_spec.py`, and it has to stay a port rather than a
 * simplification. A leading dot is Squid's `dstdomain` suffix syntax -- the deployment allowing
 * `.github.com` covers an environment declaring `api.github.com` -- so a plain string comparison
 * here would reject declarations the server accepts, which is worse than not checking at all:
 * the reader would believe a working host is forbidden.
 *
 * An empty set means egress is not restricted, so everything is covered.
 */
export const hostCoveredBy = (host: string, allowed: readonly string[]): boolean => {
  if (allowed.length === 0) return true
  if (allowed.includes(host)) return true

  return allowed.some(
    (entry) => entry.startsWith('.') && (host === entry.slice(1) || host.endsWith(entry)),
  )
}

/** Normalises the way `NetworkingSpec._normalise` does, so the page and the server agree. */
export const normaliseHosts = (raw: string): string[] => {
  const seen = new Set<string>()

  return raw
    .split(/[\s,]+/)
    .map((token) => token.trim().toLowerCase().replace(/^\*+/, ''))
    .filter((host) => {
      if (!host || seen.has(host)) return false
      seen.add(host)
      return true
    })
}

// ----------------------------------------------------------------------- triggers

/**
 * One scheduled session.
 *
 * `enabled` is derived on the server rather than stored: the switch lives in `next_run_at`, so a
 * disabled trigger cannot be picked up by the poller whatever else is wrong with the query. A
 * client reads a boolean and does not have to know that.
 */
export type ManagedTrigger = {
  id: string
  object: 'trigger'
  name: string
  agent: { id: string; config_version_id: string | null }
  environment_id: string | null
  cron_expression: string
  timezone: string
  /** The events the created session starts with. At least one, or it would go idle immediately. */
  events: Record<string, unknown>[]
  budget: SessionBudget | null
  metadata: Record<string, unknown>
  enabled: boolean
  next_run_at: string | null
  last_run_at: string | null
  last_session_id: string | null
  last_error: string | null
  created_at: string | null
  updated_at: string | null
}

/**
 * The spend limit, in Claude Managed Agents' vocabulary.
 *
 * `amount` is **integer minor units as a string** -- cents, not dollars, and a string rather than
 * a number. See `api/staffos/managed/budget.py`: a float loses cents at scale and JSON has only
 * the one numeric type, so the string is what keeps the value exact across the wire.
 */
export type SessionBudget = {
  type: 'limit'
  max_list_cost: { amount: string; currency: string }
}

export type CreateManagedTriggerBody = {
  name: string
  agent_id: string
  cron_expression: string
  events: Record<string, unknown>[]
  timezone?: string
  environment_id?: string | null
  budget?: SessionBudget | null
  enabled?: boolean
}

export type UpdateManagedTriggerBody = {
  name?: string
  cron_expression?: string
  timezone?: string
  events?: Record<string, unknown>[]
  budget?: SessionBudget | null
  enabled?: boolean
}

type TriggerListResponse = { data: ManagedTrigger[] }

export const managedTriggersQueryKey = ['staffos', 'managed', 'triggers'] as const

export const managedTriggersQueryOptions = () =>
  queryOptions({
    queryKey: managedTriggersQueryKey,
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<TriggerListResponse>('/staffos/managed/triggers'),
    select: (response: TriggerListResponse) => response.data,
    staleTime: 0,
    retry: false,
  })

export const createManagedTrigger = (body: CreateManagedTriggerBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedTrigger>('/staffos/managed/triggers', { body })

export const updateManagedTrigger = (triggerId: string, body: UpdateManagedTriggerBody) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedTrigger>(`/staffos/managed/triggers/${triggerId}`, { body })

export const deleteManagedTrigger = (triggerId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  del<{ id: string; deleted: boolean }>(`/staffos/managed/triggers/${triggerId}`)

/**
 * The one event a scheduled prompt actually is.
 *
 * `events` is a list of arbitrary event documents, and the editor offers a prompt box instead of
 * that list because a cron trigger almost always says one thing to an agent. `triggerPrompt`
 * below is the other half: anything that is *not* this exact shape is left alone rather than
 * flattened into a textarea that would silently drop the rest of it on the next save.
 */
export const promptEvent = (text: string): Record<string, unknown> => ({
  type: 'user.message',
  content: [{ type: 'text', text }],
})

/**
 * The prompt text of a trigger, when its events are exactly one text message; null otherwise.
 *
 * Null is what tells the editor to keep the stored document and show it read-only. Guessing --
 * concatenating the text parts of several events, say -- would round-trip to something the
 * author did not write.
 */
export const triggerPrompt = (events: readonly Record<string, unknown>[]): string | null => {
  if (events.length !== 1) return null

  const [event] = events
  if (event?.type !== 'user.message') return null

  const content = event.content
  if (!Array.isArray(content) || content.length !== 1) return null

  const [part] = content as { type?: unknown; text?: unknown }[]

  return part?.type === 'text' && typeof part.text === 'string' ? part.text : null
}

/**
 * Money in, money out -- as exact decimal strings, never through a float.
 *
 * The server stores integer minor units as a string for the reason its own module gives: a
 * binary float accumulating a hundred prices is off by an amount nobody can explain to a
 * customer. Parsing "25.10" with `Number` and multiplying by 100 gives 2509.999... on the way
 * in, so these do the shift by moving the decimal point in the text.
 *
 * Returns null for anything that is not a non-negative decimal, which the caller renders as a
 * validation message rather than sending.
 */
export const toMinorUnits = (major: string, exponent = 2): string | null => {
  const text = major.trim()
  if (!/^\d+(?:\.\d+)?$/.test(text)) return null

  const [whole, fraction = ''] = text.split('.')
  if (fraction.length > exponent) return null

  const digits = `${whole}${fraction.padEnd(exponent, '0')}`.replace(/^0+(?=\d)/, '')

  return digits === '' ? '0' : digits
}

/** The inverse, for showing a stored amount in an editor. */
export const toMajorUnits = (minor: string, exponent = 2): string => {
  const digits = minor.trim().replace(/^0+(?=\d)/, '')
  if (!/^\d+$/.test(digits)) return ''
  if (exponent === 0) return digits

  const padded = digits.padStart(exponent + 1, '0')

  return `${padded.slice(0, -exponent)}.${padded.slice(-exponent)}`
}

// ----------------------------------------------------------------------- sessions

/**
 * The session lifecycle, mirroring `ManagedSessionStatus` on the server.
 *
 * `archived` is deliberately not one of these: archiving is a timestamp on the row, not a state,
 * because an archived session that was mid-turn still has to report what it was doing.
 */
export const SESSION_STATUSES = ['idle', 'running', 'rescheduling', 'terminated'] as const

export type SessionStatus = (typeof SESSION_STATUSES)[number]

export type ManagedSession = {
  id: string
  object: 'session'
  agent: { id: string; version_id: string | null; version_kind: string | null }
  environment_id: string | null
  status: SessionStatus
  stop_reason: string | null
  title: string | null
  metadata: Record<string, unknown>
  budget: SessionBudget | null
  usage: Record<string, unknown>
  /** The highest event cursor written for this session. Dense, per session, starting at 1. */
  event_seq: number
  archived_at: string | null
  created_at: string | null
  updated_at: string | null
}

/**
 * One event. `seq` is the cursor -- dense per session, which is what makes "everything after N"
 * an exact request rather than a guess. Everything beyond these four keys is the event's own
 * payload, flattened in by `event_to_dict`, so the type stays open.
 */
export type ManagedSessionEvent = {
  id: string
  seq: number
  type: string
  created_at: string | null
  run_id?: string
  [key: string]: unknown
}

type SessionListResponse = { data: ManagedSession[]; next_cursor: string | null }
type EventListResponse = { data: ManagedSessionEvent[] }

export const managedSessionsQueryKey = ['staffos', 'managed', 'sessions'] as const

export type SessionFilters = { status: SessionStatus | 'all'; includeArchived: boolean }

export const managedSessionsQueryOptions = (filters: SessionFilters) =>
  queryOptions({
    queryKey: [...managedSessionsQueryKey, filters] as const,
    queryFn: () => {
      const params = new URLSearchParams()
      if (filters.status !== 'all') params.set('status', filters.status)
      if (filters.includeArchived) params.set('include_archived', 'true')
      const query = params.toString()

      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      return get<SessionListResponse>(
        `/staffos/managed/sessions${query ? `?${query}` : ''}`,
        {},
      )
    },
    select: (response: SessionListResponse) => response.data,
    staleTime: 0,
    retry: false,
  })

export const cancelManagedSession = (sessionId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedSession>(`/staffos/managed/sessions/${sessionId}/cancel`)

export const archiveManagedSession = (sessionId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<ManagedSession>(`/staffos/managed/sessions/${sessionId}/archive`)

/** One page of history. The caller pages from the last seq it actually kept -- see `replayEvents`. */
export const listManagedSessionEvents = (sessionId: string, after: number, limit = 100) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  get<EventListResponse>(
    `/staffos/managed/sessions/${sessionId}/events?after=${after}&limit=${limit}`,
    {},
  )

/**
 * The whole history, paged.
 *
 * Each page is asked for from the last seq actually collected rather than from `page * limit`,
 * so a page that comes back shorter than asked (a write landing mid-read) cannot make the next
 * request skip events. Same rule as the SDKs' `replay`.
 */
export const replayEvents = async (
  sessionId: string,
  after = 0,
  limit = 100,
): Promise<ManagedSessionEvent[]> => {
  const collected: ManagedSessionEvent[] = []
  let cursor = after

  // Bounded so a server that never returns an empty page cannot spin here forever.
  for (let page = 0; page < 200; page += 1) {
    const { data } = await listManagedSessionEvents(sessionId, cursor, limit)
    if (data.length === 0) break

    collected.push(...data)
    cursor = data[data.length - 1]!.seq
    if (data.length < limit) break
  }

  return collected
}

/** Whether a session is doing something, i.e. whether there is anything to stream. */
export const isSessionLive = (session: ManagedSession): boolean =>
  session.status === 'running' || session.status === 'rescheduling'
