import type { PickedSubject } from './subjects'
import { keepPreviousData, queryOptions, skipToken, useQuery } from '@tanstack/react-query'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { get, post, put } from '@/service/base'
import { PORTAL_ACCESS_STATUS_QUERY_KEY } from './manages-access'

/**
 * [staffos] Client for `api/controllers/staffos/portal_access_api.py`.
 *
 * Same reasoning as `staffos/home/api.ts`: `service/base` rather than `consoleQuery`, because the
 * generated contracts come from upstream's OpenAPI schema and enterprise routes are absent from
 * it. The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/
 * portal_access/` holds the server to it.
 *
 * The whole surface is a 404 while `STAFFOS_PLATFORM_ENABLED` is off, which is how the
 * console tells whether portal-access is on at all (see `usePortalAccessEnabled`).
 */

export type GrantSubjectType = 'user' | 'org'

/** What a grant lets its subject do; see `api/staffos/portal_access/policy.py` (`LEVEL_KEYS`). */
export type GrantLevel = 'view' | 'edit'

export const GRANT_LEVELS: readonly GrantLevel[] = ['view', 'edit']

/** The path segment a resource type is addressed by. */
export type GrantResourceKind = 'apps' | 'agents' | 'skills' | 'datasets'

export const GRANT_RESOURCE_KINDS: readonly GrantResourceKind[] = [
  'apps',
  'agents',
  'skills',
  'datasets',
]

export type ResourceGrant = {
  subject_type: GrantSubjectType
  subject_id: string
  subject_name: string
  include_descendants: boolean
  /** ISO 8601 in UTC, or null for no expiry. */
  expires_at: string | null
  level: GrantLevel
}

export type ResourceGrantsResponse = {
  grants: ResourceGrant[]
  /** Opaque. Sent back on save; a save against an older version is refused with 412. */
  version: string
  levels: GrantLevel[]
}

/** What the signed-in person may do with one resource. */
export type ResourceAccess = {
  permission_keys: string[]
  /** Whether they may change who reaches it: its owners and the workspace administrators. */
  can_manage_access: boolean
}

export type DirectoryOrg = { id: string; name: string; parent_id: string | null }
export type DirectoryUser = { id: string; name: string; user_name: string }
export type DirectoryUserPage = { data: DirectoryUser[]; total: number; page: number; size: number }

/** One resource on the access page, with the grants it carries. */
export type ManagedResource = {
  kind: GrantResourceKind
  id: string
  name: string
  updated_at: string | null
  grants: ResourceGrant[]
}
export type ManagedResourcePage = {
  data: ManagedResource[]
  total: number
  page: number
  limit: number
}

/** A grant naming one person or organization, with the resource it is on. */
export type SubjectHolding = ResourceGrant & {
  kind: GrantResourceKind
  resource_id: string
  resource_name: string
}

export type BatchOutcome = {
  kind: GrantResourceKind
  resource_id: string
  ok: boolean
  code: string
  message: string
}

/**
 * A rejected portal-access call, with the server's error code read off the body.
 *
 * `service/base` rejects with the bare `Response`, whose body a component cannot read while it
 * renders; the code is what tells "no portal session" (a local administrator, see
 * `api/staffos/portal_access/local_admin.py`) apart from the other 403s.
 */
export class PortalAccessRequestError extends Error {
  readonly status: number
  readonly code: string | undefined

  constructor(status: number, code: string | undefined) {
    super(code ?? `HTTP ${status}`)
    this.name = 'PortalAccessRequestError'
    this.status = status
    this.code = code
  }
}

async function withCode<T>(call: Promise<T>): Promise<T> {
  try {
    return await call
  } catch (error) {
    if (!(error instanceof Response)) throw error
    const body = (await error
      .clone()
      .json()
      .catch(() => null)) as { code?: unknown } | null
    throw new PortalAccessRequestError(
      error.status,
      typeof body?.code === 'string' ? body.code : undefined,
    )
  }
}

/** Signed in as a local administrator: no portal identity, so nothing here can be read or changed. */
export const isNoPortalIdentity = (error: unknown): boolean =>
  error instanceof PortalAccessRequestError && error.code === 'no_portal_identity'

export const portalAccessStatusQueryOptions = () =>
  queryOptions({
    queryKey: PORTAL_ACCESS_STATUS_QUERY_KEY,
    // A 404 is the answer "off", not an error worth a toast or a retry.
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      get<{ enabled: boolean }>('/staffos/portal-access/status').catch(() => ({
        enabled: false,
      })),
    select: (response: { enabled: boolean }) => response.enabled === true,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  })

