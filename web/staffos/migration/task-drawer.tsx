'use client'

import type { MigrationTaskDetail, TaskLogLine } from './api'
import { Button } from '@langgenius/dify-ui/button'
import {
  Drawer,
  DrawerBackdrop,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerTitle,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { formatFileSize } from '@/utils/format'
import {
  downloadTaskFile,
  fetchTaskLogs,
  isTaskActive,
  migrationKeys,
  taskQueryOptions,
} from './api'
import { StatusBadge, Tag } from './badges'
import { ProgressBar } from './import-panel'
import { formatTimestamp, LOG_TONE, useCountsText, useMigrationLabels } from './labels'

/**
 * [staffos] One task: where it is, what it did, and its log, followed while it runs.
 *
 * The log is read by cursor (`?after=<seq>`) rather than re-read whole, so a long import costs a
 * page of new lines per poll, and reopening a finished task replays it from the start. Polling
 * stops on the status the log endpoint reports with each page, so the drawer and the task row
 * cannot disagree about whether there is more to come.
 */

const POLL_MS = 1500

function useTaskLog(taskId: string) {
  const [lines, setLines] = useState<TaskLogLine[]>([])
  const [failed, setFailed] = useState(false)
  const [live, setLive] = useState(true)
  const cursorRef = useRef(0)
  const queryClient = useQueryClient()

  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const pull = async () => {
      try {
        let page = await fetchTaskLogs(taskId, cursorRef.current)
        for (;;) {
          if (stopped) return
          const received = page.data
          if (received.length > 0) {
            cursorRef.current = page.last_seq
            setLines((previous) => [...previous, ...received])
          }
          if (!page.has_more) break
          page = await fetchTaskLogs(taskId, cursorRef.current)
        }
        setFailed(false)
        const active = isTaskActive(page.status)
        setLive(active)
        if (active) timer = setTimeout(pull, POLL_MS)
        // The detail query polls on its own, but the last tick can land just before the task
        // finishes; one refetch here makes the result table and the log end together.
        else void queryClient.invalidateQueries({ queryKey: migrationKeys.task(taskId) })
      } catch {
        if (stopped) return
        setFailed(true)
        timer = setTimeout(pull, POLL_MS * 4)
      }
    }
    void pull()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [taskId, queryClient])

  return { lines, failed, live }
}

function TaskBody({ taskId }: { taskId: string }) {
  const { t } = useTranslation(['app', 'common'])
  const task = useQuery(taskQueryOptions(taskId))
  const { lines, failed, live } = useTaskLog(taskId)
  const logRef = useRef<HTMLOListElement>(null)

  useEffect(() => {
    // Follow the tail while the task runs; a finished log is left where the reader puts it.
    if (live && logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight
  }, [lines.length, live])

  if (task.isPending)
    return (
      <p className="p-4 system-sm-regular text-text-tertiary">
        {t(($) => $.loading, { ns: 'common' })}
      </p>
    )
  if (task.isError)
    return (
      <p role="alert" className="p-4 system-sm-regular text-text-destructive-secondary">
        {t(($) => $['staffos.migration.loadFailed'], { ns: 'common' })}
      </p>
    )

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
      <Overview task={task.data} />
      <Results task={task.data} />
      <section className="flex min-h-60 flex-col gap-2">
        <h3 className="flex items-center gap-2 system-sm-semibold text-text-secondary">
          {t(($) => $['staffos.migration.drawer.log'], { ns: 'common' })}
          {live && (
            <span
              aria-hidden
              className="inline-block size-1.5 animate-pulse rounded-full bg-util-colors-green-green-500"
            />
          )}
          {failed && (
            <span className="system-xs-regular text-text-destructive-secondary">
              {t(($) => $['staffos.migration.drawer.logFailed'], { ns: 'common' })}
            </span>
          )}
        </h3>
        <ol
          ref={logRef}
          aria-live="polite"
          className="max-h-96 min-h-40 overflow-y-auto rounded-lg bg-background-section px-3 py-2 font-mono text-xs leading-5"
        >
          {lines.length === 0 ? (
            <li className="text-text-quaternary">
              {t(($) => $['staffos.migration.drawer.logEmpty'], { ns: 'common' })}
            </li>
          ) : (
            lines.map((line) => (
              <li key={line.seq} className={`flex gap-2 ${LOG_TONE[line.level]}`}>
                <span className="shrink-0 text-text-quaternary tabular-nums">
                  {line.created_at ? new Date(line.created_at * 1000).toLocaleTimeString() : ''}
                </span>
                <span className="break-all whitespace-pre-wrap">{line.message}</span>
              </li>
            ))
          )}
        </ol>
      </section>
    </div>
  )
}

