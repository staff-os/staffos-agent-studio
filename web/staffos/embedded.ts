import { enterpriseFlag, readRawEnv } from './enterprise-flags'
import { staffosPortalBridgeEnabled } from './staffos-flags'

/**
 * [staffos] The console inside somebody else's page.
 *
 * This build is embedded: the embedding portal frames it and hands users the functional pages -- apps,
 * agents, knowledge -- inside a page that already carries the portal's own left menu. The
 * console's navigation lands next to it, so the user is looking at two menus down the left of
 * one screen, one of which is not the one they navigate with.
 *
 * ## Why this is decided in the browser
 *
 * Whether a document is framed is not something the server can know: the same URL is the console
 * someone opens directly and the console the portal frames, and nothing in the request
 * distinguishes them. Only `window.top` does.
 *
 * Which rules out doing it in React. A client component still renders once on the server, and
 * `window` is not there -- so the first paint has the navigation in it, and it goes away when
 * hydration catches up. On this app that is not a flicker: the bundle is large, the gap is
 * measured in seconds, and it ends with the whole page reflowing sideways as 248px of sidebar
 * disappears.
 *
 * So the decision is made before the first paint, by the smallest thing that can run there: a
 * script in `<head>` that marks `<html>`, and a rule in the same `<head>` that hides anything
 * marked as the host's. React renders the navigation in both cases and never learns which one
 * this is; the browser has already resolved it by the time anything is drawn.
 *
 * ## What is hidden
 *
 * What the host provides itself, which today is the main navigation and the account entry at the
 * bottom of the detail sidebar -- the portal's page carries a menu down the left and the current
 * user in its own header, so the console's copies of both sit next to somebody else's.
 *
 * Not the detail sidebar around that entry: it belongs to the page being embedded, not to the
 * console around it. And not the page content.
 *
 * ## Framing has to be allowed first
 *
 * Upstream sends `X-Frame-Options: DENY` on console paths unless `ALLOW_EMBED` is set (see
 * web/proxy.ts). A deployment that frames the console needs it regardless of this flag; without
 * it there is no frame for any of this to apply to.
 */

/**
 * Set on `<html>` by the probe below, and only when the document turns out to be framed.
 *
 * Spelled out again inside `markIfEmbedded`, which cannot refer to this one: it is shipped as
 * source and evaluated where this module does not exist. The test suite holds the two together.
 */
const EMBEDDED_ATTRIBUTE = 'data-staffos-embedded'

/** Marks an element the embedding application provides itself. */
const HOST_OWNED_ATTRIBUTE = 'data-staffos-host-owned'

const KEEP_NAV_SOURCE = {
  envKey: 'NEXT_PUBLIC_ENTERPRISE_EMBEDDED_KEEP_NAV',
  datasetKey: 'enterpriseEmbeddedKeepNav',
} as const

/** Whether this deployment defers its chrome to a page that frames it. */
export const embeddedConsoleEnabled = () => enterpriseFlag('embeddedConsole')

/**
 * Whether the left main navigation stays visible inside a portal iframe.
 *
 * StaffOS Platform's portal (`PortalLayout.vue`) renders only a 52px top product switcher and no
 * left sidebar, so child products keep their own left navigation while still hiding redundant
 * editor-footer account entries. Defaults to true when `NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE` is
 * enabled and false for a generic embedding host.
 */
export const embeddedKeepMainNav = (): boolean => {
  const raw = readRawEnv(KEEP_NAV_SOURCE)
  if (raw === 'true' || raw === '1') return true
  if (raw === 'false' || raw === '0') return false
  return staffosPortalBridgeEnabled()
}

/**
 * Whether this document is one the probe marked: the deployment opted in, and something framed
 * it. Both halves in one answer, because the attribute is only ever written when both are true.
 *
 * Only meaningful once the browser has the document, so callers read it from an effect rather
 * than while rendering -- on the server it is false, and a render that disagreed with the
 * hydration that follows would be a mismatch.
 */
export const isEmbeddedDocument = () =>
  typeof document !== 'undefined' && document.documentElement.hasAttribute(EMBEDDED_ATTRIBUTE)

/**
 * Spread onto an element the embedding application provides itself.
 *
 * Empty unless the deployment opts in, so an unconfigured build renders upstream's markup down
 * to the attributes.
 */
export const hostOwnedProps = (): { [HOST_OWNED_ATTRIBUTE]?: '' } =>
  embeddedConsoleEnabled() ? { [HOST_OWNED_ATTRIBUTE]: '' } : {}

/**
 * Spread onto the left main navigation `<aside>`.
 *
 * Keeps the main navigation visible when `embeddedKeepMainNav()` is active (StaffOS portal),
 * while delegating to `hostOwnedProps()` when the host provides its own left menu.
 */
export const hostOwnedNavProps = (): { [HOST_OWNED_ATTRIBUTE]?: '' } =>
  embeddedKeepMainNav() ? {} : hostOwnedProps()

/**
 * The probe itself: mark the document if it is not the top-level one.
 *
 * Comparing `window.self` with `window.top` does not touch the other document, so it is allowed
 * across origins and does not throw. The catch is for the contexts that break that promise
 * anyway -- a sandboxed frame with an opaque origin -- and answers them the same way: a window
 * that cannot see the top of the window is not the top of the window.
 *
 * Marking once is not enough. Whenever React takes `<html>` over on the client rather than
 * hydrating it -- recovering from a hydration mismatch, for one -- it strips every attribute off
 * the element before setting its own (`acquireSingletonInstance` in react-dom), and this one is
 * not React's to put back. The page then paints with the console's navigation next to the
 * portal's after all. So a framed document also watches the mark and restores it; the observer
 * runs as a microtask, before the next paint. Framing is asked again each time rather than
 * remembered, which keeps a test that stops pretending to be framed from being re-marked.
 *
 * Deliberately free of anything but `window` and `document`. It is shipped by being turned into
 * source and run in the page's global scope, where a reference to anything in this module would
 * be a reference to nothing.
 */
export const markIfEmbedded = () => {
  const root = document.documentElement
  const framed = () => {
    try {
      return window.self !== window.top
    } catch {
      return true
    }
  }
  const mark = () => {
    if (framed() && !root.hasAttribute('data-staffos-embedded'))
      root.setAttribute('data-staffos-embedded', '')
  }
  mark()
  if (framed())
    new MutationObserver(mark).observe(root, {
      attributes: true,
      attributeFilter: ['data-staffos-embedded'],
    })
}

/**
 * The probe, as source, for a `<script>` in `<head>`.
 *
 * Stringified from the function above rather than written out twice, which is also how
 * next-themes ships the script that stops a dark page flashing white.
 */
export const EMBED_PROBE_SCRIPT = `(${markIfEmbedded.toString()})()`

/**
 * The rule, as source, for a `<style>` in the same `<head>`.
 *
 * Inline rather than in the stylesheet because it has to be in the document before the first
 * paint, and because it is the other half of the script above -- the two are one mechanism and
 * are easier to keep true sitting next to each other.
 */
export const EMBED_HIDE_STYLE = `html[${EMBEDDED_ATTRIBUTE}] [${HOST_OWNED_ATTRIBUTE}]{display:none!important}`
