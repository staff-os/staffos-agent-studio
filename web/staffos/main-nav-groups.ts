import type { MainNavItem } from '@/app/components/main-nav/types'
import { useMemo } from 'react'
import { splitIntegrationsNavEnabled } from './main-nav-flag'

/**
 * [staffos] Build/Connect grouping for the main navigation.
 *
 * Splitting "Integrations" into "Models" and "Tools" takes the top level to six flat entries,
 * which is past the point where a flat list still reads as a list. The two groups separate them
 * by who touches them and how often: Build (studio, agents, knowledge) is where business users
 * live day to day, Connect (models, tools) is what a platform admin configures once. Home is
 * deliberately outside both -- it is the way back to the overview, not a peer of the sections.
 *
 * The group headings are unclickable 12px labels, so they add a reading aid without adding an
 * interaction level.
 *
 * Like the route overlay this is a no-op out of the box: with `NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV`
 * unset every item comes back in one unlabelled group, which renders exactly the flat list
 * upstream renders today -- same order, same DOM, so upstream's navigation spec is untouched.
 */

export type MainNavGroupLabelKey = 'staffos.mainNav.groups.build' | 'staffos.mainNav.groups.access'

export type MainNavGroup = {
  key: string
  /** Absent for the groups that carry no heading: home, and anything not classified below. */
  labelKey?: MainNavGroupLabelKey
  items: MainNavItem[]
}

const HOME_KEY = 'home'
const BUILD_KEYS = new Set(['apps', 'roster', 'datasets', 'deployments'])
/**
 * The administrator-only pages (Managed Agents, resource access and migration, the audit and
 * invocation logs, the operations overview) are no longer sidebar entries: they moved to the
 * settings dialog (see `./admin-settings`). So Connect is back to what a platform admin wires up.
 */
const CONNECT_KEYS = new Set(['models', 'tools'])

/**
 * An entry upstream adds later belongs to no group here, and dropping it would take a working
 * page out of the navigation entirely. It goes into a trailing unlabelled group instead: still
 * reachable, visibly ungrouped, and therefore obvious as something to classify at the next merge.
 */
export const groupMainNavItems = (items: readonly MainNavItem[]): MainNavGroup[] => {
  if (!splitIntegrationsNavEnabled()) return [{ key: 'all', items: [...items] }]

  const home: MainNavItem[] = []
  const build: MainNavItem[] = []
  const connect: MainNavItem[] = []
  const ungrouped: MainNavItem[] = []

  for (const item of items) {
    if (item.key === HOME_KEY) home.push(item)
    else if (BUILD_KEYS.has(item.key)) build.push(item)
    else if (CONNECT_KEYS.has(item.key)) connect.push(item)
    else ungrouped.push(item)
  }

  return [
    { key: 'home', items: home },
    { key: 'build', labelKey: 'staffos.mainNav.groups.build' as const, items: build },
    { key: 'connect', labelKey: 'staffos.mainNav.groups.access' as const, items: connect },
    { key: 'ungrouped', items: ungrouped },
  ].filter((group) => group.items.length > 0)
}

/**
 * The navigation's groups.
 *
 * This used to hold back the entries that read their visibility from the query cache until
 * hydration was over, since the server cannot see that cache. Those entries all moved to the
 * settings dialog (`./admin-settings`), which reads them through hooks, so every entry left here decides
 * from props alone and the server and the browser agree on the first render.
 */
export const useMainNavGroups = (items: readonly MainNavItem[]): MainNavGroup[] =>
  useMemo(() => groupMainNavItems(items), [items])
