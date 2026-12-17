'use client'

import type { AuditEntry, AuditEvent, AuditFilters, AuditOutcome } from './api'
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
import { useAdminPageLayout } from '../admin-settings/embed'
import {
  AUDIT_EVENTS,
  auditLogsQueryOptions,
  downloadAuditLog,
  EMPTY_FILTERS,
  isAuditLogDisabled,
  isAuditLogForbidden,
} from './api'

/**
 * [staffos] The audit log: every change made in the console, every sign-in and sign-out, every
 * web app visit turned away (`api/staffos/audit/`).
 *
 * Read-only, like the server: there is nothing here to edit or delete, and the only thing that
 * removes a row is the retention purge. Filters apply on "search" rather than on every keystroke,
 * and the export downloads exactly what the filters select.
 *
 * Workspace administrators only, as on the server.
 */

const ALL = 'all'
type EventChoice = AuditEvent | typeof ALL
type OutcomeChoice = AuditOutcome | typeof ALL

function useAuditLabels() {
  const { t } = useTranslation(['app', 'common'])

  const eventLabel = (event: EventChoice) => {
    switch (event) {
      case 'console.request':
        return t(($) => $['staffos.audit.events.request'], { ns: 'common' })
      case 'auth.signin':
        return t(($) => $['staffos.audit.events.signin'], { ns: 'common' })
      case 'auth.signin_failed':
        return t(($) => $['staffos.audit.events.signinFailed'], { ns: 'common' })
      case 'auth.signout':
        return t(($) => $['staffos.audit.events.signout'], { ns: 'common' })
      case 'webapp.denied':
        return t(($) => $['staffos.audit.events.webappDenied'], { ns: 'common' })
      default:
        return t(($) => $['staffos.audit.filters.allEvents'], { ns: 'common' })
    }
  }

  const outcomeLabel = (outcome: OutcomeChoice) => {
    switch (outcome) {
      case 'success':
        return t(($) => $['staffos.audit.outcome.success'], { ns: 'common' })
      case 'failure':
        return t(($) => $['staffos.audit.outcome.failure'], { ns: 'common' })
      default:
        return t(($) => $['staffos.audit.filters.allOutcomes'], { ns: 'common' })
    }
  }

  return { eventLabel, outcomeLabel }
}

/** The email a failed sign-in tried, which is all such a row knows about who it was. */
const attemptedEmail = (entry: AuditEntry): string => {
  try {
    const detail = JSON.parse(entry.detail) as { email?: unknown }
    return typeof detail.email === 'string' ? detail.email : ''
  } catch {
    return ''
  }
}

