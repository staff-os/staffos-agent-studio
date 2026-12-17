import { getRouteMetadata } from '@/app/route-metadata'
import AuditLog from '@/staffos/audit'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import { notFound } from '@/next/navigation'

/**
 * [staffos] Route for the audit log (console changes, sign-ins, web app refusals).
 *
 * A directory upstream never writes to, so it costs no injection point -- the same reasoning as
 * `resource-migration/`. A build without `ENTERPRISE_MODE` answers 404; with it, the page itself
 * tells anyone but a workspace administrator that the log is not theirs, and says so when the
 * server has the log switched off.
 */

export function generateMetadata() {
  return getRouteMetadata('common', ($) => $['staffos.mainNav.auditLog'])
}

export default function Page() {
  if (!enterpriseModeEnabled()) notFound()

  return <AuditLog />
}
