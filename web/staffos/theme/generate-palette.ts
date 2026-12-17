/**
 * [staffos] Regenerates palette.css from upstream's light theme.
 *
 *   pnpm exec tsx web/staffos/theme/generate-palette.ts
 *
 * Upstream owns ~700 semantic colour variables in packages/dify-ui/src/themes/light.css.
 * Hand-maintaining an override for each one would go stale the moment upstream adds a variable,
 * and the staleness would be invisible: a missed variable renders in Dify blue on an otherwise
 * dark-green page. So the override is derived instead of written.
 *
 * Two passes, in order:
 *
 * 1. **Value mapping.** Every literal upstream uses is rewritten to its counterpart in the
 *    enterprise palette (Dify blue -> dark green, cool grey -> warm grey). This is what makes a
 *    variable added upstream come out correct without anyone touching this file.
 * 2. **Explicit overrides.** A short list of variables whose *role* has no single right answer
 *    at the value level -- upstream reuses #f2f4f7 for both the page background and the tertiary
 *    button fill, and the design system wants those to be different colours.
 *
 * Only variables whose value actually changes are emitted, so the output stays reviewable and a
 * diff after an upstream merge shows exactly what moved.
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const SOURCE = join(HERE, '../../../packages/dify-ui/src/themes/light.css')
const OUTPUT = join(HERE, 'palette.css')

/** Hex literals, lowercased. Anything absent here is deliberately kept as upstream ships it. */
const HEX: Record<string, string> = {
  // Brand blue -> dark green (DESIGN.md 1. 品牌色)
  '#0033ff': '#0f4d3a',
  '#002cde': '#0a3527',
  '#085afc': '#2e7d5f',
  '#e9f0ff': '#eaf3ee',
  '#d0dfff': '#d7e8de',
  '#e5eaff': '#e3efe8',
  // The light end of the brand ramp (`blue-brand-200/300/400`, and the disabled state of
  // anything tinted by it). These carry "brand" in the name upstream, so they must follow it.
  '#a0bdff': '#8fb8a4',
  '#6694ff': '#5c9a80',
  '#3072ff': '#1f6b52',
  // Cool neutrals -> warm neutrals (DESIGN.md 1. 中性色，禁用冷蓝灰)
  '#101828': '#141414',
  '#18222f': '#141414',
  '#354052': '#5c5c56',
  '#495464': '#5c5c56',
  '#676f83': '#8a8a82',
  '#98a2b2': '#a8a8a0',
  '#d0d5dc': '#c9c8c0',
  '#e9ebf0': '#e8e6df',
  '#eaecf0': '#e8e6df',
  '#f2f4f7': '#f4f3ee',
  '#f9fafb': '#f7f6f2',
  '#fcfcfd': '#ffffff',
  // Success -> the palette's secondary green, so "running" reads as part of the brand
  '#17b26a': '#2e7d5f',
  '#079455': '#256b50',
  '#47cd89': '#4a9c7c',
}

/** Space-separated rgb() triples, for the `rgb(r g b / a)` form upstream uses for alphas. */
const RGB: Record<string, string> = {
  '0 51 255': '15 77 58',
  '49 70 255': '20 98 74',
  '16 24 40': '20 20 20',
  '200 206 218': '196 194 182',
  '23 178 106': '46 125 95',
  '9 9 11': '20 20 20',
}

/**
 * Variables where the derived value is wrong because upstream gives one literal two jobs.
 * Keep this list short: every entry is a value that stops tracking upstream.
 */
