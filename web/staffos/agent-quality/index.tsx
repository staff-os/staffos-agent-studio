'use client'

import type { ReactNode } from 'react'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@langgenius/dify-ui/tabs'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useAgentPermissions } from '@/features/agent-v2/permissions'
import { enterpriseModeEnabled } from '../enterprise-flags'
import { EvalCaseSet } from './case-set'
import { RepeatedRuns } from './repeated-runs'

/**
 * [staffos] The Agent's evaluation section, with this deployment's additions beside upstream's.
 *
 * Upstream's Evaluation (`children`) stays the first tab and unchanged: it is where the judge
 * model, metrics and judgment are configured, and a repeated run reuses those settings. The
 * other two tabs are `staffos.quality`: repeated runs with pass@k / pass^k and a case-by-case
 * comparison, and the Agent's case set.
 *
 * On an upstream build this renders `children` and nothing else, so the page reads as upstream's.
 */
export function StaffOSAgentEvaluation({
  agentId,
  children,
}: {
  agentId: string
  children: ReactNode
}) {
  if (!enterpriseModeEnabled()) return <>{children}</>
  return <EvaluationTabs agentId={agentId}>{children}</EvaluationTabs>
}

type Tab = 'upstream' | 'runs' | 'cases'

function EvaluationTabs({ agentId, children }: { agentId: string; children: ReactNode }) {
  const { t } = useTranslation(['common'])
  const { canTestAndRun } = useAgentPermissions(agentId)
  const [tab, setTab] = useState<Tab>('upstream')
  return (
    <Tabs
      value={tab}
      onValueChange={(value) => setTab(value as Tab)}
      className="flex h-full min-h-0 flex-1 flex-col"
    >
      <TabsList className="mx-6 mt-3 shrink-0">
        <TabsTab value="upstream">
          {t(($) => $['staffos.agentQuality.tabs.upstream'], { ns: 'common' })}
        </TabsTab>
        <TabsTab value="runs">
          {t(($) => $['staffos.agentQuality.tabs.runs'], { ns: 'common' })}
        </TabsTab>
        <TabsTab value="cases">
          {t(($) => $['staffos.agentQuality.tabs.cases'], { ns: 'common' })}
        </TabsTab>
      </TabsList>
      <TabsPanel value="upstream" keepMounted className="flex min-h-0 flex-1 flex-col">
        {children}
      </TabsPanel>
      <TabsPanel value="runs" className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
        <RepeatedRuns agentId={agentId} canWrite={canTestAndRun} />
      </TabsPanel>
      <TabsPanel value="cases" className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
        <EvalCaseSet agentId={agentId} canWrite={canTestAndRun} />
      </TabsPanel>
    </Tabs>
  )
}
