'use client'

import type { Invocation, InvocationFilters, InvocationSource, InvocationStatus } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Input } from '@langgenius/dify-ui/input'
import {
  Select,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectList,
  SelectPopup,
  SelectPortal,
  SelectPositioner,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { useQuery } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  currentWorkspaceLoadingAtom,
  isCurrentWorkspaceManagerAtom,
} from '@/context/workspace-state'
import Link from '@/next/link'
import { useAdminPageLayout } from '../admin-settings/embed'
import { AgentTraceButton } from '../agent-trace'
import { enterpriseModeEnabled } from '../enterprise-flags'
import {
  downloadInvocations,
  EMPTY_FILTERS,
  INVOCATION_SOURCES,
  INVOCATION_STATUSES,
  invocationsQueryOptions,
  isInvocationLogDisabled,
  isInvocationLogForbidden,
} from './api'

/**
 * [staffos] The invocation log: every run of every app in the workspace in one list -- chat turns,
 * workflow runs and Managed Agents turns -- with where it came from, how it ended, how long it
 * took and who ran it (`api/staffos/invocations/`).
 *
 * Read-only. Filters apply on "search" rather than on every keystroke, and the export downloads
 * exactly what the filters select. Without dates the server covers the last 30 days, which the
 * footer says, so an empty list is not mistaken for "never ran".
 *
 * Workspace administrators only, as on the server.
 */

const ALL = 'all'
type SourceChoice = InvocationSource | typeof ALL
type StatusChoice = InvocationStatus | typeof ALL

const STATUS_CLASS: Record<InvocationStatus, string> = {
  succeeded: 'text-text-success',
  failed: 'text-text-destructive',
  stopped: 'text-text-warning',
  running: 'text-text-accent',
}

function useInvocationLabels() {
  const { t } = useTranslation(['app', 'common'])

  const sourceLabel = (source: SourceChoice) => {
    switch (source) {
      case 'webapp':
        return t(($) => $['staffos.invocations.sources.webapp'], { ns: 'common' })
      case 'api':
        return t(($) => $['staffos.invocations.sources.api'], { ns: 'common' })
      case 'explore':
        return t(($) => $['staffos.invocations.sources.explore'], { ns: 'common' })
      case 'debug':
        return t(($) => $['staffos.invocations.sources.debug'], { ns: 'common' })
      case 'trigger':
        return t(($) => $['staffos.invocations.sources.trigger'], { ns: 'common' })
      case 'managed':
        return t(($) => $['staffos.invocations.sources.managed'], { ns: 'common' })
      case 'other':
        return t(($) => $['staffos.invocations.sources.other'], { ns: 'common' })
      default:
        return t(($) => $['staffos.invocations.filters.allSources'], { ns: 'common' })
    }
  }

  const statusLabel = (status: StatusChoice) => {
    switch (status) {
      case 'succeeded':
        return t(($) => $['staffos.invocations.statuses.succeeded'], { ns: 'common' })
      case 'failed':
        return t(($) => $['staffos.invocations.statuses.failed'], { ns: 'common' })
      case 'stopped':
        return t(($) => $['staffos.invocations.statuses.stopped'], { ns: 'common' })
      case 'running':
        return t(($) => $['staffos.invocations.statuses.running'], { ns: 'common' })
      default:
        return t(($) => $['staffos.invocations.filters.allStatuses'], { ns: 'common' })
    }
  }

  return { sourceLabel, statusLabel }
}

const formatElapsed = (seconds: number | null): string => {
  if (seconds === null) return '-'
  // Below the point where two decimals would round up to "60.00 s".
  if (seconds < 59.995) return `${seconds.toFixed(2)} s`
  // Rounded to whole seconds before splitting, so 119.6 s reads "2 min 0 s" and never "1 min 60 s".
  const whole = Math.round(seconds)
  return `${Math.floor(whole / 60)} min ${whole % 60} s`
}

