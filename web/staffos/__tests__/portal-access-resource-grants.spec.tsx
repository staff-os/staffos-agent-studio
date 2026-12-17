import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { toast } from '@/app/notifications'
import { useSkillPermissions } from '@/features/skills/permissions'
import { renderHookWithConsoleQuery, renderWithConsoleQuery } from '@/test/console/query-data'
import ResourceAccessCenter from '../portal-access/resource-access-center'
import { PortalAccessResourceGrantsPage } from '../portal-access/resource-grants'

/**
 * [staffos] Who may see or change an App, Agent, Skill or knowledge base under portal-access.
 *
 * Every change in the grant panel is saved at once, people and organizations are picked several
 * at a time, what is granted already shows as granted, and the resource access page grants the
 * same people on several resources in one go. The skill pages narrow their workspace-wide keys
 * to what the person holds on the skill at hand.
 */

const { get, post, put } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))

vi.mock('@/service/base', () => ({ get, post, put }))

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

vi.mock('@/context/permission-state', async () => {
  const { atom } = await import('jotai')
  return {
    workspacePermissionKeysAtom: atom([
      'skill.view',
      'skill.edit',
      'skill.publish',
      'skill.delete',
    ]),
  }
})

// Imported inside the factory: the skill hooks under test load react-i18next before this file's
// own imports have run.
vi.mock('react-i18next', async () =>
  (await import('@/test/i18n-mock')).createReactI18nextMock({
    'staffos.portalAccess.levels.view': 'Can view',
    'staffos.portalAccess.levels.edit': 'Can edit',
    'staffos.portalAccess.subjectUser': 'Person',
    'staffos.portalAccess.subjectOrg': 'Organization',
    'staffos.portalAccess.saved': 'Saved',
    'staffos.portalAccess.added': 'Added {{count}}',
    'staffos.portalAccess.addSelected': 'Add selected ({{count}})',
    'staffos.portalAccess.alreadyGranted': 'Granted · {{level}}',
    'staffos.portalAccess.center.batch': 'Grant in bulk ({{count}})',
    'staffos.portalAccess.center.batchDone': 'Granted on {{count}}',
    'staffos.portalAccess.noPortalIdentity': 'No portal session',
  }),
)

const PORTAL_ACCESS_FEATURES = {
  rbac_enabled: false,
  sso_enforced_for_signin: true,
  sso_enforced_for_signin_protocol: 'oauth2' as const,
}

const ORG_GRANT = {
  subject_type: 'org',
  subject_id: '100',
  subject_name: '平台部',
  include_descendants: true,
  expires_at: null,
  level: 'view',
}

const LOADED = { grants: [ORG_GRANT], version: 'v1', levels: ['view', 'edit'] }

const DIRECTORY = {
  '/staffos/portal-access/status': { enabled: true },
  '/staffos/portal-access/directory/orgs': {
    data: [
      { id: '10', name: '总部', parent_id: null },
      { id: '100', name: '平台部', parent_id: '10' },
    ],
  },
  '/staffos/portal-access/directory/users': {
    data: [
      { id: '2002', name: '李四', user_name: 'lisi' },
      { id: '3003', name: '王五', user_name: 'wangwu' },
    ],
    total: 2,
    page: 1,
    size: 20,
  },
}

const answer = (routes: Record<string, unknown>) => (url: string) => {
  const path = url.split('?')[0]!
  if (path in routes) return Promise.resolve(routes[path])
  return Promise.reject(new Response(null, { status: 404 }))
}

/** What the server answers a local administrator: signed in, but with no portal identity. */
const noPortalIdentity = () =>
  Promise.reject(
    new Response(
      JSON.stringify({ code: 'no_portal_identity', message: 'No verified portal session.' }),
      { status: 403, headers: { 'content-type': 'application/json' } },
    ),
  )

/** The checkbox on the row that shows ``text``. */
const checkboxOf = (text: string) =>
  within(screen.getByText(text).closest('label') as HTMLElement).getByRole('checkbox')

describe('the resource grants panel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('names organizations by their path and saves a level change at once', async () => {
    get.mockImplementation(
      answer({ ...DIRECTORY, '/staffos/portal-access/skills/s1/grants': LOADED }),
    )
    put.mockResolvedValue({ ...LOADED, version: 'v2' })
    renderWithConsoleQuery(<PortalAccessResourceGrantsPage kind="skills" resourceId="s1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    const row = (await screen.findByText('总部 / 平台部')).closest('li') as HTMLElement
    fireEvent.click(within(row).getByRole('radio', { name: 'Can edit' }))

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Saved'))
    expect(put).toHaveBeenCalledWith(
      '/staffos/portal-access/skills/s1/grants',
      { body: { version: 'v1', grants: [{ ...ORG_GRANT, level: 'edit' }] } },
    )
  })

  it('adds several people at once and shows who is granted already', async () => {
    get.mockImplementation(
      answer({ ...DIRECTORY, '/staffos/portal-access/datasets/d1/grants': LOADED }),
    )
    put.mockResolvedValue({ ...LOADED, version: 'v2' })
    renderWithConsoleQuery(<PortalAccessResourceGrantsPage kind="datasets" resourceId="d1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    await screen.findByText('李四')
    await userEvent.click(checkboxOf('李四'))
    await userEvent.click(checkboxOf('王五'))
    fireEvent.click(screen.getByRole('button', { name: 'Add selected (2)' }))

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Added 2'))
    const person = (id: string, name: string) => ({
      subject_type: 'user',
      subject_id: id,
      subject_name: name,
      include_descendants: false,
      expires_at: null,
      level: 'view',
    })
    expect(put).toHaveBeenCalledWith(
      '/staffos/portal-access/datasets/d1/grants',
      {
        body: {
          version: 'v1',
          grants: [ORG_GRANT, person('2002', '李四'), person('3003', '王五')],
        },
      },
    )

    fireEvent.click(screen.getByRole('radio', { name: 'Organization' }))
    const granted = checkboxOf('平台部')
    expect(granted).toHaveAttribute('aria-checked', 'true')
    expect(granted).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('Granted · Can view')).toBeInTheDocument()
    expect(checkboxOf('总部')).toHaveAttribute('aria-checked', 'false')
  })
})

