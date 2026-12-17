import { keepPreviousData, queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { get } from '@/service/base'

/**
 * [staffos] Client for `api/controllers/staffos/audit_api.py`.
 *
 * `service/base` rather than `consoleQuery` for the same reason as `staffos/migration/api.ts`:
 * the generated contracts come from upstream's OpenAPI schema, which has no enterprise routes.
 * The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/audit/`
 * holds the server to it.
 */

export type AuditEvent =
  | 'console.request'
  | 'auth.signin'
  | 'auth.signin_failed'
  | 'auth.signout'
  | 'webapp.denied'
export type AuditOutcome = 'success' | 'failure'

export const AUDIT_EVENTS: readonly AuditEvent[] = [
  'console.request',
  'auth.signin',
  'auth.signin_failed',
  'auth.signout',
  'webapp.denied',
]

export type AuditEntry = {
  id: string
  created_at: string
  event: AuditEvent
  actor: {
    account_id: string | null
    name: string
    email: string
    portal_user_id: string
    portal_user_name: string
  }
  method: string
  route: string
  path: string
  resource_type: string
  resource_id: string
  status_code: number
  ip_address: string
  user_agent: string
  detail: string
}

export type AuditPage = {
  data: AuditEntry[]
  total: number
  page: number
  limit: number
  retention_days: number
}

/**
 * The filters as the page holds them. Dates are the `yyyy-mm-dd` of a date input, in the
 * viewer's own time zone, and both ends are inclusive: "until the 3rd" includes all of the 3rd.
 */
export type AuditFilters = {
  keyword: string
  event: AuditEvent | ''
  outcome: AuditOutcome | ''
  since: string
  until: string
}

export const EMPTY_FILTERS: AuditFilters = {
  keyword: '',
  event: '',
  outcome: '',
  since: '',
  until: '',
}

export const PAGE_SIZE = 20

/** The server's `{code}` on a refusal, kept so the page can tell "switched off" from a failure. */
export class AuditRequestError extends Error {
  readonly status: number
  readonly code: string | undefined

  constructor(status: number, code: string | undefined) {
    super(code ?? `HTTP ${status}`)
    this.name = 'AuditRequestError'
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
    throw new AuditRequestError(
      error.status,
      typeof body?.code === 'string' ? body.code : undefined,
    )
  }
}

export const isAuditLogDisabled = (error: unknown): boolean =>
  error instanceof AuditRequestError && error.code === 'audit_log_disabled'

export const isAuditLogForbidden = (error: unknown): boolean =>
  error instanceof AuditRequestError && error.status === 403

/** Local midnight at the start of `date`, as the instant the server compares against. */
const startOfDay = (date: string, plusDays = 0) => {
  const [year, month, day] = date.split('-').map(Number)
  return new Date(year!, month! - 1, day! + plusDays).toISOString()
}

export function auditQueryString(filters: AuditFilters, page?: number): string {
  const params = new URLSearchParams()
  if (page !== undefined) {
    params.set('page', String(page))
    params.set('limit', String(PAGE_SIZE))
  }
  const keyword = filters.keyword.trim()
  if (keyword) params.set('keyword', keyword)
  if (filters.event) params.set('event', filters.event)
  if (filters.outcome) params.set('outcome', filters.outcome)
  if (filters.since) params.set('since', startOfDay(filters.since))
  // The server's upper bound is exclusive, so an inclusive "until" day ends at the next midnight.
  if (filters.until) params.set('until', startOfDay(filters.until, 1))
  return params.toString()
}

const BASE = '/staffos/audit-logs'

export const auditKeys = {
  all: ['staffos', 'audit'] as const,
  page: (filters: AuditFilters, page: number) => ['staffos', 'audit', filters, page] as const,
}

export const auditLogsQueryOptions = (filters: AuditFilters, page: number) =>
  queryOptions({
    queryKey: auditKeys.page(filters, page),
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      withCode(get<AuditPage>(`${BASE}?${auditQueryString(filters, page)}`)),
    placeholderData: keepPreviousData,
    retry: false,
  })

const filenameOf = (response: Response) =>
  /filename="?([^";]+)"?/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ??
  'audit-log.csv'

/** The filtered log as CSV, downloaded through the browser. At most 50,000 rows, newest first. */
export async function downloadAuditLog(filters: AuditFilters) {
  const query = auditQueryString(filters)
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
