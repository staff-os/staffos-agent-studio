import type { MainNavItem } from '@/app/components/main-nav/types'
import { beforeEach, describe, expect, it } from 'vite-plus/test'
import { groupMainNavItems } from '../main-nav-groups'

/** The flag is read off <body> in the browser, the same attribute `getDatasetMap()` writes. */
const setSplitNav = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.splitIntegrationsNav = 'true'
  else delete document.documentElement.dataset.splitIntegrationsNav
}

const item = (key: string): MainNavItem => ({
  key,
  href: `/${key}`,
  label: key,
  active: (path: string) => path === `/${key}`,
  icon: `i-${key}`,
  activeIcon: `i-${key}-active`,
})

const ITEMS = [
  item('home'),
  item('apps'),
  item('roster'),
  item('datasets'),
  item('models'),
  item('tools'),
]

const shapeOf = (items: readonly MainNavItem[]) =>
  groupMainNavItems(items).map(({ key, labelKey, items }) => ({
    key,
    labelKey,
    items: items.map((item) => item.key),
  }))

describe('groupMainNavItems', () => {
  beforeEach(() => {
    setSplitNav(false)
  })

  it('renders one unlabelled group when the deployment has not opted in', () => {
    expect(shapeOf(ITEMS)).toEqual([
      {
        key: 'all',
        labelKey: undefined,
        items: ['home', 'apps', 'roster', 'datasets', 'models', 'tools'],
      },
    ])
  })

  it('splits the entries into build and connect, with home outside both', () => {
    setSplitNav(true)

    expect(shapeOf(ITEMS)).toEqual([
      { key: 'home', labelKey: undefined, items: ['home'] },
      {
        key: 'build',
        labelKey: 'staffos.mainNav.groups.build',
        items: ['apps', 'roster', 'datasets'],
      },
      {
        key: 'connect',
        labelKey: 'staffos.mainNav.groups.access',
        items: ['models', 'tools'],
      },
    ])
  })

  it('keeps an entry upstream adds later reachable in a trailing unlabelled group', () => {
    setSplitNav(true)

    expect(shapeOf([item('home'), item('apps'), item('something-new')])).toEqual([
      { key: 'home', labelKey: undefined, items: ['home'] },
      { key: 'build', labelKey: 'staffos.mainNav.groups.build', items: ['apps'] },
      { key: 'ungrouped', labelKey: undefined, items: ['something-new'] },
    ])
  })

  it('drops a group whose entries are all hidden by permissions', () => {
    setSplitNav(true)
    // A dataset operator sees neither the studio nor the integration pages.
    expect(shapeOf([item('home'), item('datasets')])).toEqual([
      { key: 'home', labelKey: undefined, items: ['home'] },
      { key: 'build', labelKey: 'staffos.mainNav.groups.build', items: ['datasets'] },
    ])
  })
})
