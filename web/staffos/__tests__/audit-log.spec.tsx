import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { toast } from '@/app/notifications'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import AuditLog from '../audit'
import { auditQueryString, EMPTY_FILTERS } from '../audit/api'

/**
 * [staffos] The audit log page: administrators read and export the log, everyone else is told it
 * is not theirs, and a deployment with the log switched off says so instead of failing.
 */

const { get } = vi.hoisted(() => ({ get: vi.fn() }))

vi.mock('@/service/base', () => ({ get }))

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const consoleState = vi.hoisted(() => ({
  isCurrentWorkspaceManager: true,
  isLoadingCurrentWorkspace: false,
}))

vi.mock('@/context/workspace-state', async () => {
  const { createWorkspaceStateModuleMock } = await import('@/test/console/state-fixture')
  return createWorkspaceStateModuleMock(() => consoleState)
})

const entry = (overrides: Record<string, unknown> = {}) => ({
  id: 'log-1',
  created_at: '2026-10-24T02:00:00+00:00',
  event: 'console.request',
  actor: {
    account_id: 'acc-1',
    name: '张三',
    email: 'zhangsan@staffos.invalid',
    portal_user_id: '',
    portal_user_name: '',
  },
  method: 'POST',
  route: '/console/api/apps/<uuid:app_id>/workflows/draft',
  path: '/console/api/apps/a1/workflows/draft',
  resource_type: 'app',
  resource_id: 'a1',
  status_code: 200,
  ip_address: '10.1.2.3',
  user_agent: 'UA',
  detail: '{}',
  ...overrides,
})

const page = (data: unknown[], total = data.length) => ({
  data,
  total,
  page: 1,
  limit: 20,
  retention_days: 180,
})

const refusal = (status: number, code: string) =>
  new Response(JSON.stringify({ code }), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const lastListCall = () => {
  const calls = get.mock.calls.filter(([url]) => !String(url).includes('/export'))
  return new URL(String(calls.at(-1)?.[0]), 'http://x')
}

describe('audit log page', () => {
  beforeEach(() => {
    consoleState.isCurrentWorkspaceManager = true
    get.mockResolvedValue(page([entry()]))
  })

  afterEach(() => {
    vi.clearAllMocks()
  })

  it('lists who did what, where and with what result', async () => {
    get.mockResolvedValue(
      page([
        entry(),
        entry({
          id: 'log-2',
          event: 'auth.signin_failed',
          actor: {
            account_id: null,
            name: '',
            email: '',
            portal_user_id: '',
            portal_user_name: '',
          },
          method: 'POST',
          path: '/console/api/login',
          status_code: 401,
          detail: '{"email": "admin@staffos.invalid"}',
        }),
      ]),
    )
    renderWithConsoleQuery(<AuditLog />)

    const rows = await screen.findAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(within(rows[1]!).getByText('张三')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('zhangsan@staffos.invalid')).toBeInTheDocument()
    expect(
      within(rows[1]!).getByText('POST /console/api/apps/a1/workflows/draft'),
    ).toBeInTheDocument()
    expect(within(rows[1]!).getByText('common.staffos.audit.events.request')).toBeInTheDocument()
    // A failed sign-in knows nobody, only the email that was tried.
    expect(within(rows[2]!).getByText('admin@staffos.invalid')).toBeInTheDocument()
    expect(within(rows[2]!).getByText('401')).toBeInTheDocument()
    expect(lastListCall().searchParams.get('page')).toBe('1')
  })

  it('applies the filters on search and starts again from the first page', async () => {
    get.mockResolvedValue(page([entry()], 45))
    renderWithConsoleQuery(<AuditLog />)
    await screen.findByText('张三')

    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.audit.next' }))
    await waitFor(() => expect(lastListCall().searchParams.get('page')).toBe('2'))

    fireEvent.change(
      screen.getByRole('textbox', { name: 'common.staffos.audit.filters.keyword' }),
      {
        target: { value: ' 张三 ' },
      },
    )
    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.audit.filters.search' }))

    await waitFor(() => expect(lastListCall().searchParams.get('keyword')).toBe('张三'))
    expect(lastListCall().searchParams.get('page')).toBe('1')
  })

  it('says the log is switched off rather than failing', async () => {
    get.mockRejectedValue(refusal(404, 'audit_log_disabled'))
    renderWithConsoleQuery(<AuditLog />)

    expect(await screen.findByRole('status')).toHaveTextContent('common.staffos.audit.disabled')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('offers a retry when the log cannot be read', async () => {
    get.mockRejectedValue(refusal(500, 'internal_server_error'))
    renderWithConsoleQuery(<AuditLog />)

    expect(await screen.findByRole('alert')).toHaveTextContent('common.staffos.audit.loadFailed')
  })

  it('is not shown to members, and nothing is fetched for them', () => {
    consoleState.isCurrentWorkspaceManager = false
    renderWithConsoleQuery(<AuditLog />)

    expect(screen.getByText('common.staffos.audit.managersOnly')).toBeInTheDocument()
    expect(get).not.toHaveBeenCalled()
  })

  it('exports what the filters select, under the name the server gives it', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    URL.createObjectURL = vi.fn(() => 'blob:audit')
    URL.revokeObjectURL = vi.fn()
    renderWithConsoleQuery(<AuditLog />)
    await screen.findByText('张三')

    get.mockResolvedValueOnce(
      new Response('\uFEFFtime_utc\n', {
        headers: { 'Content-Disposition': 'attachment; filename="audit-log-20261024-100000.csv"' },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.audit.export' }))

    await waitFor(() => expect(click).toHaveBeenCalled())
    const [url, , options] = get.mock.calls.at(-1)!
    expect(url).toBe('/staffos/audit-logs/export')
    expect(options).toEqual({ needAllResponseContent: true })
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe(
      'audit-log-20261024-100000.csv',
    )
    expect(toast.error).not.toHaveBeenCalled()
    click.mockRestore()
  })
})

describe('audit query string', () => {
  it('sends only what is set, with whole days in the viewer’s time zone', () => {
    expect(auditQueryString(EMPTY_FILTERS)).toBe('')

    const params = new URLSearchParams(
      auditQueryString(
        {
          keyword: ' 李四 ',
          event: 'auth.signin',
          outcome: 'failure',
          since: '2026-10-01',
          until: '2026-10-03',
        },
        2,
      ),
    )
    expect(params.get('page')).toBe('2')
    expect(params.get('limit')).toBe('20')
    expect(params.get('keyword')).toBe('李四')
    expect(params.get('event')).toBe('auth.signin')
    expect(params.get('outcome')).toBe('failure')
    expect(params.get('since')).toBe(new Date(2026, 9, 1).toISOString())
    // Inclusive: the 3rd is searched up to the midnight that ends it.
    expect(params.get('until')).toBe(new Date(2026, 9, 4).toISOString())
  })
})
