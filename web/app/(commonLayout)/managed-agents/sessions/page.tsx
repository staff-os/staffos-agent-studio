import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ManagedSessionsPage from '@/staffos/managed/sessions'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the Managed Agents session page. Same shape and gate as its siblings --
 * see the token route for why the flag is read here rather than in the page.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.managed.sessions.title'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ManagedSessionsPage />
}
