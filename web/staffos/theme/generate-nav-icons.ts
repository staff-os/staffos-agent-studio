/**
 * [staffos] Regenerates nav-icons.css — the main navigation icons, normalised to a 20x20 grid.
 *
 *   node --experimental-strip-types web/staffos/theme/generate-nav-icons.ts
 *
 * The sidebar renders every nav icon in a fixed 20x20 slot (`h-5 w-5` in main-nav/nav-link.tsx),
 * and upstream keeps its own `main-nav-*` sprites at exactly 20x20 for that reason — there is a
 * dimension check in packages/iconify-collections/scripts/check-icon-dimensions.ts that enforces
 * it. That check matches by icon *name*, so the sprites this overlay swaps in (see
 * staffos/main-nav-routes.ts) were never covered by it, and three of them are wrong:
 *
 *   - `integrations-tools` / `-active` are 12.3333x14. The icons plugin emits a `width: 0.89em`
 *     to preserve that ratio, but `w-5` overrides it, so the glyph is stretched 13.6% wider.
 *   - The remixicon entries are 24x24, i.e. a second grid again.
 *
 * None of that shows up in the pages those sprites were drawn for — the integrations list renders
 * them in a 16px slot through the plugin's ratio-preserving width. It only goes wrong in the
 * sidebar's square slot. So the fix belongs here rather than in the shared collection: the source
 * sprites keep serving their original call sites unchanged, and this file emits a second,
 * square-normalised copy for the sidebar alone.
 *
 * The apps entry is the one case where geometry was not enough. It used to draw
 * `integrations-workflow-as-tool` / `-active`, which are not a line/fill pair at all but two
 * separately drawn glyphs — two squares joined by an S-curve when idle, three pills and two
 * connectors when current — so selecting the entry replaced the icon rather than filling it in.
 * Upstream can ship them that way because the integrations list never renders the pair as two
 * states of one thing. The sidebar does, so this uses remixicon's git-branch pair instead: one
 * glyph, two weights, which is what every other entry here already does.
 *
 * Normalisation is uniform scale + centring, never a stretch: min(20/w, 20/h) keeps the aspect
 * ratio, then the glyph is translated to the middle of the 20x20 canvas. An icon already at
 * 20x20 passes through untouched, byte for byte.
 *
 * Self-contained on purpose. The obvious implementation imports @iconify/utils, but that is a
 * transitive dependency of @egoist/tailwindcss-icons rather than one of web's own, so importing
 * it would mean adding a dependency to web/package.json — an upstream file — to run a script
 * that only this overlay needs. The helpers below are ports of the ones it would have called
 * (svg/url.js, svg/html.js); assertPlain covers what iconToSVG would have handled.
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const OUTPUT = join(HERE, 'nav-icons.css')
const GRID = 20

const require_ = createRequire(import.meta.url)

type IconData = { body: string; width?: number; height?: number }
type IconifyCollection = {
  icons: Record<string, IconData>
  aliases?: Record<string, unknown>
  width?: number
  height?: number
}

const readCollection = (specifier: string): IconifyCollection =>
  JSON.parse(readFileSync(require_.resolve(specifier), 'utf8')) as IconifyCollection

const ri = readCollection('@iconify-json/ri/icons.json')
const vender = readCollection('@dify/iconify-collections/custom-vender/icons.json')

/**
 * `key` names the nav entry, not the sprite, so swapping the artwork later does not leave the
 * class named after an icon it no longer points at.
 */
const ICONS: { key: string; from: IconifyCollection; name: string }[] = [
  { key: 'home', from: ri, name: 'dashboard-line' },
  { key: 'home-active', from: ri, name: 'dashboard-fill' },
  { key: 'apps', from: ri, name: 'git-branch-line' },
  { key: 'apps-active', from: ri, name: 'git-branch-fill' },
  { key: 'roster', from: ri, name: 'robot-2-line' },
  { key: 'roster-active', from: ri, name: 'robot-2-fill' },
  { key: 'models', from: ri, name: 'brain-2-line' },
  { key: 'models-active', from: ri, name: 'brain-2-fill' },
  { key: 'tools', from: vender, name: 'integrations-tools' },
  { key: 'tools-active', from: vender, name: 'integrations-tools-active' },
  { key: 'managed-agents', from: ri, name: 'server-line' },
  { key: 'managed-agents-active', from: ri, name: 'server-fill' },
  { key: 'resource-access', from: ri, name: 'shield-user-line' },
  { key: 'resource-access-active', from: ri, name: 'shield-user-fill' },
  { key: 'resource-migration', from: ri, name: 'swap-box-line' },
  { key: 'resource-migration-active', from: ri, name: 'swap-box-fill' },
  { key: 'audit-log', from: ri, name: 'file-search-line' },
  { key: 'audit-log-active', from: ri, name: 'file-search-fill' },
  { key: 'invocations', from: ri, name: 'pulse-line' },
  { key: 'invocations-active', from: ri, name: 'pulse-fill' },
  { key: 'ops', from: ri, name: 'heart-pulse-line' },
  { key: 'ops-active', from: ri, name: 'heart-pulse-fill' },
]

