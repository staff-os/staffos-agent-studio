import type { MainNavRouteConfig } from '@/app/components/main-nav/routes'
import { beforeEach, describe, expect, it } from 'vite-plus/test'
import { applyMainNavOverlay } from '../main-nav-routes'

/**
 * The overlay reads the browser-side value straight off <body>, the same attribute `getDatasetMap()`
 * writes, rather than through `@/env` — see the comment on `splitIntegrationsNavEnabled`.
 */
const setSplitNav = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.splitIntegrationsNav = 'true'
  else delete document.documentElement.dataset.splitIntegrationsNav
}

/** The master switch, read the same way, which is what the Managed Agents entry hangs off. */
const setEnterpriseMode = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.enterpriseMode = 'true'
  else delete document.documentElement.dataset.enterpriseMode
}

const route = (key: string, href: string): MainNavRouteConfig => ({
  key,
  href,
  label: key,
  active: (path: string) => path === href,
  icon: `i-${key}`,
  activeIcon: `i-${key}-active`,
  visibility: () => true,
})

/** Upstream hard-codes the English label on this one entry rather than using a key. */
const AGENTS_ROUTE = {
  key: 'roster',
  href: '/agents',
  label: 'Agents',
  active: (path: string) => path === '/agents',
  icon: 'i-roster',
  activeIcon: 'i-roster-active',
  visibility: () => true,
  feature: 'agentV2',
} as const satisfies MainNavRouteConfig

const UPSTREAM = [
  route('home', '/'),
  route('apps', '/apps'),
  route('integrations', '/integrations/model-provider'),
  route('deployments', '/deployments'),
] as const satisfies readonly MainNavRouteConfig[]

const keysOf = (routes: readonly MainNavRouteConfig[]) => routes.map((item) => item.key)

const activeOf = (routes: readonly MainNavRouteConfig[], key: string) => {
  const found = routes.find((item) => item.key === key)

  if (!found) throw new Error(`no ${key} route`)

  return found.active
}

