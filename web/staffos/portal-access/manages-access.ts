import { getQueryClient } from '@/app/get-query-client'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'

/**
 * [staffos] Whether portal-access grants manage access here, for code that cannot call hooks --
 * upstream's capability helpers in `utils/permission.ts` -- read synchronously from the cache.
 *
 * Kept apart from `./api` so that a utility imported all over upstream pulls in no more than the
 * query client and the system-features query.
 *
 * It goes by the system features, which every page has loaded and re-renders on, so a caller that
 * already depends on them stays correct without subscribing to anything new: no RBAC, and sign-in
 * enforced through OAuth2 SSO, which is what the backend advertises with portal-access on (see
 * `_fulfill_staffos_portal_access_from_env`). The status call is consulted only once it has
 * answered "off". Upstream's specs run with an empty cache, or a partial console mock: no.
 */

export const PORTAL_ACCESS_STATUS_QUERY_KEY = ['staffos', 'portal-access', 'status'] as const

type SystemFeaturesShape = {
  rbac_enabled?: boolean
  sso_enforced_for_signin?: boolean
  sso_enforced_for_signin_protocol?: string
}

export function portalAccessManagesAccess(): boolean {
  try {
    const client = getQueryClient()
    const systemFeatures = client.getQueryData(systemFeaturesQueryOptions().queryKey) as
      | SystemFeaturesShape
      | undefined
    const plausible =
      !!systemFeatures &&
      !systemFeatures.rbac_enabled &&
      !!systemFeatures.sso_enforced_for_signin &&
      systemFeatures.sso_enforced_for_signin_protocol === 'oauth2'
    const status = client.getQueryData<{ enabled: boolean }>(PORTAL_ACCESS_STATUS_QUERY_KEY)
    return plausible && status?.enabled !== false
  } catch {
    return false
  }
}
