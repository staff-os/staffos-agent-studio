import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { SettingsModal } from '@/app/components/header/account-setting/settings-modal'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createNuqsTestWrapper } from '@/test/nuqs-testing'
import { useEmbeddedInSettings } from '../admin-settings/embed'

/**
 * [staffos] The administrator pages sit in the settings dialog as a "System administration" group
 * beside "Workspace", and open in the dialog's right pane rather than as pages of their own.
 *
 * The pages themselves are stubbed: each owns behavior tested elsewhere. The stubs report whether
 * they were told they are inside the dialog, which is what decides their frame.
 */

vi.mock('@/service/console', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/console')>()
  const { withConsoleResponses } = await import('@/test/console/service-responses')
  return {
    ...actual,
    consoleQuery: withConsoleResponses(actual.consoleQuery, {
      'workspaces.current.members.get': async () => ({ accounts: [] }),
      'workspaces.byWorkspaceId.members.pendingInvitations.get': async () => ({ invitations: [] }),
    }),
  }
})

const stubPage = (name: string) => ({
  default: function StubPage() {
    return <p>{`${name} page${useEmbeddedInSettings() ? ' (in settings)' : ''}`}</p>
  },
})

vi.mock('@/staffos/admin-settings/managed-agents', () => stubPage('managed agents'))
vi.mock('@/staffos/portal-access/resource-access-center', () => stubPage('resource access'))
vi.mock('@/staffos/migration', () => stubPage('migration'))
vi.mock('@/staffos/audit', () => stubPage('audit'))
vi.mock('@/staffos/invocations', () => stubPage('invocations'))
vi.mock('@/staffos/ops', () => stubPage('ops'))

const setEnterpriseMode = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.enterpriseMode = 'true'
  else delete document.documentElement.dataset.enterpriseMode
}

const GROUP = 'common.staffos.settings.adminGroup'

function renderSettings(destination: string, role: string) {
  const { wrapper: UrlProvider, onUrlUpdate } = createNuqsTestWrapper({
    searchParams: `?settings=${destination}`,
    hasMemory: true,
  })
  renderWithConsoleQuery(
    <UrlProvider>
      <SettingsModal />
    </UrlProvider>,
    {
      currentWorkspace: { role } as never,
      workspacePermissionKeys: ['workspace.member.manage'],
      features: {},
    },
  )
  return { onUrlUpdate }
}

const findSettings = async () => {
  await act(async () => vi.dynamicImportSettled())
  return screen.findByRole('dialog', { name: 'navigation.settings.settings' })
}

describe('the System administration group of the settings dialog', () => {
  beforeEach(() => {
    setEnterpriseMode(true)
  })

  afterEach(() => {
    setEnterpriseMode(false)
  })

  it('lists the administrator pages beside Workspace and opens them in the right pane', async () => {
    const user = userEvent.setup()
    const { onUrlUpdate } = renderSettings('audit-log', 'owner')
    const dialog = await findSettings()

    expect(within(dialog).getByText(GROUP)).toBeInTheDocument()
    expect(within(dialog).getByText('navigation.settings.workspace')).toBeInTheDocument()
    // Resource access waits for portal-access, which is off here.
    for (const name of ['managedAgents', 'resourceMigration', 'auditLog', 'invocations', 'ops'])
      expect(
        within(dialog).getByRole('button', { name: `common.staffos.mainNav.${name}` }),
      ).toBeInTheDocument()
    expect(
      within(dialog).queryByRole('button', { name: 'common.staffos.mainNav.resourceAccess' }),
    ).not.toBeInTheDocument()

    // The dialog draws the heading; the page is told it is inside the dialog.
    expect(
      within(dialog).getByRole('heading', { name: 'common.staffos.mainNav.auditLog', level: 3 }),
    ).toBeVisible()
    expect(await within(dialog).findByText('audit page (in settings)')).toBeInTheDocument()

    // One click to the next page, without leaving the dialog.
    await user.click(within(dialog).getByRole('button', { name: 'common.staffos.mainNav.ops' }))
    await waitFor(() =>
      expect(onUrlUpdate.mock.lastCall?.[0].searchParams.get('settings')).toBe('ops'),
    )
    await act(async () => vi.dynamicImportSettled())
    expect(await within(dialog).findByText('ops page (in settings)')).toBeInTheDocument()
  })

  it('is absent for a member who is not an administrator, who lands on Members instead', async () => {
    renderSettings('audit-log', 'normal')
    const dialog = await findSettings()

    expect(within(dialog).queryByText(GROUP)).not.toBeInTheDocument()
    expect(
      within(dialog).getByRole('heading', { name: 'navigation.settings.members', level: 3 }),
    ).toBeVisible()
    expect(within(dialog).queryByText(/audit page/)).not.toBeInTheDocument()
  })

  it('is absent from a build without ENTERPRISE_MODE, where every one of these pages is a 404', async () => {
    setEnterpriseMode(false)
    renderSettings('members', 'owner')
    const dialog = await findSettings()

    expect(within(dialog).queryByText(GROUP)).not.toBeInTheDocument()
  })
})
