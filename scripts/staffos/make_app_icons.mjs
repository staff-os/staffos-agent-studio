/**
 * [staffos] Renders the PWA / browser-tab icon set from the corporate mark.
 *
 * Upstream ships `icon-*.png`, `apple-touch-icon.png` and `manifest.json` at the web root and
 * names them from static tags in `app/layout.tsx`. Those tags are server-rendered, so the
 * requests go out with the first byte of HTML -- long before `useDocumentTitle` gets a chance to
 * swap the favicon on the client. An enterprise console therefore asks for Dify's icons on every
 * page load no matter what branding says, and the browser tab, the install prompt and the iOS
 * home screen all show them.
 *
 * These are the replacements. They are rendered rather than drawn: `logo.svg` is the mark this
 * fork already ships, so a corrected mark reaches every size by re-running this script instead of
 * being redrawn nine times.
 *
 * Run from `web/` after changing the mark or the palette:
 *
 *   node ../scripts/staffos/make_app_icons.mjs
 *
 * Consumed by web/staffos/branding.ts and web/public/staffos/manifest.json.
 * See docs/staffos/branding-assets.md.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
// 复用项目处理图像的工作区依赖，从任意目录运行时均能定位。
const require = createRequire(join(HERE, '..', '..', 'packages', 'image-resources', 'package.json'))
const sharp = require('sharp')
const ASSETS = join(HERE, '..', '..', 'web', 'public', 'staffos')
/**
 * 登录标志与浏览器图标共享 StaffOS 门户图形及 Studio 配色。
 */
const MARK = join(ASSETS, 'logo-mark.svg')

/**
 * The skin's deepest green and its page background (web/staffos/theme/palette.css). Written in
 * rather than imported: these files are read by the browser chrome and by iOS, neither of which
 * can resolve a CSS variable.
 */
const BRAND = '#0f4d3a'
const PAPER = '#fafaf7'

/**
 * `coverage` is how much of the square's edge the mark spans.
 *
 * A maskable icon may be cropped to any shape the platform likes, down to a circle inscribed in
 * the middle 80%; the mark is kept inside that so a rounded-square launcher never clips the
 * shield's corners. Apple composites onto black instead of honouring transparency, so its icon
 * gets the paper background rather than none.
 */
const TARGETS = [
  { file: 'icon-192x192.png', size: 192, coverage: 0.92, background: null },
  { file: 'icon-512x512.png', size: 512, coverage: 0.92, background: null },
  { file: 'icon-maskable-512x512.png', size: 512, coverage: 0.56, background: PAPER },
  { file: 'apple-touch-icon.png', size: 180, coverage: 0.78, background: PAPER },
]

const TRANSPARENT = { r: 0, g: 0, b: 0, alpha: 0 }

const svg = readFileSync(MARK)

mkdirSync(ASSETS, { recursive: true })

for (const { file, size, coverage, background } of TARGETS) {
  // Rendered at the box the mark should occupy and then padded out to the full square, rather
  // than rendered at full size and scaled: the SVG is vector, so rasterising once at the final
  // dimensions keeps the edges crisp.
  const box = Math.round(size * coverage)
  const mark = await sharp(svg, { density: 384 })
    .resize(box, box, { fit: 'contain', background: TRANSPARENT })
    .png()
    .toBuffer()

  const canvas = sharp({
    create: {
      width: size,
      height: size,
      channels: 4,
      background: background ?? TRANSPARENT,
    },
  })

  await canvas
    .composite([{ input: mark, gravity: 'centre' }])
    .png({ compressionLevel: 9 })
    .toFile(join(ASSETS, file))

  console.log(`${file}  ${size}×${size}  mark ${box}px${background ? ` on ${background}` : ''}`)
}

/**
 * The manifest names the icons above and nothing else the deployment cannot serve. Upstream's
 * shortcuts are dropped rather than translated: they point at 工作室 and 知识库 under names and
 * an icon size this set does not carry, and a shortcut is not what makes the console usable.
 *
 * Every URL here is RELATIVE, and has to stay that way. A manifest's URLs resolve against the
 * manifest's own address, which is `<basePath>/staffos/manifest.json` -- so a relative one comes
 * out right whether the console is mounted at the root or under /dify, and a root-relative one
 * ('/staffos/icon-192x192.png', '/apps') is correct only at the root and 404s everywhere else.
 * Nothing can fix it after the fact either: the manifest is a static file, and the base path is
 * not known when it is written.
 */
const manifest = {
  name: '智能体平台',
  short_name: '智能体平台',
  description: '构建企业级智能体与工作流',
  icons: [
    { src: 'icon-192x192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: 'icon-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    {
      src: 'icon-maskable-512x512.png',
      sizes: '512x512',
      type: 'image/png',
      purpose: 'maskable',
    },
  ],
  theme_color: BRAND,
  background_color: PAPER,
  display: 'standalone',
  // ../ is the console root: the manifest sits one directory down, in staffos/.
  scope: '../',
  start_url: '../apps',
  orientation: 'portrait-primary',
  categories: ['productivity', 'utilities', 'developer'],
  lang: 'zh-Hans',
  dir: 'ltr',
  prefer_related_applications: false,
}

const manifestPath = join(ASSETS, 'manifest.json')
writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`)
console.log('manifest.json')

/**
 * The browser-tab icon, as a multi-size ICO.
 *
 * Written by hand rather than with an image library: sharp does not encode ICO, and the format
 * is a 6-byte header, one 16-byte directory entry per size, and the payloads. Since Vista those
 * payloads may be PNG as-is, so nothing is re-encoded here -- the entries are PNGs sharp
 * produced.
 *
 * Three sizes because the browser picks per context: 16 for the tab, 32 for the bookmark bar and
 * the task switcher, 48 for a pinned Windows shortcut. A single 32 would be scaled into all
 * three, and the shield's outline is what goes first when it is.
 */
const ICO_SIZES = [16, 32, 48]

const entries = await Promise.all(
  ICO_SIZES.map(async (size) => ({
    size,
    png: await sharp(svg, { density: 384 })
      .resize(size, size, { fit: 'contain', background: TRANSPARENT })
      .png({ compressionLevel: 9 })
      .toBuffer(),
  })),
)

const header = Buffer.alloc(6)
header.writeUInt16LE(0, 0) // reserved
header.writeUInt16LE(1, 2) // 1 = icon
header.writeUInt16LE(entries.length, 4)

// Payloads start after the header and the whole directory.
let offset = 6 + entries.length * 16

const directory = entries.map(({ size, png }) => {
  const entry = Buffer.alloc(16)
  // A 0 in the width/height byte means 256; every size here is smaller, so it is written as-is.
  entry.writeUInt8(size, 0)
  entry.writeUInt8(size, 1)
  entry.writeUInt8(0, 2) // palette entries -- none, the payload is truecolour PNG
  entry.writeUInt8(0, 3) // reserved
  entry.writeUInt16LE(1, 4) // colour planes
  entry.writeUInt16LE(32, 6) // bits per pixel
  entry.writeUInt32LE(png.length, 8)
  entry.writeUInt32LE(offset, 12)
  offset += png.length
  return entry
})

writeFileSync(
  join(ASSETS, 'favicon.ico'),
  Buffer.concat([header, ...directory, ...entries.map(({ png }) => png)]),
)
console.log(`favicon.ico  ${ICO_SIZES.join('/')}`)
