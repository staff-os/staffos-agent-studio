import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import ManagedTokensPage from '@/staffos/managed/tokens'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the Managed Agents token page.
 *
 * A new path under an upstream directory rather than an edit to an upstream file, so it costs no
 * injection point: upstream owns `app/(commonLayout)/`, but it does not own `managed-agents/`,
 * and a directory it never writes to cannot conflict at a merge.
 *
 * The flag is read here rather than inside the page so that a build without `ENTERPRISE_MODE`
 * answers 404 instead of rendering a console for a feature it does not have. That is the same
 * answer `managed_agents_required` gives on the API side, which keeps the two halves of "this
 * deployment does not have Managed Agents" telling one story.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.managed.tokens.title'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <ManagedTokensPage />
}
