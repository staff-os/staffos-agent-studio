import { render, screen } from '@testing-library/react'
import { createStore, Provider as JotaiProvider } from 'jotai'
import { queryClientAtom } from 'jotai-tanstack-query'
import { renderToReadableStream } from 'react-dom/server'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { MainNav } from '@/app/components/main-nav'
import { getQueryClient } from '@/app/get-query-client'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
import { usePathname } from '@/next/navigation'
import {
  createConsoleQueryClient,
  createConsoleQueryWrapper,
  renderWithConsoleQuery,
} from '@/test/console/query-data'

/**
 * [staffos] Proves the enterprise navigation as a user reads it: no home entry, then the two
 * labelled groups. Upstream's own navigation spec covers the default (mode off) rendering, so
 * this one only exercises the opted-in shape -- the one upstream never sees.
 *
 * The surrounding chrome is stubbed out. Every piece of it -- workspace card, account section,
 * search, tour -- owns behavior tested elsewhere and would only add fixtures here.
 */

/**
 * Set before the module graph loads: `MAIN_NAV_ROUTES` applies the overlay once, at import time,
 * matching production where the flags are fixed by the time anything renders. One switch, since
 * that is how a deployment turns this on -- the per-item overrides are covered in
 * `enterprise-flags.spec`.
 */
vi.hoisted(() => {
  document.documentElement.dataset.enterpriseMode = 'true'
})

vi.mock('react-i18next', async () => {
  const actual = await vi.importActual<typeof import('react-i18next')>('react-i18next')
  const { createReactI18nextMock } = await import('@/test/i18n-mock')

  // Only the labels this spec reads; everything else falls back to its key path.
  return {
    ...actual,
    ...createReactI18nextMock({
      'contacts.directory.title': '通讯录',
      'navigation.mainNav.home': '主页',
      'navigation.menus.apps': '工作室',
      'navigation.menus.datasets': '知识库',
      'navigation.menus.tools': '工具',
      'navigation.menus.status': '',
      'navigation.mainNav.integrations': '集成',
      'common.staffos.mainNav.models': '模型服务',
      'common.staffos.mainNav.agents': '智能体',
      'common.staffos.mainNav.managedAgents': '托管智能体',
      'common.staffos.mainNav.resourceAccess': '资源权限',
      'common.staffos.mainNav.resourceMigration': '资源迁移',
      'common.staffos.mainNav.auditLog': '审计日志',
      'common.staffos.mainNav.invocations': '调用日志',
      'common.staffos.mainNav.ops': '运行总览',
      'common.staffos.mainNav.groups.build': '构建',
      'common.staffos.mainNav.groups.access': '接入',
    }),
  }
})
vi.mock('@/next/navigation', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/next/navigation')>()

  return { ...actual, usePathname: vi.fn() }
})
vi.mock('@/features/agent-v2/feature-flag', () => ({ isAgentV2Enabled: () => true }))
vi.mock('@/app/components/main-nav/components/workspace-card', () => ({
  WorkspaceCard: () => null,
}))
vi.mock('@/app/components/main-nav/components/account-section', () => ({ default: () => null }))
vi.mock('@/app/components/main-nav/components/search-button', () => ({
  MainNavSearchButton: () => null,
}))
vi.mock('@/app/components/main-nav/components/contact-support', () => ({ default: () => null }))
vi.mock('@/app/components/main-nav/components/help-menu', () => ({ default: () => null }))
vi.mock('@/app/components/main-nav/components/web-apps-section', () => ({ default: () => null }))
vi.mock('@/app/components/step-by-step-tour/mount', () => ({ default: () => null }))
vi.mock('@/staffos/main-nav-recent-apps', () => ({ default: () => null }))

const renderNav = () => {
  const queryClient = createConsoleQueryClient()
  const store = createStore()
  store.set(queryClientAtom, queryClient)

  return renderWithConsoleQuery(
    <JotaiProvider store={store}>
      <MainNav />
    </JotaiProvider>,
    // `features` is seeded because MainNav reads it itself: left unseeded, its real fetch goes out
    // or not depending on how far the test gets before cleanup, which is load-dependent.
    { queryClient, workspacePermissionKeys: ['agent.manage'], features: {} },
  )
}

