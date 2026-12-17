'use client'

import { useTheme } from 'next-themes'
import { useEffect } from 'react'
import { usePathname } from '@/next/navigation'
import { PORTAL_BRIDGE_CHANNEL, staffosPortalBridgeEnabled } from './staffos-flags'
import { getForcedTheme } from './theme'

export { PORTAL_BRIDGE_CHANNEL, staffosPortalBridgeEnabled }

/**
 * [staffos] Same-origin bridge for StaffOS Platform (`platform-portal` / `@platform/portal-sdk`).
 *
 * Implements the `staffos-platform-portal-v1` postMessage contract strictly bound to
 * `window.location.origin`:
 *   - Portal -> Child: `PORTAL_INIT`, `THEME_CHANGE`, `DICT_UPDATED`
 *   - Child -> Portal: `ROUTE_SYNC`, `SESSION_EXPIRED`
 *
 * Inert unless `NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE=true` is set, so non-StaffOS deployments and
 * upstream tests attach no listeners and emit no messages.
 */
export type StaffosPortalTheme = 'light' | 'dark' | 'blue-nssa'

type StaffosIncomingMessage =
  | {
      channel: typeof PORTAL_BRIDGE_CHANNEL
      type: 'PORTAL_INIT'
      payload?: { theme?: StaffosPortalTheme; productKey?: string; hideChrome?: boolean }
    }
  | {
      channel: typeof PORTAL_BRIDGE_CHANNEL
      type: 'THEME_CHANGE'
      payload?: { theme?: StaffosPortalTheme }
    }
  | {
      channel: typeof PORTAL_BRIDGE_CHANNEL
      type: 'DICT_UPDATED'
      payload?: { group?: string }
    }

const isFramed = (): boolean => {
  try {
    return typeof window !== 'undefined' && window.self !== window.top
  } catch {
    return true
  }
}

export const postToStaffosPortal = (
  type: 'ROUTE_SYNC' | 'SESSION_EXPIRED',
  payload: Record<string, unknown>,
): void => {
  if (!isFramed() || typeof window === 'undefined') return
  window.parent.postMessage(
    {
      channel: PORTAL_BRIDGE_CHANNEL,
      type,
      payload,
    },
    window.location.origin,
  )
}

export const notifyPortalSessionExpired = (reason = 'session_expired'): void => {
  if (!staffosPortalBridgeEnabled()) return
  postToStaffosPortal('SESSION_EXPIRED', { reason })
}

export function StaffosPortalBridge() {
  const pathname = usePathname()
  const { setTheme } = useTheme()

  useEffect(() => {
    if (!staffosPortalBridgeEnabled()) return

    const origin = window.location.origin
    const applyPortalTheme = (portalTheme?: StaffosPortalTheme) => {
      if (!portalTheme) return
      document.documentElement.dataset.staffosTheme = portalTheme
      if (!getForcedTheme()) {
        setTheme(portalTheme === 'dark' ? 'dark' : 'light')
      }
    }

    const onMessage = (event: MessageEvent) => {
      if (event.origin !== origin) return
      const msg = event.data as StaffosIncomingMessage | undefined
      if (!msg || msg.channel !== PORTAL_BRIDGE_CHANNEL) return

      if (msg.type === 'PORTAL_INIT') {
        applyPortalTheme(msg.payload?.theme)
      } else if (msg.type === 'THEME_CHANGE') {
        applyPortalTheme(msg.payload?.theme)
      } else if (msg.type === 'DICT_UPDATED') {
        window.dispatchEvent(new CustomEvent('staffos:dict-updated', { detail: msg.payload ?? {} }))
      }
    }

    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener('message', onMessage)
    }
  }, [setTheme])

  useEffect(() => {
    if (!staffosPortalBridgeEnabled() || !pathname) return
    postToStaffosPortal('ROUTE_SYNC', {
      path: pathname,
      title: typeof document !== 'undefined' ? document.title : undefined,
    })
  }, [pathname])

  return null
}
