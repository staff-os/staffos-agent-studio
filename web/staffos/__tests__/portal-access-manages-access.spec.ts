import { afterEach, describe, expect, it } from 'vite-plus/test'
import { getQueryClient } from '@/app/get-query-client'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
import { getAppACLCapabilities, getDatasetACLCapabilities } from '@/utils/permission'
import {
  PORTAL_ACCESS_STATUS_QUERY_KEY,
  portalAccessManagesAccess,
} from '../portal-access/manages-access'

/**
 * [staffos] Upstream shows the access-config entry of apps and knowledge bases only with RBAC on.
 * Under portal-access the grants are that configuration, so the entry follows the key instead --
 * which only owners and workspace administrators are given.
 */

const PORTAL_ACCESS_FEATURES = {
  rbac_enabled: false,
  sso_enforced_for_signin: true,
  sso_enforced_for_signin_protocol: 'oauth2',
}

const seed = (systemFeatures: object, status?: { enabled: boolean }) => {
  const client = getQueryClient()
  client.setQueryData(systemFeaturesQueryOptions().queryKey, systemFeatures as never)
  if (status) client.setQueryData(PORTAL_ACCESS_STATUS_QUERY_KEY, status)
}

describe('portalAccessManagesAccess', () => {
  afterEach(() => {
    getQueryClient().clear()
  })

  it('is no with nothing loaded, as in upstream specs', () => {
    expect(portalAccessManagesAccess()).toBe(false)
    expect(getAppACLCapabilities(['app.acl.access_config']).canAccessConfig).toBe(false)
  })

  it('follows the system features portal-access advertises', () => {
    seed(PORTAL_ACCESS_FEATURES)
    expect(portalAccessManagesAccess()).toBe(true)
    expect(getAppACLCapabilities(['app.acl.access_config']).canAccessConfig).toBe(true)
    expect(getDatasetACLCapabilities(['dataset.acl.access_config']).canAccessConfig).toBe(true)
    // The key still decides: grantees are never given it.
    expect(getDatasetACLCapabilities(['dataset.acl.readonly']).canAccessConfig).toBe(false)
  })

  it('is no once the status call has said off, or with RBAC on', () => {
    seed(PORTAL_ACCESS_FEATURES, { enabled: false })
    expect(portalAccessManagesAccess()).toBe(false)
    getQueryClient().clear()
    seed({ ...PORTAL_ACCESS_FEATURES, rbac_enabled: true })
    expect(portalAccessManagesAccess()).toBe(false)
  })
})
