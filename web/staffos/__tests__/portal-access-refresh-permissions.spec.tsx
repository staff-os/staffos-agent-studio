import {
  Menu,
  MenuContent,
  MenuTrigger,
} from '@langgenius/dify-ui/menu'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { toast } from '@/app/notifications'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { PortalAccessRefreshPermissionsMenuItem } from '../portal-access/refresh-permissions-menu-item'

/**
 * [staffos] The account menu's "refresh enterprise permissions" item.
 *
 * It exists for one situation -- a role was changed in portal-access after the person signed in --
 * so what matters is that it shows up only where portal-access runs, that a success re-reads what
 * the page shows, and that a failure is only reported.
 */

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))

vi.mock('@/service/base', () => ({ get, post, put: vi.fn() }))

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.portalAccess.refresh.label': 'Refresh enterprise permissions',
    'staffos.portalAccess.refresh.done': 'Refreshed',
    'staffos.portalAccess.refresh.unavailable': 'Portal unreachable',
    'staffos.portalAccess.refresh.failed': 'Refresh failed',
    'staffos.portalAccess.refresh.noPortalIdentity': 'No portal session',
  }),
)

// What the backend advertises with STAFFOS_PLATFORM_ENABLED on.
const PORTAL_ACCESS_FEATURES = {
  rbac_enabled: false,
  sso_enforced_for_signin: true,
  sso_enforced_for_signin_protocol: 'oauth2' as const,
}

const renderItem = (systemFeatures = PORTAL_ACCESS_FEATURES) =>
  renderWithConsoleQuery(
    <Menu open={true} onOpenChange={() => {}}>
      <MenuTrigger>open</MenuTrigger>
      <MenuContent>
        <PortalAccessRefreshPermissionsMenuItem />
      </MenuContent>
    </Menu>,
    { systemFeatures },
  )

describe('the refresh enterprise permissions menu item', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    get.mockResolvedValue({ enabled: true })
  })

  it('is absent, without asking, where the system features do not look like portal-access', async () => {
    renderItem({ ...PORTAL_ACCESS_FEATURES, sso_enforced_for_signin: false })

    await waitFor(() => expect(screen.getByText('open')).toBeInTheDocument())
    expect(screen.queryByText('Refresh enterprise permissions')).toBeNull()
    expect(get).not.toHaveBeenCalled()
  })

  it('is absent when the status endpoint answers 404', async () => {
    get.mockRejectedValue(new Response(null, { status: 404 }))

    renderItem()

    await waitFor(() =>
      expect(get).toHaveBeenCalledWith('/staffos/portal-access/status'),
    )
    expect(screen.queryByText('Refresh enterprise permissions')).toBeNull()
  })

  it('refreshes, says so, and re-reads every query on success', async () => {
    post.mockResolvedValue({ function_codes: [] })
    const { queryClient } = renderItem()
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')

    fireEvent.click(await screen.findByText('Refresh enterprise permissions'))

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Refreshed'))
    expect(post).toHaveBeenCalledWith(
      '/staffos/portal-access/refresh-permissions',
    )
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith())
  })

  it.each([
    [503, 'Portal unreachable'],
    [403, 'Refresh failed'],
    [401, 'Refresh failed'],
  ])('only reports a %i, leaving the cached permissions alone', async (status, message) => {
    post.mockRejectedValue(new Response(null, { status }))
    const { queryClient } = renderItem()
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')

    fireEvent.click(await screen.findByText('Refresh enterprise permissions'))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(toast.success).not.toHaveBeenCalled()
    expect(invalidate).not.toHaveBeenCalled()
  })

  it('tells a local administrator there is no portal session to refresh', async () => {
    post.mockRejectedValue(
      new Response(JSON.stringify({ code: 'no_portal_identity' }), {
        status: 403,
        headers: { 'content-type': 'application/json' },
      }),
    )
    renderItem()

    fireEvent.click(await screen.findByText('Refresh enterprise permissions'))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('No portal session'))
  })
})
