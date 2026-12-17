import type { RecentAppResponse } from '@dify/contracts/api/console/apps/types.gen'
import { screen } from '@testing-library/react'
import { createStore, Provider as JotaiProvider } from 'jotai'
import { queryClientAtom } from 'jotai-tanstack-query'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { usePathname } from '@/next/navigation'
import { consoleQuery } from '@/service/console'
import { createConsoleQueryClient, renderWithConsoleQuery } from '@/test/console/query-data'
import { AppACLPermission } from '@/utils/permission'
import MainNavRecentApps from '../main-nav-recent-apps'

vi.mock('@/next/navigation', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/next/navigation')>()

  return { ...actual, usePathname: vi.fn() }
})

/** The flag is read off <body> in the browser, the same attribute `getDatasetMap()` writes. */
const setSplitNav = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.splitIntegrationsNav = 'true'
  else delete document.documentElement.dataset.splitIntegrationsNav
}

/** Matches the fetch limit the section asks for, which is what keys its cache entry. */
const recentAppsInput = { query: { limit: 6 } }

const app = (overrides: Partial<RecentAppResponse> = {}): RecentAppResponse => ({
  id: 'app-1',
  name: 'Alert triage',
  mode: 'advanced-chat',
  icon_type: 'emoji',
  icon: '🤖',
  icon_background: '#FFEAD5',
  icon_url: null,
  author_name: 'Chen',
  maintainer: null,
  permission_keys: [AppACLPermission.Edit],
  updated_at: 1_700_000_000,
  ...overrides,
})

const renderSection = (apps: RecentAppResponse[]) => {
  const queryClient = createConsoleQueryClient()
  queryClient.setQueryData(consoleQuery.apps.recent.get.queryKey({ input: recentAppsInput }), {
    data: apps,
  })
  // The profile and permission atoms derive from the query cache, so seeding the client is
  // what gives them values -- `renderWithConsoleQuery` fills both by default.
  const store = createStore()
  store.set(queryClientAtom, queryClient)

  return renderWithConsoleQuery(
    <JotaiProvider store={store}>
      <MainNavRecentApps />
    </JotaiProvider>,
    { queryClient },
  )
}

describe('MainNavRecentApps', () => {
  beforeEach(() => {
    setSplitNav(true)
    vi.mocked(usePathname).mockReturnValue('/apps')
  })

  it('links each recent app to the page the user can actually resume work on', () => {
    renderSection([app({ id: 'app-1', name: 'Alert triage', mode: 'advanced-chat' })])

    expect(screen.getByRole('link', { name: 'Alert triage' })).toHaveAttribute(
      'href',
      '/app/app-1/workflow',
    )
  })

  it('shows no more than three apps, so the section stays a shortcut', () => {
    renderSection(
      Array.from({ length: 5 }, (_, index) =>
        app({ id: `app-${index}`, name: `App ${index}`, mode: 'chat' }),
      ),
    )

    expect(screen.getAllByRole('link')).toHaveLength(3)
  })

  it('drops an app the user may only preview rather than showing a row that goes nowhere', () => {
    renderSection([
      app({ id: 'app-1', name: 'Preview only', permission_keys: [AppACLPermission.Preview] }),
      app({ id: 'app-2', name: 'Editable' }),
    ])

    expect(screen.queryByRole('link', { name: 'Preview only' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Editable' })).toBeInTheDocument()
  })

  it('renders nothing at all when the workspace has no recent apps', () => {
    const { container } = renderSection([])

    expect(container).toBeEmptyDOMElement()
  })

  it('renders nothing when the deployment has not opted into the enterprise navigation', () => {
    setSplitNav(false)
    const { container } = renderSection([app()])

    expect(container).toBeEmptyDOMElement()
  })
})
