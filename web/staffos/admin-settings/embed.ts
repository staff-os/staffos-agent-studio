import { createContext, useContext } from 'react'

/**
 * [staffos] Whether an administration page is drawn inside the settings dialog rather than as a
 * page of its own.
 *
 * The same components serve both: the stand-alone routes (`/audit-logs`, `/ops`, ...) still exist
 * for links and bookmarks, and the dialog's "System administration" group shows them in its right
 * pane. In the pane the dialog already draws the heading and description, owns the scroll area and
 * the padding, and sits inside a dialog rather than the page's main landmark -- so a page asks
 * `useAdminPageLayout` for its frame instead of hard-coding the stand-alone one.
 */
export const AdminSettingsEmbedContext = createContext(false)

export const useEmbeddedInSettings = () => useContext(AdminSettingsEmbedContext)

export type AdminPageLayout = {
  embedded: boolean
  /** The page's outermost box. */
  root: string
  /** Horizontal inset of the page's own sections. */
  inset: string
  /** What makes the content area scroll on its own. Empty in the dialog, which scrolls itself. */
  scroll: string
  /** The content element: the page's main landmark, or a plain box inside the dialog. */
  Main: 'main' | 'div'
}

export function useAdminPageLayout(): AdminPageLayout {
  const embedded = useEmbeddedInSettings()

  return embedded
    ? { embedded, root: 'flex flex-col', inset: 'px-0', scroll: '', Main: 'div' }
    : {
        embedded,
        root: 'flex h-full min-h-0 flex-col overflow-hidden bg-background-body',
        inset: 'px-12',
        scroll: 'min-h-0 flex-1 overflow-y-auto',
        Main: 'main',
      }
}
