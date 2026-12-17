'use client'

import type { ComponentType, LazyExoticComponent } from 'react'
import type { AdminSettingTab } from './tabs'
import { lazy } from 'react'
import { AdminSettingsEmbedContext } from './embed'
import { ADMIN_SETTING_TAB } from './tabs'

/**
 * [staffos] The "System administration" group of the settings dialog.
 *
 * Managed Agents, resource access, resource migration, the audit and invocation logs and the
 * operations overview are workspace-administrator tools. They sit in the settings dialog as a group
 * of their own, beside "Workspace", so an administrator moves between them -- and between them and
 * members or permissions -- with one click each, in the dialog's right pane, without leaving it.
 *
 * Listed only in an `ENTERPRISE_MODE` build (without it every one of these pages answers 404) and
 * only to the workspace owner or an administrator, which is who the server serves them to. Resource
 * access additionally waits for portal-access to manage access here.
 *
 * Visibility is read through hooks, not the synchronous cache reads the main navigation used: the
 * dialog can be opened from the URL (`?settings=audit-log`) on a full-page load, and hooks give the
 * server and the browser the same answer.
 */

/** Loaded on first open, so the settings dialog does not carry six pages for everyone else. */
const PAGES: Record<AdminSettingTab, LazyExoticComponent<ComponentType>> = {
  [ADMIN_SETTING_TAB.MANAGED_AGENTS]: lazy(() => import('./managed-agents')),
  [ADMIN_SETTING_TAB.RESOURCE_ACCESS]: lazy(() => import('../portal-access/resource-access-center')),
  [ADMIN_SETTING_TAB.RESOURCE_MIGRATION]: lazy(() => import('../migration')),
  [ADMIN_SETTING_TAB.AUDIT_LOG]: lazy(() => import('../audit')),
  [ADMIN_SETTING_TAB.INVOCATIONS]: lazy(() => import('../invocations')),
  [ADMIN_SETTING_TAB.OPS]: lazy(() => import('../ops')),
}

/** The right pane for one of the group's tabs. Suspends while its page loads. */
export function AdminSettingPage({ tab }: { tab: AdminSettingTab }) {
  const Page = PAGES[tab]

  return (
    <AdminSettingsEmbedContext value>
      <Page />
    </AdminSettingsEmbedContext>
  )
}
