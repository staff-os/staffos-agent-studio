import type { QueryClient } from '@tanstack/react-query'
import { infiniteQueryOptions, queryOptions, useQuery } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- same reason as `staffos/portal-access/api.ts`
import { get, post } from '@/service/base'
import { PortalAccessRequestError, usePortalAccessEnabled } from '../portal-access/api'

/**
 * [staffos] Client for `api/controllers/staffos/skill_market_api.py`, the skill market backed by
 * SkillHub.
 *
 * The market rides on the portal-access blueprint -- it acts toward SkillHub with the person's
 * portal session -- so it exists only where portal-access is on, and is then switched on its own
 * by `STAFFOS_SKILL_MARKET_ENABLED`. `/status` answers which; every other path is a 404 while it
 * is off. The types below are hand-written and are the contract;
 * `api/tests/unit_tests/staffos/skill_market/` holds the server to it.
 */

const BASE = '/staffos/portal-access/skill-market'

/**
 * Every request of this module, with the server's error code read off a rejection (as
 * `PortalAccessRequestError`, the way `staffos/portal-access/api.ts` does it for its own calls).
 *
 * One place for the `service/base` calls: upstream deprecates them for console routes that have
 * a generated contract, and enterprise routes have none.
 */
async function request<T>(method: 'GET' | 'POST', path: string, body?: object): Promise<T> {
  try {
    return method === 'GET'
      ? // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        await get<T>(`${BASE}${path}`)
      : // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
        await post<T>(`${BASE}${path}`, body ? { body } : {})
  } catch (error) {
    if (!(error instanceof Response)) throw error
    const payload = (await error
      .clone()
      .json()
      .catch(() => null)) as { code?: unknown } | null
    throw new PortalAccessRequestError(
      error.status,
      typeof payload?.code === 'string' ? payload.code : undefined,
    )
  }
}

/** A workspace skill installed from the market, as the market remembers it. */
export type MarketInstall = {
  skill_id: string
  namespace: string
  slug: string
  installed_version: string
  installed_at: string
  /** Published here since it was installed: an update overwrites that. */
  locally_modified: boolean
}

export type MarketSkill = {
  namespace: string
  slug: string
  display_name: string
  summary: string
  download_count: number
  star_count: number
  rating_avg: number
  latest_version: string | null
  updated_at: string | null
  install: MarketInstall | null
}

export type MarketSkillPage = { items: MarketSkill[]; total: number; page: number; size: number }

export type MarketVersion = {
  version: string
  status: string
  changelog: string
  published_at: string | null
  download_available: boolean
}

export type MarketSkillDetail = MarketSkill & {
  versions: MarketVersion[]
  /** SKILL.md of the latest version, cut to a preview; null when the market had none to give. */
  readme: string | null
}

export type MarketUpdateCheck = MarketInstall & {
  latest_version: string | null
  has_update: boolean
  /** The installed version was published again with different files. */
  rereleased: boolean
  /** The installed version was withdrawn in the market. */
  installed_yanked: boolean
  /** The market does not answer for this skill (gone, or not visible to this person). */
  unavailable: boolean
  changelog: string | null
}

export const skillMarketKeys = {
  all: ['staffos', 'skill-market'] as const,
  status: () => [...skillMarketKeys.all, 'status'] as const,
  search: (q: string) => [...skillMarketKeys.all, 'search', q] as const,
  detail: (namespace: string, slug: string) =>
    [...skillMarketKeys.all, 'detail', namespace, slug] as const,
  updates: () => [...skillMarketKeys.all, 'updates'] as const,
}

/** After an install or update: what the market said about this workspace's skills is out of date. */
export function invalidateMarketQueries(queryClient: QueryClient) {
  for (const segment of ['search', 'detail', 'updates'])
    void queryClient.invalidateQueries({ queryKey: [...skillMarketKeys.all, segment] })
}

const statusQueryOptions = () =>
  queryOptions({
    queryKey: skillMarketKeys.status(),
    // A 404 is the answer "off", not an error worth a toast or a retry.
    queryFn: () =>
      request<{ enabled: boolean }>('GET', '/status').catch(() => ({ enabled: false })),
    select: (response: { enabled: boolean }) => response.enabled === true,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  })

/** Whether the skill market is on here. False until known, and without a request off portal-access. */
export function useSkillMarketEnabled() {
  const portalAccessEnabled = usePortalAccessEnabled()
  return useQuery({ ...statusQueryOptions(), enabled: portalAccessEnabled }).data === true
}

export const SEARCH_PAGE_SIZE = 20

const fetchMarketSkills = (q: string, page: number) => {
  const query = new URLSearchParams({ page: String(page), size: String(SEARCH_PAGE_SIZE) })
  if (q) query.set('q', q)
  return request<MarketSkillPage>('GET', `/skills?${query.toString()}`)
}

export const marketSkillsQueryOptions = (q: string) =>
  infiniteQueryOptions({
    queryKey: skillMarketKeys.search(q),
    queryFn: ({ pageParam }) => fetchMarketSkills(q, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last: MarketSkillPage) =>
      (last.page + 1) * last.size < last.total ? last.page + 1 : undefined,
    retry: false,
  })

export const marketSkillDetailQueryOptions = (namespace: string, slug: string) =>
  queryOptions({
    queryKey: skillMarketKeys.detail(namespace, slug),
    queryFn: () =>
      request<MarketSkillDetail>(
        'GET',
        `/skills/${encodeURIComponent(namespace)}/${encodeURIComponent(slug)}`,
      ),
    staleTime: 30_000,
    retry: false,
  })

/**
 * Every installed skill against the market, in one call. Shared by the skills page, which runs it
 * each time the list is opened, and the cards, which only read what it found.
 */
export const marketUpdatesQueryOptions = () =>
  queryOptions({
    queryKey: skillMarketKeys.updates(),
    queryFn: () =>
      request<{ data: MarketUpdateCheck[] }>('POST', '/check-updates').then(
        (response) => response.data,
      ),
    retry: false,
  })

export const installMarketSkill = (body: { namespace: string; slug: string; version?: string }) =>
  request<{ skill_id: string; name: string; display_name: string; installed_version: string }>(
    'POST',
    '/installs',
    body,
  )

export const updateMarketSkill = (
  skillId: string,
  body: { version?: string; confirm_overwrite: boolean },
) =>
  request<{ skill_id: string; installed_version: string }>(
    'POST',
    `/installs/${skillId}/update`,
    body,
  )

/** Error codes with a message of their own; anything else reads as the generic failure. */
export const KNOWN_ERRORS = [
  'no_portal_identity',
  'skill_market_session_refused',
  'skill_market_forbidden',
  'skill_market_not_found',
  'skill_market_unavailable',
  'skill_market_rate_limited',
  'already_installed',
  'fingerprint_mismatch',
  'archive_too_large',
  'missing_skill_md',
  'local_changes',
  'forbidden',
  'skill_limit_exceeded',
] as const

export type KnownMarketError = (typeof KNOWN_ERRORS)[number]

export const knownMarketError = (error: unknown): KnownMarketError | undefined => {
  if (!(error instanceof PortalAccessRequestError)) return undefined
  return KNOWN_ERRORS.find((code) => code === error.code)
}
