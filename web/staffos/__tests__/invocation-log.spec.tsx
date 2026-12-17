import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { toast } from '@/app/notifications'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import InvocationLog from '../invocations'
import { EMPTY_FILTERS, invocationQueryString } from '../invocations/api'

/**
 * [staffos] The invocation log page: administrators read every run with its source, status,
 * duration and operator, and export it; everyone else is told it is not theirs, and a deployment
 * with the log switched off says so instead of failing.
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

const run = (overrides: Record<string, unknown> = {}) => ({
  id: 'run-1',
  kind: 'message',
  created_at: '2026-10-24T02:00:00+00:00',
  app: { id: 'app-1', name: '客服问答', mode: 'chat' },
  source: 'webapp',
  status: 'succeeded',
  elapsed: 1.25,
  tokens: 1234,
  operator: { kind: 'portal_user', id: '1001', name: '张三', detail: '1001' },
  error: '',
  ...overrides,
})

const page = (data: unknown[], total = data.length) => ({
  data,
  total,
  page: 1,
  limit: 20,
  default_days: 30,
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

describe('invocation log page', () => {
  beforeEach(() => {
    consoleState.isCurrentWorkspaceManager = true
    get.mockResolvedValue(page([run()]))
  })

  afterEach(() => {
    vi.clearAllMocks()
  })

  it('lists each run with where it came from, how it ended and who ran it', async () => {
    get.mockResolvedValue(
      page([
        run(),
        run({
          id: 'run-2',
          kind: 'workflow_run',
          app: { id: 'app-2', name: '报表生成', mode: 'workflow' },
          source: 'trigger',
          status: 'failed',
          // Just under two minutes: rounding must carry into the minutes, not show "1 min 60 s".
          elapsed: 119.6,
          tokens: null,
          operator: {
            kind: 'account',
            id: 'acc-1',
            name: '李四',
            detail: 'lisi@staffos.invalid',
          },
          error: 'quota exceeded',
        }),
        run({
          id: 'run-3',
          kind: 'managed_turn',
          app: { id: 'app-3', name: '运维助手', mode: 'agent' },
          source: 'managed',
          status: 'running',
          elapsed: null,
          tokens: null,
          operator: { kind: 'managed_session', id: 's-1', name: '', detail: '' },
        }),
      ]),
    )
    renderWithConsoleQuery(<InvocationLog />)

    const rows = await screen.findAllByRole('row')
    expect(rows).toHaveLength(4)

    const portal = within(rows[1]!)
    expect(portal.getByRole('link', { name: '客服问答' })).toHaveAttribute(
      'href',
      '/app/app-1/logs',
    )
    expect(portal.getByText('common.staffos.invocations.sources.webapp')).toBeInTheDocument()
    expect(portal.getByText('张三')).toBeInTheDocument()
    expect(portal.getByText(/common\.staffos\.invocations\.operator\.portal/)).toBeInTheDocument()
    expect(portal.getByText('common.staffos.invocations.statuses.succeeded')).toBeInTheDocument()
    expect(portal.getByText('1.25 s')).toBeInTheDocument()
    expect(portal.getByText((1234).toLocaleString())).toBeInTheDocument()

    const failed = within(rows[2]!)
    expect(failed.getByText('lisi@staffos.invalid')).toBeInTheDocument()
    expect(failed.getByText('2 min 0 s')).toBeInTheDocument()
    expect(failed.getByText('quota exceeded')).toBeInTheDocument()

    // A managed turn has nothing on upstream's log page, so its app is not a link there.
    const managed = within(rows[3]!)
    expect(managed.queryByRole('link')).not.toBeInTheDocument()
    expect(managed.getByText('运维助手')).toBeInTheDocument()
    expect(managed.getByText('common.staffos.invocations.operator.managed')).toBeInTheDocument()
    expect(managed.getAllByText('-')).toHaveLength(2)

    expect(screen.getByText(/common.staffos.invocations.defaultWindow/)).toBeInTheDocument()
    expect(lastListCall().searchParams.get('page')).toBe('1')
  })

  it('applies the filters on search and starts again from the first page', async () => {
    get.mockResolvedValue(page([run()], 45))
    renderWithConsoleQuery(<InvocationLog />)
    await screen.findByText('张三')

    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.invocations.next' }))
    await waitFor(() => expect(lastListCall().searchParams.get('page')).toBe('2'))

    fireEvent.change(
      screen.getByRole('textbox', { name: 'common.staffos.invocations.filters.keyword' }),
      { target: { value: ' 张三 ' } },
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'common.staffos.invocations.filters.search' }),
    )

    await waitFor(() => expect(lastListCall().searchParams.get('keyword')).toBe('张三'))
    expect(lastListCall().searchParams.get('page')).toBe('1')
  })

  it('says the log is switched off rather than failing', async () => {
    get.mockRejectedValue(refusal(404, 'invocation_log_disabled'))
    renderWithConsoleQuery(<InvocationLog />)

    expect(await screen.findByRole('status')).toHaveTextContent(
      'common.staffos.invocations.disabled',
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('offers a retry when the log cannot be read', async () => {
    get.mockRejectedValue(refusal(500, 'internal_server_error'))
    renderWithConsoleQuery(<InvocationLog />)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'common.staffos.invocations.loadFailed',
    )
  })

  it('is not shown to members, and nothing is fetched for them', () => {
    consoleState.isCurrentWorkspaceManager = false
    renderWithConsoleQuery(<InvocationLog />)

    expect(screen.getByText('common.staffos.invocations.managersOnly')).toBeInTheDocument()
    expect(get).not.toHaveBeenCalled()
  })

  it('exports what the filters select, under the name the server gives it', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    URL.createObjectURL = vi.fn(() => 'blob:invocations')
    URL.revokeObjectURL = vi.fn()
    renderWithConsoleQuery(<InvocationLog />)
    await screen.findByText('张三')

    get.mockResolvedValueOnce(
      new Response('﻿time_utc\n', {
        headers: {
          'Content-Disposition': 'attachment; filename="invocations-20261024-100000.csv"',
        },
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.invocations.export' }))

    await waitFor(() => expect(click).toHaveBeenCalled())
    const [url, , options] = get.mock.calls.at(-1)!
    expect(url).toBe('/staffos/invocations/export')
    expect(options).toEqual({ needAllResponseContent: true })
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe(
      'invocations-20261024-100000.csv',
    )
    expect(toast.error).not.toHaveBeenCalled()
    click.mockRestore()
  })
})

describe('invocation query string', () => {
  it('sends only what is set, with whole days in the viewer’s time zone', () => {
    expect(invocationQueryString(EMPTY_FILTERS)).toBe('')

    const params = new URLSearchParams(
      invocationQueryString(
        {
          keyword: ' 李四 ',
          source: 'api',
          status: 'failed',
          since: '2026-10-01',
          until: '2026-10-03',
        },
        2,
      ),
    )
    expect(params.get('page')).toBe('2')
    expect(params.get('limit')).toBe('20')
    expect(params.get('keyword')).toBe('李四')
    expect(params.get('source')).toBe('api')
    expect(params.get('status')).toBe('failed')
    expect(params.get('since')).toBe(new Date(2026, 9, 1).toISOString())
    // The last day is included: the bound sent is the midnight after it.
    expect(params.get('until')).toBe(new Date(2026, 9, 4).toISOString())
  })
})
