import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { needsStaffosSignin } from '../staffos-session.server'

const config = vi.hoisted(() => ({
  NEXT_PUBLIC_BASE_PATH: '/apps/agentstudio',
  NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE: false as boolean | undefined,
}))
const jar = vi.hoisted(() => new Map<string, { value: string }>())
vi.mock('@/env', () => ({ env: config }))
vi.mock('@/next/headers', () => ({ cookies: async () => jar }))

describe('StaffOS 首次登录', () => {
  beforeEach(() => {
    config.NEXT_PUBLIC_BASE_PATH = '/apps/agentstudio'
    config.NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE = false
    jar.clear()
  })

  it('仅有门户会话、其他产品凭证或空凭证时先走单点登录', async () => {
    jar.set('STAFFOS_SID', { value: 'portal' })
    jar.set('webapp_access_token', { value: 'webapp' })
    jar.set('access_token', { value: '' })
    expect(await needsStaffosSignin()).toBe(true)
  })

  it('开启 STAFFOS_PORTAL_BRIDGE 时自定义挂载路径同样先走单点登录', async () => {
    config.NEXT_PUBLIC_BASE_PATH = '/apps/custom-studio'
    config.NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE = true
    jar.set('STAFFOS_SID', { value: 'portal' })
    expect(await needsStaffosSignin()).toBe(true)
  })

  it.each(['access_token', 'refresh_token', '__Host-access_token', '__Host-refresh_token'])(
    '存在 %s 时保留工作室校验与续期流程',
    async (name) => {
      jar.set(name, { value: 'present' })
      expect(await needsStaffosSignin()).toBe(false)
    },
  )

  it('独立部署仍执行原有登录检查', async () => {
    config.NEXT_PUBLIC_BASE_PATH = ''
    config.NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE = false
    expect(await needsStaffosSignin()).toBe(false)
  })
})
