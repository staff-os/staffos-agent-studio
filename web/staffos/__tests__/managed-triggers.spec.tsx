import type { ManagedTrigger } from '../managed/api'
import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { promptEvent, toMajorUnits, toMinorUnits, triggerPrompt } from '../managed/api'
import ManagedTriggersPage from '../managed/triggers'

/**
 * [staffos] The trigger list, plus the two helpers that can lose data if they are wrong.
 *
 * `toMinorUnits` handles money, which the server is emphatic about keeping away from floats, and
 * `triggerPrompt` decides whether the editor may rewrite a trigger's stored events or has to hand
 * them back untouched. A mistake in either is silent: the first is off by cents, the second drops
 * part of a document somebody wrote.
 */

const get = vi.hoisted(() => vi.fn())

vi.mock('@/service/base', () => ({ get, post: vi.fn(), del: vi.fn() }))

vi.mock('@/next/navigation', () => ({ usePathname: () => '/managed-agents/triggers' }))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.mainNav.managedAgents': 'Managed Agents',
    'staffos.managed.tabs.tokens': 'Tokens',
    'staffos.managed.tabs.webhooks': 'Webhooks',
    'staffos.managed.tabs.environments': 'Environments',
    'staffos.managed.tabs.triggers': 'Triggers',
    'staffos.managed.triggers.title': 'Scheduled triggers',
    'staffos.managed.triggers.subtitle': 'Start a session on a schedule',
    'staffos.managed.triggers.create': 'New trigger',
    'staffos.managed.triggers.empty': 'No triggers yet',
    'staffos.managed.triggers.emptyHint': 'Create one',
    'staffos.managed.triggers.failed': 'The trigger list did not load',
    'staffos.managed.triggers.failedHint': 'Reload to try again',
    'staffos.managed.tokens.disabled': 'Managed Agents is not enabled',
    'staffos.managed.tokens.disabledHint': 'Ask an administrator',
    'staffos.managed.triggers.column.name': 'Name',
    'staffos.managed.triggers.column.agent': 'Agent',
    'staffos.managed.triggers.column.schedule': 'Schedule',
    'staffos.managed.triggers.column.next': 'Next run',
    'staffos.managed.triggers.column.last': 'Last run',
    'staffos.managed.triggers.disabled': 'Disabled',
    'staffos.managed.triggers.neverRun': 'Not fired yet',
    'staffos.managed.triggers.lastOk': 'OK · {{time}}',
    'staffos.managed.triggers.lastFailed': 'Last run failed',
    'staffos.managed.triggers.enabledLabel': 'Enabled',
    'staffos.managed.triggers.edit': 'Edit',
    'staffos.managed.triggers.delete': 'Delete',
  }),
)

const trigger = (overrides: Partial<ManagedTrigger> = {}): ManagedTrigger => ({
  id: 'trg-1',
  object: 'trigger',
  name: 'Morning digest',
  agent: { id: 'agent-1', config_version_id: null },
  environment_id: null,
  cron_expression: '0 9 * * 1-5',
  timezone: 'Asia/Shanghai',
  events: [promptEvent('Summarise yesterday')],
  budget: null,
  metadata: {},
  enabled: true,
  next_run_at: '2026-09-17T01:00:00+00:00',
  last_run_at: null,
  last_session_id: null,
  last_error: null,
  created_at: '2026-09-01T00:00:00+00:00',
  updated_at: '2026-09-01T00:00:00+00:00',
  ...overrides,
})

const answerWith = (rows: ManagedTrigger[]) =>
  get.mockImplementation(() => Promise.resolve({ data: rows }))

const renderPage = () => renderWithConsoleQuery(<ManagedTriggersPage />)

