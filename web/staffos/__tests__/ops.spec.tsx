import type { ReactElement } from 'react'
import type { Alert, ModelRow, SubjectRow } from '../ops/api'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vite-plus/test'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { AlertsPanel } from '../ops/alerts'
import { actOnAlert, subjectHref } from '../ops/api'
import { niceCeiling } from '../ops/labels'
import { ModelsPanel } from '../ops/models'
import { SubjectsTable } from '../ops/subjects'

vi.mock('../ops/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../ops/api')>()),
  actOnAlert: vi.fn(() => Promise.resolve({ result: 'success' })),
  alertHistoryQueryOptions: () => ({ queryKey: ['history'], queryFn: () => ({ data: [] }) }),
}))

/**
 * The overlay keys are merged at runtime, so the handful the assertions read are declared here;
 * the rest render as their namespaced key.
 */
vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.ops.alerts.kind.failureSpike': '{{name}} failed {{failed}} of {{runs}}',
    'staffos.ops.alerts.kind.budgetStopped': 'Session {{title}} hit its budget',
    'staffos.ops.alerts.kind.componentDown': '{{component}} is down',
    'staffos.ops.health.component.database': 'Database',
    'staffos.ops.alerts.view': 'View',
    'staffos.ops.subjects.filter.attention': 'Needs attention',
    'staffos.ops.subjects.filter.all': 'Any status',
    'staffos.ops.subjects.filter.idle': 'No runs',
    'staffos.ops.subjects.idleMore': '{{count}} more with no runs',
    'staffos.ops.subjects.idleOmitted': '{{count}} more not listed',
    'pagination.next': 'Next page',
    'staffos.ops.subjects.type.agent': 'Agents',
    'staffos.ops.subjects.search': 'Search by name',
    'staffos.ops.alerts.empty': 'All clear',
    'staffos.ops.alerts.acknowledge': 'Acknowledge',
    'staffos.ops.alerts.acknowledgedBy': 'acknowledged by {{name}}',
    'staffos.ops.alerts.unsilence': 'Unsilence',
    'staffos.ops.alerts.kind.stuckRun': '{{name}} stuck for {{duration}}',
    'staffos.ops.stop.button': 'Stop',
    'staffos.ops.models.unknown': 'Model not recorded',
  }),
)

const withQueries = (ui: ReactElement) =>
  render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)

const unseen = {
  id: null,
  first_seen_at: null,
  acknowledged_by: null,
  acknowledged_at: null,
  silenced_until: null,
  silenced_by: null,
}

const row = (overrides: Partial<SubjectRow>): SubjectRow => ({
  type: 'app',
  id: 'id',
  name: 'name',
  mode: 'workflow',
  icon_type: null,
  icon: null,
  icon_background: null,
  status: 'ok',
  last_run_hour: null,
  series: [0, 1, 2],
  runs: 10,
  succeeded: 10,
  failed: 0,
  stopped: 0,
  paused: 0,
  success_rate: 1,
  p95: 1.2,
  avg_latency: 1,
  tokens: 100,
  ...overrides,
})

const names = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((tr) => within(tr).getAllByRole('cell')[0]!.querySelector('a')!.textContent)