const EXPLICIT: Record<string, string> = {
  // The page ground is the warmest surface in the palette; the tertiary fill above it is not.
  '--color-background-body': '#fafaf7',
  '--color-background-body-transparent': 'rgb(250 250 247 / 0)',
  '--color-background-default-subtle': '#fffefb',
  // Cards and panels sit on that ground as pure white with a 1px warm border, never a shadow.
  '--color-components-card-bg': '#ffffff',
  '--color-components-card-border': '#e8e6df',
  '--color-components-panel-border': '#e8e6df',
  '--color-components-panel-border-subtle': '#f0efe9',
  // DESIGN.md names three divider weights; upstream's alphas do not land on them.
  '--color-divider-subtle': '#f0efe9',
  '--color-divider-regular': '#e8e6df',
  '--color-divider-deep': '#e2e0d8',
  '--color-divider-solid': '#e2e0d8',
  '--color-divider-accent': '#0f4d3a26',
  // Inputs and the tertiary button share the "浅灰面" role.
  '--color-components-input-bg-normal': '#f7f6f2',
  '--color-components-input-bg-hover': '#f4f3ee',
  '--color-components-input-bg-active': '#ffffff',
  '--color-components-input-border-hover': '#e2e0d8',
  '--color-components-input-border-active': '#0f4d3a88',
  '--color-components-button-tertiary-bg': '#f4f3ee',
  '--color-components-button-tertiary-bg-hover': '#eceae3',
  '--color-components-button-secondary-border': '#e2e0d8',
  '--color-components-button-secondary-border-hover': '#0f4d3a66',
  // Nav and menu active states are the brand tint, not a grey wash.
  '--color-components-menu-item-bg-active': '#0f4d3a12',
  '--color-components-menu-item-bg-hover': '#0f4d3a0d',
  '--color-state-base-hover': '#0f4d3a0d',
  '--color-state-base-active': '#0f4d3a12',
  // The brand ramp's dark end. Upstream derives it from #0033ff, and the value mapping only
  // catches the exact literals, so the ramp is restated here in dark green.
  '--color-brand-color-opacity-200': '#b6cec2',
  '--color-brand-color-opacity-300': '#8fb3a3',
  '--color-brand-color-opacity-400': '#4a8a72',
  '--color-brand-color-opacity-600': '#0c4030',
  '--color-brand-color-opacity-700': '#0a3527',
  '--color-brand-color-opacity-800': '#08291f',
  '--color-brand-color-opacity-900': '#061e17',
  '--color-brand-color-opacity-1000': '#04120e',
  // Accent borders upstream tints with the information blue rather than the brand ramp. Named
  // here rather than value-mapped: the same literal is also the status/util blue, which stays.
  '--color-components-input-border-active-prompt-1': '#2e7d5f',
  '--color-components-input-border-active-prompt-2': '#0f4d3a',
}

const source = readFileSync(SOURCE, 'utf8')

const mapValue = (value: string): string => {
  let next = value
  for (const [from, to] of Object.entries(HEX)) next = next.replaceAll(new RegExp(from, 'gi'), to)
  for (const [from, to] of Object.entries(RGB)) next = next.replaceAll(`rgb(${from}`, `rgb(${to}`)
  return next
}

/** Upstream declares one variable per statement; splitting on `;` survives reformatting. */
const declarations = source
  .split(';')
  // No `\s*` after the colon: it would overlap `[^;]+` on a space, which reads as a
  // super-linear backtracking risk. The value is trimmed on the next line anyway.
  .map((chunk) => /(--color-[\w-]+)\s*:([^;]+)$/.exec(chunk.trim()))
  .filter((match) => match !== null)
  .map((match): [string, string] => [match[1] ?? '', (match[2] ?? '').replace(/\s+/g, ' ').trim()])

const emitted: Array<[string, string]> = []
const seen = new Set<string>()

for (const [name, value] of declarations) {
  if (seen.has(name)) continue
  seen.add(name)
  const mapped = EXPLICIT[name] ?? mapValue(value)
  if (mapped !== value) emitted.push([name, mapped])
}

for (const [name, value] of Object.entries(EXPLICIT)) {
  if (!seen.has(name)) emitted.push([name, value])
}

const body = emitted.map(([name, value]) => `  ${name}: ${value};`).join('\n')
const derived = emitted.length - Object.keys(EXPLICIT).length

writeFileSync(
  OUTPUT,
  `/* Attention: Generated by generate-palette.ts. Do not edit by hand.
 *
 * ${emitted.length} of ${declarations.length} upstream colour variables are re-pointed at the
 * enterprise palette (${derived} derived by value mapping, ${Object.keys(EXPLICIT).length} overridden by name).
 * Variables not listed here keep the value upstream ships -- warning and error colours are
 * deliberately among them, since the palette defines no replacement for them.
 *
 * Scoped to [data-staffos-skin='on'] rather than [data-theme='light'] so the skin is opt-in:
 * without the attribute the app renders exactly as upstream does. Same specificity as
 * upstream's own selector, so this wins only by being imported after it.
 *
 * Regenerate after an upstream merge:  pnpm exec tsx web/staffos/theme/generate-palette.ts
 */
html[data-staffos-skin='on'] {\n${body}\n}\n`,
  'utf8',
)

// Reported on stderr because the lint config reserves console.log.
console.warn(
  `palette.css: ${emitted.length} overrides (${derived} derived, ` +
    `${Object.keys(EXPLICIT).length} explicit) from ${declarations.length} upstream variables`,
)
