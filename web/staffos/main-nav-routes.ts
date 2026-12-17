import type { MainNavRouteConfig } from '@/app/components/main-nav/routes'
import { buildIntegrationPath } from '@/app/components/integrations/routes'
import { splitIntegrationsNavEnabled } from './main-nav-flag'

/**
 * [staffos] Main navigation overlay.
 *
 * Upstream puts model providers and tools behind one "Integrations" entry. For an enterprise
 * deployment those are two different jobs done by two different people -- binding an inference
 * service is a one-off platform-admin task, wiring a tool is ongoing build work -- so they are
 * listed side by side at the top level instead.
 *
 * The entries themselves are plain data in `MAIN_NAV_ROUTES`, and editing that array in place
 * would put a conflict on the file at every upstream merge, since upstream reorders and extends
 * it often. So the array stays untouched and is passed through this function instead: upstream
 * keeps a single import plus a single call, both outside the array literal, which is where the
 * merge conflicts would otherwise land.
 *
 * Like the i18n overlay, this is a no-op out of the box. With `NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV`
 * unset the upstream array is returned by identity, so the ~1400-line upstream navigation spec
 * keeps passing without a single edit -- the deployment opts in, the test suite does not.
 *
 * Both entries point at existing integration pages. There is no `/models` or `/tools` route to
 * build: splitting the top level is a navigation change, not a new surface.
 *
 * Two smaller edits ride along in the same pass, for the same reason -- they are edits to the
 * same array, and the array is the file that merges: the roster entry is relabelled (see
 * `AGENTS_LABEL_OVERLAY`) and three entries are redrawn (see `ICON_OVERLAY`).
 */

const MODEL_PROVIDER_PATH = buildIntegrationPath('provider')

const isPathUnderRoute = (pathname: string, route: string) =>
  pathname === route || pathname.startsWith(`${route}/`)

const VISIBLE_TO_ALL = (): boolean => true

/**
 * Everything under `/integrations` that is not the model-provider page is reached from the tools
 * entry -- data sources, endpoints, triggers, agent strategies and extensions included. Phrasing
 * it as "the rest" rather than listing the sections means a section added upstream is still
 * reachable and still highlights something, instead of silently leaving the navigation with no
 * active item. `/tools` is upstream's legacy path, kept here because links to it still exist.
 */
const isToolsPathname = (pathname: string) =>
  isPathUnderRoute(pathname, '/tools') ||
  (isPathUnderRoute(pathname, '/integrations') && !isPathUnderRoute(pathname, MODEL_PROVIDER_PATH))

/**
 * The tools entry reuses `menus.tools` (工具 / Tools), which already ships in every locale.
 *
 * The models entry does not reuse `settings.provider`: that key reads "模型供应商 / Model
 * Provider" and is also the label of the second-level page it points at, so reusing it would
 * name the section and the page inside it identically. It gets its own overlay key instead --
 * the top level names the domain, the page inside it names the page.
 */
const SPLIT_INTEGRATION_ROUTES = [
  {
    key: 'models',
    href: MODEL_PROVIDER_PATH,
    labelKey: 'staffos.mainNav.models',
    active: (path: string) => isPathUnderRoute(path, MODEL_PROVIDER_PATH),
    icon: 'i-staffos-nav-models',
    activeIcon: 'i-staffos-nav-models-active',
    visibility: VISIBLE_TO_ALL,
  },
  {
    key: 'tools',
    href: buildIntegrationPath('builtin'),
    labelKey: 'menus.tools',
    active: isToolsPathname,
    icon: 'i-staffos-nav-tools',
    activeIcon: 'i-staffos-nav-tools-active',
    visibility: VISIBLE_TO_ALL,
  },
] as const satisfies readonly MainNavRouteConfig[]

export type SplitIntegrationRoute = (typeof SPLIT_INTEGRATION_ROUTES)[number]

/**
 * The administrator-only pages -- Managed Agents, resource access, resource migration, the audit
 * and invocation logs, the operations overview -- used to be appended here. They now live in the
 * settings dialog's "System administration" group instead (`./admin-settings`), so the main
 * navigation lists only what people build and connect with.
 */

const HOME_ROUTE_KEY = 'home'

/**
 * Upstream labels the agent roster with a hard-coded English `label: 'Agents'` rather than a
 * translation key, so a Chinese console renders the entry in English while every neighbour
 * around it is translated. Rewriting it here rather than in the upstream array keeps the fix
 * out of the file that merges, at the cost of one more overlay key.
 *
 * Only the label changes -- href, highlight rule, icons and visibility stay whatever upstream
 * currently ships, so an upstream change to the roster entry still lands.
 */
const AGENTS_ROUTE_KEY = 'roster'
const AGENTS_LABEL_OVERLAY = { labelKey: 'staffos.mainNav.agents' } as const

