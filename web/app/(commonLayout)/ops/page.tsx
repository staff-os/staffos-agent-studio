import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import OpsOverview from '@/staffos/ops'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the operations overview (health, live runs, alerts and the numbers of every
 * app and agent in the workspace).
 *
 * A directory upstream never writes to, so it costs no injection point -- the same reasoning as
 * `resource-migration/`. A build without `ENTERPRISE_MODE` answers 404; with it, the page itself
 * tells anyone but a workspace administrator that the feature is not theirs.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.mainNav.ops'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <OpsOverview />
}
