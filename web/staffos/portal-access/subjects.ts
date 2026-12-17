import type { TFunction } from 'i18next'
import type { GrantLevel, GrantSubjectType, ResourceGrant } from './api'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { directoryOrgsQueryOptions } from './api'

/**
 * [staffos] What the grant panels, the picker and the resource access page share about subjects:
 * how one is keyed, how it is named, and how its level reads.
 */

export type PickedSubject = {
  subject_type: GrantSubjectType
  subject_id: string
  subject_name: string
}

export const subjectKey = (subject: Pick<PickedSubject, 'subject_type' | 'subject_id'>) =>
  `${subject.subject_type}:${subject.subject_id}`

/**
 * Organization id -> its full path ("总部 / 研发部 / 平台组"), for showing grants by name.
 * Only organizations within the grantor's own scope are known; anything else shows as stored.
 */
export function useOrgPaths(): Map<string, string> {
  const orgs = useQuery(directoryOrgsQueryOptions())
  return useMemo(() => {
    const byId = new Map((orgs.data ?? []).map((org) => [org.id, org]))
    const paths = new Map<string, string>()
    const pathOf = (id: string, seen = new Set<string>()): string => {
      const cached = paths.get(id)
      if (cached) return cached
      const org = byId.get(id)
      if (!org) return ''
      seen.add(id)
      const parent = org.parent_id && !seen.has(org.parent_id) ? pathOf(org.parent_id, seen) : ''
      const path = parent ? `${parent} / ${org.name}` : org.name
      paths.set(id, path)
      return path
    }
    for (const id of byId.keys()) pathOf(id)
    return paths
  }, [orgs.data])
}

/** How a granted subject is named: an organization by its full path where the directory knows it. */
export function subjectLabel(
  row: Pick<ResourceGrant, 'subject_type' | 'subject_id' | 'subject_name'>,
  orgPaths: ReadonlyMap<string, string>,
) {
  if (row.subject_type === 'org')
    return orgPaths.get(row.subject_id) || row.subject_name || row.subject_id
  return row.subject_name || row.subject_id
}

export function levelLabel(t: TFunction<readonly ['app', 'common']>, level: GrantLevel) {
  return level === 'edit'
    ? t(($) => $['staffos.portalAccess.levels.edit'], { ns: 'common' })
    : t(($) => $['staffos.portalAccess.levels.view'], { ns: 'common' })
}