/**
 * The system-features query, or one that never runs where there is none to ask.
 *
 * Upstream specs render whole pages -- skills among them -- over a partial `@/service/console`
 * mock that has no `systemFeatures`; building the query options there throws. An enterprise seam
 * on such a page must not be what breaks upstream's suite, so it reads as "not portal-access".
 */
function systemFeaturesProbe(): ReturnType<typeof systemFeaturesQueryOptions> {
  try {
    return systemFeaturesQueryOptions()
  } catch {
    return {
      queryKey: ['staffos', 'portal-access', 'no-system-features'],
      queryFn: skipToken,
      enabled: false,
    } as unknown as ReturnType<typeof systemFeaturesQueryOptions>
  }
}

/**
 * Whether app, agent and skill access is managed by portal-access grants here. False until known.
 *
 * Asked only when the system features already look like portal-access -- sign-in enforced through
 * OAuth2 SSO and no RBAC, which is what the backend advertises with the switch on (see
 * `_fulfill_staffos_portal_access_from_env`). Everywhere else the answer is no without a request,
 * so an ordinary deployment, and upstream's tests, never see the status call.
 */
export function usePortalAccessEnabled() {
  // Read from the cache only: the app shell has loaded the system features long before any page
  // asks, and a card that never needed them upstream must not start fetching them (its specs do
  // not answer that request).
  const { data: systemFeatures } = useQuery({ ...systemFeaturesProbe(), enabled: false })
  const plausible =
    !!systemFeatures &&
    !systemFeatures.rbac_enabled &&
    systemFeatures.sso_enforced_for_signin &&
    systemFeatures.sso_enforced_for_signin_protocol === 'oauth2'
  return useQuery({ ...portalAccessStatusQueryOptions(), enabled: plausible }).data === true
}

/** What `/me` and `/refresh-permissions` answer with: the identity snapshot the guard works from. */
export type PortalAccessMe = {
  external_user_id: string
  user_name: string
  display_name: string
  org_ids: string[]
  function_codes: string[]
  agent_keys: string[]
  can_create_agent: boolean
  expires_at: string | null
}

export const portalAccessMeQueryOptions = () =>
  queryOptions({
    queryKey: ['staffos', 'portal-access', 'me'] as const,
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => withCode(get<PortalAccessMe>('/staffos/portal-access/me')),
    staleTime: 60_000,
    retry: false,
  })

/**
 * Re-reads this person's roles from portal-access now. Function codes otherwise come from the
 * gateway session snapshot taken at portal sign-in, so a role changed in portal-access would only
 * show up after signing in to the portal again.
 */
export const refreshPortalAccessPermissions = () =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  withCode(post<PortalAccessMe>('/staffos/portal-access/refresh-permissions'))

export const resourceGrantsQueryKey = (kind: GrantResourceKind, resourceId: string) =>
  ['staffos', 'portal-access', 'grants', kind, resourceId] as const

export const resourceGrantsQueryOptions = (kind: GrantResourceKind, resourceId: string) =>
  queryOptions({
    queryKey: resourceGrantsQueryKey(kind, resourceId),
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<ResourceGrantsResponse>(
          `/staffos/portal-access/${kind}/${resourceId}/grants`,
          {},
        ),
      ),
    staleTime: 0,
    retry: false,
  })

export const saveResourceGrants = (
  kind: GrantResourceKind,
  resourceId: string,
  body: { grants: ResourceGrant[]; version: string },
) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  put<ResourceGrantsResponse>(
    `/staffos/portal-access/${kind}/${resourceId}/grants`,
    { body },
  )

export const resourceAccessQueryKey = (kind: GrantResourceKind, resourceId: string) =>
  ['staffos', 'portal-access', 'access', kind, resourceId] as const

export const resourceAccessQueryOptions = (kind: GrantResourceKind, resourceId: string) =>
  queryOptions({
    queryKey: resourceAccessQueryKey(kind, resourceId),
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<ResourceAccess>(
          `/staffos/portal-access/${kind}/${resourceId}/access`,
          {},
        ),
      ),
    staleTime: 30_000,
    retry: false,
  })

export const directoryOrgsQueryOptions = () =>
  queryOptions({
    queryKey: ['staffos', 'portal-access', 'directory', 'orgs'] as const,
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<{ data: DirectoryOrg[] }>('/staffos/portal-access/directory/orgs'),
      ),
    select: (response: { data: DirectoryOrg[] }) => response.data,
    staleTime: 5 * 60_000,
    retry: false,
  })

export const DIRECTORY_PAGE_SIZE = 20

