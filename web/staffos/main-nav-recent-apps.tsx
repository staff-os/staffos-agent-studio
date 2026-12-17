'use client'

import { cn } from '@langgenius/dify-ui/cn'
import { useQuery, useSuspenseQuery } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import { workspacePermissionKeysAtom } from '@/context/permission-state'
import { userProfileQueryOptions } from '@/features/account-profile/client'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
import Link from '@/next/link'
import { usePathname } from '@/next/navigation'
import { consoleQuery } from '@/service/console'
import { getRedirectionPath } from '@/utils/app-redirection'
import { hasOnlyAppPreviewPermission } from '@/utils/permission'
import { splitIntegrationsNavEnabled } from './main-nav-flag'

/**
 * [staffos] "Recently opened" section at the foot of the main navigation.
 *
 * Once the top level is grouped, the sections themselves are stable enough that a user landing
 * in the console still needs two clicks to reach the app they were editing five minutes ago.
 * This is the shortcut, and it reuses the query the home page already runs for its "Continue
 * work" row -- same endpoint, same cache entry, so opening the console does not cost an extra
 * request.
 *
 * A no-op unless the deployment opted into the enterprise navigation, so upstream renders
 * exactly what it renders today.
 */

/** Fetch a couple more than are shown: preview-only apps are dropped below, not shown greyed. */
const RECENT_APPS_FETCH_LIMIT = 6
const RECENT_APPS_VISIBLE_LIMIT = 3

const recentAppsInput = { query: { limit: RECENT_APPS_FETCH_LIMIT } }

const MainNavRecentAppsContent = () => {
  const { t } = useTranslation(['app', 'common'])
  const pathname = usePathname()
  const { data: currentUserId } = useSuspenseQuery({
    ...userProfileQueryOptions(),
    select: (data) => data.profile.id,
  })
  const workspacePermissionKeys = useAtomValue(workspacePermissionKeysAtom)
  const { data: systemFeatures } = useSuspenseQuery(systemFeaturesQueryOptions())
  const { data: recentApps } = useQuery(
    consoleQuery.apps.recent.get.queryOptions({
      input: recentAppsInput,
      select: (response) =>
        response.data
          // An app the user may only preview is not somewhere they can resume work, so it would
          // be a dead entry here. The home page shows those disabled; a 20px nav row has no room
          // to explain why a row does nothing.
          .filter((app) => !hasOnlyAppPreviewPermission(app.permission_keys))
          .slice(0, RECENT_APPS_VISIBLE_LIMIT)
          .map((app) => ({
            id: app.id,
            name: app.name,
            iconType: app.icon_type,
            icon: app.icon ?? undefined,
            iconBackground: app.icon_background,
            iconUrl: app.icon_url,
            href: getRedirectionPath(app, {
              currentUserId,
              resourceMaintainer: app.maintainer,
              workspacePermissionKeys,
              isRbacEnabled: systemFeatures.rbac_enabled,
            }),
          })),
    }),
  )

  if (!recentApps?.length) return null

  return (
    <div className="mt-1 shrink-0 border-t border-divider-subtle p-2">
      <div className="flex h-6 items-center px-2 system-xs-medium text-text-quaternary">
        {t(($) => $['staffos.mainNav.recentApps'], { ns: 'common' })}
      </div>
      <nav
        aria-label={t(($) => $['staffos.mainNav.recentApps'], { ns: 'common' })}
        className="flex flex-col gap-px"
      >
        {recentApps.map((app) => (
          <Link
            key={app.id}
            href={app.href}
            title={app.name}
            aria-current={pathname === app.href ? 'page' : undefined}
            className={cn(
              'flex h-8 w-full items-center gap-2 rounded-[10px] px-2 py-1.5 outline-hidden transition-colors',
              'system-xs-regular text-components-main-nav-nav-button-text hover:bg-components-main-nav-nav-button-bg-hover',
              'focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-state-accent-solid focus-visible:outline-solid',
              'aria-[current=page]:system-xs-medium aria-[current=page]:text-text-accent',
            )}
          >
            <AppIcon
              size="tiny"
              className="size-5 shrink-0 rounded-md"
              icon={{
                icon_type: app.iconType,
                icon: app.icon,
                icon_background: app.iconBackground,
                icon_url: app.iconUrl,
              }}
            />
            <span className="min-w-0 truncate">{app.name}</span>
          </Link>
        ))}
      </nav>
    </div>
  )
}

const MainNavRecentApps = () => {
  if (!splitIntegrationsNavEnabled()) return null

  return <MainNavRecentAppsContent />
}

export default MainNavRecentApps
