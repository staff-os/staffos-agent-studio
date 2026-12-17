import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ManagedWebhooksPage from '@/staffos/managed/webhooks'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the Managed Agents webhook page. Same shape as the token route next door,
 * and gated the same way -- see that file for why the flag is read here rather than in the page.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.managed.webhooks.title'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ManagedWebhooksPage />
}
