'use client'

import dynamic from 'next/dynamic'

/**
 * [staffos] Client entry for the enterprise overview.
 *
 * `app/(commonLayout)/page.tsx` is a server component, so the `ssr: false` import that keeps the
 * overview's enterprise endpoints off the server render cannot live there. This module is the
 * client boundary that can hold it, and it is deliberately thin: everything the overview
 * actually pulls in stays behind the dynamic import, so a deployment that did not opt in never
 * loads it.
 */
const EnterpriseHome = dynamic(() => import('.'), { ssr: false })

export default function EnterpriseHomeEntry() {
  return <EnterpriseHome />
}
