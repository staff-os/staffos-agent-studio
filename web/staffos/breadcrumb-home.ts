import { useSyncExternalStore } from 'react'
import { embeddedKeepMainNav, isEmbeddedDocument } from './embedded'

/**
 * [staffos] Where the breadcrumb's first step goes when somebody else's page is framing us.
 *
 * The detail sidebars start their breadcrumb with a back arrow and a house, linked to `/` -- the
 * overview page. Opened directly that is exactly right. Framed by the embedding portal it is a way out
 * of the section the host menu just opened, and the host menu cannot get back in.
 *
 * The reason is that the host drives this frame by its `src`. Its menu maps 应用管理 to
 * `<base>/apps` and 智能体 to `<base>/agents`, and clicking an entry sets the frame's `src` to
 * that URL. Navigation *inside* the frame is invisible from out there: the attribute still reads
 * `<base>/apps` while the document has moved to `/`, so clicking 应用管理 again assigns the value
 * the attribute already holds, nothing reloads, and the user is left looking at the overview with
 * two menu entries that no longer do anything. Only the host can fix that properly, by tracking
 * where its frame actually is; from in here the fix is to stay inside the section the host
 * opened, so its menu never falls out of step in the first place.
 *
 * So the house leads one level up instead of all the way home: from an app to `/apps`, from an
 * agent to `/agents`. The overview is not lost -- it is the host's own 总览 entry, which is a
 * different `src` and therefore still switches.
 *
 * ## Why `useSyncExternalStore`
 *
 * The answer depends on `window.top`, which the server does not have, so the two renders would
 * disagree and hydration would throw the tree away. `useSyncExternalStore` is the one hook that
 * takes both answers: the server snapshot is what gets rendered and hydrated, the client snapshot
 * is adopted immediately afterwards. Nothing subscribes, because nothing changes -- a document
 * that is framed stays framed for as long as it exists.
 *
 * Unlike the navigation this pairs with (see ./embedded), a wrong first frame here costs nothing
 * visible: the two answers differ only in where a link points, and both are drawn identically.
 */

/** Upstream's target, and what the server renders in both modes. */
const HOME_HREF = '/'

const NEVER_CHANGES = () => () => {}

const serverSnapshot = () => HOME_HREF

/**
 * @param sectionHref the list page this detail view belongs to -- `/apps`, `/agents`.
 */
export const useBreadcrumbHomeHref = (sectionHref: string) =>
  useSyncExternalStore(
    NEVER_CHANGES,
    () => (isEmbeddedDocument() && !embeddedKeepMainNav() ? sectionHref : HOME_HREF),
    serverSnapshot,
  )
