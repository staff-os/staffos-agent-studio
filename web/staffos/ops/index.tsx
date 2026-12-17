'use client'

import type { ReactNode } from 'react'
import type { OpsRange } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { cn } from '@langgenius/dify-ui/cn'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  currentWorkspaceLoadingAtom,
  isCurrentWorkspaceManagerAtom,
} from '@/context/workspace-state'
import { useAdminPageLayout } from '../admin-settings/embed'
import { AlertsPanel } from './alerts'
import {
  alertsQueryOptions,
  healthQueryOptions,
  liveQueryOptions,
  modelsQueryOptions,
  opsKeys,
  subjectsQueryOptions,
  summaryQueryOptions,
  trendsQueryOptions,
} from './api'
import { TrendChart } from './charts'
import { useOpsLabels } from './labels'
import { ModelsPanel } from './models'
import { HealthStrip, KpiRow, LoadFailed, NowPanel, Panel } from './panels'
import { SettingsButton } from './settings'
import { Rankings, SubjectsTable } from './subjects'

/**
 * [staffos] Operations overview: the state of every app and agent in the workspace, for the
 * people who run the platform rather than the people building on it.
 *
 * Read top to bottom it goes from "is anything broken" to "where": component health, the six
 * numbers for the range, runs over time beside what is running right now, the alerts beside the
 * top consumers, the models it all runs on, and finally every app and agent in one table. Every name links to that app's or
 * agent's own monitoring or logs, so nothing here repeats a per-app page.
 *
 * Workspace administrators only, as on the server (`api/controllers/staffos/ops.py`). Design:
 * `docs/staffos/ops-overview.md`.
 */

export default function OpsOverview() {
  const { t } = useTranslation(['app', 'common'])
  const isManager = useAtomValue(isCurrentWorkspaceManagerAtom)
  const loading = useAtomValue(currentWorkspaceLoadingAtom)
  const layout = useAdminPageLayout()

  return (
    <div className={layout.root}>
      {loading ? null : !isManager ? (
        <>
          <Header />
          <p className={cn('py-6 system-sm-regular text-text-tertiary', layout.inset)}>
            {t(($) => $['staffos.ops.managersOnly'], { ns: 'common' })}
          </p>
        </>
      ) : (
        <Dashboard />
      )}
    </div>
  )
}

function Header({ children }: { children?: ReactNode }) {
  const { t } = useTranslation(['app', 'common'])
  const layout = useAdminPageLayout()

  // In the settings dialog the dialog draws the heading and description; only the controls stay.
  if (layout.embedded) {
    return children ? (
      <div className="flex shrink-0 flex-wrap items-end gap-x-6 gap-y-3 pb-4">{children}</div>
    ) : null
  }

  return (
    <header className="flex shrink-0 flex-wrap items-end gap-x-6 gap-y-3 px-12 pt-8 pb-4">
      <div className="flex min-w-0 flex-col gap-1">
        <h1 className="system-xl-semibold text-text-primary">
          {t(($) => $['staffos.mainNav.ops'], { ns: 'common' })}
        </h1>
        <p className="system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.ops.description'], { ns: 'common' })}
        </p>
      </div>
      {children}
    </header>
  )
}

function Dashboard() {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const queryClient = useQueryClient()
  const [range, setRange] = useState<OpsRange>('24h')
  const [includeDebugger, setIncludeDebugger] = useState(false)

  const summary = useQuery(summaryQueryOptions(range, includeDebugger))
  const trends = useQuery(trendsQueryOptions(range, includeDebugger))
  const subjects = useQuery(subjectsQueryOptions(range, includeDebugger))
  const live = useQuery(liveQueryOptions())
  const health = useQuery(healthQueryOptions())
  const alerts = useQuery(alertsQueryOptions())
  const models = useQuery(modelsQueryOptions(range, includeDebugger))
  const updatedAt = Math.max(summary.dataUpdatedAt, live.dataUpdatedAt, health.dataUpdatedAt)
  const layout = useAdminPageLayout()
  const Main = layout.Main

  return (
    <>
      <Header>
        <div className="ms-auto flex flex-wrap items-center gap-3">
          {updatedAt ? (
            <span className="system-xs-regular text-text-tertiary tabular-nums">
              {t(($) => $['staffos.ops.updatedAt'], {
                ns: 'common',
                time: labels.clock(Math.floor(updatedAt / 1000)),
              })}
            </span>
          ) : null}
          <SegmentedControl<OpsRange> value={range} onValueChange={(value) => setRange(value)}>
            {(['24h', '7d', '30d'] as const).map((value) => (
              <SegmentedControlItem<OpsRange> key={value} value={value}>
                {labels.rangeLabel(value)}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>
          <label className="flex items-center gap-2 system-sm-regular text-text-secondary">
            <Checkbox checked={includeDebugger} onCheckedChange={setIncludeDebugger} />
            {t(($) => $['staffos.ops.includeDebugger'], { ns: 'common' })}
          </label>
          <Button
            size="small"
            onClick={() => void queryClient.invalidateQueries({ queryKey: opsKeys.all })}
          >
            {t(($) => $['staffos.ops.refresh'], { ns: 'common' })}
          </Button>
          <SettingsButton />
        </div>
      </Header>
      {/* Sections keep their height and the page scrolls: a flex item with overflow-hidden (the KPI
          row) would otherwise shrink to nothing once the panels outgrow the viewport. */}
      <Main className={cn('flex flex-col gap-3.5 pb-10 *:shrink-0', layout.scroll, layout.inset)}>
        <HealthStrip components={health.data?.components} failed={health.isError} />
        <KpiRow summary={summary.data} failed={summary.isError} />
        <div className="grid gap-3.5 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <Panel
            title={t(($) => $['staffos.ops.trend.title'], { ns: 'common' })}
            hint={t(($) => $['staffos.ops.trend.hint'], { ns: 'common' })}
          >
            {trends.data ? (
              <TrendChart trends={trends.data} />
            ) : trends.isError ? (
              <LoadFailed />
            ) : null}
          </Panel>
          <NowPanel live={live.data} failed={live.isError} />
        </div>
        <div className="grid gap-3.5 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <AlertsPanel
            alerts={alerts.data?.data}
            silenced={alerts.data?.silenced}
            generatedAt={alerts.data?.generated_at}
            failed={alerts.isError}
          />
          <Rankings rows={subjects.data?.data} />
        </div>
        <ModelsPanel rows={models.data?.data} failed={models.isError} />
        <SubjectsTable rows={subjects.data?.data} idleOmitted={subjects.data?.idle_omitted ?? 0} />
        {subjects.isError ? <LoadFailed /> : null}
      </Main>
    </>
  )
}
