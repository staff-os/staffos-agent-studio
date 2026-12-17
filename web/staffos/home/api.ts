import { queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { get } from '@/service/base'

/**
 * [staffos] Client for the two overview endpoints in `api/controllers/staffos/home.py`.
 *
 * These use `service/base`'s `get` rather than `consoleQuery`. That helper is deprecated for
 * console JSON APIs except for endpoints whose generated contract is missing, and these have
 * none: `packages/contracts/generated` is produced from upstream's OpenAPI schema, which
 * enterprise routes are deliberately absent from. The types below are therefore hand-written and
 * are the contract; `api/tests/unit_tests/staffos/home/` is what holds the server to it.
 * `features/account-profile/client.ts` reaches for the same helper for the same reason.
 *
 * The paths are relative to `API_PREFIX` (`/console/api`), which is why the enterprise console
 * blueprint is mounted there: bearer header, 401 refresh and re-login redirect all come for free.
 */

/** What an item is about, which is what decides where clicking it goes. */
export type HomeSubjectKind = 'app' | 'dataset' | 'agent'

export type HomeTodoKind =
  | 'human_input_pending'
  | 'comment_mention'
  | 'annotation_pending'
  | 'document_error'

export type HomeActivityKind = 'app_published' | 'app_created' | 'agent_created' | 'dataset_updated'

/**
 * One row in either list. Deliberately one shape for every kind: the backend reports what
 * happened to which subject, and the locale files decide how to phrase it.
 *
 * `count` is 1 for items naming a single event and the group size for items that aggregate.
 * `detail` carries the one extra fragment a kind needs -- a comment excerpt, a version string.
 * `happened_at` is epoch seconds, and absent on items that aggregate over time rather than
 * naming a moment.
 */
export type HomeItem<Kind extends string> = {
  kind: Kind
  key: string
  subject_kind: HomeSubjectKind
  subject_id: string
  subject_name: string
  count: number
  actor_name: string | null
  detail: string | null
  happened_at: number | null
}

export type HomeTodoItem = HomeItem<HomeTodoKind>
export type HomeActivityItem = HomeItem<HomeActivityKind>

type HomeListResponse<T> = { items: T[] }

const TODOS_LIMIT = 6
const ACTIVITY_LIMIT = 5

/**
 * Both lists are cheap to be slightly stale and expensive to refetch on every tab focus: they
 * are five joins each. A minute keeps a returning tab from re-running them while still moving
 * within one working session.
 */
const STALE_TIME_MS = 60_000

export const homeTodosQueryOptions = () =>
  queryOptions({
    queryKey: ['staffos', 'home', 'todos', TODOS_LIMIT] as const,
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<HomeListResponse<HomeTodoItem>>(`/staffos/home/todos?limit=${TODOS_LIMIT}`),
    select: (response: HomeListResponse<HomeTodoItem>) => response.items,
    staleTime: STALE_TIME_MS,
    // The endpoint is 404 when the enterprise extension layer is off. Retrying that three times
    // on every mount delays the empty state for no gain.
    retry: false,
  })

export const homeActivityQueryOptions = () =>
  queryOptions({
    queryKey: ['staffos', 'home', 'activity', ACTIVITY_LIMIT] as const,
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      get<HomeListResponse<HomeActivityItem>>(`/staffos/home/activity?limit=${ACTIVITY_LIMIT}`),
    select: (response: HomeListResponse<HomeActivityItem>) => response.items,
    staleTime: STALE_TIME_MS,
    retry: false,
  })

/** Where a row navigates to. Kept here so both lists answer the question the same way. */
export const homeItemHref = (item: HomeItem<string>): string => {
  if (item.subject_kind === 'dataset') return `/datasets/${item.subject_id}/documents`
  // An Agent is edited in the composer, not in the app editor of the Agent App behind it -- and
  // `subject_id` is the Agent id for exactly that reason, so it must not be read as an app id.
  if (item.subject_kind === 'agent') return `/agents/${item.subject_id}/configure`

  switch (item.kind) {
    case 'annotation_pending':
      return `/app/${item.subject_id}/annotations`
    case 'human_input_pending':
      return `/app/${item.subject_id}/logs`
    case 'comment_mention':
      return `/app/${item.subject_id}/workflow`
    default:
      return `/app/${item.subject_id}/overview`
  }
}