function Operator({ invocation }: { invocation: Invocation }) {
  const { t } = useTranslation(['app', 'common'])
  const { kind, id, name, detail } = invocation.operator
  let primary = name
  let secondary = ''
  switch (kind) {
    case 'account':
      secondary = detail !== name ? detail : ''
      break
    case 'portal_user':
      secondary = t(($) => $['staffos.invocations.operator.portal'], { ns: 'common', id })
      break
    case 'end_user':
      primary = t(($) => $['staffos.invocations.operator.endUser'], { ns: 'common' })
      secondary = detail
      break
    case 'managed_session':
      primary = name || t(($) => $['staffos.invocations.operator.managed'], { ns: 'common' })
      break
  }

  if (!primary)
    return (
      <span className="text-text-quaternary">
        {t(($) => $['staffos.invocations.operator.unknown'], { ns: 'common' })}
      </span>
    )
  return (
    <div className="flex min-w-0 flex-col">
      <span className="truncate system-sm-medium text-text-primary" title={primary}>
        {primary}
      </span>
      {secondary && (
        <span className="truncate system-xs-regular text-text-quaternary" title={secondary}>
          {secondary}
        </span>
      )}
    </div>
  )
}

/**
 * The local Agent trace of a chat turn or workflow run (`web/staffos/agent-trace`). Asked for only
 * once clicked; a run that had no Agent in it says so in the viewer. Managed turns are traced by
 * the agent backend itself and have none here.
 */
function InvocationTrace({ invocation }: { invocation: Invocation }) {
  const appId = invocation.app.id
  if (!appId || invocation.kind === 'managed_turn') return null
  return (
    <AgentTraceButton
      source={{
        kind: invocation.kind === 'workflow_run' ? 'workflow' : 'message',
        appId,
        sourceId: invocation.id,
      }}
    />
  )
}

function AppName({ invocation }: { invocation: Invocation }) {
  const { t } = useTranslation(['app', 'common'])
  const { id, name } = invocation.app
  const label = name || '-'
  // Upstream's own log page has the run's inputs, outputs and trace; a managed turn has none there.
  if (!id || invocation.kind === 'managed_turn')
    return (
      <span className="block truncate system-sm-medium text-text-primary" title={label}>
        {label}
      </span>
    )
  return (
    <Link
      href={`/app/${id}/logs`}
      className="block truncate system-sm-medium text-text-primary hover:text-text-accent"
      title={t(($) => $['staffos.invocations.openLogs'], { ns: 'common', name: label })}
    >
      {label}
    </Link>
  )
}

