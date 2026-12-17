import type { EnvironmentConfig, ManagedEnvironment } from '../managed/api'
import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { hostCoveredBy, normaliseHosts } from '../managed/api'
import ManagedEnvironmentsPage from '../managed/environments'

/**
 * [staffos] The environment list, and the two helpers that decide whether the editor and the
 * server can disagree.
 *
 * `hostCoveredBy` and `normaliseHosts` are ports of `_covered_by` and `NetworkingSpec._normalise`
 * in `api/staffos/managed/environment_spec.py`. A port that drifts is worse than no check at
 * all: it would tell somebody a host is forbidden when the server would have accepted it. So
 * those two get the same cases the Python side is held to.
 */

const get = vi.hoisted(() => vi.fn())

vi.mock('@/service/base', () => ({ get, post: vi.fn(), del: vi.fn() }))

vi.mock('@/next/navigation', () => ({ usePathname: () => '/managed-agents/environments' }))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.mainNav.managedAgents': 'Managed Agents',
    'staffos.managed.tabs.tokens': 'Tokens',
    'staffos.managed.tabs.webhooks': 'Webhooks',
    'staffos.managed.tabs.environments': 'Environments',
    'staffos.managed.environments.title': 'Sandbox environments',
    'staffos.managed.environments.subtitle': 'Templates',
    'staffos.managed.environments.create': 'New environment',
    'staffos.managed.environments.showArchived': 'Show archived',
    'staffos.managed.environments.empty': 'No environments yet',
    'staffos.managed.environments.emptyHint': 'Sessions run without one',
    'staffos.managed.environments.failed': 'The environment list did not load',
    'staffos.managed.environments.failedHint': 'Reload to try again',
    'staffos.managed.tokens.disabled': 'Managed Agents is not enabled',
    'staffos.managed.tokens.disabledHint': 'Ask an administrator',
    'staffos.managed.environments.column.name': 'Name',
    'staffos.managed.environments.column.image': 'Image',
    'staffos.managed.environments.column.egress': 'Egress',
    'staffos.managed.environments.column.resources': 'Resources',
    'staffos.managed.environments.defaultImage': 'Deployment default image',
    'staffos.managed.environments.defaultResources': 'Deployment default',
    'staffos.managed.environments.egressUnrestricted': 'Unrestricted',
    'staffos.managed.environments.egressNone': 'None declared',
    'staffos.managed.environments.egressHosts': '{{total}} hosts',
    'staffos.managed.environments.archivedBadge': 'Archived',
    'staffos.managed.environments.edit': 'Edit',
    'staffos.managed.environments.archive': 'Archive',
  }),
)

const config = (overrides: Partial<EnvironmentConfig> = {}): EnvironmentConfig => ({
  type: 'container',
  image: null,
  setup_script: null,
  networking: {
    type: 'limited',
    allowed_hosts: [],
    allow_package_managers: true,
    allow_mcp_servers: false,
  },
  resources: { memory_mb: null, cpus: null, pids_limit: null },
  ...overrides,
})

const environment = (overrides: Partial<ManagedEnvironment> = {}): ManagedEnvironment => ({
  id: 'env-1',
  object: 'environment',
  name: 'Build box',
  description: null,
  config: config(),
  metadata: {},
  archived_at: null,
  created_at: '2026-09-01T00:00:00+00:00',
  updated_at: '2026-09-01T00:00:00+00:00',
  ...overrides,
})

/** The list and the policy share one mock; the policy call is the one with `policy` in the path. */
const answerWith = (rows: ManagedEnvironment[]) =>
  get.mockImplementation((url: string) =>
    url.includes('/policy')
      ? Promise.resolve({
          object: 'environment_policy',
          images: [],
          egress_allowed_hosts: [],
          max_allowed_hosts: 200,
          max_setup_script_bytes: 65536,
        })
      : Promise.resolve({ data: rows, next_cursor: null }),
  )

const renderPage = () => renderWithConsoleQuery(<ManagedEnvironmentsPage />)

