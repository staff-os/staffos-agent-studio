import type { AgentAppPartial } from '@dify/contracts/api/console/agent/types.gen'
import { Menu, MenuContent } from '@langgenius/dify-ui/menu'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, renderHook, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { AgentPermission } from '@/features/agent-v2/acl'
import { AgentRosterList } from '@/features/agent-v2/roster/components/agent-roster-list'
import { usePortalAccessSkillAccessEntry } from '../portal-access/skill-access'

/**
 * [staffos] Access grants open from the Agent and Skill list cards' "more" menus, so managing
 * who may see or change one does not mean opening it first.
 */

const portalAccess = vi.hoisted(() => ({ enabled: true, canManageSkill: true }))

vi.mock('../portal-access/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../portal-access/api')>()),
  usePortalAccessEnabled: () => portalAccess.enabled,
}))

vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    // Only the per-skill access question goes through useQuery in these hooks.
    useQuery: (options: { queryKey: readonly unknown[] }) =>
      options.queryKey[0] === 'staffos'
        ? {
            data: { permission_keys: [], can_manage_access: portalAccess.canManageSkill },
          }
        : actual.useQuery(options as never),
  }
})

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

vi.mock('@/features/agent-v2/roster/components/agent-roster-tags', () => ({ AgentRosterTags: () => null }))

vi.mock('@/features/agent-v2/permissions', () => ({ useCanCreateAgents: () => true }))

vi.mock('@/app/components/app/use-export-app-dsl', () => ({
  useExportAppDsl: () => ({ exportAppDsl: vi.fn(), isExporting: false }),
}))

vi.mock('@/hooks/use-timestamp', () => ({
  default: () => ({ formatTime: () => '06/12/2026 12:00:00 PM' }),
}))

vi.mock('@/service/console', () => ({
  consoleQuery: {
    agent: {
      byAgentId: {
        get: { queryKey: () => ['agent-detail'] },
        copy: { post: { mutationOptions: () => ({ mutationFn: vi.fn() }) } },
        delete: { mutationOptions: () => ({ mutationFn: vi.fn() }) },
        put: { mutationOptions: () => ({ mutationFn: vi.fn() }) },
      },
    },
  },
}))

const createAgent = (permissionKeys: string[]): AgentAppPartial => ({
  permission_keys: permissionKeys,
  active_config_is_published: true,
  app_id: 'app-1',
  description: '',
  id: 'agent-1',
  icon: '🧸',
  icon_background: '#F5F3FF',
  icon_type: 'emoji',
  icon_url: null,
  mode: 'agent',
  name: 'Research Agent',
  published_reference_count: 0,
  published_references: [],
  role: 'Research Assistant',
})

const renderRoster = (agent: AgentAppPartial) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentRosterList
        onOpenTagManagement={vi.fn()}
        state={{
          status: 'ready',
          agents: [agent],
          emptyState: 'roster',
          footer: { status: 'none' },
          isFetching: false,
        }}
      />
    </QueryClientProvider>,
  )

const ACCESS_ITEM = /staffos\.portalAccess\.title/
const MORE = /agentRoster\.roster\.moreActions/

describe('the agent card menu', () => {
  beforeEach(() => {
    portalAccess.enabled = true
  })

  it('opens the access grants from the more menu', async () => {
    const user = userEvent.setup()
    renderRoster(createAgent(Object.values(AgentPermission)))

    await user.click(screen.getByRole('button', { name: MORE }))
    await user.click(await screen.findByRole('menuitem', { name: ACCESS_ITEM }))

    expect(await screen.findByRole('dialog')).toHaveTextContent('grants agents/agent-1')
  })

  it('still shows the more button to someone who may only grant access', async () => {
    const user = userEvent.setup()
    renderRoster(createAgent([AgentPermission.AccessConfig]))

    await user.click(screen.getByRole('button', { name: MORE }))
    const menu = await screen.findByRole('menu')
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(1)
    expect(within(menu).getByRole('menuitem', { name: ACCESS_ITEM })).toBeInTheDocument()
  })

  it('offers nothing without the access_config key', async () => {
    const user = userEvent.setup()
    renderRoster(
      createAgent(Object.values(AgentPermission).filter((k) => k !== AgentPermission.AccessConfig)),
    )

    await user.click(screen.getByRole('button', { name: MORE }))
    await screen.findByRole('menu')
    expect(screen.queryByRole('menuitem', { name: ACCESS_ITEM })).not.toBeInTheDocument()
  })

  it('stays upstream when portal-access is off', async () => {
    portalAccess.enabled = false
    const user = userEvent.setup()
    renderRoster(createAgent(Object.values(AgentPermission)))

    await user.click(screen.getByRole('button', { name: MORE }))
    await screen.findByRole('menu')
    expect(screen.queryByRole('menuitem', { name: ACCESS_ITEM })).not.toBeInTheDocument()
  })
})

describe('the skill card entry', () => {
  beforeEach(() => {
    portalAccess.enabled = true
    portalAccess.canManageSkill = true
  })

  const renderEntry = () =>
    renderHook(() => usePortalAccessSkillAccessEntry('skill-1', 'Refund approval'), {
      wrapper: ({ children }) => (
        <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
      ),
    })

  it('opens the access grants from the menu item', async () => {
    const user = userEvent.setup()
    const { result, rerender } = renderEntry()
    const { unmount } = render(
      <Menu open>
        <MenuContent>{result.current.menuItem}</MenuContent>
      </Menu>,
    )

    await user.click(screen.getByRole('menuitem', { name: ACCESS_ITEM }))
    unmount()
    rerender()
    render(<>{result.current.dialog}</>)

    expect(screen.getByRole('dialog')).toHaveTextContent('grants skills/skill-1')
  })

  it('is absent for someone who may not manage access', () => {
    portalAccess.canManageSkill = false
    const { result } = renderEntry()

    expect(result.current).toEqual({ menuItem: null, dialog: null })
  })
})
