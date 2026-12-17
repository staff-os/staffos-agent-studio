import type { GetSystemFeaturesResponse } from '@dify/contracts/api/console/system-features/types.gen'
import { queryOptions, useQuery } from '@tanstack/react-query'
import { API_PREFIX } from '@/config'

/**
 * [staffos] Whether web apps are held to the portal here (`STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED`
 * with portal-access on), for the web app's sign-in page; see `./webapp-signin-notice`.
 *
 * Asked of the console's portal-access status without cookies: the person may hold a console
 * session too, and a console request that carries one without a portal session is one the
 * console guard ends. Opening a web app must not sign anybody out of the console.
 */
export const webAppPortalGateQueryOptions = () =>
  queryOptions({
    queryKey: ['staffos', 'portal-access', 'webapp-portal-gate'] as const,
    queryFn: async () => {
      // oxlint-disable-next-line no-restricted-globals -- must send no cookies (credentials: omit); generated clients always send the console session
      const response = await fetch(`${API_PREFIX}/staffos/portal-access/status`, {
        credentials: 'omit',
      }).catch(() => undefined)
      if (!response?.ok) return false
      const body = (await response.json().catch(() => null)) as {
        webapp_access_control?: unknown
      } | null
      return body?.webapp_access_control === true
    },
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  })

/**
 * `undefined` until known. Asked only where upstream would show "disabled" and the system
 * features already look like portal-access (see `usePortalAccessEnabled`); everywhere else the answer
 * is no without a request.
 */
export function useWebAppPortalGate(
  systemFeatures: Pick<
    GetSystemFeaturesResponse,
    'webapp_auth' | 'rbac_enabled' | 'sso_enforced_for_signin' | 'sso_enforced_for_signin_protocol'
  >,
): boolean | undefined {
  const asks =
    !systemFeatures.webapp_auth.enabled &&
    !systemFeatures.rbac_enabled &&
    systemFeatures.sso_enforced_for_signin &&
    systemFeatures.sso_enforced_for_signin_protocol === 'oauth2'
  const gate = useQuery({ ...webAppPortalGateQueryOptions(), enabled: asks })
  return asks ? gate.data : false
}