describe('the managed environment page', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('explains a 404 as the feature being off, not as a failure', async () => {
    get.mockRejectedValue({ status: 404 })

    renderPage()

    expect(await screen.findByText('Managed Agents is not enabled')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /New environment/ })).toBeNull()
  })

  it('says an empty list is fine rather than broken', async () => {
    answerWith([])

    renderPage()

    // Unlike tokens and webhooks, having none is a working state -- sessions fall back to the
    // deployment's default sandbox -- so the empty state has to say that, not just "none".
    expect(await screen.findByText('No environments yet')).toBeInTheDocument()
    expect(screen.getByText('Sessions run without one')).toBeInTheDocument()
  })

  it('names the deployment default rather than leaving the image blank', async () => {
    answerWith([environment()])

    renderPage()

    // A blank cell would read as "unset", which is the same word people use for "unlimited".
    expect(await screen.findByText('Deployment default image')).toBeInTheDocument()
    expect(screen.getByText('Deployment default')).toBeInTheDocument()
  })

  it('calls unrestricted egress what it is', async () => {
    answerWith([
      environment({
        config: config({
          networking: {
            type: 'unrestricted',
            allowed_hosts: ['api.github.com'],
            allow_package_managers: true,
            allow_mcp_servers: false,
          },
        }),
      }),
    ])

    renderPage()

    // The declared hosts are beside the point once the type is unrestricted; reporting "1 host"
    // there would describe a box that can reach anything as one locked to a single domain.
    expect(await screen.findByText('Unrestricted')).toBeInTheDocument()
    expect(screen.queryByText('1 hosts')).toBeNull()
  })

  it('does not offer to archive something already archived', async () => {
    answerWith([
      environment({ archived_at: '2026-09-10T00:00:00+00:00' }),
      environment({ id: 'env-2', name: 'Live box' }),
    ])

    renderPage()

    await waitFor(() => expect(screen.getByText('Live box')).toBeInTheDocument())
    expect(screen.getByText('Archived')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Archive' })).toHaveLength(1)
    // Editing stays available on both: a retired environment is still worth reading and fixing.
    expect(screen.getAllByRole('button', { name: 'Edit' })).toHaveLength(2)
  })
})

describe('hostCoveredBy', () => {
  it('treats an empty deployment set as unrestricted', () => {
    // The shipped default. Turning "no policy configured" into "everything refused" would break
    // every environment on an upgrade that changed no configuration.
    expect(hostCoveredBy('anything.test', [])).toBe(true)
  })

  it('accepts an exact match', () => {
    expect(hostCoveredBy('pypi.org', ['pypi.org'])).toBe(true)
  })

  it('honours the leading-dot suffix rule the proxy uses', () => {
    // Squid `dstdomain`: `.github.com` covers the domain and everything under it. Comparing
    // strings instead would reject a declaration the server accepts.
    expect(hostCoveredBy('api.github.com', ['.github.com'])).toBe(true)
    expect(hostCoveredBy('github.com', ['.github.com'])).toBe(true)
  })

  it('does not let a suffix match cross a domain boundary by accident', () => {
    expect(hostCoveredBy('evilgithub.com', ['.github.com'])).toBe(false)
    expect(hostCoveredBy('pypi.org.attacker.test', ['pypi.org'])).toBe(false)
  })

  it('refuses a host outside the set', () => {
    expect(hostCoveredBy('npmjs.org', ['pypi.org', '.github.com'])).toBe(false)
  })
})

describe('normaliseHosts', () => {
  it('lower-cases, trims and drops duplicates while keeping the author’s order', () => {
    // Same contract as `NetworkingSpec._normalise`: reordering a list somebody wrote makes the
    // diff on the next edit lie about what changed.
    expect(normaliseHosts('  API.GitHub.com \n pypi.org\napi.github.com ')).toEqual([
      'api.github.com',
      'pypi.org',
    ])
  })

  it('accepts commas as well as newlines, because people paste both', () => {
    expect(normaliseHosts('pypi.org, files.pythonhosted.org')).toEqual([
      'pypi.org',
      'files.pythonhosted.org',
    ])
  })

  it('strips a leading wildcard the way the server does', () => {
    expect(normaliseHosts('*.github.com')).toEqual(['.github.com'])
  })

  it('drops blanks rather than sending empty hosts', () => {
    expect(normaliseHosts('\n\n  \n')).toEqual([])
  })
})
