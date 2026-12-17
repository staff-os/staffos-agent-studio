'use client'

import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import Link from '@/next/link'
import { consoleQuery } from '@/service/console'
import { HomeSection } from './section'

/**
 * [staffos] "Recently used" -- the apps this person has been *talking to*, not editing.
 *
 * This is the half of the overview that belongs to someone who never opens the studio. Upstream
 * already keeps the list: every visit to an installed app stamps `last_used_at`, and the console
 * endpoint returns them pinned-first then most-recent-first, so asking for the first few is
 * the whole ranking.
 *
 * The normalised row drops `last_used_at`, so a card shows no timestamp -- the ordering is what
 * carries recency here, and re-fetching the raw shape under the same query key would collide
 * with the sidebar's cache entry for a line of text.
 */

const VISIBLE_LIMIT = 4

// Asked for by page rather than sliced client-side: 1.17.1 made this endpoint cursor-
// paginated, so a bare call would fetch a default page of rows to show four of them.
const installedAppsInput = { query: { limit: VISIBLE_LIMIT } }

export function HomeRecentlyUsed() {
  const { t } = useTranslation(['app', 'common'])
  const { data } = useQuery(
    consoleQuery.installedApps.get.queryOptions({
      input: installedAppsInput,
      select: (response) => response.installed_apps.slice(0, VISIBLE_LIMIT),
    }),
  )
  const apps = data ?? []

  // Nothing installed is the normal state for a fresh workspace; an empty card would only take
  // up the room "Continue work" and the todo list can use.
  if (apps.length === 0) return null

  return (
    <HomeSection
      title={t(($) => $['staffos.home.recentlyUsed.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.home.recentlyUsed.subtitle'], { ns: 'common' })}
      moreHref="/explore/apps"
      moreLabel={t(($) => $['staffos.home.recentlyUsed.all'], { ns: 'common' })}
    >
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-2.5">
        {apps.map(({ id, is_pinned, app }) => (
          <li key={id} className="min-w-0">
            <Link
              href={`/explore/installed/${id}`}
              title={app.name}
              className="flex min-w-0 items-center gap-2.5 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-3.5 py-3 shadow-xs shadow-shadow-shadow-3 transition-colors hover:bg-state-base-hover"
            >
              <AppIcon size="small" className="shrink-0" icon={app} />
              <span className="min-w-0 flex-1 truncate system-sm-medium text-text-secondary">
                {app.name}
              </span>
              {is_pinned && (
                <span
                  role="img"
                  aria-label={t(($) => $['staffos.home.recentlyUsed.pinned'], { ns: 'common' })}
                  className="i-ri-star-fill size-3.5 shrink-0 text-text-accent"
                />
              )}
            </Link>
          </li>
        ))}
      </ul>
    </HomeSection>
  )
}
