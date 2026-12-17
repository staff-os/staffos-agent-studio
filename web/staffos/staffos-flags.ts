import { readRawEnv } from './enterprise-flags'

/**
 * [staffos] Pure runtime flags for StaffOS Platform portal integration.
 *
 * Kept separate from `staffos-bridge.tsx` (`'use client'`) so Server Components (`layout.tsx`,
 * `embedded.ts`) can read them on the server without crossing the client-component boundary.
 */
export const PORTAL_BRIDGE_CHANNEL = 'staffos-platform-portal-v1'

const STAFFOS_BRIDGE_SOURCE = {
  envKey: 'NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE',
  datasetKey: 'staffosPortalBridge',
} as const

export const staffosPortalBridgeEnabled = (): boolean => {
  const raw = readRawEnv(STAFFOS_BRIDGE_SOURCE)
  return raw === 'true' || raw === '1'
}
