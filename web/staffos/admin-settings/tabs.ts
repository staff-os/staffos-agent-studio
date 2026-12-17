/**
 * [staffos] The settings-dialog tabs of the "System administration" group.
 *
 * Kept in a file with no imports: upstream's `account-setting/constants.ts` spreads these into
 * `ACCOUNT_SETTING_TAB`, and everything that reads the tab names -- the `?settings=` URL parser
 * included -- must not pull the administration pages along with them.
 *
 * The values double as the `?settings=` destination, so they must not collide with an upstream
 * account-setting tab or integration section name.
 */
export const ADMIN_SETTING_TAB = {
  MANAGED_AGENTS: 'managed-agents',
  RESOURCE_ACCESS: 'resource-access',
  RESOURCE_MIGRATION: 'resource-migration',
  AUDIT_LOG: 'audit-log',
  INVOCATIONS: 'invocations',
  OPS: 'ops',
} as const

export type AdminSettingTab = (typeof ADMIN_SETTING_TAB)[keyof typeof ADMIN_SETTING_TAB]

/** In the order the group lists them. */
export const ADMIN_SETTING_TAB_VALUES = [
  ADMIN_SETTING_TAB.MANAGED_AGENTS,
  ADMIN_SETTING_TAB.RESOURCE_ACCESS,
  ADMIN_SETTING_TAB.RESOURCE_MIGRATION,
  ADMIN_SETTING_TAB.AUDIT_LOG,
  ADMIN_SETTING_TAB.INVOCATIONS,
  ADMIN_SETTING_TAB.OPS,
] as const

export const isAdminSettingTab = (tab: string | null | undefined): tab is AdminSettingTab =>
  ADMIN_SETTING_TAB_VALUES.some((value) => value === tab)