function Filters({
  value,
  onSearch,
  onExport,
  exporting,
}: {
  value: InvocationFilters
  onSearch: (filters: InvocationFilters) => void
  onExport: () => void
  exporting: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const { sourceLabel, statusLabel } = useInvocationLabels()
  const [draft, setDraft] = useState(value)
  const change = (patch: Partial<InvocationFilters>) =>
    setDraft((current) => ({ ...current, ...patch }))

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        className="w-64"
        aria-label={t(($) => $['staffos.invocations.filters.keyword'], { ns: 'common' })}
        placeholder={t(($) => $['staffos.invocations.filters.keyword'], { ns: 'common' })}
        value={draft.keyword}
        onChange={(event) => change({ keyword: event.target.value })}
        onKeyDown={(event) => event.key === 'Enter' && onSearch(draft)}
      />
      <Select<SourceChoice>
        value={draft.source || ALL}
        onValueChange={(next) => change({ source: !next || next === ALL ? '' : next })}
        itemToStringLabel={sourceLabel}
        itemToStringValue={(choice) => choice}
      >
        <SelectTrigger
          className="w-32"
          aria-label={t(($) => $['staffos.invocations.columns.source'], { ns: 'common' })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectPortal>
          <SelectPositioner>
            <SelectPopup>
              <SelectList>
                {[ALL, ...INVOCATION_SOURCES].map((choice) => (
                  <SelectItem key={choice} value={choice}>
                    <SelectItemText>{sourceLabel(choice as SourceChoice)}</SelectItemText>
                    <SelectItemIndicator />
                  </SelectItem>
                ))}
              </SelectList>
            </SelectPopup>
          </SelectPositioner>
        </SelectPortal>
      </Select>
      <Select<StatusChoice>
        value={draft.status || ALL}
        onValueChange={(next) => change({ status: !next || next === ALL ? '' : next })}
        itemToStringLabel={statusLabel}
        itemToStringValue={(choice) => choice}
      >
        <SelectTrigger
          className="w-32"
          aria-label={t(($) => $['staffos.invocations.columns.status'], { ns: 'common' })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectPortal>
          <SelectPositioner>
            <SelectPopup>
              <SelectList>
                {[ALL, ...INVOCATION_STATUSES].map((choice) => (
                  <SelectItem key={choice} value={choice}>
                    <SelectItemText>{statusLabel(choice as StatusChoice)}</SelectItemText>
                    <SelectItemIndicator />
                  </SelectItem>
                ))}
              </SelectList>
            </SelectPopup>
          </SelectPositioner>
        </SelectPortal>
      </Select>
      <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
        {t(($) => $['staffos.invocations.filters.since'], { ns: 'common' })}
        <Input
          type="date"
          className="w-40"
          value={draft.since}
          onChange={(event) => change({ since: event.target.value })}
        />
      </label>
      <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
        {t(($) => $['staffos.invocations.filters.until'], { ns: 'common' })}
        <Input
          type="date"
          className="w-40"
          value={draft.until}
          onChange={(event) => change({ until: event.target.value })}
        />
      </label>
      <Button size="small" variant="primary" onClick={() => onSearch(draft)}>
        {t(($) => $['staffos.invocations.filters.search'], { ns: 'common' })}
      </Button>
      <Button
        size="small"
        onClick={() => {
          setDraft(EMPTY_FILTERS)
          onSearch(EMPTY_FILTERS)
        }}
      >
        {t(($) => $['staffos.invocations.filters.reset'], { ns: 'common' })}
      </Button>
      <Button size="small" className="ms-auto" disabled={exporting} onClick={onExport}>
        {t(($) => $['staffos.invocations.export'], { ns: 'common' })}
      </Button>
    </div>
  )
}

function InvocationTable({ filters }: { filters: InvocationFilters }) {
  const { t } = useTranslation(['app', 'common'])
  const { sourceLabel, statusLabel } = useInvocationLabels()
  const [page, setPage] = useState(1)
  const runs = useQuery(invocationsQueryOptions(filters, page))
  const rows = runs.data?.data ?? []
  const pages = runs.data ? Math.max(1, Math.ceil(runs.data.total / runs.data.limit)) : 1
  const traces = enterpriseModeEnabled()

  if (isInvocationLogDisabled(runs.error))
    return (
      <p role="status" className="py-6 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.invocations.disabled'], { ns: 'common' })}
      </p>
    )
  if (isInvocationLogForbidden(runs.error))
    return (
      <p className="py-6 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.invocations.managersOnly'], { ns: 'common' })}
      </p>
    )

  return (
    <div className="flex flex-col gap-4">
      <div className="overflow-x-auto rounded-xl border border-divider-subtle bg-components-panel-bg">
        {runs.isPending ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $.loading, { ns: 'common' })}
          </p>
        ) : runs.isError ? (
          <div role="alert" className="flex items-center gap-3 p-4 system-sm-regular">
            {t(($) => $['staffos.invocations.loadFailed'], { ns: 'common' })}
            <Button size="small" onClick={() => void runs.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.invocations.empty'], { ns: 'common' })}
          </p>
        ) : (
          <table className="w-full min-w-240 system-sm-regular" aria-busy={runs.isFetching}>
            <thead>
              <tr className="border-b border-divider-subtle text-start system-xs-medium-uppercase text-text-tertiary">
                <th className="w-44 px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.time'], { ns: 'common' })}
                </th>
                <th className="w-48 px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.app'], { ns: 'common' })}
                </th>
                <th className="w-24 px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.source'], { ns: 'common' })}
                </th>
                <th className="w-48 px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.operator'], { ns: 'common' })}
                </th>
                <th className="w-20 px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.status'], { ns: 'common' })}
                </th>
                <th className="w-28 px-4 py-2 text-end font-medium">
                  {t(($) => $['staffos.invocations.columns.elapsed'], { ns: 'common' })}
                </th>
                <th className="w-24 px-4 py-2 text-end font-medium">
                  {t(($) => $['staffos.invocations.columns.tokens'], { ns: 'common' })}
                </th>
                <th className="px-4 py-2 font-medium">
                  {t(($) => $['staffos.invocations.columns.error'], { ns: 'common' })}
                </th>
                {traces && (
                  <th className="w-20 px-4 py-2 font-medium">
                    {t(($) => $['staffos.invocations.columns.trace'], { ns: 'common' })}
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((invocation) => (
                <tr key={invocation.id} className="border-b border-divider-subtle last:border-b-0">
                  <td className="px-4 py-2.5 system-xs-regular text-text-tertiary">
                    {new Date(invocation.created_at).toLocaleString()}
                  </td>
                  <td className="max-w-48 px-4 py-2.5">
                    <AppName invocation={invocation} />
                  </td>
                  <td className="px-4 py-2.5 system-xs-regular text-text-secondary">
                    {sourceLabel(invocation.source)}
                  </td>
                  <td className="max-w-48 px-4 py-2.5">
                    <Operator invocation={invocation} />
                  </td>
                  <td className={`px-4 py-2.5 system-xs-medium ${STATUS_CLASS[invocation.status]}`}>
                    {statusLabel(invocation.status)}
                  </td>
                  <td className="px-4 py-2.5 text-end system-xs-regular text-text-secondary tabular-nums">
                    {formatElapsed(invocation.elapsed)}
                  </td>
                  <td className="px-4 py-2.5 text-end system-xs-regular text-text-secondary tabular-nums">
                    {invocation.tokens === null ? '-' : invocation.tokens.toLocaleString()}
                  </td>
                  <td className="max-w-0 px-4 py-2.5">
                    <div
                      className="truncate system-xs-regular text-text-destructive"
                      title={invocation.error}
                    >
                      {invocation.error}
                    </div>
                  </td>
                  {traces && (
                    <td className="px-2 py-1.5">
                      <InvocationTrace invocation={invocation} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {runs.data && runs.data.total > 0 && (
        <div className="flex items-center justify-end gap-2 system-xs-regular text-text-tertiary">
          <span className="me-auto">
            {t(($) => $['staffos.invocations.total'], { ns: 'common', count: runs.data.total })}
            {!filters.since && !filters.until && (
              <>
                {' · '}
                {t(($) => $['staffos.invocations.defaultWindow'], {
                  ns: 'common',
                  days: runs.data.default_days,
                })}
              </>
            )}
          </span>
          <Button size="small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            {t(($) => $['staffos.invocations.prev'], { ns: 'common' })}
          </Button>
          <span>
            {page} / {pages}
          </span>
          <Button size="small" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            {t(($) => $['staffos.invocations.next'], { ns: 'common' })}
          </Button>
        </div>
      )}
    </div>
  )
}

export default function InvocationLog() {
  const { t } = useTranslation(['app', 'common'])
  const isManager = useAtomValue(isCurrentWorkspaceManagerAtom)
  const loading = useAtomValue(currentWorkspaceLoadingAtom)
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  // Bumped on every search, so the table starts again from page one even when the filters
  // searched for are the ones already applied.
  const [searches, setSearches] = useState(0)
  const [exporting, setExporting] = useState(false)
  const layout = useAdminPageLayout()
  const Main = layout.Main

  const exportRuns = () => {
    setExporting(true)
    downloadInvocations(filters)
      .catch(() => toast.error(t(($) => $['staffos.invocations.exportFailed'], { ns: 'common' })))
      .finally(() => setExporting(false))
  }

  return (
    <div className={layout.root}>
      {!layout.embedded && (
        <header className="flex shrink-0 flex-col gap-1 px-12 pt-8 pb-2">
          <h1 className="system-xl-semibold text-text-primary">
            {t(($) => $['staffos.mainNav.invocations'], { ns: 'common' })}
          </h1>
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.invocations.description'], { ns: 'common' })}
          </p>
        </header>
      )}
      {loading ? null : !isManager ? (
        <p className={cn('py-6 system-sm-regular text-text-tertiary', layout.inset)}>
          {t(($) => $['staffos.invocations.managersOnly'], { ns: 'common' })}
        </p>
      ) : (
        <Main className={cn('flex flex-col gap-4 pt-4 pb-10', layout.scroll, layout.inset)}>
          <Filters
            value={filters}
            exporting={exporting}
            onExport={exportRuns}
            onSearch={(next) => {
              setFilters(next)
              setSearches((count) => count + 1)
            }}
          />
          <InvocationTable key={searches} filters={filters} />
        </Main>
      )}
    </div>
  )
}