describe('applyMainNavOverlay', () => {
  beforeEach(() => {
    setSplitNav(false)
    setEnterpriseMode(false)
  })

  it('returns the upstream routes untouched when the deployment has not opted in', () => {
    // Identity, not just equality: the default path must not rebuild the array at all.
    expect(applyMainNavOverlay(UPSTREAM)).toBe(UPSTREAM)
  })

  it('replaces the integrations entry in place, keeping the surrounding order', () => {
    setSplitNav(true)

    expect(keysOf(applyMainNavOverlay(UPSTREAM))).toEqual([
      'home',
      'apps',
      'models',
      'tools',
      'deployments',
    ])
  })

  it('leaves routes alone when upstream no longer ships an integrations entry', () => {
    setSplitNav(true)
    const withoutIntegrations = [route('home', '/'), route('apps', '/apps')] as const

    expect(keysOf(applyMainNavOverlay(withoutIntegrations))).toEqual(['home', 'apps'])
  })

  it('labels the two entries from keys that resolve in every locale', () => {
    setSplitNav(true)
    const routes = applyMainNavOverlay(UPSTREAM)
    const labelKeyOf = (key: string) => {
      const found = routes.find((item) => item.key === key)

      return found && 'labelKey' in found ? found.labelKey : undefined
    }

    // The models entry deliberately does not reuse `settings.provider`: that key also labels the
    // page it points at, so the section and the page inside it would carry the same name.
    expect(labelKeyOf('models')).toBe('staffos.mainNav.models')
    expect(labelKeyOf('tools')).toBe('menus.tools')
  })

  it('swaps the roster entry to a translation key so a Chinese console stops reading "Agents"', () => {
    setSplitNav(true)
    const upstream = [route('home', '/'), AGENTS_ROUTE] as const

    const roster = applyMainNavOverlay(upstream).find((item) => item.key === 'roster')

    expect(roster && 'labelKey' in roster ? roster.labelKey : undefined).toBe(
      'staffos.mainNav.agents',
    )
    expect(roster && 'label' in roster ? roster.label : undefined).toBeUndefined()
    // The entry is gated on the agentV2 flag; dropping `feature` would show it unconditionally.
    expect(roster && 'feature' in roster ? roster.feature : undefined).toBe('agentV2')
  })

  it('leaves the roster label alone when the deployment has not opted in', () => {
    const upstream = [AGENTS_ROUTE] as const

    expect(applyMainNavOverlay(upstream)).toBe(upstream)
  })

  it('activates the models entry only on the model-provider page', () => {
    setSplitNav(true)
    const isActive = activeOf(applyMainNavOverlay(UPSTREAM), 'models')

    expect(isActive('/integrations/model-provider')).toBe(true)
    expect(isActive('/integrations/model-provider/openai')).toBe(true)
    expect(isActive('/integrations/tools/built-in')).toBe(false)
    expect(isActive('/apps')).toBe(false)
  })

  it('activates the tools entry on every integration page that is not the model provider', () => {
    setSplitNav(true)
    const isActive = activeOf(applyMainNavOverlay(UPSTREAM), 'tools')

    expect(isActive('/integrations/tools/built-in')).toBe(true)
    expect(isActive('/integrations/tools/mcp')).toBe(true)
    expect(isActive('/integrations/trigger')).toBe(true)
    // A section upstream adds later still highlights the tools entry rather than nothing.
    expect(isActive('/integrations/something-new')).toBe(true)
    // Upstream's legacy tools path is still linked to from a few places.
    expect(isActive('/tools')).toBe(true)

    expect(isActive('/integrations/model-provider')).toBe(false)
    expect(isActive('/datasets')).toBe(false)
  })

  it('keeps the Home entry, which now leads to the enterprise overview', () => {
    setSplitNav(true)

    // An earlier revision hid this entry, because the page behind it was upstream's template
    // gallery. `web/staffos/home` replaced that page, so the entry is wanted in both modes.
    expect(keysOf(applyMainNavOverlay(UPSTREAM))).toContain('home')
  })

  it('redraws the studio and roster entries as what they list', () => {
    setSplitNav(true)
    const routes = applyMainNavOverlay([
      route('home', '/'),
      route('apps', '/apps'),
      AGENTS_ROUTE,
    ] as const)
    const iconsOf = (key: string) => {
      const found = routes.find((item) => item.key === key)

      return found && { icon: found.icon, activeIcon: found.activeIcon }
    }

    // Upstream draws these as the person doing the work; the entries list workflows and agents.
    // The classes are the 20x20 copies from theme/generate-nav-icons.ts, not the source sprites:
    // the sidebar slot is square, and the sprites are 16x16, 12.1x11.4333 and 24x24.
    expect(iconsOf('apps')).toEqual({
      icon: 'i-staffos-nav-apps',
      activeIcon: 'i-staffos-nav-apps-active',
    })
    expect(iconsOf('roster')).toEqual({
      icon: 'i-staffos-nav-roster',
      activeIcon: 'i-staffos-nav-roster-active',
    })
    // Upstream's house icon suits a landing page; the entry now leads to a dashboard.
    expect(iconsOf('home')).toEqual({
      icon: 'i-staffos-nav-home',
      activeIcon: 'i-staffos-nav-home-active',
    })
  })

  it('leaves an entry it has no icon for exactly as upstream ships it', () => {
    setSplitNav(true)
    const upstream = [route('datasets', '/datasets')] as const

    expect(applyMainNavOverlay(upstream)[0]).toBe(upstream[0])
  })

  it('lists none of the administrator pages, which moved to the account menu', () => {
    setEnterpriseMode(true)
    setSplitNav(true)

    // They live in the settings dialog's "System administration" group (`../admin-settings`).
    expect(keysOf(applyMainNavOverlay(UPSTREAM))).toEqual([
      'home',
      'apps',
      'models',
      'tools',
      'deployments',
    ])

    // In enterprise mode an unset switch follows the master switch (on), so a deployment that
    // keeps upstream's navigation turns it off explicitly.
    document.documentElement.dataset.splitIntegrationsNav = 'false'
    expect(applyMainNavOverlay(UPSTREAM)).toBe(UPSTREAM)
  })
})
