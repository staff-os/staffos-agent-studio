import { env } from '@/env'
import { cookies } from '@/next/headers'

// 门户会话不能代替工作室会话。这里只判断是否需要发起请求，凭证有效性仍由 API 校验。
export async function needsStaffosSignin() {
  if (!env.NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE && env.NEXT_PUBLIC_BASE_PATH !== '/apps/agentstudio')
    return false

  const jar = await cookies()
  return !['access_token', 'refresh_token', '__Host-access_token', '__Host-refresh_token'].some(
    (name) => jar.get(name)?.value,
  )
}