const navigationText = () =>
  screen
    .getAllByRole('link')
    .map((link) => link.textContent?.trim())
    .filter(Boolean)

const adminLinkSelector = [
  'a[href^="/managed-agents"]',
  'a[href="/resource-access"]',
  'a[href="/resource-migration"]',
  'a[href="/audit-logs"]',
  'a[href="/invocations"]',
  'a[href="/ops"]',
].join(', ')

describe('MainNav with the enterprise navigation', () => {
  beforeEach(() => {
    vi.mocked(usePathname).mockReturnValue('/apps')
  })

  it('groups the sections under Build and Connect, keeping the overview on top', () => {
    const { container } = renderNav()

    expect(screen.getByText('构建')).toBeInTheDocument()
    expect(screen.getByText('接入')).toBeInTheDocument()
    // 主页 is the enterprise overview (`web/staffos/home`), relabelled 总览 by the copy overlay,
    // which this shell renders without.
    // No administrator pages here: they live in the settings dialog (`admin-settings`).
    expect(navigationText()).toEqual([
      '主页',
      '工作室',
      '智能体',
      '知识库',
      '模型服务',
      '工具',
      '通讯录',
    ])
    expect(container.querySelector(adminLinkSelector)).toBeNull()
  })

  /**
   * A full-page load used to hang on its skeleton: the server's query client is always empty, so
   * it rendered the "nothing known" list, while the browser hydrated with the role and system
   * features already cached and drew a different one. The sidebar sits outside every Suspense
   * boundary, so React could not contain the mismatch and the root never finished hydrating.
   */
  describe('on a full-page load', () => {
    afterEach(() => {
      getQueryClient().clear()
    })

    it('hydrates the server markup as is, even when the browser cache knows more', async () => {
      const { wrapper: Wrapper } = createConsoleQueryWrapper({
        workspacePermissionKeys: ['agent.manage'],
        features: {},
      })
      const ui = (
        <Wrapper>
          <MainNav />
        </Wrapper>
      )

      // The server: `getQueryClient()` hands it a fresh client, so nothing is cached.
      getQueryClient().clear()
      const stream = await renderToReadableStream(ui)
      await stream.allReady
      const html = await new Response(stream).text()

      // The browser: portal-access manages access here, and the layout has hydrated that already.
      getQueryClient().setQueryData(systemFeaturesQueryOptions().queryKey, {
        rbac_enabled: false,
        sso_enforced_for_signin: true,
        sso_enforced_for_signin_protocol: 'oauth2',
      } as never)
      const container = document.body.appendChild(document.createElement('div'))
      container.innerHTML = html
      const onRecoverableError = vi.fn()

      render(ui, { container, hydrate: true, onRecoverableError })

      expect(onRecoverableError).not.toHaveBeenCalled()
      expect(navigationText()).toEqual([
        '主页',
        '工作室',
        '智能体',
        '知识库',
        '模型服务',
        '工具',
        '通讯录',
      ])
      expect(container.querySelector(adminLinkSelector)).toBeNull()
    })
  })

  it('draws the studio and roster entries as what they list', () => {
    const { container } = renderNav()

    // Upstream draws these as the person doing the work -- a figure with a sparkle, a pair of
    // boots. What the entries list is workflows and agents. The classes are the square 20x20
    // copies (theme/generate-nav-icons.ts), which is what the sidebar's `h-5 w-5` slot needs.
    expect(container.querySelector('.i-staffos-nav-apps-active')).toBeInTheDocument()
    expect(container.querySelector('.i-staffos-nav-roster')).toBeInTheDocument()
    expect(container.querySelector('.i-custom-vender-main-nav-studio')).toBeNull()
    expect(container.querySelector('.i-custom-vender-main-nav-roster')).toBeNull()
  })
})
