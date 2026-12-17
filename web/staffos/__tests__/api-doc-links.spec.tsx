import { Dialog } from '@langgenius/dify-ui/dialog'
import { Popover } from '@langgenius/dify-ui/popover'
import { render, screen } from '@testing-library/react'
import { ServiceApiCardView } from '@/app/components/app/access-point/shared/service-api-card-view'
import ApiAccessCard from '@/app/components/datasets/extra-info/api-access/card'
import { ServiceApiCard } from '@/app/components/datasets/extra-info/service-api/card'
import { renderWithAccountProfile } from '@/test/console/account-profile'
import { DatasetACLPermission } from '@/utils/permission'

/**
 * [staffos] The API references -- docs.dify.ai, out of reach of an intranet -- go with the rest of
 * the documentation entry points: both places a knowledge base offers its own, and the app's
 * service API card, whose disabled placeholder must not stand in for the link either.
 */

let mockDocLinkEnabled = false

vi.mock('@/staffos/doc-links', () => ({
  useDocLinkEnabled: () => mockDocLinkEnabled,
}))

vi.mock('@/hooks/use-api-access-url', () => ({
  useDatasetApiAccessUrl: () => 'https://docs.dify.ai/api-reference/datasets',
}))

vi.mock('@/context/i18n', () => ({
  useDocLink: () => (path: string) => `https://docs.example.test/en${path}`,
}))

vi.mock('@/app/components/app/access-point/shared/api-secret-key-button', () => ({
  ApiSecretKeyButton: () => <button type="button">api-secret-keys</button>,
}))

vi.mock('@/context/workspace-state', async () => {
  const { createWorkspaceStateModuleMock } = await import('@/test/console/state-fixture')
  return createWorkspaceStateModuleMock(() => ({
    currentWorkspace: { id: 'workspace-1' },
  }))
})

vi.mock('@/context/permission-state', async () => {
  const { createPermissionStateModuleMock } = await import('@/test/console/state-fixture')
  return createPermissionStateModuleMock(() => ({
    workspacePermissionKeys: [],
  }))
})

vi.mock('@/context/dataset-detail', () => ({
  useDatasetDetailContextWithSelector: (selector: (state: Record<string, unknown>) => unknown) =>
    selector({
      dataset: { id: 'dataset-123', permission_keys: [DatasetACLPermission.Edit] },
      mutateDatasetRes: vi.fn(),
    }),
}))

vi.mock('@/service/knowledge/use-dataset', () => ({
  useEnableDatasetServiceApi: () => ({ mutateAsync: vi.fn() }),
  useDisableDatasetServiceApi: () => ({ mutateAsync: vi.fn() }),
}))

const renderServiceApiCard = () =>
  render(
    <Dialog>
      <Popover>
        <ServiceApiCard apiBaseUrl="https://api.example.com" canManageApiKey />
      </Popover>
    </Dialog>,
  )

const renderAppServiceApiCard = (available: boolean) =>
  render(
    <ServiceApiCardView
      apiKeyAction={<button type="button">api-secret-keys</button>}
      apiUrl="https://api.example.com/v1"
      appMode="chat"
      available={available}
      status="inService"
      switchDisabled={false}
    />,
  )

describe('API reference links', () => {
  beforeEach(() => {
    mockDocLinkEnabled = false
  })

  it('leaves the service API card with its key button only', () => {
    renderServiceApiCard()

    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'dataset.serviceApi.card.apiKey' }),
    ).toBeInTheDocument()
  })

  it('drops the API access popover link along with the divider above it', () => {
    const { container } = renderWithAccountProfile(<ApiAccessCard apiEnabled />)

    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByRole('switch')).toBeInTheDocument()
    expect(container.querySelector('.h-px')).toBeNull()
  })

  it('drops the app service API card button, disabled placeholder included', () => {
    renderAppServiceApiCard(true)
    renderAppServiceApiCard(false)

    expect(screen.queryByText('appOverview.overview.apiInfo.doc')).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'api-secret-keys' })).toHaveLength(2)
  })

  it('keeps the app service API card button when documentation entry points are shown', () => {
    mockDocLinkEnabled = true
    renderAppServiceApiCard(true)

    expect(
      screen.getByRole('link', { name: /appOverview\.overview\.apiInfo\.doc/ }),
    ).toBeInTheDocument()
  })

  it('keeps both knowledge links when documentation entry points are shown', () => {
    mockDocLinkEnabled = true
    renderServiceApiCard()
    renderWithAccountProfile(<ApiAccessCard apiEnabled />)

    expect(screen.getAllByRole('link')).toHaveLength(2)
  })
})
