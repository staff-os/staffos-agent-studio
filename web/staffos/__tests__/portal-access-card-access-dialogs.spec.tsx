import { createAlertDialogHandle } from '@langgenius/dify-ui/alert-dialog'
import { createDialogHandle } from '@langgenius/dify-ui/dialog'
import type { AppPartial } from '@dify/contracts/api/console/apps/types.gen'
import type { DatasetCardItem } from '@/app/components/datasets/list/dataset-card/types'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { AppCardInteractions } from '@/app/components/apps/app-card/interactions'
import DatasetCard from '@/app/components/datasets/list/dataset-card'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { AppACLPermission, DatasetACLPermission } from '@/utils/permission'

/**
 * [staffos] The App and knowledge base cards already carry upstream's "access permissions" menu
 * item; with portal-access on it opens the same grants dialog as the Agent and Skill cards instead
 * of sending the person into the detail page. With portal-access off it still navigates.
 */

const portalAccess = vi.hoisted(() => ({ enabled: true }))
const mockPush = vi.hoisted(() => vi.fn())

vi.mock('../portal-access/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../portal-access/api')>()),
  usePortalAccessEnabled: () => portalAccess.enabled,
}))

vi.mock('../portal-access/manages-access', () => ({
  portalAccessManagesAccess: () => portalAccess.enabled,
}))

vi.mock('../portal-access/resource-grants', () => ({
  PortalAccessResourceGrantsDialog: ({
    kind,
    resourceId,
    open,
  }: {
    kind: string
    resourceId: string
    open: boolean
  }) => (open ? <div role="dialog">{`grants ${kind}/${resourceId}`}</div> : null),
}))

vi.mock('@/next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: vi.fn() }),
}))

vi.mock('@/app/components/app/use-export-app-dsl', () => ({
  useExportAppDsl: () => ({ exportAppDsl: vi.fn(), isExporting: false }),
  useExportWorkflowAppDsl: () => ({ exportWorkflowAppDsl: vi.fn(), isExporting: false }),
}))

vi.mock('@/service/access-control/use-app-access-control', () => ({
  useGetUserCanAccessApp: () => ({ data: { result: false }, isLoading: false }),
}))

const consoleState = vi.hoisted(() => ({
  userProfile: { id: 'user-1' },
  workspacePermissionKeys: [] as string[],
  isCurrentWorkspaceDatasetOperator: false,
}))

vi.mock('@/context/workspace-state', async () => {
  const { createWorkspaceStateModuleMock } = await import('@/test/console/state-fixture')
  return createWorkspaceStateModuleMock(() => consoleState)
})
vi.mock('@/context/permission-state', async () => {
  const { createPermissionStateModuleMock } = await import('@/test/console/state-fixture')
  return createPermissionStateModuleMock(() => consoleState)
})

// The knowledge base card's own pieces are upstream's business; only its menu matters here.
vi.mock('@/app/components/datasets/list/dataset-card/components/corner-labels', () => ({
  default: () => null,
}))
vi.mock('@/app/components/datasets/list/dataset-card/components/dataset-card-header', () => ({
  default: () => null,
}))
vi.mock('@/app/components/datasets/list/dataset-card/components/dataset-card-footer', () => ({
  default: () => null,
}))
vi.mock('@/app/components/datasets/list/dataset-card/components/description', () => ({
  default: () => null,
}))
vi.mock('@/app/components/datasets/list/dataset-card/components/dataset-card-modals', () => ({
  default: () => null,
}))
vi.mock('@/features/tag-management/components/dataset-card-tags', () => ({
  DatasetCardTags: () => null,
}))
vi.mock('@/app/components/datasets/list/dataset-card/components/operations-menu', () => ({
  default: ({ openAccessConfig }: { openAccessConfig: () => void }) => (
    // Like the real dropdown, keep the click from reaching the card's own navigation.
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation()
        openAccessConfig()
      }}
    >
      access
    </button>
  ),
}))

const render = (ui: React.ReactElement) =>
  renderWithConsoleQuery(ui, {
    accountProfile: consoleState.userProfile,
    systemFeatures: {
      rbac_enabled: false,
      sso_enforced_for_signin: true,
      sso_enforced_for_signin_protocol: 'oauth2',
      webapp_auth: { enabled: false },
    },
  })

const app = {
  id: 'app-1',
  name: '周报生成',
  mode: 'workflow',
  icon_type: 'emoji',
  icon: '🤖',
  icon_background: '#FFEAD5',
  description: '',
  created_by: 'someone-else',
  maintainer: 'someone-else',
  permission_keys: [AppACLPermission.AccessConfig],
  is_starred: false,
} as unknown as AppPartial

const dataset = {
  id: 'dataset-1',
  name: '制度库',
  provider: 'vendor',
  runtime_mode: 'general',
  is_published: true,
  embedding_available: true,
  created_by: 'someone-else',
  maintainer: 'someone-else',
  permission_keys: [DatasetACLPermission.AccessConfig, 'dataset.acl.readonly'],
  tags: [],
} as unknown as DatasetCardItem

describe('the app card', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    portalAccess.enabled = true
  })

  const openAccess = async () => {
    render(
      <AppCardInteractions
        onDelete={vi.fn()}
        app={app}
        dialogs={{
          edit: createDialogHandle(),
          duplicate: createDialogHandle(),
          switchApp: createDialogHandle(),
          exportSecrets: createAlertDialogHandle(),
        }}
      >
        <a href="/app/app-1">card</a>
      </AppCardInteractions>,
    )
    fireEvent.click(screen.getByRole('button', { name: /operation\.moreActionsFor/ }))
    await waitFor(() => {
      fireEvent.click(screen.getByText('navigation.settings.resourceAccess'))
    })
  }

  it('opens the grants dialog instead of the detail page', async () => {
    await openAccess()

    expect(await screen.findByRole('dialog')).toHaveTextContent('grants apps/app-1')
    expect(mockPush).not.toHaveBeenCalled()
  })
})

describe('the knowledge base card', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    portalAccess.enabled = true
  })

  it('opens the grants dialog instead of the detail page', async () => {
    render(<DatasetCard onDelete={vi.fn()} dataset={dataset} />)
    fireEvent.click(screen.getByRole('button', { name: 'access' }))

    expect(await screen.findByRole('dialog')).toHaveTextContent('grants datasets/dataset-1')
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('still goes to the detail page when portal-access is off', () => {
    portalAccess.enabled = false
    render(<DatasetCard onDelete={vi.fn()} dataset={dataset} />)
    fireEvent.click(screen.getByRole('button', { name: 'access' }))

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mockPush).toHaveBeenCalledTimes(1)
    expect(mockPush).toHaveBeenCalledWith('/datasets/dataset-1/access-config')
  })
})
