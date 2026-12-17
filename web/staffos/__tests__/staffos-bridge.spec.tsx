import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import {
  notifyPortalSessionExpired,
  PORTAL_BRIDGE_CHANNEL,
  StaffosPortalBridge,
  staffosPortalBridgeEnabled,
} from '../staffos-bridge'

const mockSetTheme = vi.fn()
let mockPathname = '/apps'

vi.mock('next-themes', () => ({
  useTheme: () => ({ setTheme: mockSetTheme }),
}))

vi.mock('@/next/navigation', () => ({
  usePathname: () => mockPathname,
}))

const topDescriptor = Object.getOwnPropertyDescriptor(window, 'top')!
const parentDescriptor = Object.getOwnPropertyDescriptor(window, 'parent')!

describe('StaffosPortalBridge', () => {
  afterEach(() => {
    mockSetTheme.mockReset()
    mockPathname = '/apps'
    delete document.documentElement.dataset.staffosPortalBridge
    delete document.documentElement.dataset.enterpriseMode
    delete document.documentElement.dataset.enterpriseSkin
    delete document.documentElement.dataset.staffosTheme
    Object.defineProperty(window, 'top', topDescriptor)
    Object.defineProperty(window, 'parent', parentDescriptor)
  })

  it('is inert when NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE is off', () => {
    const postMessage = vi.fn()
    Object.defineProperty(window, 'top', { configurable: true, value: {} })
    Object.defineProperty(window, 'parent', { configurable: true, value: { postMessage } })

    expect(staffosPortalBridgeEnabled()).toBe(false)
    render(<StaffosPortalBridge />)
    notifyPortalSessionExpired('expired')

    window.dispatchEvent(
      new MessageEvent('message', {
        origin: window.location.origin,
        data: { channel: PORTAL_BRIDGE_CHANNEL, type: 'THEME_CHANGE', payload: { theme: 'dark' } },
      }),
    )

    expect(postMessage).not.toHaveBeenCalled()
    expect(mockSetTheme).not.toHaveBeenCalled()
  })

  it('syncs theme, ignores foreign origins, and posts ROUTE_SYNC & SESSION_EXPIRED when enabled', () => {
    const postMessage = vi.fn()
    document.documentElement.dataset.staffosPortalBridge = 'true'
    document.documentElement.dataset.enterpriseSkin = 'false'
    Object.defineProperty(window, 'top', { configurable: true, value: {} })
    Object.defineProperty(window, 'parent', { configurable: true, value: { postMessage } })

    const dictEvents: unknown[] = []
    const onDict = (event: Event) => dictEvents.push((event as CustomEvent).detail)
    window.addEventListener('staffos:dict-updated', onDict)

    render(<StaffosPortalBridge />)

    expect(postMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        channel: PORTAL_BRIDGE_CHANNEL,
        type: 'ROUTE_SYNC',
        payload: expect.objectContaining({ path: '/apps' }),
      }),
      window.location.origin,
    )

    // Foreign origin must be rejected.
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://evil.example',
          data: { channel: PORTAL_BRIDGE_CHANNEL, type: 'THEME_CHANGE', payload: { theme: 'dark' } },
        }),
      )
    })
    expect(mockSetTheme).not.toHaveBeenCalled()

    // Same-origin PORTAL_INIT & THEME_CHANGE sync theme.
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: {
            channel: PORTAL_BRIDGE_CHANNEL,
            type: 'PORTAL_INIT',
            payload: { theme: 'dark', productKey: 'agentstudio', hideChrome: true },
          },
        }),
      )
    })
    expect(document.documentElement.dataset.staffosTheme).toBe('dark')
    expect(mockSetTheme).toHaveBeenCalledWith('dark')

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: { channel: PORTAL_BRIDGE_CHANNEL, type: 'THEME_CHANGE', payload: { theme: 'blue-nssa' } },
        }),
      )
    })
    expect(document.documentElement.dataset.staffosTheme).toBe('blue-nssa')
    expect(mockSetTheme).toHaveBeenCalledWith('light')

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: { channel: PORTAL_BRIDGE_CHANNEL, type: 'DICT_UPDATED', payload: { group: 'sys_status' } },
        }),
      )
    })
    expect(dictEvents).toEqual([{ group: 'sys_status' }])

    notifyPortalSessionExpired('token_revoked')
    expect(postMessage).toHaveBeenCalledWith(
      {
        channel: PORTAL_BRIDGE_CHANNEL,
        type: 'SESSION_EXPIRED',
        payload: { reason: 'token_revoked' },
      },
      window.location.origin,
    )

    window.removeEventListener('staffos:dict-updated', onDict)
  })

  it('respects forced light theme when enterprise skin is active', () => {
    document.documentElement.dataset.staffosPortalBridge = 'true'
    document.documentElement.dataset.enterpriseMode = 'true'
    document.documentElement.dataset.enterpriseSkin = 'true'

    render(<StaffosPortalBridge />)
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: { channel: PORTAL_BRIDGE_CHANNEL, type: 'THEME_CHANGE', payload: { theme: 'dark' } },
        }),
      )
    })

    expect(document.documentElement.dataset.staffosTheme).toBe('dark')
    expect(mockSetTheme).not.toHaveBeenCalled()
  })
})