describe('the resource grants panel without a portal session', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('says so instead of offering a retry', async () => {
    get.mockImplementation((url: string) =>
      url === '/staffos/portal-access/apps/a1/grants'
        ? noPortalIdentity()
        : answer({ '/staffos/portal-access/status': { enabled: true } })(url),
    )
    renderWithConsoleQuery(<PortalAccessResourceGrantsPage kind="apps" resourceId="a1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('No portal session')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('the resource access page', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('tells a local administrator why there is nothing to manage', async () => {
    get.mockImplementation((url: string) =>
      url === '/staffos/portal-access/me'
        ? noPortalIdentity()
        : answer({ '/staffos/portal-access/status': { enabled: true } })(url),
    )
    renderWithConsoleQuery(<ResourceAccessCenter />, { systemFeatures: PORTAL_ACCESS_FEATURES })

    expect(await screen.findByRole('alert')).toHaveTextContent('No portal session')
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    expect(get).not.toHaveBeenCalledWith(
      expect.stringContaining('/staffos/portal-access/resources'),
      expect.anything(),
      expect.anything(),
    )
  })

  it('echoes the grants on each resource and grants several at once', async () => {
    get.mockImplementation(
      answer({
        ...DIRECTORY,
        '/staffos/portal-access/resources': {
          data: [
            { kind: 'apps', id: 'a1', name: '周报生成', updated_at: null, grants: [ORG_GRANT] },
            { kind: 'apps', id: 'a2', name: '合同审查', updated_at: null, grants: [] },
          ],
          total: 2,
          page: 1,
          limit: 20,
        },
      }),
    )
    post.mockResolvedValue({
      results: [
        { kind: 'apps', resource_id: 'a1', ok: true, code: '', message: '' },
        { kind: 'apps', resource_id: 'a2', ok: true, code: '', message: '' },
      ],
    })
    renderWithConsoleQuery(<ResourceAccessCenter />, { systemFeatures: PORTAL_ACCESS_FEATURES })

    const row = (await screen.findByText('周报生成')).closest('li') as HTMLElement
    expect(within(row).getByText('总部 / 平台部')).toBeInTheDocument()
    expect(within(row).getByText('· Can view')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('checkbox', { name: '周报生成' }))
    await userEvent.click(screen.getByRole('checkbox', { name: '合同审查' }))
    fireEvent.click(screen.getByRole('button', { name: 'Grant in bulk (2)' }))

    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('李四')
    await userEvent.click(
      within(within(dialog).getByText('李四').closest('label') as HTMLElement).getByRole(
        'checkbox',
      ),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add selected (1)' }))

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Granted on 2'))
    expect(post).toHaveBeenCalledWith(
      '/staffos/portal-access/grants/batch',
      {
        body: {
          resources: [
            { kind: 'apps', id: 'a1' },
            { kind: 'apps', id: 'a2' },
          ],
          grants: [
            {
              subject_type: 'user',
              subject_id: '2002',
              include_descendants: false,
              expires_at: null,
              level: 'view',
            },
          ],
        },
      },
    )
  })
})

describe('per-skill permissions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('narrow the workspace keys to the ones held on the skill', async () => {
    get.mockImplementation(
      answer({
        '/staffos/portal-access/status': { enabled: true },
        '/staffos/portal-access/skills/s1/access': {
          permission_keys: ['skill.view'],
          can_manage_access: false,
        },
      }),
    )
    const { result } = renderHookWithConsoleQuery(() => useSkillPermissions('s1'), {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    await waitFor(() => expect(result.current.canEdit).toBe(false))
    expect(result.current.canView).toBe(true)
    expect(result.current.canDelete).toBe(false)
    expect(get).toHaveBeenCalledWith('/staffos/portal-access/skills/s1/access', {})
  })

  it('are the workspace keys, without asking, where portal-access is off', async () => {
    const { result } = renderHookWithConsoleQuery(() => useSkillPermissions('s1'), {
      systemFeatures: { ...PORTAL_ACCESS_FEATURES, sso_enforced_for_signin: false },
    })

    expect(result.current.canEdit).toBe(true)
    expect(result.current.canDelete).toBe(true)
    expect(get).not.toHaveBeenCalled()
  })

  it('are the workspace keys for pages that name no skill', async () => {
    get.mockResolvedValue({ enabled: true })
    const { result } = renderHookWithConsoleQuery(() => useSkillPermissions(), {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    expect(result.current.canEdit).toBe(true)
  })
})
