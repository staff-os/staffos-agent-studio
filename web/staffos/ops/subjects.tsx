'use client'

import type { SubjectRow, SubjectStatus } from './api'
import { cn } from '@langgenius/dify-ui/cn'
import { Input } from '@langgenius/dify-ui/input'
import {
  Pagination,
  PaginationContent,
  PaginationNavigation,
  PaginationNext,
  PaginationPageJump,
  PaginationPageList,
  PaginationPageSize,
  PaginationPrevious,
} from '@langgenius/dify-ui/pagination'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import Link from '@/next/link'
import { subjectHref } from './api'
import { Sparkline } from './charts'
import { useOpsLabels } from './labels'
import { Panel } from './panels'

/**
 * [staffos] Rankings and the table of every app and agent.
 *
 * Both are views of the one `/ops/subjects` response -- the whole workspace, sorted, filtered and
 * paged here -- so switching a ranking, a filter or a page costs no request.
 *
 * The table opens on what ran or is alerting. Idle rows stay one click away rather than gone:
 * finding what nobody uses is a question the page should answer too.
 */

type RankBy = 'runs' | 'failed' | 'tokens' | 'p95'
type TypeFilter = 'all' | 'agent' | 'workflow' | 'chat'
type StatusFilter = 'active' | 'attention' | 'idle' | 'all'
type SortKey = 'attention' | 'runs' | 'success_rate' | 'p95' | 'tokens'

const PAGE_SIZES = [20, 50, 100] as const
type PageSize = (typeof PAGE_SIZES)[number]

const ATTENTION: Record<SubjectStatus, number> = {
  critical: 0,
  warning: 1,
  info: 2,
  ok: 3,
  idle: 4,
}

const DOT: Record<SubjectStatus, 'error' | 'warning' | 'normal' | 'success' | 'disabled'> = {
  critical: 'error',
  warning: 'warning',
  info: 'normal',
  ok: 'success',
  idle: 'disabled',
}

const rankValue = (row: SubjectRow, by: RankBy) =>
  by === 'p95'
    ? (row.p95 ?? 0)
    : by === 'tokens'
      ? row.tokens
      : by === 'failed'
        ? row.failed
        : row.runs

const matchesType = (row: SubjectRow, filter: TypeFilter) => {
  if (filter === 'all') return true
  if (filter === 'agent') return row.type === 'agent'
  if (filter === 'workflow') return row.mode === 'workflow'
  return row.type === 'app' && row.mode !== 'workflow'
}

const matchesStatus = (row: SubjectRow, filter: StatusFilter) => {
  if (filter === 'all') return true
  if (filter === 'idle') return row.status === 'idle'
  if (filter === 'active') return row.status !== 'idle'
  return ATTENTION[row.status] <= ATTENTION.info
}