function Overview({ task }: { task: MigrationTaskDetail }) {
  const { t } = useTranslation(['app', 'common'])
  const { kindLabel } = useMigrationLabels()
  const countsText = useCountsText()
  const download = (which: 'package' | 'backup') => {
    const name =
      which === 'package'
        ? (task.package_name ?? 'package.zip')
        : `backup-${task.package_name ?? `${task.id}.zip`}`
    downloadTaskFile(task.id, which, name).catch(() =>
      toast.error(t(($) => $['staffos.migration.tasks.downloadFailed'], { ns: 'common' })),
    )
  }

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-4">
      <div className="flex items-center gap-2">
        <Tag tone="accent">{kindLabel(task.kind)}</Tag>
        <StatusBadge status={task.status} />
        <span className="ms-auto system-xs-regular text-text-tertiary tabular-nums">
          {task.progress}%
        </span>
      </div>
      <ProgressBar value={task.progress} />
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 system-xs-regular">
        <dt className="text-text-tertiary">
          {t(($) => $['staffos.migration.drawer.createdBy'], { ns: 'common' })}
        </dt>
        <dd className="text-text-secondary">{task.created_by_name || '-'}</dd>
        <dt className="text-text-tertiary">
          {t(($) => $['staffos.migration.tasks.createdAt'], { ns: 'common' })}
        </dt>
        <dd className="text-text-secondary">{formatTimestamp(task.created_at)}</dd>
        <dt className="text-text-tertiary">
          {t(($) => $['staffos.migration.drawer.startedAt'], { ns: 'common' })}
        </dt>
        <dd className="text-text-secondary">{formatTimestamp(task.started_at)}</dd>
        <dt className="text-text-tertiary">
          {t(($) => $['staffos.migration.drawer.finishedAt'], { ns: 'common' })}
        </dt>
        <dd className="text-text-secondary">{formatTimestamp(task.finished_at)}</dd>
        {task.counts && (
          <>
            <dt className="text-text-tertiary">
              {t(($) => $['staffos.migration.tasks.result'], { ns: 'common' })}
            </dt>
            <dd className="text-text-secondary">{countsText(task)}</dd>
          </>
        )}
      </dl>
      {task.error && (
        <p
          role="alert"
          className="rounded-lg bg-util-colors-red-red-50 p-2.5 system-xs-regular text-text-destructive-secondary"
        >
          {task.error}
        </p>
      )}
      {(task.has_package || task.has_backup) && (
        <div className="flex flex-wrap gap-2">
          {task.has_package && (
            <Button size="small" onClick={() => download('package')}>
              <span aria-hidden className="me-1 i-ri-download-2-line size-3.5" />
              {t(($) => $['staffos.migration.drawer.downloadPackage'], {
                ns: 'common',
                size: formatFileSize(task.package_size ?? 0),
              })}
            </Button>
          )}
          {task.has_backup && (
            <Button size="small" onClick={() => download('backup')}>
              <span aria-hidden className="me-1 i-ri-shield-check-line size-3.5" />
              {t(($) => $['staffos.migration.drawer.downloadBackup'], {
                ns: 'common',
                size: formatFileSize(task.backup_size ?? 0),
              })}
            </Button>
          )}
        </div>
      )}
      {task.has_backup && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.migration.drawer.backupHint'], { ns: 'common' })}
        </p>
      )}
    </section>
  )
}

