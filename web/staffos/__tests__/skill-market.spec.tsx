import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { toast } from '@/app/notifications'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { SkillMarketCardBadge } from '../skill-market/card-badge'
import { SkillMarketToolbarEntry } from '../skill-market/toolbar-entry'

/**
 * [staffos] The skill market on the skills page: the toolbar entry and the update check it runs,
 * the card badge with its one-click update, and installing from the drawer.
 *
 * The server side -- what an install or update does to the workspace -- is held to its contract
 * by `api/tests/unit_tests/staffos/skill_market/`; here it is the requests the page sends and
 * what it shows of the answers.
 */

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  marketEnabled: true,
  permissions: { canEdit: true, canPublish: true },
  references: vi.fn(),
}))

vi.mock('@/service/base', () => ({ get: mocks.get, post: mocks.post, put: vi.fn() }))

vi.mock('../portal-access/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../portal-access/api')>()),
  usePortalAccessEnabled: () => mocks.marketEnabled,
}))

vi.mock('@/features/skills/permissions', () => ({
  useSkillPermissions: () => mocks.permissions,
}))

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

vi.mock('@/service/console', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/console')>()
  const { withConsoleResponses } = await import('@/test/console/service-responses')
  return {
    ...actual,
    consoleQuery: withConsoleResponses(actual.consoleQuery, {
      'workspaces.current.skills.bySkillId.references.get': mocks.references,
    }),
  }
})

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.skillMarket.title': 'Skill market',
    'staffos.skillMarket.installed': 'Installed',
    'staffos.skillMarket.install.action': 'Install',
    'staffos.skillMarket.install.done': 'Installed {{name}} v{{version}}',
    'staffos.skillMarket.badge.version': 'Market v{{version}}',
    'staffos.skillMarket.badge.update': 'Update to v{{version}}',
    'staffos.skillMarket.badge.unavailable': 'Not visible',
    'staffos.skillMarket.update.overwrite': 'Overwrites local changes',
    'staffos.skillMarket.update.confirm': 'Update',
    'staffos.skillMarket.update.done': '{{name}} updated to v{{version}}',
    'staffos.skillMarket.errors.failed': 'Failed',
    'staffos.skillMarket.errors.forbidden': 'No permission',
  }),
)

const BASE = '/staffos/portal-access/skill-market'

const install = {
  skill_id: 'skill-1',
  namespace: 'team',
  slug: 'code-review',
  installed_version: '1.0.0',
  installed_at: '2026-10-31T08:00:00',
  locally_modified: false,
}

const check = (overrides: Record<string, unknown> = {}) => ({
  ...install,
  latest_version: '1.1.0',
  has_update: true,
  rereleased: false,
  installed_yanked: false,
  unavailable: false,
  changelog: 'Faster.',
  ...overrides,
})

const marketSkill = {
  namespace: 'team',
  slug: 'code-review',
  display_name: '代码评审',
  summary: 'Reviews code.',
  download_count: 3,
  star_count: 0,
  rating_avg: 0,
  latest_version: '1.1.0',
  updated_at: null,
  install: null,
}

function answer(checks: unknown[]) {
  mocks.get.mockImplementation(async (url: string) => {
    if (url === `${BASE}/status`) return { enabled: mocks.marketEnabled }
    if (url.startsWith(`${BASE}/skills?`))
      return { items: [marketSkill], total: 1, page: 0, size: 20 }
    if (url === `${BASE}/skills/team/code-review`)
      return {
        ...marketSkill,
        versions: [
          {
            version: '1.1.0',
            status: 'PUBLISHED',
            changelog: '',
            published_at: null,
            download_available: true,
          },
          {
            version: '1.0.0',
            status: 'PUBLISHED',
            changelog: '',
            published_at: null,
            download_available: true,
          },
        ],
        readme: '# Code review',
      }
    throw new Error(`unexpected GET ${url}`)
  })
  mocks.post.mockImplementation(async (url: string) => {
    if (url === `${BASE}/check-updates`) return { data: checks }
    if (url === `${BASE}/installs`)
      return {
        skill_id: 'skill-2',
        name: 'code-review',
        display_name: '代码评审',
        installed_version: '1.0.0',
      }
    if (url === `${BASE}/installs/skill-1/update`)
      return { skill_id: 'skill-1', installed_version: '1.1.0' }
    throw new Error(`unexpected POST ${url}`)
  })
}

const posted = (url: string) => mocks.post.mock.calls.filter(([called]) => called === url)