export function Rankings({ rows }: { rows?: SubjectRow[] }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const [by, setBy] = useState<RankBy>('runs')
  const top = useMemo(
    () =>
      (rows ?? [])
        .filter((row) => rankValue(row, by) > 0)
        .sort((a, b) => rankValue(b, by) - rankValue(a, by))
        .slice(0, 8),
    [rows, by],
  )
  const max = top.length ? rankValue(top[0]!, by) : 1
  const format = (row: SubjectRow) =>
    by === 'p95'
      ? labels.seconds(row.p95)
      : by === 'tokens'
        ? labels.compact(row.tokens)
        : labels.number(rankValue(row, by))

  return (
    <Panel
      title={t(($) => $['staffos.ops.rank.title'], { ns: 'common' })}
      extra={
        <SegmentedControl<RankBy> value={by} onValueChange={setBy}>
          <SegmentedControlItem<RankBy> value="runs">
            {t(($) => $['staffos.ops.rank.runs'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<RankBy> value="failed">
            {t(($) => $['staffos.ops.rank.failed'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<RankBy> value="tokens">
            {t(($) => $['staffos.ops.rank.tokens'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<RankBy> value="p95">
            {t(($) => $['staffos.ops.rank.p95'], { ns: 'common' })}
          </SegmentedControlItem>
        </SegmentedControl>
      }
    >
      {rows && top.length === 0 ? (
        <p className="py-4 system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.ops.rank.empty'], { ns: 'common' })}
        </p>
      ) : null}
      <ol className="flex flex-col gap-2">
        {top.map((row, index) => (
          <li
            key={`${row.type}-${row.id}`}
            className="grid grid-cols-[1rem_minmax(0,9rem)_1fr_4rem] items-center gap-2 system-xs-regular"
          >
            <span className="text-text-quaternary tabular-nums">{index + 1}</span>
            <Link
              href={subjectHref(row)}
              className="truncate text-text-secondary hover:text-text-accent"
            >
              {row.name}
            </Link>
            <span className="h-1.5 overflow-hidden rounded-full bg-divider-subtle">
              <span
                className={cn(
                  'block h-1.5 rounded-full',
                  by === 'failed' ? 'bg-text-destructive' : 'bg-text-accent',
                )}
                style={{ width: `${(rankValue(row, by) / max) * 100}%` }}
              />
            </span>
            <span className="text-end text-text-secondary tabular-nums">{format(row)}</span>
          </li>
        ))}
      </ol>
    </Panel>
  )
}

export function SubjectsTable({ rows, idleOmitted }: { rows?: SubjectRow[]; idleOmitted: number }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const [type, setTypeState] = useState<TypeFilter>('all')
  const [status, setStatusState] = useState<StatusFilter>('active')
  const [search, setSearchState] = useState('')
  const [sort, setSortState] = useState<SortKey>('attention')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSizeState] = useState<PageSize>(PAGE_SIZES[0])

  // Any change to what is listed starts again from the first page.
  const fromFirstPage =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value)
      setPage(1)
    }
  const setType = fromFirstPage(setTypeState)
  const setStatus = fromFirstPage(setStatusState)
  const setSearch = fromFirstPage(setSearchState)
  const setSort = fromFirstPage(setSortState)
  const setPageSize = fromFirstPage(setPageSizeState)

  const { visible, idleHidden } = useMemo(() => {
    const needle = search.trim().toLowerCase()
    const matching = (rows ?? [])
      .filter((row) => matchesType(row, type))
      .filter((row) => !needle || row.name.toLowerCase().includes(needle))
    return {
      visible: matching
        .filter((row) => matchesStatus(row, status))
        .sort((a, b) => {
          if (sort === 'attention')
            return ATTENTION[a.status] - ATTENTION[b.status] || b.runs - a.runs
          if (sort === 'success_rate') return (a.success_rate ?? 2) - (b.success_rate ?? 2)
          if (sort === 'p95') return (b.p95 ?? -1) - (a.p95 ?? -1)
          return (b[sort] ?? 0) - (a[sort] ?? 0)
        }),
      idleHidden: status === 'active' ? matching.filter((row) => row.status === 'idle').length : 0,
    }
  }, [rows, type, status, search, sort])

  const totalPages = Math.max(Math.ceil(visible.length / pageSize), 1)
  // Rows can shrink under the current page on a refetch; show the last page that exists.
  const currentPage = Math.min(page, totalPages)
  const pageRows = visible.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  const header = (key: SortKey | null, label: string, align: 'left' | 'right' = 'left') => (
    <th
      className={cn(
        'px-3 py-2 system-xs-medium whitespace-nowrap text-text-tertiary',
        align === 'right' ? 'text-end' : 'text-start',
      )}
    >
      {key ? (
        <button
          type="button"
          className={cn('hover:text-text-secondary', sort === key && 'text-text-primary')}
          onClick={() => setSort(key)}
        >
          {label}
          {sort === key ? ' ↓' : ''}
        </button>
      ) : (
        label
      )}
    </th>
  )

  return (
    <Panel
      title={t(($) => $['staffos.ops.subjects.title'], { ns: 'common' })}
      hint={
        rows
          ? t(($) => $['staffos.ops.subjects.count'], { ns: 'common', count: visible.length })
          : undefined
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        <SegmentedControl<TypeFilter> value={type} onValueChange={setType}>
          <SegmentedControlItem<TypeFilter> value="all">
            {t(($) => $['staffos.ops.subjects.type.all'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<TypeFilter> value="agent">
            {t(($) => $['staffos.ops.subjects.type.agent'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<TypeFilter> value="workflow">
            {t(($) => $['staffos.ops.subjects.type.workflow'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<TypeFilter> value="chat">
            {t(($) => $['staffos.ops.subjects.type.chat'], { ns: 'common' })}
          </SegmentedControlItem>
        </SegmentedControl>
        <SegmentedControl<StatusFilter> value={status} onValueChange={setStatus}>
          <SegmentedControlItem<StatusFilter> value="active">
            {t(($) => $['staffos.ops.subjects.filter.active'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<StatusFilter> value="attention">
            {t(($) => $['staffos.ops.subjects.filter.attention'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<StatusFilter> value="idle">
            {t(($) => $['staffos.ops.subjects.filter.idle'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<StatusFilter> value="all">
            {t(($) => $['staffos.ops.subjects.filter.all'], { ns: 'common' })}
          </SegmentedControlItem>
        </SegmentedControl>
        <Input
          className="ms-auto w-56"
          value={search}
          placeholder={t(($) => $['staffos.ops.subjects.search'], { ns: 'common' })}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[56rem] border-collapse">
          <thead className="border-b border-divider-subtle">
            <tr>
              {header(
                null,
                t(($) => $['staffos.ops.subjects.column.name'], { ns: 'common' }),
              )}
              {header(
                'attention',
                t(($) => $['staffos.ops.subjects.column.status'], { ns: 'common' }),
              )}
              {header(
                'runs',
                t(($) => $['staffos.ops.subjects.column.runs'], { ns: 'common' }),
                'right',
              )}
              {header(
                'success_rate',
                t(($) => $['staffos.ops.subjects.column.successRate'], { ns: 'common' }),
                'right',
              )}
              {header(
                'p95',
                t(($) => $['staffos.ops.subjects.column.p95'], { ns: 'common' }),
                'right',
              )}
              {header(
                'tokens',
                t(($) => $['staffos.ops.subjects.column.tokens'], { ns: 'common' }),
                'right',
              )}
              {header(
                null,
                t(($) => $['staffos.ops.subjects.column.lastRun'], { ns: 'common' }),
              )}
              {header(
                null,
                t(($) => $['staffos.ops.subjects.column.series'], { ns: 'common' }),
              )}
            </tr>
          </thead>
          <tbody>
            {pageRows.map((row) => (
              <tr
                key={`${row.type}-${row.id}`}
                className="border-t border-divider-subtle first:border-t-0"
              >
                <td className="max-w-64 px-3 py-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <Link
                      href={subjectHref(row)}
                      className="truncate system-sm-medium text-text-primary hover:text-text-accent"
                    >
                      {row.name}
                    </Link>
                    <span className="shrink-0 rounded-md bg-background-section px-1.5 py-0.5 system-2xs-medium text-text-tertiary">
                      {labels.modeLabel(row.mode)}
                    </span>
                  </div>
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  <span
                    className={cn(
                      'inline-flex items-center gap-1.5 system-xs-regular',
                      row.status === 'critical'
                        ? 'text-text-destructive'
                        : row.status === 'warning'
                          ? 'text-text-warning'
                          : 'text-text-secondary',
                    )}
                  >
                    <StatusDot status={DOT[row.status]} size="small" />
                    {labels.statusLabel(row.status)}
                  </span>
                </td>
                <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                  {labels.number(row.runs)}
                </td>
                <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                  {labels.percent(row.success_rate)}
                </td>
                <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                  {labels.seconds(row.p95)}
                </td>
                <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                  {labels.compact(row.tokens)}
                </td>
                <td className="px-3 py-2 system-xs-regular whitespace-nowrap text-text-tertiary tabular-nums">
                  {row.last_run_hour ? labels.clock(row.last_run_hour, true) : '—'}
                </td>
                <td className="px-3 py-1">
                  <Sparkline
                    values={row.series}
                    tone={row.status === 'critical' ? 'destructive' : 'accent'}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows && visible.length === 0 ? (
          <p className="py-6 text-center system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.ops.subjects.empty'], { ns: 'common' })}
          </p>
        ) : null}
      </div>
      {visible.length > PAGE_SIZES[0] ? (
        <Pagination
            page={currentPage}
            totalPages={totalPages}
            onPageChange={setPage}
            labels={{
              previous: t(($) => $['pagination.previous'], { ns: 'common' }),
              next: t(($) => $['pagination.next'], { ns: 'common' }),
              editPageNumber: (current, pageCount) =>
                t(($) => $['pagination.editPageNumber'], {
                  ns: 'common',
                  page: current,
                  totalPages: pageCount,
                }),
              pageNumberInput: t(($) => $['pagination.pageNumber'], { ns: 'common' }),
            }}
        >
          <PaginationContent>
            <PaginationNavigation>
              <PaginationPrevious />
              <PaginationPageJump />
              <PaginationNext />
            </PaginationNavigation>
            <PaginationPageList />
            <PaginationPageSize
              value={pageSize}
              options={PAGE_SIZES}
              onValueChange={(size) => {
                setPageSize(size)
                setPage(1)
              }}
            />
          </PaginationContent>
        </Pagination>
      ) : null}
      {idleHidden > 0 ? (
        <button
          type="button"
          className="self-start system-xs-regular text-text-tertiary hover:text-text-accent"
          onClick={() => setStatus('idle')}
        >
          {t(($) => $['staffos.ops.subjects.idleMore'], { ns: 'common', count: idleHidden })}
        </button>
      ) : null}
      {status !== 'active' && status !== 'attention' && idleOmitted > 0 ? (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.ops.subjects.idleOmitted'], { ns: 'common', count: idleOmitted })}
        </p>
      ) : null}
    </Panel>
  )
}
