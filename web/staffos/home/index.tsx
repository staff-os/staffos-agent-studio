'use client'

import type { RecentAppResponse } from '@dify/contracts/api/console/apps/types.gen'
import { useQuery } from '@tanstack/react-query'
import { ContinueWork } from '@/features/home/continue-work/continue-work'
import { consoleQuery } from '@/service/console'
import { homeTodosQueryOptions } from './api'
import { HomeHeader } from './header'
import { HomeRecentAgents } from './recent-agents'
import { HomeRecentlyUsed } from './recently-used'
import { HomeSearchBar } from './search-bar'
import { HomeTeamActivity } from './team-activity'
import { HomeTodos } from './todos'

/**
 * [staffos] The enterprise overview served at `/` in place of upstream's template gallery.
 *
 * Upstream's home is a catalogue of Dify's own sample apps. In a deployment where the apps are
 * built in-house and the audience is the company's own staff, that page is a permanent detour --
 * which is why this fork dropped it from the navigation. This is what replaces it.
 *
 * The page answers two different questions with one layout. Someone who builds apps opens it to
 * get back into what they were editing (the search bar, "Continue work" and, since the roster
 * became a section of its own, "Recent agents"); someone who only wants an agent to do a job
 * opens it to reach the agent they used yesterday ("Recently used"). Underneath, the two lists
 * that are about *people*: what is waiting on you, and what the rest of the team shipped.
 *
 * "Continue work" is upstream's component, mounted whole -- it already resolves preview-only
 * permissions, RBAC redirection and relative times, and inheriting that is worth more than
 * matching the mock's card exactly. Its own padding is neutralised so the page owns the rhythm.
 */

const CONTINUE_WORK_LIMIT = 8

const continueWorkInput = { query: { limit: CONTINUE_WORK_LIMIT } }

export default function EnterpriseHome() {
  // Held here rather than inside the todo list so the header can say how many are waiting
  // without running the query a second time.
  const todos = useQuery(homeTodosQueryOptions())
  const { data: continueWorkApps } = useQuery(
    consoleQuery.apps.recent.get.queryOptions({
      input: continueWorkInput,
      select: (response): RecentAppResponse[] => response.data,
    }),
  )

  const todoItems = todos.data ?? []

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden border-s-[0.5px] border-divider-regular">
      <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-6">
        <HomeHeader pendingCount={todos.isSuccess ? todoItems.length : undefined} />
        <HomeSearchBar />
        <ContinueWork apps={continueWorkApps ?? []} className="px-0 pb-0" />
        <HomeRecentAgents />
        <HomeRecentlyUsed />
        <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
          <HomeTodos items={todoItems} isError={todos.isError} isPending={todos.isPending} />
          <HomeTeamActivity />
        </div>
      </div>
    </div>
  )
}