export type LocalisedAgentsRoute = {
  key: string
  href: string
  active: (pathname: string) => boolean
  icon: string
  activeIcon: string
  visibility: MainNavRouteConfig['visibility']
  feature?: MainNavRouteConfig['feature']
} & typeof AGENTS_LABEL_OVERLAY

const localiseAgentsLabel = <T extends MainNavRouteConfig>(route: T): T | LocalisedAgentsRoute => {
  if (route.key !== AGENTS_ROUTE_KEY || route.label === undefined) return route

  // Rebuilt field by field rather than spread: the upstream entry carries `label?: never` as the
  // discriminant of its union, and a spread would keep that and collapse the new key to `never`.
  return {
    key: route.key,
    href: route.href,
    active: route.active,
    icon: route.icon,
    activeIcon: route.activeIcon,
    visibility: route.visibility,
    // Carried through, or the roster entry would outlive the `agentV2` flag that gates it.
    ...(route.feature ? { feature: route.feature } : {}),
    ...AGENTS_LABEL_OVERLAY,
  }
}

/**
 * Icon swaps for three upstream entries.
 *
 * Upstream draws the studio entry as a person with a sparkle and the agent roster as a pair of
 * boots. Both are metaphors for the person doing the work; what the entries actually list is a
 * set of workflows and a set of agents, so they are redrawn as the thing they contain.
 *
 * Home is redrawn for a different reason: the house means "the page you start on", which was
 * right for a gallery and is wrong for a page whose job is to show the state of your work. A
 * dashboard glyph says what the page now is.
 *
 * All three replacements are existing remixicon sprites, not new artwork, and each is a genuine
 * line/fill pair -- one glyph in two weights, which is what the active state needs. The workflow
 * entry used upstream's "workflow as tool" sprite at first; it had to go because its two files
 * are not a pair but two separately drawn glyphs, so selecting the entry swapped the icon out
 * instead of filling it in. git-branch says the same thing with one glyph.
 *
 * They are referenced through `i-staffos-nav-*` rather than the sprite's own class, because the
 * sidebar slot is a square 20x20 and neither source is drawn on that grid: remixicon is 24x24 and
 * the tools glyph is 12.3333x14, which `w-5` stretched 13.6% wider. Upstream's own main-nav
 * sprites are all 20x20 and there is a dimension check enforcing that, but it matches by icon
 * name, so nothing caught these. web/staffos/theme/generate-nav-icons.ts emits a
 * uniformly-scaled, centred 20x20 copy of each; the source sprites are untouched and still serve
 * the integrations list at its own 16px size.
 *
 * Icons only -- href, highlight rule, visibility and feature gate stay whatever upstream ships.
 */
const ICON_OVERLAY: Record<string, Pick<MainNavRouteConfig, 'icon' | 'activeIcon'>> = {
  [HOME_ROUTE_KEY]: {
    icon: 'i-staffos-nav-home',
    activeIcon: 'i-staffos-nav-home-active',
  },
  apps: {
    icon: 'i-staffos-nav-apps',
    activeIcon: 'i-staffos-nav-apps-active',
  },
  [AGENTS_ROUTE_KEY]: {
    icon: 'i-staffos-nav-roster',
    activeIcon: 'i-staffos-nav-roster-active',
  },
}

const applyIconOverlay = <T extends MainNavRouteConfig | LocalisedAgentsRoute>(route: T): T => {
  const icons = ICON_OVERLAY[route.key]

  // Cast because a spread over a generic widens to `T & {...}`, which TypeScript will not accept
  // back as `T`. Only `icon` and `activeIcon` are replaced, and both already have that type.
  return icons ? ({ ...route, ...icons } as T) : route
}

/**
 * Replaces the integrations entry in place, so the two new entries inherit its position in the
 * order rather than being appended after whatever upstream adds next.
 *
 * The Home entry used to be dropped here, because the page behind it was upstream's gallery of
 * example apps. `/` now serves the enterprise overview (see `web/staffos/home`), so the entry
 * stays where upstream puts it and only its icon is redrawn below; its label is reworded through
 * the i18n overlay, which reaches the document title at the same time.
 */
export const applyMainNavOverlay = <T extends MainNavRouteConfig>(
  routes: readonly T[],
): readonly (T | SplitIntegrationRoute | LocalisedAgentsRoute)[] => {
  if (!splitIntegrationsNavEnabled()) return routes

  return routes.flatMap<T | SplitIntegrationRoute | LocalisedAgentsRoute>((route) =>
    route.key === 'integrations'
      ? [...SPLIT_INTEGRATION_ROUTES]
      : [applyIconOverlay(localiseAgentsLabel(route))],
  )
}
