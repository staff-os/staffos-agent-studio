'use client'

import type { HomeActivityItem } from './api'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import Link from '@/next/link'
import { homeActivityQueryOptions, homeItemHref } from './api'
import { HomeCard, HomeCardMessage } from './card'

/**
 * [staffos] "Team activity" -- what other people in the workspace shipped lately.
 *
 * Its job on this page is orientation, not notification: someone who only uses agents finds out
 * a new one exists, and someone building finds out a teammate published over the app they were
 * about to edit. Nothing here is addressed to the reader -- that is the todo list's half of the
 * row -- so rows carry a single "open" link rather than an action verb.
 *
 * The backend derives this from creation and update timestamps rather than an event log, so it
 * is an approximation by construction; `api/staffos/home/service.py` says so at more length.
 */

const useActivityCopy = () => {
  const { t } = useTranslation(['app', 'common'])

  return (item: HomeActivityItem) => {
    const actor = item.actor_name ?? t(($) => $['staffos.home.unknownActor'], { ns: 'common' })

    switch (item.kind) {
      case 'app_published':
        return t(($) => $['staffos.home.activity.appPublished'], {
          ns: 'common',
          actor,
          app: item.subject_name,
          version: item.detail ?? '',
        })
      case 'app_created':
        return t(($) => $['staffos.home.activity.appCreated'], {
          ns: 'common',
          actor,
          app: item.subject_name,
        })
      case 'agent_created':
        return t(($) => $['staffos.home.activity.agentCreated'], {
          ns: 'common',
          actor,
          agent: item.subject_name,
        })
      case 'dataset_updated':
        return t(($) => $['staffos.home.activity.datasetUpdated'], {
          ns: 'common',
          actor,
          dataset: item.subject_name,
        })
    }
  }
}

/**
 * The avatar is the actor's first character rather than their profile picture: the endpoint
 * returns a name, and fetching an avatar per row would cost a request each to decorate a list
 * nobody acts on.
 */
const initial = (name: string) => Array.from(name)[0] ?? '?'

export function HomeTeamActivity() {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const copyFor = useActivityCopy()
  const { data, isError, isPending } = useQuery(homeActivityQueryOptions())
  const items = data ?? []

  return (
    <HomeCard title={t(($) => $['staffos.home.activity.title'], { ns: 'common' })}>
      {isError && (
        <HomeCardMessage>
          {t(($) => $['staffos.home.activity.failed'], { ns: 'common' })}
        </HomeCardMessage>
      )}
      {!isError && !isPending && items.length === 0 && (
        <HomeCardMessage>
          {t(($) => $['staffos.home.activity.empty'], { ns: 'common' })}
        </HomeCardMessage>
      )}
      {items.map((item) => {
        const actor = item.actor_name ?? t(($) => $['staffos.home.unknownActor'], { ns: 'common' })

        return (
          <div
            key={item.key}
            className="flex items-center gap-2.5 border-t border-divider-subtle px-4 py-2.5"
          >
            <span
              aria-hidden
              className="flex size-6 shrink-0 items-center justify-center rounded-lg bg-components-badge-bg-dimm system-2xs-medium-uppercase text-text-tertiary"
            >
              {initial(actor)}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate system-sm-regular text-text-secondary">{copyFor(item)}</p>
              {item.happened_at !== null && (
                <p className="system-xs-regular text-text-quaternary">
                  {formatTimeFromNow(item.happened_at * 1000)}
                </p>
              )}
            </div>
            <Link
              href={homeItemHref(item)}
              className="shrink-0 system-xs-medium text-text-accent hover:text-text-accent-secondary"
            >
              {t(($) => $['staffos.home.activity.open'], { ns: 'common' })}
            </Link>
          </div>
        )
      })}
    </HomeCard>
  )
}
