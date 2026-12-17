import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import WebSSOForm from '@/app/(webapp)/webapp-signin/page'
import { toast } from '@/app/notifications'
import { AccessMode } from '@/models/access-control'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { WebAppAccessSection } from '../portal-access/webapp-access'

/**
 * [staffos] Who may open an App's published web app, under portal-access.
 *
 * The access dialog of apps and agents gets a section for it, shown only where the backend holds
 * web apps to the portal; and the web app's sign-in page, where the backend sends people without
 * a portal session, says to sign in to the portal instead of upstream's "sign-in is disabled".
 */

const { get, post, put } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))

vi.mock('@/service/base', () => ({ get, post, put }))

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const navigation = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  searchParams: new URLSearchParams(),
}))

vi.mock('@/next/navigation', () => ({
  useRouter: () => ({ push: navigation.push, replace: navigation.replace }),
  useSearchParams: () => navigation.searchParams,
  usePathname: () => '/',
}))

vi.mock('@/context/web-app-context', () => ({
  useWebAppStore: (selector: (state: object) => unknown) =>
    selector({ shareCode: 'abc', webAppAccessMode: AccessMode.PUBLIC }),
}))

vi.mock('@/service/share', () => ({
  fetchWebOAuth2SSOUrl: vi.fn(),
  fetchWebOIDCSSOUrl: vi.fn(),
  fetchWebSAMLSSOUrl: vi.fn(),
}))

vi.mock('@/service/webapp-auth', () => ({ webAppLogout: vi.fn() }))

const PORTAL_ACCESS_FEATURES = {
  rbac_enabled: false,
  sso_enforced_for_signin: true,
  sso_enforced_for_signin_protocol: 'oauth2' as const,
}

const LOADED = {
  access_mode: 'organization',
  subjects: [],
  version: 'v1',
  modes: ['public', 'organization', 'specific'],
  enforced: true,
}

const ORG = {
  subject_type: 'org',
  subject_id: '100',
  subject_name: '平台部',
  include_descendants: true,
  expires_at: null,
  level: 'use',
}

const DIRECTORY = {
  '/staffos/portal-access/directory/orgs': {
    data: [
      { id: '10', name: '总部', parent_id: null },
      { id: '100', name: '平台部', parent_id: '10' },
    ],
  },
  '/staffos/portal-access/directory/users': {
    data: [{ id: '2002', name: '李四', user_name: 'lisi' }],
    total: 1,
    page: 1,
    size: 20,
  },
}

const answer = (routes: Record<string, unknown>) => (url: string) => {
  const path = url.split('?')[0]!
  if (path in routes) return Promise.resolve(routes[path])
  return Promise.reject(new Response(null, { status: 404 }))
}

const ACCESS_URL = '/staffos/portal-access/apps/a1/webapp-access'