function Results({ task }: { task: MigrationTaskDetail }) {
  const { t } = useTranslation(['app', 'common'])
  const { typeLabel, actionLabel } = useMigrationLabels()

  if (task.kind === 'import') {
    const results = task.summary.results ?? []
    if (results.length === 0) return null
    return (
      <section className="flex flex-col gap-2">
        <h3 className="system-sm-semibold text-text-secondary">
          {t(($) => $['staffos.migration.drawer.results'], { ns: 'common' })}
        </h3>
        <ul className="overflow-hidden rounded-xl border border-divider-subtle bg-components-panel-bg">
          {results.map((result) => (
            <li
              key={result.key}
              className="flex flex-col gap-0.5 border-b border-divider-subtle px-3 py-2 last:border-b-0"
            >
              <span className="flex items-center gap-1.5">
                <Tag tone="accent">{typeLabel(result.type)}</Tag>
                <span className="min-w-0 truncate system-sm-medium text-text-primary">
                  {result.name}
                </span>
                <span
                  className={`ms-auto shrink-0 system-xs-medium ${
                    result.action === 'failed'
                      ? 'text-text-destructive-secondary'
                      : 'text-text-secondary'
                  }`}
                >
                  {actionLabel(result.action)}
                </span>
              </span>
              {result.target_name && result.target_name !== result.name && (
                <span className="system-xs-regular text-text-tertiary">→ {result.target_name}</span>
              )}
              {result.message && (
                <span
                  className={`system-xs-regular ${
                    result.action === 'failed'
                      ? 'text-text-destructive-secondary'
                      : 'text-text-tertiary'
                  }`}
                >
                  {result.message}
                </span>
              )}
            </li>
          ))}
        </ul>
      </section>
    )
  }

  const resources = task.summary.resources ?? []
  if (resources.length === 0) return null
  return (
    <section className="flex flex-col gap-2">
      <h3 className="system-sm-semibold text-text-secondary">
        {t(($) => $['staffos.migration.drawer.packaged'], {
          ns: 'common',
          count: resources.length,
        })}
      </h3>
      <ul className="flex flex-wrap gap-1.5">
        {resources.map((resource) => (
          <li
            key={resource.key}
            className="flex items-center gap-1 rounded-md bg-background-section px-1.5 py-0.5 system-xs-regular text-text-secondary"
          >
            <span className="text-text-quaternary">{typeLabel(resource.type)}</span>
            {resource.name}
          </li>
        ))}
      </ul>
      {(task.summary.failed ?? []).length > 0 && (
        <p className="system-xs-regular text-text-destructive-secondary">
          {t(($) => $['staffos.migration.drawer.exportFailed'], {
            ns: 'common',
            keys: (task.summary.failed ?? []).join('、'),
          })}
        </p>
      )}
    </section>
  )
}

export function TaskDrawer({
  taskId,
  onOpenChange,
}: {
  taskId: string | null
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const task = useQuery({ ...taskQueryOptions(taskId ?? ''), enabled: taskId !== null })

  return (
    <Drawer open={taskId !== null} modal swipeDirection="right" onOpenChange={onOpenChange}>
      <DrawerPortal>
        <DrawerBackdrop />
        <DrawerViewport>
          <DrawerPopup className="data-[swipe-direction=right]:top-16 data-[swipe-direction=right]:right-2 data-[swipe-direction=right]:bottom-3 data-[swipe-direction=right]:h-auto data-[swipe-direction=right]:w-160 data-[swipe-direction=right]:max-w-[calc(100vw-1rem)] data-[swipe-direction=right]:rounded-xl data-[swipe-direction=right]:border-r-[0.5px] data-[swipe-direction=right]:border-divider-subtle">
            <DrawerContent className="flex min-h-0 flex-1 flex-col p-0 pb-0">
              <div className="flex items-start justify-between gap-4 border-b-[0.5px] border-divider-subtle p-4">
                <div className="min-w-0">
                  <DrawerTitle className="truncate title-md-semi-bold text-text-primary">
                    {task.data?.title ??
                      t(($) => $['staffos.migration.drawer.title'], { ns: 'common' })}
                  </DrawerTitle>
                  <p className="mt-0.5 font-mono text-xs text-text-quaternary">{taskId}</p>
                </div>
                <Button size="small" className="shrink-0" onClick={() => onOpenChange(false)}>
                  {t(($) => $['operation.close'], { ns: 'common' })}
                </Button>
              </div>
              {taskId && <TaskBody key={taskId} taskId={taskId} />}
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}