describe('ops overview', () => {
  describe('niceCeiling', () => {
    it('rounds an axis maximum up to 1, 2 or 5 times a power of ten', () => {
      expect(niceCeiling(0)).toBe(1)
      expect(niceCeiling(7)).toBe(10)
      expect(niceCeiling(12)).toBe(20)
      expect(niceCeiling(480)).toBe(500)
      expect(niceCeiling(1000)).toBe(1000)
    })
  })

  describe('subjectHref', () => {
    it("opens an agent's monitoring and an app's overview, or their logs", () => {
      const agent = { type: 'agent' as const, id: 'a1', name: 'x', mode: 'agent' }
      const app = { type: 'app' as const, id: 'w1', name: 'y', mode: 'workflow' }
      expect(subjectHref(agent)).toBe('/agents/a1/monitoring')
      expect(subjectHref(agent, 'logs')).toBe('/agents/a1/logs')
      expect(subjectHref(app)).toBe('/app/w1/overview')
      expect(subjectHref(app, 'logs')).toBe('/app/w1/logs')
    })
  })

  describe('the subjects table', () => {
    const rows = [
      row({ id: 'busy', name: 'Busy workflow', runs: 300 }),
      row({
        id: 'failing',
        name: 'Failing agent',
        type: 'agent',
        mode: 'agent',
        status: 'critical',
      }),
      row({ id: 'quiet', name: 'Quiet chat', mode: 'chat', status: 'idle', runs: 0 }),
    ]

    it('puts what needs attention first, then the busiest, and leaves idle rows out', () => {
      render(<SubjectsTable rows={rows} idleOmitted={0} />)
      expect(names()).toEqual(['Failing agent', 'Busy workflow'])
    })

    it('keeps idle rows one click away', () => {
      render(<SubjectsTable rows={rows} idleOmitted={4} />)
      expect(screen.queryByText('4 more not listed')).toBeNull()

      fireEvent.click(screen.getByText('1 more with no runs'))
      expect(names()).toEqual(['Quiet chat'])
      expect(screen.getByText('4 more not listed')).toBeTruthy()
    })

    it('filters by status and by type without another request', () => {
      render(<SubjectsTable rows={rows} idleOmitted={0} />)

      fireEvent.click(screen.getByText('Needs attention'))
      expect(names()).toEqual(['Failing agent'])

      fireEvent.click(screen.getByText('Any status'))
      expect(names()).toEqual(['Failing agent', 'Busy workflow', 'Quiet chat'])
      fireEvent.click(screen.getByText('Agents'))
      expect(names()).toEqual(['Failing agent'])
    })

    it('searches by name', () => {
      render(<SubjectsTable rows={rows} idleOmitted={0} />)
      fireEvent.click(screen.getByText('No runs'))
      fireEvent.change(screen.getByPlaceholderText('Search by name'), {
        target: { value: 'quiet' },
      })
      expect(names()).toEqual(['Quiet chat'])
    })

    it('pages a long list and goes back to the first page when the filter changes', () => {
      const many = Array.from({ length: 45 }, (_, index) =>
        row({ id: `w${index}`, name: `Workflow ${index}`, runs: 100 - index }),
      )
      render(<SubjectsTable rows={many} idleOmitted={0} />)
      expect(names()).toHaveLength(20)
      expect(names()[0]).toBe('Workflow 0')

      fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
      expect(names()[0]).toBe('Workflow 20')

      fireEvent.click(screen.getByText('Any status'))
      expect(names()[0]).toBe('Workflow 0')
    })

    it('shows no pager while everything fits on one page', () => {
      render(<SubjectsTable rows={rows} idleOmitted={0} />)
      expect(screen.queryByRole('button', { name: 'Next page' })).toBeNull()
    })
  })

  describe('the alerts panel', () => {
    it('writes each alert as a sentence and links it where it can be handled', () => {
      const alerts: Alert[] = [
        {
          ...unseen,
          kind: 'failure_spike',
          severity: 'critical',
          subject: { type: 'app', id: 'w1', name: 'Contracts', mode: 'workflow' },
          values: { failed: 12, runs: 40 },
          fingerprint: 'failure_spike|app:w1',
        },
        {
          ...unseen,
          kind: 'budget_stopped',
          severity: 'info',
          subject: null,
          values: { title: 'Night shift', session_id: 's1' },
          fingerprint: 'budget_stopped|session_id:s1',
        },
        {
          ...unseen,
          kind: 'component_down',
          severity: 'critical',
          subject: null,
          values: { component: 'database' },
          fingerprint: 'component_down|component:database',
        },
      ]
      withQueries(<AlertsPanel alerts={alerts} silenced={[]} failed={false} />)

      expect(screen.getByText('Contracts failed 12 of 40')).toBeInTheDocument()
      expect(screen.getByText('Session Night shift hit its budget')).toBeInTheDocument()
      expect(screen.getByText('Database is down')).toBeInTheDocument()
      const links = screen.getAllByRole('link').map((link) => link.getAttribute('href'))
      expect(links).toEqual(['/app/w1/logs', '/managed-agents/sessions'])
    })

    it('says so when nothing needs attention', () => {
      withQueries(<AlertsPanel alerts={[]} silenced={[]} failed={false} />)
      expect(screen.getByText('All clear')).toBeInTheDocument()
    })

    it('acknowledges by fingerprint and offers to stop a stuck run', async () => {
      const stuck: Alert = {
        ...unseen,
        kind: 'stuck_run',
        severity: 'warning',
        subject: { type: 'app', id: 'w1', name: 'Morning report', mode: 'workflow' },
        values: { run_id: 'r1', minutes: 95 },
        fingerprint: 'stuck_run|app:w1|run_id:r1',
      }
      withQueries(<AlertsPanel alerts={[stuck]} silenced={[]} failed={false} />)

      expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Acknowledge' }))
      await waitFor(() =>
        expect(actOnAlert).toHaveBeenCalledWith('stuck_run|app:w1|run_id:r1', {
          action: 'acknowledge',
        }),
      )
    })

    it('says who took an alert instead of offering to take it again', () => {
      const taken: Alert = {
        ...unseen,
        kind: 'component_down',
        severity: 'critical',
        subject: null,
        values: { component: 'database' },
        fingerprint: 'component_down|component:database',
        first_seen_at: 1_000,
        acknowledged_by: { id: 'a1', name: 'Ops' },
      }
      withQueries(<AlertsPanel alerts={[taken]} silenced={[]} generatedAt={1_600} failed={false} />)

      expect(screen.getByText(/acknowledged by Ops/)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    })
  })

  describe('the models panel', () => {
    const model = (overrides: Partial<ModelRow>): ModelRow => ({
      provider: 'langgenius/openai_api_compatible/openai_api_compatible',
      model: 'qwen3',
      calls: 10,
      failed: 1,
      failure_rate: 0.1,
      tokens: 1000,
      p95: 2,
      avg_latency: 1,
      ...overrides,
    })

    it('shortens the provider and names unattributed calls', () => {
      render(
        <ModelsPanel
          rows={[model({}), model({ provider: '', model: '', calls: 2 })]}
          failed={false}
        />,
      )

      expect(screen.getByText('qwen3')).toBeInTheDocument()
      expect(screen.getByText('openai_api_compatible')).toBeInTheDocument()
      expect(screen.getByText('Model not recorded')).toBeInTheDocument()
    })
  })
})
