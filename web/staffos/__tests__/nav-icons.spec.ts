/**
 * [staffos] The sidebar renders every nav icon in a square 20x20 slot (`h-5 w-5` in
 * main-nav/nav-link.tsx). Upstream keeps its own `main-nav-*` sprites at exactly 20x20 for that
 * reason, enforced by packages/iconify-collections/scripts/check-icon-dimensions.ts -- but that
 * check matches by icon *name*, so the sprites this overlay swaps in were never covered by it,
 * and three of them were off-grid: 16x16, 12.1x11.4333 and 12.3333x14, the last stretched 13.6%
 * wider by `w-5`.
 *
 * theme/generate-nav-icons.ts emits a square copy of each. These tests are the check that was
 * missing: the geometry is right, every class the navigation asks for exists, and the generated
 * file is not stale.
 */
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vite-plus/test'
import { applyMainNavOverlay } from '../main-nav-routes'

const HERE = dirname(fileURLToPath(import.meta.url))
const THEME_DIR = join(HERE, '../theme')
const CSS = readFileSync(join(THEME_DIR, 'nav-icons.css'), 'utf8')

type Emitted = { key: string; svg: string }

/** Every `.i-staffos-nav-*` rule in the generated file, with its data: URI decoded back to SVG. */
const emitted = (): Emitted[] => {
  const pattern =
    /\.i-staffos-nav-([a-z-]+)\s*\{[\s\S]*?--svg: url\("data:image\/svg\+xml,(.*?)"\);/g
  const found: Emitted[] = []

  for (const [, key, encoded] of CSS.matchAll(pattern)) {
    if (!key || !encoded) continue

    // The generator only percent-encodes these four; decodeURIComponent would throw on the rest.
    const svg = encoded
      .replace(/%3C/g, '<')
      .replace(/%3E/g, '>')
      .replace(/%23/g, '#')
      .replace(/%25/g, '%')
    found.push({ key, svg })
  }

  return found
}

describe('enterprise nav icons', () => {
  it('emits every icon on a 20x20 grid', () => {
    const icons = emitted()

    expect(icons.length).toBeGreaterThan(0)
    for (const { key, svg } of icons)
      expect(`${key}: ${svg.match(/viewBox='([^']+)'/)?.[1]}`).toBe(`${key}: 0 0 20 20`)
  })

  it('scales uniformly rather than stretching to fill the square slot', () => {
    for (const { key, svg } of emitted()) {
      const transform = svg.match(/transform='translate\([^)]*\) scale\(([^)]+)\)'/)

      // An icon already at 20x20 is passed through with no wrapper at all; one that needed
      // resizing gets a single scale factor, never the `scale(x, y)` pair that would distort it.
      if (transform) expect(`${key}: ${transform[1]}`).not.toContain(',')
    }
  })

  it('defines every class the navigation asks for', () => {
    // The overlay reads the flags off <body>, the same way main-nav-routes.spec.ts sets them.
    // Both are on so that every entry the overlay can add is in the list being checked --
    // Managed Agents hangs off the mode rather than the split, and its icons need covering too.
    document.documentElement.dataset.splitIntegrationsNav = 'true'
    document.documentElement.dataset.enterpriseMode = 'true'

    const defined = new Set(emitted().map(({ key }) => `i-staffos-nav-${key}`))
    const referenced = applyMainNavOverlay([
      {
        key: 'home',
        href: '/',
        label: 'Home',
        active: () => false,
        icon: 'x',
        activeIcon: 'x',
        visibility: () => true,
      },
      {
        key: 'apps',
        href: '/apps',
        label: 'Apps',
        active: () => false,
        icon: 'x',
        activeIcon: 'x',
        visibility: () => true,
      },
      {
        key: 'roster',
        href: '/agents',
        label: 'Agents',
        active: () => false,
        icon: 'x',
        activeIcon: 'x',
        visibility: () => true,
      },
      {
        key: 'integrations',
        href: '/integrations',
        label: 'Integrations',
        active: () => false,
        icon: 'x',
        activeIcon: 'x',
        visibility: () => true,
      },
    ])
      .flatMap((route) => [route.icon, route.activeIcon])
      .filter((name) => name.startsWith('i-staffos-nav-'))

    expect(referenced.length).toBeGreaterThan(0)
    for (const name of referenced)
      expect(`${name} defined: ${defined.has(name)}`).toBe(`${name} defined: true`)
  })

  it('is regenerated from the current icon list', () => {
    // Fails when the list in generate-nav-icons.ts, or a source sprite, moved on without the
    // CSS being rebuilt -- in which case the sidebar still points at the old glyphs.
    expect(() =>
      execFileSync(
        process.execPath,
        ['--experimental-strip-types', join(THEME_DIR, 'generate-nav-icons.ts'), '--check'],
        { stdio: 'pipe' },
      ),
    ).not.toThrow()
  })
})