function Actor({ entry }: { entry: AuditEntry }) {
  const { t } = useTranslation(['app', 'common'])
  const { name, email, portal_user_id: portalId, portal_user_name: portalName } = entry.actor
  const primary = name || portalName || email || attemptedEmail(entry)
  const secondary = [name ? email : '', portalId ? `${portalName || ''} ${portalId}`.trim() : '']
    .filter((part) => part && part !== primary)
    .join(' · ')

  if (!primary)
    return (
      <span className="text-text-quaternary">
        {t(($) => $['staffos.audit.unknownActor'], { ns: 'common' })}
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

function Filters({
  value,
  onSearch,
  onExport,
  exporting,
}: {
  value: AuditFilters
  onSearch: (filters: AuditFilters) => void
  onExport: () => void
  exporting: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const { eventLabel, outcomeLabel } = useAuditLabels()
  const [draft, setDraft] = useState(value)
  const change = (patch: Partial<AuditFilters>) => setDraft((current) => ({ ...current, ...patch }))

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        className="w-64"
        aria-label={t(($) => $['staffos.audit.filters.keyword'], { ns: 'common' })}
        placeholder={t(($) => $['staffos.audit.filters.keyword'], { ns: 'common' })}
        value={draft.keyword}
        onChange={(event) => change({ keyword: event.target.value })}
        onKeyDown={(event) => event.key === 'Enter' && onSearch(draft)}
      />
      <Select<EventChoice>
        value={draft.event || ALL}
        onValueChange={(next) => change({ event: !next || next === ALL ? '' : next })}
        itemToStringLabel={eventLabel}
        itemToStringValue={(choice) => choice}
      >
        <SelectTrigger
          className="w-40"
          aria-label={t(($) => $['staffos.audit.columns.event'], { ns: 'common' })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectPortal>
          <SelectPositioner>
            <SelectPopup>
              <SelectList>
                {[ALL, ...AUDIT_EVENTS].map((choice) => (
                  <SelectItem key={choice} value={choice}>
                    <SelectItemText>{eventLabel(choice as EventChoice)}</SelectItemText>
                    <SelectItemIndicator />
                  </SelectItem>
                ))}
              </SelectList>
            </SelectPopup>
          </SelectPositioner>
        </SelectPortal>
      </Select>
      <Select<OutcomeChoice>
        value={draft.outcome || ALL}
        onValueChange={(next) => change({ outcome: !next || next === ALL ? '' : next })}
        itemToStringLabel={outcomeLabel}
        itemToStringValue={(choice) => choice}
      >
        <SelectTrigger
          className="w-32"
          aria-label={t(($) => $['staffos.audit.columns.result'], { ns: 'common' })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectPortal>
          <SelectPositioner>
            <SelectPopup>
              <SelectList>
                {([ALL, 'success', 'failure'] as const).map((choice) => (
                  <SelectItem key={choice} value={choice}>
                    <SelectItemText>{outcomeLabel(choice)}</SelectItemText>
                    <SelectItemIndicator />
                  </SelectItem>
                ))}
              </SelectList>
            </SelectPopup>
          </SelectPositioner>
        </SelectPortal>
      </Select>
      <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
        {t(($) => $['staffos.audit.filters.since'], { ns: 'common' })}
        <Input
          type="date"
          className="w-40"
          value={draft.since}
          onChange={(event) => change({ since: event.target.value })}
        />
      </label>
      <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
        {t(($) => $['staffos.audit.filters.until'], { ns: 'common' })}
        <Input
          type="date"
          className="w-40"
          value={draft.until}
          onChange={(event) => change({ until: event.target.value })}
        />
      </label>
      <Button size="small" variant="primary" onClick={() => onSearch(draft)}>
        {t(($) => $['staffos.audit.filters.search'], { ns: 'common' })}
      </Button>
      <Button
        size="small"
        onClick={() => {
          setDraft(EMPTY_FILTERS)
          onSearch(EMPTY_FILTERS)
        }}
      >
        {t(($) => $['staffos.audit.filters.reset'], { ns: 'common' })}
      </Button>
      <Button size="small" className="ms-auto" disabled={exporting} onClick={onExport}>
        {t(($) => $['staffos.audit.export'], { ns: 'common' })}
      </Button>
    </div>
  )
}

function AuditTable({ filters }: { filters: AuditFilters }) {
  const { t } = useTranslation(['app', 'common'])
  const { eventLabel } = useAuditLabels()
  const [page, setPage] = useState(1)
  const logs = useQuery(auditLogsQueryOptions(filters, page))
  const rows = logs.data?.data ?? []
  const pages = logs.data ? Math.max(1, Math.ceil(logs.data.total / logs.data.limit)) : 1

  if (isAuditLogDisabled(logs.error))
    return (
      <p role="status" className="py-6 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.audit.disabled'], { ns: 'common' })}
      </p>
    )
  if (isAuditLogForbidden(logs.error))
    return (
      <p className="py-6 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.audit.managersOnly'], { ns: 'common' })}
      </p>
    )

  return (
    <div className="flex flex-col gap-4">
      <div className="overflow-x-auto rounded-xl border border-divider-subtle bg-components-panel-bg">
        {logs.isPending ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $.loading, { ns: 'common' })}
          </p>
        ) : logs.isError ? (
          <div role="alert" className="flex items-center gap-3 p-4 system-sm-regular">
            {t(($) => $['staffos.audit.loadFailed'], { ns: 'common' })}
            <Button size="small" onClick={() => void logs.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.audit.empty'], { ns: 'common' })}
          </p>
        ) : (
          <table className="w-full min-w-240 system-sm-regular" aria-busy={logs.isFetching}>
            <thead>
              <tr className="border-b border-divider-subtle text-start system-xs-medium-uppercase text-text-tertiary">
                <th className="w-44 px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.time'], { ns: 'common' })}
                </th>
                <th className="w-56 px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.actor'], { ns: 'common' })}
                </th>
                <th className="w-32 px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.event'], { ns: 'common' })}
                </th>
                <th className="px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.action'], { ns: 'common' })}
                </th>
                <th className="w-20 px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.result'], { ns: 'common' })}
                </th>
                <th className="w-36 px-4 py-2 font-medium">
                  {t(($) => $['staffos.audit.columns.ip'], { ns: 'common' })}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((entry) => (
                <tr key={entry.id} className="border-b border-divider-subtle last:border-b-0">
                  <td className="px-4 py-2.5 system-xs-regular text-text-tertiary">
                    {new Date(entry.created_at).toLocaleString()}
                  </td>
                  <td className="max-w-56 px-4 py-2.5">
                    <Actor entry={entry} />
                  </td>
                  <td className="px-4 py-2.5 system-xs-regular text-text-secondary">
                    {eventLabel(entry.event)}
                  </td>
                  <td className="max-w-0 px-4 py-2.5">
                    <div
                      className="truncate font-mono system-xs-regular text-text-secondary"
                      title={entry.route || entry.path}
                    >
                      {entry.method} {entry.path}
                    </div>
                  </td>
                  <td
                    className={
                      entry.status_code >= 400
                        ? 'px-4 py-2.5 system-xs-medium text-text-destructive'
                        : 'px-4 py-2.5 system-xs-medium text-text-success'
                    }
                  >
                    {entry.status_code}
                  </td>
                  <td className="px-4 py-2.5 system-xs-regular text-text-tertiary">
                    {entry.ip_address || '-'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {logs.data && logs.data.total > 0 && (
        <div className="flex items-center justify-end gap-2 system-xs-regular text-text-tertiary">
          <span className="me-auto">
            {t(($) => $['staffos.audit.total'], { ns: 'common', count: logs.data.total })}
            {' · '}
            {logs.data.retention_days > 0
              ? t(($) => $['staffos.audit.retention'], {
                  ns: 'common',
                  days: logs.data.retention_days,
                })
              : t(($) => $['staffos.audit.retentionForever'], { ns: 'common' })}
          </span>
          <Button size="small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            {t(($) => $['staffos.audit.prev'], { ns: 'common' })}
          </Button>
          <span>
            {page} / {pages}
          </span>
          <Button size="small" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            {t(($) => $['staffos.audit.next'], { ns: 'common' })}
          </Button>
        </div>
      )}
    </div>
  )
}

export default function AuditLog() {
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

  const exportLog = () => {
    setExporting(true)
    downloadAuditLog(filters)
      .catch(() => toast.error(t(($) => $['staffos.audit.exportFailed'], { ns: 'common' })))
      .finally(() => setExporting(false))
  }

  return (
    <div className={layout.root}>
      {!layout.embedded && (
        <header className="flex shrink-0 flex-col gap-1 px-12 pt-8 pb-2">
          <h1 className="system-xl-semibold text-text-primary">
            {t(($) => $['staffos.mainNav.auditLog'], { ns: 'common' })}
          </h1>
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.audit.description'], { ns: 'common' })}
          </p>
        </header>
      )}
      {loading ? null : !isManager ? (
        <p className={cn('py-6 system-sm-regular text-text-tertiary', layout.inset)}>
          {t(($) => $['staffos.audit.managersOnly'], { ns: 'common' })}
        </p>
      ) : (
        <Main className={cn('flex flex-col gap-4 pt-4 pb-10', layout.scroll, layout.inset)}>
          <Filters
            value={filters}
            exporting={exporting}
            onExport={exportLog}
            onSearch={(next) => {
              setFilters(next)
              setSearches((count) => count + 1)
            }}
          />
          <AuditTable key={searches} filters={filters} />
        </Main>
      )}
    </div>
  )
}