describe('the skill market on the skills page', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.marketEnabled = true
    mocks.permissions = { canEdit: true, canPublish: true }
    mocks.references.mockResolvedValue({ data: [] })
    answer([check()])
  })

  it('stays out of the toolbar, without asking the market, where it is off', async () => {
    mocks.marketEnabled = false

    renderWithConsoleQuery(<SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />)

    await waitFor(() => expect(screen.queryByText('Skill market')).toBeNull())
    expect(mocks.get).not.toHaveBeenCalled()
    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('checks for updates when the list opens, also for people who may not add skills', async () => {
    renderWithConsoleQuery(<SkillMarketToolbarEntry canEdit={false} onInstalled={vi.fn()} />)

    await waitFor(() => expect(posted(`${BASE}/check-updates`)).toHaveLength(1))
    expect(screen.queryByText('Skill market')).toBeNull()
  })

  it('updates a card in one click once confirmed', async () => {
    const onUpdated = vi.fn()
    renderWithConsoleQuery(
      <>
        <SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />
        <SkillMarketCardBadge skillId="skill-1" displayName="代码评审" onUpdated={onUpdated} />
      </>,
    )

    fireEvent.click(await screen.findByRole('button', { name: /Update to v1\.1\.0/ }))
    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).queryByText('Overwrites local changes')).toBeNull()
    const confirm = within(dialog).getByRole('button', { name: 'Update' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)

    await waitFor(() => expect(onUpdated).toHaveBeenCalled())
    expect(posted(`${BASE}/installs/skill-1/update`)[0]?.[1]).toEqual({
      body: { confirm_overwrite: false },
    })
    expect(toast.success).toHaveBeenCalledWith('代码评审 updated to v1.1.0')
  })

  it('warns before overwriting what was published here, and confirming carries the consent', async () => {
    answer([check({ locally_modified: true })])
    renderWithConsoleQuery(
      <>
        <SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />
        <SkillMarketCardBadge skillId="skill-1" displayName="代码评审" onUpdated={vi.fn()} />
      </>,
    )

    fireEvent.click(await screen.findByRole('button', { name: /Update to v1\.1\.0/ }))
    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByText('Overwrites local changes')).toBeInTheDocument()
    const confirm = within(dialog).getByRole('button', { name: 'Update' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)

    await waitFor(() => expect(posted(`${BASE}/installs/skill-1/update`)).toHaveLength(1))
    expect(posted(`${BASE}/installs/skill-1/update`)[0]?.[1]).toEqual({
      body: { confirm_overwrite: true },
    })
  })

  it('shows the update without offering it to someone who may not publish the skill', async () => {
    mocks.permissions = { canEdit: true, canPublish: false }
    renderWithConsoleQuery(
      <>
        <SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />
        <SkillMarketCardBadge skillId="skill-1" displayName="代码评审" onUpdated={vi.fn()} />
      </>,
    )

    expect(await screen.findByRole('button', { name: /Update to v1\.1\.0/ })).toBeDisabled()
  })

  it('marks an up-to-date install with its version, and leaves other skills alone', async () => {
    answer([check({ has_update: false, latest_version: '1.0.0' })])
    renderWithConsoleQuery(
      <>
        <SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />
        <SkillMarketCardBadge skillId="skill-1" displayName="代码评审" onUpdated={vi.fn()} />
        <SkillMarketCardBadge skillId="skill-9" displayName="其他" onUpdated={vi.fn()} />
      </>,
    )

    expect(await screen.findByText('Market v1.0.0')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Update to/ })).toBeNull()
    expect(screen.getAllByText(/Market v/)).toHaveLength(1)
  })

  it('installs the chosen skill from the drawer', async () => {
    const onInstalled = vi.fn()
    renderWithConsoleQuery(<SkillMarketToolbarEntry canEdit onInstalled={onInstalled} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Skill market' }))
    fireEvent.click(await screen.findByRole('button', { name: /代码评审/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Install' }))

    await waitFor(() => expect(onInstalled).toHaveBeenCalled())
    expect(posted(`${BASE}/installs`)[0]?.[1]).toEqual({
      body: { namespace: 'team', slug: 'code-review', version: '1.1.0' },
    })
    expect(toast.success).toHaveBeenCalledWith('Installed 代码评审 v1.0.0')
  })

  it('reports a refused install by its reason', async () => {
    mocks.post.mockImplementation(async (url: string) => {
      if (url === `${BASE}/check-updates`) return { data: [] }
      throw new Response(JSON.stringify({ code: 'forbidden' }), { status: 403 })
    })
    renderWithConsoleQuery(<SkillMarketToolbarEntry canEdit onInstalled={vi.fn()} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Skill market' }))
    fireEvent.click(await screen.findByRole('button', { name: /代码评审/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Install' }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('No permission'))
  })
})
