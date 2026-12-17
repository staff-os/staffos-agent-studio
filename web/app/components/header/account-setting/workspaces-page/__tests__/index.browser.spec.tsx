import type {
  ManagedWorkspaceResponse,
  WorkspaceManagementResponse,
} from '@dify/contracts/api/console/workspaces/types.gen'
import type { consoleClient } from '@/service/console'
import { page } from 'vite-plus/test/browser'
import { render } from 'vitest-browser-react'
import { QueryClientTestProvider } from '@/test/console/query-provider'
import { createTestQueryClient } from '@/test/query-client'
import WorkspacesPage from '../index'

const api = vi.hoisted(() => ({
  list: vi.fn<typeof consoleClient.workspaces.manage.get>(),
  create: vi.fn<typeof consoleClient.workspaces.manage.post>(),
  rename: vi.fn<typeof consoleClient.workspaces.manage.byWorkspaceId.patch>(),
  remove: vi.fn<typeof consoleClient.workspaces.manage.byWorkspaceId.delete>(),
}))

// boundary: 用传输响应替代服务器，保留真实查询缓存、表单和确认弹窗。
vi.mock('@/service/console', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/console')>()
  const { withConsoleResponses } = await import('@/test/console/service-responses')
  return {
    ...actual,
    consoleQuery: withConsoleResponses(actual.consoleQuery, {
      'workspaces.manage.get': api.list,
      'workspaces.manage.post': api.create,
      'workspaces.manage.byWorkspaceId.patch': api.rename,
      'workspaces.manage.byWorkspaceId.delete': api.remove,
    }),
  }
})

const workspace = (id: string, name: string): ManagedWorkspaceResponse => ({
  id,
  name,
  current: false,
  can_switch: true,
  can_edit: true,
  can_delete: true,
})
let overview: WorkspaceManagementResponse

beforeEach(() => {
  overview = {
    is_platform_admin: true,
    can_create: true,
    workspaces: [{ ...workspace('home', 'Home'), current: true, can_delete: false }],
  }
  api.list.mockReset().mockImplementation(async () => structuredClone(overview))
  api.create.mockReset().mockImplementation(async ({ body }) => {
    overview.workspaces.push(workspace('new', body.name))
    return { result: 'success' }
  })
  api.rename.mockReset().mockImplementation(async ({ params, body }) => {
    overview.workspaces = overview.workspaces.map((row) =>
      row.id === params.workspace_id ? { ...row, name: body.name } : row,
    )
    return { result: 'success' }
  })
  api.remove.mockReset().mockImplementation(async ({ params }) => {
    overview.workspaces = overview.workspaces.filter((row) => row.id !== params.workspace_id)
  })
})

async function setup() {
  const queryClient = createTestQueryClient()
  onTestFinished(() => queryClient.clear())
  return render(
    <QueryClientTestProvider queryClient={queryClient}>
      <WorkspacesPage />
    </QueryClientTestProvider>,
  )
}

it('creates, renames and deletes a workspace through the real controls and refreshes the list', async () => {
  const screen = await setup()
  await screen.getByRole('button', { name: 'navigation.workspaces.create' }).click()
  await screen.getByRole('textbox', { name: 'navigation.workspaces.name' }).fill('  Research  ')
  await screen.getByRole('button', { name: 'common.operation.save' }).click()
  await expect.element(screen.getByText('Research', { exact: true })).toBeVisible()
  expect(api.create).toHaveBeenCalledExactlyOnceWith({ body: { name: 'Research' } })
  const row = screen.getByRole('listitem').filter({ hasText: 'Research' })
  await row.getByRole('button', { name: 'common.operation.edit' }).click()
  await screen.getByRole('textbox', { name: 'navigation.workspaces.name' }).fill('  Engineering  ')
  await screen.getByRole('button', { name: 'common.operation.save' }).click()
  await expect.element(screen.getByText('Engineering', { exact: true })).toBeVisible()
  expect(api.rename).toHaveBeenCalledExactlyOnceWith({
    params: { workspace_id: 'new' },
    body: { name: 'Engineering' },
  })
  await screen
    .getByRole('listitem')
    .filter({ hasText: 'Engineering' })
    .getByRole('button', { name: 'common.operation.delete' })
    .click()
  const dialog = page.getByRole('alertdialog')
  await expect.element(dialog).toBeVisible()
  expect(api.remove).not.toHaveBeenCalled()
  await dialog.getByRole('button', { name: 'common.operation.cancel' }).click()
  await expect.element(dialog).not.toBeInTheDocument()
  await screen
    .getByRole('listitem')
    .filter({ hasText: 'Engineering' })
    .getByRole('button', { name: 'common.operation.delete' })
    .click()
  await dialog.getByRole('button', { name: 'common.operation.delete' }).click()
  await expect.element(screen.getByText('Engineering', { exact: true })).not.toBeInTheDocument()
  expect(api.remove).toHaveBeenCalledExactlyOnceWith({ params: { workspace_id: 'new' } })
  await expect.element(screen.getByText('Home', { exact: true })).toBeVisible()
})

it('shows only authorized controls and preserves names on a narrow screen', async () => {
  await page.viewport(360, 800)
  overview = {
    is_platform_admin: false,
    can_create: false,
    workspaces: [
      {
        ...workspace('member', 'A workspace with a long name'),
        current: true,
        can_edit: false,
        can_delete: false,
      },
    ],
  }
  const screen = await setup()
  await expect.element(screen.getByText('A workspace with a long name')).toBeVisible()
  await expect
    .element(screen.getByRole('button', { name: 'navigation.workspaces.create' }))
    .not.toBeInTheDocument()
  await expect
    .element(screen.getByRole('button', { name: 'common.operation.edit' }))
    .not.toBeInTheDocument()
  await expect
    .element(screen.getByRole('button', { name: 'common.operation.delete' }))
    .not.toBeInTheDocument()
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth)
})

it('keeps the draft after a failed creation so the user can retry', async () => {
  api.create.mockRejectedValueOnce(new Error('Network unavailable'))
  const screen = await setup()
  await screen.getByRole('button', { name: 'navigation.workspaces.create' }).click()
  const name = screen.getByRole('textbox', { name: 'navigation.workspaces.name' })
  await name.fill('Retry workspace')
  const save = screen.getByRole('button', { name: 'common.operation.save' })
  await save.click()
  await expect.element(save).toBeEnabled()
  await expect.element(name).toHaveValue('Retry workspace')
  await save.click()
  await expect.element(screen.getByText('Retry workspace', { exact: true })).toBeVisible()
  expect(api.create).toHaveBeenCalledTimes(2)
})