/** Port of @iconify/utils svg/url.js — encodes only what url() actually needs. */
const encodeSVGforURL = (svg: string) =>
  svg
    .replace(/"/g, "'")
    .replace(/%/g, '%25')
    .replace(/#/g, '%23')
    .replace(/</g, '%3C')
    .replace(/>/g, '%3E')
    .replace(/\s+/g, ' ')

const svgToURL = (svg: string) => `url("data:image/svg+xml,${encodeSVGforURL(svg)}")`

/** Port of @iconify/utils svg/html.js, minus the xlink branch these sprites never hit. */
const iconToHTML = (body: string, attributes: Record<string, string>) => {
  const attrs = Object.entries(attributes)
    .map(([key, value]) => ` ${key}="${value}"`)
    .join('')
  return `<svg xmlns="http://www.w3.org/2000/svg"${attrs}>${body}</svg>`
}

/**
 * Everything below assumes a plain icon: no viewBox offset, no rotate/flip. Every icon in the
 * list is one today. Rather than reimplement iconToSVG's transform handling for a case that does
 * not exist, fail loudly if a future swap brings one in.
 */
const assertPlain = (name: string, icon: Record<string, unknown>) => {
  const extras = Object.keys(icon).filter((key) => !['body', 'width', 'height'].includes(key))
  if (extras.length)
    throw new Error(
      `[staffos] nav icon "${name}" carries ${extras.join(', ')}, which this script does not ` +
        'apply. Handle it here (see @iconify/utils iconToSVG) before using the icon.',
    )
}

const round = (value: number) => Number(value.toFixed(4))

const buildIcon = ({ key, from, name }: (typeof ICONS)[number]) => {
  const icon = from.icons[name]
  if (!icon) {
    const aliased = from.aliases && name in from.aliases
    throw new Error(
      `[staffos] nav icon source missing: ${name}${
        aliased ? ' (it is an alias; resolve it first)' : ''
      }`,
    )
  }
  assertPlain(name, icon)

  const width = icon.width ?? from.width ?? 16
  const height = icon.height ?? from.height ?? 16
  const scale = Math.min(GRID / width, GRID / height)
  const alreadySquare = width === GRID && height === GRID

  const body = alreadySquare
    ? icon.body
    : `<g transform="translate(${round((GRID - width * scale) / 2)} ${round(
        (GRID - height * scale) / 2,
      )}) scale(${round(scale)})">${icon.body}</g>`

  const url = svgToURL(
    iconToHTML(body.replace(/currentColor/g, 'black'), {
      viewBox: `0 0 ${GRID} ${GRID}`,
      width: `${GRID}`,
      height: `${GRID}`,
    }),
  )

  return { key, url, source: `${width}x${height}`, scale: alreadySquare ? 1 : round(scale) }
}

const built = ICONS.map(buildIcon)

const rules = built
  .map(
    ({ key, url, source }) => `  /* ${source} -> ${GRID}x${GRID} */
  .i-staffos-nav-${key} {
    display: block;
    background-color: currentColor;
    -webkit-mask-image: var(--svg);
    mask-image: var(--svg);
    -webkit-mask-repeat: no-repeat;
    mask-repeat: no-repeat;
    -webkit-mask-size: 100% 100%;
    mask-size: 100% 100%;
    --svg: ${url};
  }`,
  )
  .join('\n\n')

const output = `/* [staffos] GENERATED by ./generate-nav-icons.ts -- do not edit by hand.
 *
 * Main navigation icons, every one normalised to a ${GRID}x${GRID} grid so the sidebar's square
 * ${GRID}px slot never stretches them. Regenerate after changing the icon list in that script.
 *
 * layer(components), NOT layer(utilities). The icons plugin can sit in utilities because Tailwind
 * orders its own classes after the plugin's, so \`hidden\` still beats the icon's display:block --
 * which is what makes nav-link.tsx's \`hidden group-aria-[current=page]:block\` pair swap between
 * the line and active glyph. This file is a plain @import landing *after* tailwind's utilities,
 * so in that layer its display:block would win and both glyphs would render at once. components
 * ranks below utilities, so \`hidden\`, \`h-5\` and \`w-5\` all keep the upper hand.
 *
 * No width/height for the same reason the plugin's classes get overridden: the call site's
 * h-5 w-5 owns the slot size.
 */

@layer components {
${rules}
}
`

/**
 * `--check` re-derives the CSS and compares instead of writing, so a change to the icon list
 * that was never regenerated fails a test rather than shipping a sidebar still pointing at the
 * old glyphs. See __tests__/nav-icons.spec.ts.
 */
if (process.argv.includes('--check')) {
  const current = readFileSync(OUTPUT, 'utf8')
  if (current !== output) {
    console.error(
      `[staffos] ${OUTPUT} is stale -- regenerate it:\n` +
        '  node --experimental-strip-types web/staffos/theme/generate-nav-icons.ts',
    )
    process.exit(1)
  }
  // Reported on stderr because the lint config reserves console.log, same as generate-palette.ts.
  console.warn(`[staffos] ${OUTPUT} is up to date (${built.length} icons)`)
} else {
  writeFileSync(OUTPUT, output)

  for (const { key, source, scale } of built)
    console.warn(`  ${key.padEnd(14)} ${source.padEnd(16)} scale ${scale}`)
  console.warn(`\n[staffos] wrote ${OUTPUT} (${built.length} icons)`)
}
