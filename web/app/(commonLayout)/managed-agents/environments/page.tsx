import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ManagedEnvironmentsPage from '@/staffos/managed/environments'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the Managed Agents environment page. Same shape and gate as its two
 * siblings -- see the token route for why the flag is read here rather than in the page.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.managed.environments.title'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ManagedEnvironmentsPage />
}