describe('the web app access section', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows nothing where web apps are not held to the portal', async () => {
    get.mockImplementation(answer({ [ACCESS_URL]: { ...LOADED, enforced: false } }))
    const { container } = renderWithConsoleQuery(
      <WebAppAccessSection kind="apps" resourceId="a1" />,
      { systemFeatures: PORTAL_ACCESS_FEATURES },
    )
    await waitFor(() => expect(get).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('is not asked for at all on skills and knowledge bases', () => {
    renderWithConsoleQuery(<WebAppAccessSection kind="skills" resourceId="s1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })
    expect(get).not.toHaveBeenCalled()
  })

  it('saves a mode change at once, with the version it was loaded at', async () => {
    get.mockImplementation(answer({ ...DIRECTORY, [ACCESS_URL]: LOADED }))
    put.mockResolvedValue({ ...LOADED, access_mode: 'public', version: 'v2' })
    renderWithConsoleQuery(<WebAppAccessSection kind="apps" resourceId="a1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    fireEvent.click(
      await screen.findByRole('radio', { name: 'common.staffos.portalAccess.webapp.modes.public' }),
    )

    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(put).toHaveBeenCalledWith(
      ACCESS_URL,
      { body: { access_mode: 'public', subjects: [], version: 'v1' } },
    )
  })

  it('offers only the modes the deployment allows', async () => {
    get.mockImplementation(
      answer({ [ACCESS_URL]: { ...LOADED, modes: ['organization', 'specific'] } }),
    )
    renderWithConsoleQuery(<WebAppAccessSection kind="apps" resourceId="a1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })
    await screen.findByRole('radio', { name: 'common.staffos.portalAccess.webapp.modes.specific' })
    expect(
      screen.queryByRole('radio', { name: 'common.staffos.portalAccess.webapp.modes.public' }),
    ).not.toBeInTheDocument()
  })

  it('adds organizations with everything below them, and removes a listed one', async () => {
    get.mockImplementation(
      answer({
        ...DIRECTORY,
        [ACCESS_URL]: { ...LOADED, access_mode: 'specific', subjects: [ORG] },
      }),
    )
    put.mockResolvedValue({ ...LOADED, access_mode: 'specific', subjects: [ORG], version: 'v2' })
    renderWithConsoleQuery(<WebAppAccessSection kind="apps" resourceId="a1" />, {
      systemFeatures: PORTAL_ACCESS_FEATURES,
    })

    const listed = (await screen.findByText('总部 / 平台部')).closest('li') as HTMLElement
    fireEvent.click(
      within(listed).getByRole('button', { name: 'common.staffos.portalAccess.remove' }),
    )
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        ACCESS_URL,
        { body: { access_mode: 'specific', subjects: [], version: 'v1' } },
      ),
    )

    put.mockClear()
    fireEvent.click(screen.getByRole('radio', { name: 'common.staffos.portalAccess.subjectOrg' }))
    const org = within(screen.getByText('总部').closest('label') as HTMLElement).getByRole(
      'checkbox',
    )
    await userEvent.click(org)
    fireEvent.click(
      screen.getByRole('button', { name: /common\.staffos\.portalAccess\.addSelected/ }),
    )
    await waitFor(() => expect(put).toHaveBeenCalled())
    expect(put.mock.calls[0]![1]).toEqual({
      body: {
        access_mode: 'specific',
        version: 'v2',
        subjects: [
          { subject_type: 'org', subject_id: '100', include_descendants: true, expires_at: null },
          { subject_type: 'org', subject_id: '10', include_descendants: true, expires_at: null },
        ],
      },
    })
  })
})

describe('the web app sign-in page under portal-access', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
    vi.stubGlobal('fetch', fetchMock)
    navigation.searchParams = new URLSearchParams({ redirect_url: '/chat/abc' })
    window.history.replaceState({}, '', '/webapp-signin?redirect_url=%2Fchat%2Fabc')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  const status = (body: object) =>
    fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status: 200 }))

  it('asks people to sign in to the portal, and goes back to the app', async () => {
    status({ enabled: true, webapp_access_control: true })
    renderWithConsoleQuery(<WebSSOForm />, {
      systemFeatures: { ...PORTAL_ACCESS_FEATURES, webapp_auth: { enabled: false } },
    })

    await userEvent.click(
      await screen.findByRole('button', { name: 'common.staffos.portalAccess.webapp.signin.retry' }),
    )
    // Back the way upstream goes after a sign-in here, so the App's page asks afresh.
    expect(navigation.replace).toHaveBeenCalledWith('/chat/abc')
    // Without cookies: a console session must not be ended by opening a web app.
    expect(fetchMock.mock.calls[0]![1]).toEqual({ credentials: 'omit' })
  })

  it("keeps upstream's text where the gate is off", async () => {
    status({ enabled: true, webapp_access_control: false })
    renderWithConsoleQuery(<WebSSOForm />, {
      systemFeatures: { ...PORTAL_ACCESS_FEATURES, webapp_auth: { enabled: false } },
    })
    expect(await screen.findByText('login.webapp.disabled')).toBeInTheDocument()
  })

  it('does not ask outside portal-access', async () => {
    renderWithConsoleQuery(<WebSSOForm />, {
      systemFeatures: { webapp_auth: { enabled: false } },
    })
    expect(await screen.findByText('login.webapp.disabled')).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
