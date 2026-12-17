'use client'

import type { GrantResourceKind } from './api'
import { useCallback, useState } from 'react'
import { usePortalAccessEnabled } from './api'
import { PortalAccessResourceGrantsDialog } from './resource-grants'

/**
 * [staffos] The "access permissions" entry of a list card's action menu, and the dialog it opens,
 * so access to an App, Agent, Skill or knowledge base is managed from its list without opening it.
 * The same dialog everywhere: the detail pages no longer carry an entry of their own under
 * portal-access.
 *
 * A hook rather than a component because the two live in different places: the item inside the
 * dropdown (or context menu), which unmounts as soon as it is clicked, and the dialog next to it,
 * which must outlive the menu. `onOpen` is `undefined` and `dialog` is `null` unless portal-access
 * manages access and the caller says this person may manage it on this resource.
 */
export function usePortalAccessGrantsEntry({
  kind,
  resourceId,
  resourceName,
  canManage,
}: {
  kind: GrantResourceKind
  resourceId: string
  resourceName: string
  canManage: boolean
}) {
  const portalAccessEnabled = usePortalAccessEnabled()
  const [open, setOpen] = useState(false)
  const onOpen = useCallback(() => setOpen(true), [])
  if (!portalAccessEnabled || !canManage) return { onOpen: undefined, dialog: null }
  return {
    onOpen,
    dialog: (
      <PortalAccessResourceGrantsDialog
        kind={kind}
        resourceId={resourceId}
        resourceName={resourceName}
        open={open}
        onOpenChange={setOpen}
      />
    ),
  }
}
