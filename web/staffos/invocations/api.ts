import { keepPreviousData, queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { get } from '@/service/base'

/**
 * [staffos] Client for `api/controllers/staffos/invocations_api.py`.
 *
 * `service/base` rather than `consoleQuery` for the same reason as `staffos/audit/api.ts`: the
 * generated contracts come from upstream's OpenAPI schema, which has no enterprise routes. The
 * types below are hand-written and are the contract; `api/tests/unit_tests/staffos/invocations/`
 * holds the server to it.
 */

export type InvocationSource =
  | 'webapp'
  | 'api'
  | 'explore'
  | 'debug'
  | 'trigger'
  | 'managed'
  | 'other'
export type InvocationStatus = 'succeeded' | 'failed' | 'stopped' | 'running'

export const INVOCATION_SOURCES: readonly InvocationSource[] = [
  'webapp',
  'api',
  'explore',
  'debug',
  'trigger',
  'managed',
  'other',
]
export const INVOCATION_STATUSES: readonly InvocationStatus[] = [
  'succeeded',
  'failed',
  'stopped',
  'running',
]

export type OperatorKind = 'account' | 'portal_user' | 'end_user' | 'managed_session' | ''

export type Invocation = {
  id: string
  kind: 'message' | 'workflow_run' | 'managed_turn'
  created_at: string
  app: { id: string | null; name: string; mode: string }
  source: InvocationSource
  status: InvocationStatus
  /** Seconds; null while a run is still going, or where nothing measured it. */
  elapsed: number | null
  /** Null for managed turns, whose tokens the agent backend keeps. */
  tokens: number | null
  operator: { kind: OperatorKind; id: string | null; name: string; detail: string }
  error: string
}

export type InvocationPage = {
  data: Invocation[]
  total: number
  page: number
  limit: number
  default_days: number
}

/**
 * The filters as the page holds them. Dates are the `yyyy-mm-dd` of a date input, in the
 * viewer's own time zone, and both ends are inclusive. With neither date the server covers the
 * last `default_days` days.
 */
export type InvocationFilters = {
  keyword: string
  source: InvocationSource | ''
  status: InvocationStatus | ''
  since: string
  until: string
}

export const EMPTY_FILTERS: InvocationFilters = {
  keyword: '',
  source: '',
  status: '',
  since: '',
  until: '',
}

export const PAGE_SIZE = 20

/** The server's `{code}` on a refusal, kept so the page can tell "switched off" from a failure. */
export class InvocationRequestError extends Error {
  readonly status: number
  readonly code: string | undefined

  constructor(status: number, code: string | undefined) {
    super(code ?? `HTTP ${status}`)
    this.name = 'InvocationRequestError'
    this.status = status
    this.code = code
  }
}

async function withCode<T>(call: Promise<T>): Promise<T> {
  try {
    return await call
  } catch (error) {
    if (!(error instanceof Response)) throw error
    const body = (await error
      .clone()
      .json()
      .catch(() => null)) as { code?: unknown } | null
    throw new InvocationRequestError(
      error.status,
      typeof body?.code === 'string' ? body.code : undefined,
    )
  }
}

export const isInvocationLogDisabled = (error: unknown): boolean =>
  error instanceof InvocationRequestError && error.code === 'invocation_log_disabled'

export const isInvocationLogForbidden = (error: unknown): boolean =>
  error instanceof InvocationRequestError && error.status === 403

/** Local midnight at the start of `date`, as the instant the server compares against. */
const startOfDay = (date: string, plusDays = 0) => {
  const [year, month, day] = date.split('-').map(Number)
  return new Date(year!, month! - 1, day! + plusDays).toISOString()
}

export function invocationQueryString(filters: InvocationFilters, page?: number): string {
  const params = new URLSearchParams()
  if (page !== undefined) {
    params.set('page', String(page))
    params.set('limit', String(PAGE_SIZE))
  }
  const keyword = filters.keyword.trim()
  if (keyword) params.set('keyword', keyword)
  if (filters.source) params.set('source', filters.source)
  if (filters.status) params.set('status', filters.status)
  if (filters.since) params.set('since', startOfDay(filters.since))
  // The server's upper bound is exclusive, so an inclusive "until" day ends at the next midnight.
  if (filters.until) params.set('until', startOfDay(filters.until, 1))
  return params.toString()
}

const BASE = '/staffos/invocations'

export const invocationKeys = {
  all: ['staffos', 'invocations'] as const,
  page: (filters: InvocationFilters, page: number) =>
    ['staffos', 'invocations', filters, page] as const,
}

export const invocationsQueryOptions = (filters: InvocationFilters, page: number) =>
  queryOptions({
    queryKey: invocationKeys.page(filters, page),
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<InvocationPage>(
          `${BASE}?${invocationQueryString(filters, page)}`,
          {},
        ),
      ),
    placeholderData: keepPreviousData,
    retry: false,
  })

const filenameOf = (response: Response) =>
  /filename="?([^";]+)"?/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ??
  'invocations.csv'

/** The filtered runs as CSV, downloaded through the browser. At most 50,000 rows, newest first. */
export async function downloadInvocations(filters: InvocationFilters) {
  const query = invocationQueryString(filters)
  const response = await withCode(
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    get<Response>(
      `${BASE}/export${query ? `?${query}` : ''}`,
      {},
      { needAllResponseContent: true },
    ),
  )
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filenameOf(response)
  anchor.click()
  URL.revokeObjectURL(url)
}
