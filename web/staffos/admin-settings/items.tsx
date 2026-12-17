import type { JSX } from 'react'
import type { AdminSettingTab } from './tabs'
import { cn } from '@langgenius/dify-ui/cn'
import { useAtomValue } from 'jotai'
import { useTranslation } from 'react-i18next'
import { isCurrentWorkspaceManagerAtom } from '@/context/workspace-state'
import { enterpriseModeEnabled } from '../enterprise-flags'
import { usePortalAccessEnabled } from '../portal-access/api'
import { ADMIN_SETTING_TAB } from './tabs'

/**
 * [staffos] The entries of the settings dialog's "System administration" group, for the current
 * reader: empty outside an `ENTERPRISE_MODE` build and for anyone but the workspace owner or an
 * administrator. Kept apart from `./index` (the pages) so that module exports components only.
 */
export type AdminSettingItem = {
  key: AdminSettingTab
  name: string
  description?: string
  icon: JSX.Element
  activeIcon: JSX.Element
}

export function useAdminSettingItems(iconClassName: string): AdminSettingItem[] {
  const { t } = useTranslation(['common'])
  const isCurrentWorkspaceManager = useAtomValue(isCurrentWorkspaceManagerAtom)
  const portalAccessManagesAccess = usePortalAccessEnabled()

  if (!enterpriseModeEnabled() || !isCurrentWorkspaceManager) return []

  const icons = (name: string) => ({
    icon: <span className={cn(`i-staffos-nav-${name}`, iconClassName)} />,
    activeIcon: <span className={cn(`i-staffos-nav-${name}-active`, iconClassName)} />,
  })

  const items: (AdminSettingItem | false)[] = [
    {
      key: ADMIN_SETTING_TAB.MANAGED_AGENTS,
      name: t(($) => $['staffos.mainNav.managedAgents'], { ns: 'common' }),
      ...icons('managed-agents'),
    },
    portalAccessManagesAccess && {
      key: ADMIN_SETTING_TAB.RESOURCE_ACCESS,
      name: t(($) => $['staffos.mainNav.resourceAccess'], { ns: 'common' }),
      description: t(($) => $['staffos.portalAccess.center.description'], { ns: 'common' }),
      ...icons('resource-access'),
    },
    {
      key: ADMIN_SETTING_TAB.RESOURCE_MIGRATION,
      name: t(($) => $['staffos.mainNav.resourceMigration'], { ns: 'common' }),
      description: t(($) => $['staffos.migration.description'], { ns: 'common' }),
      ...icons('resource-migration'),
    },
    {
      key: ADMIN_SETTING_TAB.AUDIT_LOG,
      name: t(($) => $['staffos.mainNav.auditLog'], { ns: 'common' }),
      description: t(($) => $['staffos.audit.description'], { ns: 'common' }),
      ...icons('audit-log'),
    },
    {
      key: ADMIN_SETTING_TAB.INVOCATIONS,
      name: t(($) => $['staffos.mainNav.invocations'], { ns: 'common' }),
      description: t(($) => $['staffos.invocations.description'], { ns: 'common' }),
      ...icons('invocations'),
    },
    {
      key: ADMIN_SETTING_TAB.OPS,
      name: t(($) => $['staffos.mainNav.ops'], { ns: 'common' }),
      description: t(($) => $['staffos.ops.description'], { ns: 'common' }),
      ...icons('ops'),
    },
  ]

  return items.filter((item): item is AdminSettingItem => item !== false)
}
