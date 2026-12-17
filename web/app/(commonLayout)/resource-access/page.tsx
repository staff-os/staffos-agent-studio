import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ResourceAccessCenter from '@/staffos/portal-access/resource-access-center'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the resource access page (portal-access data permissions).
 *
 * A directory upstream never writes to, so it costs no injection point -- the same reasoning as
 * `managed-agents/`. A build without `ENTERPRISE_MODE` answers 404; with it, the page itself
 * shows nothing but its heading until the console knows portal-access manages access here.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.mainNav.resourceAccess'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ResourceAccessCenter />
}
