import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ResourceMigration from '@/staffos/migration'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for resource migration (export and import of apps, agents and skills).
 *
 * A directory upstream never writes to, so it costs no injection point -- the same reasoning as
 * `resource-access/`. A build without `ENTERPRISE_MODE` answers 404; with it, the page itself
 * tells anyone but a workspace administrator that the feature is not theirs.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.mainNav.resourceMigration'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ResourceMigration />
}
