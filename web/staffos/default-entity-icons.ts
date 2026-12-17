import { withBasePath } from './base-path'
import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] What a create form starts on: an enterprise icon rather than upstream's emoji.
 *
 * Upstream seeds a new app with 🤖 and a new agent with 🧸. Both are placeholders, and both are
 * wrong for this console after the navigation was regrouped: the studio now lists workflows and
 * the roster lists agents, so a new app opens on the workflow mark and a new agent on the robot.
 *
 * ## Why `link` and not a new icon type
 *
 * `icon_type` already has three values -- `emoji`, `image`, `link` -- and `link` means exactly
 * this: the icon is an image somewhere else, and `icon` holds its URL. The agent roster already
 * reads and writes it. So nothing is invented here; the assets ship under `web/public/staffos`
 * and the stored value is an ordinary root-relative URL.
 *
 * The alternative was a sentinel emoji that a patched renderer swaps for a glyph. That puts a
 * value in the database that means nothing to anything else -- the DSL export, the webapp, the
 * chat avatar -- and renders as literal text everywhere the patch does not reach.
 *
 * ## What is stored
 *
 * The bare path, without `basePath`, and the prefix is put back when the icon is drawn.
 *
 * Storing it the other way round was tried first, on the reading that several places draw a
 * `link` icon and only one of them was ours. They turn out to converge: `AppIcon` is the single
 * component that renders one, whether it arrives as `icon` with `iconType='link'` or as an
 * `imageUrl` that the agent surfaces produce by mapping `link` onto `image` themselves. One
 * `resolveShippedIconUrl` there covers every call site, with no further injection points.
 *
 * Which makes the bare path the better thing to keep. A stored prefix is a copy of a deployment
 * setting inside a data row: correct until the deployment moves, and orphaning every icon created
 * before it did -- which is exactly what happened when this console went under /dify, and what
 * the normalisation below also repairs for the rows already written.
 *
 * Turning the flag off afterwards does not rewrite existing rows; apps created while it was on
 * keep their icon, which still renders, because the assets ship in every build.
 */

export type EnterpriseLinkIcon = {
  type: 'link'
  icon: string
  url: string
}

/** Everything the web container ships lives here, which is what makes the test below safe. */
const SHIPPED_PREFIX = '/staffos/'

const APP_ICON_PATH = `${SHIPPED_PREFIX}app-icon-workflow.svg`
const AGENT_ICON_PATH = `${SHIPPED_PREFIX}agent-icon-robot.svg`

const enterpriseEntityIconsEnabled = () => enterpriseFlag('entityIcons')

const linkIcon = (path: string): EnterpriseLinkIcon => ({ type: 'link', icon: path, url: path })

/**
 * Point a shipped-asset URL at where this container actually serves it.
 *
 * Narrow on purpose. Only a path under `/staffos/` is touched -- those are files this build
 * carries, so the base path it is mounted at is the whole answer for them. Everything else is
 * returned untouched: an absolute URL belongs to another host, and the signed URL behind an
 * `image` icon is the API's to compose, not ours to rewrite.
 *
 * Idempotent, so a row written while the prefix was being stored is left as it is.
 */
export const resolveShippedIconUrl = (url: string | undefined) =>
  url?.startsWith(SHIPPED_PREFIX) ? withBasePath(url) : url

/**
 * The icon a blank app is created with, or `undefined` to leave upstream's emoji in place.
 * Returned rather than thrown at the caller as a constant so the flag is read at render time,
 * which is when the `<body>` attributes it reads are available.
 */
export const enterpriseDefaultAppIcon = (): EnterpriseLinkIcon | undefined =>
  enterpriseEntityIconsEnabled() ? linkIcon(APP_ICON_PATH) : undefined

/** The icon a blank agent is created with, or `undefined` to leave upstream's emoji in place. */
export const enterpriseDefaultAgentIcon = (): EnterpriseLinkIcon | undefined =>
  enterpriseEntityIconsEnabled() ? linkIcon(AGENT_ICON_PATH) : undefined

/**
 * The `<img src>` for a stored `link` icon, or `undefined` for any other icon type.
 *
 * Upstream's `AppIcon` renders only `iconType === 'image'`, for which the backend signs a URL and
 * sends it as a separate `icon_url` field. A `link` icon has no such field -- the URL is the
 * `icon` value itself -- so `AppIcon` needs this to draw one at all. Returning `undefined`
 * otherwise leaves upstream's emoji and image handling untouched.
 */
export const resolveIconUrl = (iconType: string | null | undefined, icon: string | undefined) =>
  iconType === 'link' && icon ? icon : undefined
