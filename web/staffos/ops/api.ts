import { keepPreviousData, queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { get, post, put } from '@/service/base'

/**
 * [staffos] Client for `api/controllers/staffos/ops.py`.
 *
 * `service/base` rather than `consoleQuery`, for the reason `staffos/migration/api.ts` gives: the
 * generated contracts come from upstream's OpenAPI schema and enterprise routes are absent from
 * it. The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/ops/`
 * holds the server to it.
 *
 * Every query polls every 30 s while the page is open. The server caches each answer for 15–30 s,
 * so polling faster would only re-read the cache.
 */

export type OpsRange = '24h' | '7d' | '30d'
export type SubjectType = 'app' | 'agent'
export type Severity = 'critical' | 'warning' | 'info'
export type SubjectStatus = Severity | 'ok' | 'idle'
export type ComponentStatus = 'ok' | 'slow' | 'down' | 'unknown'

export type Totals = {
  runs: number
  succeeded: number
  failed: number
  stopped: number
  paused: number
  success_rate: number | null
  p95: number | null
  avg_latency: number | null
  tokens: number
}

export type Summary = {
  range: OpsRange
  current: Totals & {
    active_subjects: number
    total_subjects: number
    active_users: number | null
  }
  previous: Totals
}

export type TrendPoint = Totals & { t: number }
export type Trends = { range: OpsRange; granularity: 'hour' | 'day'; points: TrendPoint[] }

export type SubjectRef = { type: SubjectType; id: string; name: string; mode: string }

export type SubjectRow = Totals &
  SubjectRef & {
    icon_type: string | null
    icon: string | null
    icon_background: string | null
    status: SubjectStatus
    last_run_hour: number | null
    series: number[]
  }
export type Subjects = {
  range: OpsRange
  granularity: 'hour' | 'day'
  data: SubjectRow[]
  /** Idle rows past the server's cap; anything that ran or is alerting is always in `data`. */
  idle_omitted: number
}

export type StuckRun = {
  run_id: string
  app_id: string
  triggered_from: string
  started_at: number | null
  minutes: number
  subject: SubjectRef | null
}
export type Live = {
  workflows: { running: number; paused: number; stuck_total: number; stuck: StuckRun[] }
  human_input: {
    waiting: number
    oldest_at: number | null
    by_app: {
      app_id: string
      count: number
      oldest_at: number | null
      subject: SubjectRef | null
    }[]
  }
  managed: {
    running: number
    queued_turns: number
    oldest_queued_at: number | null
    budget_stopped: {
      session_id: string
      agent_id: string
      title: string
      stopped_at: number | null
      subject: SubjectRef | null
    }[]
  }
  queues: { queue: string; length: number }[] | null
  generated_at: number
}

export type Component = {
  component: string
  status: ComponentStatus
  latency_ms: number | null
  detail: string
  age_s?: number
}
export type Health = { components: Component[]; generated_at: number }

export type AlertKind =
  | 'failure_spike'
  | 'latency_regression'
  | 'stuck_run'
  | 'human_input_backlog'
  | 'queue_backlog'
  | 'turn_backlog'
  | 'budget_stopped'
  | 'component_down'
  | 'component_slow'
export type Person = { id: string; name: string }

/** What `staffos.ops.alert_store` knows about an alert; all `null` until the beat task saw it. */
export type AlertState = {
  id: string | null
  first_seen_at: number | null
  acknowledged_by: Person | null
  acknowledged_at: number | null
  silenced_until: number | null
  silenced_by: Person | null
}
export type Alert = AlertState & {
  kind: AlertKind
  severity: Severity
  subject: SubjectRef | null
  values: Record<string, string | number | null | undefined>
  fingerprint: string
}
export type Alerts = { data: Alert[]; silenced: Alert[]; generated_at: number }
export type AlertHistoryItem = Alert & {
  last_seen_at: number
  resolved_at: number | null
  notified_at: number | null
}
export type AlertHistory = { data: AlertHistoryItem[]; generated_at: number }
export type AlertAction =
  | { action: 'acknowledge' }
  | { action: 'silence'; minutes: SilenceMinutes }
  | { action: 'unsilence' }
export const SILENCE_CHOICES = [60, 240, 1440, 10080] as const
export type SilenceMinutes = (typeof SILENCE_CHOICES)[number]

export type ModelRow = {
  provider: string
  model: string
  calls: number
  failed: number
  failure_rate: number | null
  tokens: number
  p95: number | null
  avg_latency: number | null
}
export type Models = { range: OpsRange; data: ModelRow[] }

export type Thresholds = {
  failure_min: number
  failure_rate: number
  latency_factor: number
  latency_min_runs: number
  stuck_minutes: number
  stuck_factor: number
  human_input_wait_minutes: number
  queue_backlog: number
  turn_wait_minutes: number
}
export type Notification = {
  enabled: boolean
  min_severity: Severity
  /** `null` means every owner and admin of the workspace. */
  recipients: string[] | null
}
export type OpsSettings = {
  thresholds: Thresholds
  defaults: Thresholds
  notification: Notification
  mail_ready: boolean
  admins: (Person & { email: string })[]
}

export type StopResult = { signalled: boolean; forced: boolean; status: string }

const BASE = '/staffos/ops'
const POLL_MS = 30_000

export const opsKeys = {
  all: ['staffos', 'ops'] as const,
  ranged: (name: string, range: OpsRange, includeDebugger: boolean) =>
    ['staffos', 'ops', name, range, includeDebugger] as const,
  plain: (name: string) => ['staffos', 'ops', name] as const,
}

const query = (range: OpsRange, includeDebugger: boolean) =>
  `range=${range}${includeDebugger ? '&include_debugger=true' : ''}`

const ranged = <T>(name: string, range: OpsRange, includeDebugger: boolean) =>
  queryOptions({
    queryKey: opsKeys.ranged(name, range, includeDebugger),
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<T>(`${BASE}/${name}?${query(range, includeDebugger)}`),
    placeholderData: keepPreviousData,
    refetchInterval: POLL_MS,
    retry: false,
  })

const plain = <T>(name: string) =>
  queryOptions({
    queryKey: opsKeys.plain(name),
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<T>(`${BASE}/${name}`),
    refetchInterval: POLL_MS,
    retry: false,
  })

export const summaryQueryOptions = (range: OpsRange, includeDebugger: boolean) =>
  ranged<Summary>('summary', range, includeDebugger)
export const trendsQueryOptions = (range: OpsRange, includeDebugger: boolean) =>
  ranged<Trends>('trends', range, includeDebugger)
export const subjectsQueryOptions = (range: OpsRange, includeDebugger: boolean) =>
  ranged<Subjects>('subjects', range, includeDebugger)
export const liveQueryOptions = () => plain<Live>('live')
export const healthQueryOptions = () => plain<Health>('health')
export const alertsQueryOptions = () => plain<Alerts>('alerts')
export const alertHistoryQueryOptions = () => plain<AlertHistory>('alerts/history')
export const modelsQueryOptions = (range: OpsRange, includeDebugger: boolean) =>
  ranged<Models>('models', range, includeDebugger)
export const settingsQueryOptions = () =>
  queryOptions({
    queryKey: opsKeys.plain('settings'),
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<OpsSettings>(`${BASE}/settings`),
  })

export const actOnAlert = (fingerprint: string, action: AlertAction) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<{ result: string }>(
    `${BASE}/alerts/actions`,
    { body: { fingerprint, ...action } },
  )
export const saveSettings = (body: { thresholds: Thresholds; notification: Notification }) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  put<OpsSettings>(`${BASE}/settings`, { body })
export const stopRun = (runId: string, force: boolean) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<StopResult>(`${BASE}/runs/${runId}/stop`, { body: { force } })

/** Where a subject's own monitoring lives in the console. */
export const subjectHref = (subject: SubjectRef, page: 'overview' | 'logs' = 'overview') =>
  subject.type === 'agent'
    ? `/agents/${subject.id}/${page === 'logs' ? 'logs' : 'monitoring'}`
    : `/app/${subject.id}/${page === 'logs' ? 'logs' : 'overview'}`
