/**
 * [staffos] Generates the default avatars a new app and a new agent are created with.
 *
 * Upstream seeds a new app with 🤖 and a new agent with 🧸. After the navigation was regrouped
 * the studio lists workflows and the roster lists agents, so those two defaults are redrawn as
 * what the sections actually hold.
 *
 * The glyphs are not new artwork -- they are lifted from the icon sets the app already ships, so
 * an upstream icon refresh carries them along instead of leaving two drawings behind. The colours
 * are written into the file because an avatar is loaded through <img>, where CSS variables and
 * the `icon_background` column both have no reach.
 *
 * Run from `web/` after changing the size or the palette:
 *
 *   node ../scripts/staffos/make_entity_icons.mjs
 *
 * Consumed by web/staffos/default-entity-icons.ts. See docs/staffos/branding-assets.md.
 */
import { writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'

// Resolved from the working directory, not from this file: the icon packages are `web/`'s
// dependencies, and this script lives outside the workspace that installs them.
const require = createRequire(join(process.cwd(), 'package.json'))
const sets = {
  ri: require('@iconify-json/ri/icons.json'),
  vender: require('@dify/iconify-collections/custom-vender/icons.json'),
}

/** `components-icon-bg-blue-soft` and `text-accent` from web/staffos/theme/palette.css. */
const BACKGROUND = '#eaf3ee'
const FOREGROUND = '#0f4d3a'
const BOX = 48
const GLYPH = 28

const OUTPUTS = [
  { file: 'public/staffos/app-icon-workflow.svg', set: 'vender', name: 'integrations-workflow-as-tool' },
  { file: 'public/staffos/agent-icon-robot.svg', set: 'ri', name: 'robot-2-line' },
]

const render = (setName, iconName) => {
  const set = sets[setName]
  const icon = set.icons[iconName]

  if (!icon) throw new Error(`${setName}:${iconName} is no longer in the icon set`)

  const width = icon.width ?? set.width ?? 24
  const height = icon.height ?? set.height ?? 24
  const scale = GLYPH / Math.max(width, height)
  const x = ((BOX - width * scale) / 2).toFixed(3)
  const y = ((BOX - height * scale) / 2).toFixed(3)

  return [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${BOX}" height="${BOX}" viewBox="0 0 ${BOX} ${BOX}" role="img">`,
    `  <rect width="${BOX}" height="${BOX}" fill="${BACKGROUND}"/>`,
    // Both `color` and `style` so `currentColor` in the glyph resolves in every SVG renderer.
    `  <g transform="translate(${x} ${y}) scale(${scale.toFixed(5)})" color="${FOREGROUND}" style="color:${FOREGROUND}">`,
    `    ${icon.body}`,
    '  </g>',
    '</svg>',
    '',
  ].join('\n')
}

for (const { file, set, name } of OUTPUTS) {
  writeFileSync(file, render(set, name))
  console.log(`wrote ${file}`)
}
