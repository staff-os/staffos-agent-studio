'use client'

import type { AgentAppPartial } from '@dify/contracts/api/console/agent/types.gen'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import { isAgentV2Enabled } from '@/features/agent-v2/feature-flag'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import Link from '@/next/link'
import { consoleQuery } from '@/service/console'
import { HomeSection } from './section'

/**
 * [staffos] "Recent agents" -- the roster half of "pick up where you left off".
 *
 * Upstream's "Continue work" lists apps only: `get_recent_apps` filters to the five classic app
 * modes, so an Agent App is invisible there by construction. In this console the roster is a
 * top-level section of its own, which left the overview claiming to show recent work while
 * silently omitting an entire kind of it.
 *
 * Rather than widening upstream's endpoint -- which would put Agent Apps into the studio's own
 * lists, where the roster deliberately does not show them -- this asks the roster endpoint the
 * question the roster page already asks, sorted by last modified. That also means the cards link
 * where the roster links (`/agents/<agent id>/configure`), rather than to the app editor of the
 * Agent App behind each row.
 *
 * Both gates are the roster's own: the section is hidden when the deployment has Agent V2 off,
 * and when the account lacks `agent.manage`, which is what the endpoint requires and what the
 * navigation entry is gated on.
 */

const VISIBLE_LIMIT = 4

const recentAgentsInput = {
  query: { page: 1, limit: VISIBLE_LIMIT, sort_by: 'last_modified' },
} as const

export function HomeRecentAgents() {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  // 1.17.1 retired the workspace-wide `agent.manage` key for a per-agent ACL, and the
  // roster it links to no longer gates on anything either: the list endpoint returns what
  // the caller may see, so an empty answer already hides this section.
  const enabled = isAgentV2Enabled()
  const { data } = useQuery({
    ...consoleQuery.agent.get.queryOptions({
      input: recentAgentsInput,
      select: (response): AgentAppPartial[] => response.data,
    }),
    enabled,
  })
  const agents = data ?? []

  // A workspace with no agents yet gets nothing rather than an empty card: the roster is reached
  // from the navigation, and this block is a shortcut back into work already started.
  if (!enabled || agents.length === 0) return null

  return (
    <HomeSection
      title={t(($) => $['staffos.home.recentAgents.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.home.recentAgents.subtitle'], { ns: 'common' })}
      moreHref="/agents"
      moreLabel={t(($) => $['staffos.home.recentAgents.all'], { ns: 'common' })}
    >
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(296px,1fr))] gap-2.5">
        {agents.map((agent) => {
          return (
            <li key={agent.id} className="min-w-0">
              <Link
                href={`/agents/${agent.id}/configure`}
                title={agent.name}
                className="flex min-w-0 items-center gap-3 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-4 py-4 shadow-xs shadow-shadow-shadow-3 transition-colors hover:bg-state-base-hover"
              >
                <AppIcon size="large" className="shrink-0" icon={agent} />
                <div className="min-w-0 py-px">
                  <h3 className="truncate system-md-semibold text-text-secondary">{agent.name}</h3>
                  <div className="flex min-w-0 items-center gap-1 system-xs-regular text-text-tertiary">
                    {agent.author_name && (
                      <>
                        <span className="shrink-0">{agent.author_name}</span>
                        <span className="shrink-0">·</span>
                      </>
                    )}
                    <span className="min-w-0 truncate">
                      {agent.updated_at
                        ? t(($) => $['staffos.home.recentAgents.editedAt'], {
                            ns: 'common',
                            time: formatTimeFromNow(agent.updated_at * 1000),
                          })
                        : (agent.role ?? '')}
                    </span>
                  </div>
                </div>
              </Link>
            </li>
          )
        })}
      </ul>
    </HomeSection>
  )
}
