'use client'

import type { ComponentType } from 'react'
import type { ManagedTabKey } from '../managed/section'
import { useMemo, useState } from 'react'
import ManagedEnvironmentsPage from '../managed/environments'
import ManagedSessionsPage from '../managed/sessions'
import { ManagedTabSwitchContext } from '../managed/tab-switch'
import ManagedTokensPage from '../managed/tokens'
import ManagedTriggersPage from '../managed/triggers'
import ManagedWebhooksPage from '../managed/webhooks'

/**
 * [staffos] Managed Agents inside the settings dialog.
 *
 * On its own the section is five routes under `/managed-agents/`, and its tab strip links between
 * them. Following a link from the dialog would close it, so here the current tab is state and the
 * strip switches it in place (see `ManagedTabSwitchContext`).
 */
const PAGES = {
  tokens: ManagedTokensPage,
  webhooks: ManagedWebhooksPage,
  environments: ManagedEnvironmentsPage,
  triggers: ManagedTriggersPage,
  sessions: ManagedSessionsPage,
} satisfies Record<ManagedTabKey, ComponentType>

export default function ManagedAgentsSettingsPage() {
  const [tab, setTab] = useState<ManagedTabKey>('tokens')
  const switcher = useMemo(() => ({ active: tab, select: setTab }), [tab])
  const Page = PAGES[tab]

  return (
    <ManagedTabSwitchContext value={switcher}>
      <Page />
    </ManagedTabSwitchContext>
  )
}
