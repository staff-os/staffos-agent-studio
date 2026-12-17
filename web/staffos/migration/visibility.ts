import { getQueryClient } from '@/app/get-query-client'
import { consoleQuery } from '@/service/console'

/**
 * [staffos] Whether to list resource migration in the main navigation, for the route table,
 * which cannot call hooks -- read synchronously from the query cache.
 *
 * Kept apart from `./api` and the page so the navigation pulls in nothing but the query client.
 *
 * Unknown counts as yes: the navigation renders before the workspace summary may have answered,
 * and an entry that appears and then goes is better than one that never shows up for the
 * administrator it is for. The page and the server both check again, so a member who clicks it
 * in that window is told it is not theirs rather than shown anything.
 */

export const RESOURCE_MIGRATION_PATH = '/resource-migration'

export function resourceMigrationVisible(): boolean {
  try {
    const summary = getQueryClient().getQueryData(
      consoleQuery.workspaces.current.summary.get.queryKey(),
    ) as { role?: string } | undefined
    return !summary?.role || summary.role === 'owner' || summary.role === 'admin'
  } catch {
    return false
  }
}