/** One page of the people the grantor may pick; no keyword browses everyone in their scope. */
export const directoryUsersQueryOptions = (keyword: string, page = 1) =>
  queryOptions({
    queryKey: ['staffos', 'portal-access', 'directory', 'users', keyword, page] as const,
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<DirectoryUserPage>(
          `/staffos/portal-access/directory/users?keyword=${encodeURIComponent(keyword)}&page=${page}&size=${DIRECTORY_PAGE_SIZE}`,
          {},
        ),
      ),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  })

export const MANAGED_RESOURCES_PAGE_SIZE = 20

export const managedResourcesQueryKey = (kind?: GrantResourceKind) =>
  kind
    ? (['staffos', 'portal-access', 'resources', kind] as const)
    : (['staffos', 'portal-access', 'resources'] as const)

export const managedResourcesQueryOptions = (
  kind: GrantResourceKind,
  keyword: string,
  page: number,
) =>
  queryOptions({
    queryKey: [...managedResourcesQueryKey(kind), keyword, page] as const,
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<ManagedResourcePage>(
          `/staffos/portal-access/resources?kind=${kind}&keyword=${encodeURIComponent(keyword)}&page=${page}&limit=${MANAGED_RESOURCES_PAGE_SIZE}`,
          {},
        ),
      ),
    placeholderData: keepPreviousData,
    staleTime: 0,
    retry: false,
  })

export const subjectHoldingsQueryKey = (subjectType?: GrantSubjectType, subjectId?: string) =>
  subjectType && subjectId
    ? (['staffos', 'portal-access', 'holdings', subjectType, subjectId] as const)
    : (['staffos', 'portal-access', 'holdings'] as const)

export const subjectHoldingsQueryOptions = (subjectType: GrantSubjectType, subjectId: string) =>
  queryOptions({
    queryKey: subjectHoldingsQueryKey(subjectType, subjectId),
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<{ data: SubjectHolding[] }>(
          `/staffos/portal-access/subjects/${subjectType}/${encodeURIComponent(subjectId)}/grants`,
          {},
        ),
      ),
    select: (response: { data: SubjectHolding[] }) => response.data,
    staleTime: 0,
    retry: false,
  })

/** The same grants added to, or taken off, several resources; each resource succeeds on its own. */
export const changeGrantsInBatch = (body: {
  resources: { kind: GrantResourceKind; id: string }[]
  grants?: Omit<ResourceGrant, 'subject_name'>[]
  remove?: { subject_type: GrantSubjectType; subject_id: string }[]
}) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<{ results: BatchOutcome[] }>('/staffos/portal-access/grants/batch', { body })

/**
 * Who may open an App's published web app; see `api/staffos/portal_access/webapp.py`. Apps and
 * agents only. `public` is anyone with the link, `organization` anyone signed in to the portal,
 * `specific` the subjects listed plus everyone who already reaches the App in the console.
 */
export type WebAppAccessMode = 'public' | 'organization' | 'specific'

export type WebAppAccessSubject = PickedSubject & {
  include_descendants: boolean
  expires_at: string | null
}

export type WebAppAccessResponse = {
  access_mode: WebAppAccessMode
  subjects: WebAppAccessSubject[]
  /** Opaque, covering the mode and the list. A save against an older one is refused with 412. */
  version: string
  /** The modes this deployment offers: `public` is absent where upstream's setting forbids it. */
  modes: WebAppAccessMode[]
  /** Whether web apps are held to the portal here at all; the section shows only when they are. */
  enforced: boolean
}

export type WebAppAccessKind = Extract<GrantResourceKind, 'apps' | 'agents'>

export const webAppAccessQueryKey = (kind: WebAppAccessKind, resourceId: string) =>
  ['staffos', 'portal-access', 'webapp-access', kind, resourceId] as const

export const webAppAccessQueryOptions = (kind: WebAppAccessKind, resourceId: string) =>
  queryOptions({
    queryKey: webAppAccessQueryKey(kind, resourceId),
    queryFn: () =>
      withCode(
        // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        get<WebAppAccessResponse>(
          `/staffos/portal-access/${kind}/${resourceId}/webapp-access`,
          {},
        ),
      ),
    staleTime: 0,
    retry: false,
  })

export const saveWebAppAccess = (
  kind: WebAppAccessKind,
  resourceId: string,
  body: {
    access_mode: WebAppAccessMode
    subjects: Omit<WebAppAccessSubject, 'subject_name'>[]
    version: string
  },
) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  put<WebAppAccessResponse>(
    `/staffos/portal-access/${kind}/${resourceId}/webapp-access`,
    { body },
  )

/** The HTTP status a rejected `service/base` call carries, when it carries one. */
export const errorStatus = (error: unknown): number | undefined =>
  error instanceof Response || error instanceof PortalAccessRequestError ? error.status : undefined
