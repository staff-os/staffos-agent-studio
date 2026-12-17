import { getRouteMetadata } from '@/app/route-metadata'
import EnterpriseHome from '@/staffos/home/entry'
// [staffos] Enterprise overview replaces upstream's home at `/`; see the branch below.
import { enterpriseHomeEnabled } from '@/staffos/home/flag'
import { HomePage } from '@/features/home/page'

export function generateMetadata() {
  return getRouteMetadata('navigation', ($) => $['mainNav.home'])
}

export default function Page() {
  // [staffos] Upstream's home is a gallery of Dify's own sample apps, which is a detour in a
  // deployment whose apps are all built in-house. The overview shows this workspace's own work
  // instead -- under the same title, so the metadata above covers both branches.
  if (enterpriseHomeEnabled()) return <EnterpriseHome />

  return <HomePage />
}