describe('the managed trigger page', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('explains a 404 as the feature being off, not as a failure', async () => {
    get.mockRejectedValue({ status: 404 })

    renderPage()

    expect(await screen.findByText('Managed Agents is not enabled')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /New trigger/ })).toBeNull()
  })

  it('reports any other failure as a failure', async () => {
    get.mockRejectedValue({ status: 500 })

    renderPage()

    expect(await screen.findByText('The trigger list did not load')).toBeInTheDocument()
    expect(screen.queryByText('No triggers yet')).toBeNull()
  })

  it('says a trigger that has never fired has never fired', async () => {
    answerWith([trigger()])

    renderPage()

    // Not a failure, and rendering it in the failure colour would send somebody debugging a
    // schedule whose first firing simply has not come round yet.
    expect(await screen.findByText('Not fired yet')).toBeInTheDocument()
    expect(screen.queryByText('Last run failed')).toBeNull()
  })

  it('reports a failed last run even though the schedule itself is healthy', async () => {
    answerWith([
      trigger({
        last_run_at: '2026-09-16T01:00:00+00:00',
        last_error: 'agent returned no output',
      }),
    ])

    renderPage()

    // The two columns answer different questions: firing on time says nothing about whether the
    // thing it starts works.
    expect(await screen.findByText('Last run failed')).toBeInTheDocument()
    expect(screen.getByTitle('agent returned no output')).toBeInTheDocument()
  })

  it('says "disabled" in the next-run column rather than showing a stale time', async () => {
    answerWith([trigger({ enabled: false, next_run_at: null })])

    renderPage()

    expect(await screen.findByText('Disabled')).toBeInTheDocument()
  })

  it('shows the schedule with the zone it is written in', async () => {
    answerWith([trigger()])

    renderPage()

    // "9am" means nothing without the zone, and the server stores one per trigger.
    expect(await screen.findByText('0 9 * * 1-5')).toBeInTheDocument()
    expect(screen.getByText('Asia/Shanghai')).toBeInTheDocument()
  })

  it('offers pausing beside deleting', async () => {
    answerWith([trigger()])

    renderPage()

    await waitFor(() => expect(screen.getByText('Morning digest')).toBeInTheDocument())
    expect(screen.getByRole('switch', { name: 'Enabled' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
  })
})

describe('toMinorUnits', () => {
  it('shifts the decimal point in the text rather than multiplying a float', () => {
    // Number('25.10') * 100 is 2509.9999999999995. The server stores integer cents as a string
    // precisely so this stays exact end to end.
    expect(toMinorUnits('25.10')).toBe('2510')
    expect(toMinorUnits('0.07')).toBe('7')
    expect(toMinorUnits('1234567890.99')).toBe('123456789099')
  })

  it('pads a short or absent fraction', () => {
    expect(toMinorUnits('25')).toBe('2500')
    expect(toMinorUnits('25.1')).toBe('2510')
  })

  it('reads zero as zero rather than as empty', () => {
    expect(toMinorUnits('0')).toBe('0')
    expect(toMinorUnits('0.00')).toBe('0')
  })

  it('refuses anything that is not a non-negative decimal', () => {
    // Refusing is what puts a message on the field; guessing would send a wrong limit.
    expect(toMinorUnits('-1')).toBeNull()
    expect(toMinorUnits('1.234')).toBeNull()
    expect(toMinorUnits('abc')).toBeNull()
    expect(toMinorUnits('')).toBeNull()
    expect(toMinorUnits('1e3')).toBeNull()
  })
})

describe('toMajorUnits', () => {
  it('is the inverse of toMinorUnits for the values an editor round-trips', () => {
    for (const major of ['25.10', '0.07', '1234567890.99', '0.00'])
      expect(toMajorUnits(toMinorUnits(major)!)).toBe(Number(major).toFixed(2))
  })

  it('pads an amount smaller than one major unit', () => {
    expect(toMajorUnits('7')).toBe('0.07')
    expect(toMajorUnits('0')).toBe('0.00')
  })
})

describe('triggerPrompt', () => {
  it('reads back exactly what promptEvent wrote', () => {
    expect(triggerPrompt([promptEvent('Summarise yesterday')])).toBe('Summarise yesterday')
  })

  it('refuses to flatten anything else, so the editor keeps it instead of rewriting it', () => {
    // Each of these would lose something if it were squeezed into a textarea and saved back.
    expect(triggerPrompt([promptEvent('one'), promptEvent('two')])).toBeNull()
    expect(triggerPrompt([{ type: 'tool.result', content: [] }])).toBeNull()
    expect(
      triggerPrompt([
        { type: 'user.message', content: [{ type: 'text', text: 'hi' }, { type: 'image' }] },
      ]),
    ).toBeNull()
    expect(triggerPrompt([{ type: 'user.message' }])).toBeNull()
    expect(triggerPrompt([])).toBeNull()
  })
})
