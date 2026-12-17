'use client'

import { MenuItem } from '@langgenius/dify-ui/menu'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { MenuItemContent } from '@/app/components/header/account-menu/menu-item-content'
import { toast } from '@/app/notifications'
import {
  errorStatus,
  isNoPortalIdentity,
  refreshPortalAccessPermissions,
  usePortalAccessEnabled,
} from './api'

/**
 * [staffos] "Refresh enterprise permissions" in the account menu, present only with portal-access on.
 *
 * Function codes are read from the gateway session snapshot taken at portal sign-in, so a role
 * changed in portal-access would otherwise wait for the next portal sign-in. This asks the backend
 * to re-read them now. A failure only says so: nothing is locked and the old permissions stay.
 */
export function PortalAccessRefreshPermissionsMenuItem() {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const enabled = usePortalAccessEnabled()

  const refresh = useMutation({
    mutationFn: refreshPortalAccessPermissions,
    onSuccess: async () => {
      toast.success(t(($) => $['staffos.portalAccess.refresh.done'], { ns: 'common' }))
      // Function codes reach well past the RBAC snapshot -- the workspace role, which agents are
      // listed, what each agent page offers -- so everything on screen is re-read, not one query.
      await queryClient.invalidateQueries()
    },
    onError: (error) => {
      if (isNoPortalIdentity(error)) {
        toast.error(t(($) => $['staffos.portalAccess.refresh.noPortalIdentity'], { ns: 'common' }))
        return
      }
      toast.error(
        errorStatus(error) === 503
          ? t(($) => $['staffos.portalAccess.refresh.unavailable'], { ns: 'common' })
          : t(($) => $['staffos.portalAccess.refresh.failed'], { ns: 'common' }),
      )
    },
  })

  if (!enabled) return null

  return (
    <MenuItem
      className="mx-0 h-8 gap-1 px-3 py-1"
      disabled={refresh.isPending}
      onClick={() => refresh.mutate()}
    >
      <MenuItemContent
        iconClassName="i-ri-refresh-line"
        label={t(($) => $['staffos.portalAccess.refresh.label'], { ns: 'common' })}
      />
    </MenuItem>
  )
}
