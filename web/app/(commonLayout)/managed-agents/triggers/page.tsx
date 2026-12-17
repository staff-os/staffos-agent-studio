import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ManagedTriggersPage from '@/staffos/managed/triggers'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the Managed Agents trigger page. Same shape and gate as its siblings --
 * see the token route for why the flag is read here rather than in the page.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.managed.triggers.title'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ManagedTriggersPage />
}
