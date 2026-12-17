import { getRouteMetadata } from '@/app/route-metadata'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import InvocationLog from '@/staffos/invocations'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the invocation log (every run of every app, with source, status, duration
 * and operator).
 *
 * A directory upstream never writes to, so it costs no injection point -- the same reasoning as
 * `audit-logs/`. A build without `ENTERPRISE_MODE` answers 404; with it, the page itself tells
 * anyone but a workspace administrator that the log is not theirs, and says so when the server
 * has the log switched off.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.mainNav.invocations'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <InvocationLog />
}
