'use client'

import type { MigrationTask, TaskKind } from './api'
import {
  AlertDialog,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { invalidateQueryKeys } from '@/service/query-invalidation'
import { deleteTask, downloadTaskFile, isTaskActive, migrationKeys, tasksQueryOptions } from './api'
import { StatusBadge } from './badges'
import { ProgressBar } from './import-panel'
import { formatTimestamp, useCountsText, useMigrationLabels } from './labels'

/**
 * [staffos] Every export and import this workspace has run, newest first.
 *
 * The record is the server's (`staffos_migration_tasks` and its log table), so it outlives the
 * browser tab that started a task; this list follows the page while anything on it is still
 * running and goes quiet otherwise.
 */

type KindFilter = TaskKind | 'all'

export function TaskList({ onOpen }: { onOpen: (taskId: string) => void }) {
  const { t } = useTranslation(['app', 'common'])
  const { kindLabel } = useMigrationLabels()
  const countsText = useCountsText()
  const queryClient = useQueryClient()
  const [kind, setKind] = useState<KindFilter>('all')
  const [page, setPage] = useState(1)
  const [deleting, setDeleting] = useState<MigrationTask | null>(null)
  const tasks = useQuery(tasksQueryOptions(kind, page))
  const rows = tasks.data?.data ?? []

  const removal = useMutation({
    mutationFn: (taskId: string) => deleteTask(taskId),
    onSuccess: () => {
      void invalidateQueryKeys(queryClient, [migrationKeys.all])
      setDeleting(null)
    },
    onError: () =>
      toast.error(t(($) => $['staffos.migration.tasks.deleteFailed'], { ns: 'common' })),
  })

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-3">
        <SegmentedControl<KindFilter>
          value={kind}
          onValueChange={(value) => {
            setKind(value)
            setPage(1)
          }}
        >
          <SegmentedControlItem<KindFilter> value="all">
            {t(($) => $['staffos.migration.tasks.all'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<KindFilter> value="export">
            {kindLabel('export')}
          </SegmentedControlItem>
          <SegmentedControlItem<KindFilter> value="import">
            {kindLabel('import')}
          </SegmentedControlItem>
        </SegmentedControl>
        <Button size="small" className="ms-auto" onClick={() => void tasks.refetch()}>
          {t(($) => $['staffos.migration.tasks.refresh'], { ns: 'common' })}
        </Button>
      </div>

      <div className="overflow-x-auto rounded-xl border border-divider-subtle bg-components-panel-bg">
        {tasks.isPending ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $.loading, { ns: 'common' })}
          </p>
        ) : tasks.isError ? (
          <div role="alert" className="flex items-center gap-3 p-4 system-sm-regular">
            {t(($) => $['staffos.migration.loadFailed'], { ns: 'common' })}
            <Button size="small" onClick={() => void tasks.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.migration.tasks.empty'], { ns: 'common' })}
          </p>
        ) : (
          <table className="w-full min-w-200 system-sm-regular" aria-busy={tasks.isFetching}>
            <thead>
              <tr className="border-b border-divider-subtle text-start system-xs-medium-uppercase text-text-tertiary">
                <th className="px-4 py-2 font-medium">
                  {t(($) => $['staffos.migration.tasks.task'], { ns: 'common' })}
                </th>
                <th className="w-40 px-4 py-2 font-medium">
                  {t(($) => $['staffos.migration.tasks.status'], { ns: 'common' })}
                </th>
                <th className="px-4 py-2 font-medium">
                  {t(($) => $['staffos.migration.tasks.result'], { ns: 'common' })}
                </th>
                <th className="w-44 px-4 py-2 font-medium">
                  {t(($) => $['staffos.migration.tasks.createdAt'], { ns: 'common' })}
                </th>
                <th className="w-52 px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {rows.map((task) => (
                <tr key={task.id} className="border-b border-divider-subtle last:border-b-0">
                  <td className="px-4 py-2.5">
                    <button
                      type="button"
                      className="flex max-w-full flex-col items-start text-start"
                      onClick={() => onOpen(task.id)}
                    >
                      <span className="max-w-full truncate system-sm-medium text-text-primary hover:text-text-accent">
                        {task.title}
                      </span>
                      <span className="system-xs-regular text-text-quaternary">
                        {kindLabel(task.kind)}
                        {task.created_by_name ? ` · ${task.created_by_name}` : ''}
                      </span>
                    </button>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-col gap-1.5">
                      <StatusBadge status={task.status} />
                      {isTaskActive(task.status) && <ProgressBar value={task.progress} />}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 system-xs-regular text-text-tertiary">
                    {task.counts ? (
                      countsText(task)
                    ) : task.error ? (
                      <span className="line-clamp-2 text-text-destructive-secondary">
                        {task.error}
                      </span>
                    ) : (
                      '-'
                    )}
                  </td>
                  <td className="px-4 py-2.5 system-xs-regular text-text-tertiary">
                    {formatTimestamp(task.created_at)}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex justify-end gap-1.5">
                      <Button size="small" onClick={() => onOpen(task.id)}>
                        {t(($) => $['staffos.migration.tasks.detail'], { ns: 'common' })}
                      </Button>
                      {task.has_package && (
                        <Button
                          size="small"
                          onClick={() =>
                            void downloadTaskFile(
                              task.id,
                              'package',
                              task.package_name ?? 'package.zip',
                            ).catch(() =>
                              toast.error(
                                t(($) => $['staffos.migration.tasks.downloadFailed'], {
                                  ns: 'common',
                                }),
                              ),
                            )
                          }
                        >
                          {t(($) => $['operation.download'], { ns: 'common' })}
                        </Button>
                      )}
                      {!isTaskActive(task.status) && (
                        <Button
                          size="small"
                          variant="ghost"
                          tone="destructive"
                          onClick={() => setDeleting(task)}
                        >
                          {t(($) => $['operation.delete'], { ns: 'common' })}
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {tasks.data && (page > 1 || tasks.data.has_more) && (
        <div className="flex items-center justify-end gap-2 system-xs-regular text-text-tertiary">
          <Button size="small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            {t(($) => $['staffos.migration.tasks.prev'], { ns: 'common' })}
          </Button>
          <span>
            {page} / {Math.max(1, Math.ceil(tasks.data.total / tasks.data.limit))}
          </span>
          <Button size="small" disabled={!tasks.data.has_more} onClick={() => setPage(page + 1)}>
            {t(($) => $['staffos.migration.tasks.next'], { ns: 'common' })}
          </Button>
        </div>
      )}

      <AlertDialog open={deleting !== null} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent backdropProps={{ forceRender: true }}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['staffos.migration.tasks.deleteTitle'], {
                ns: 'common',
                name: deleting?.title ?? '',
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['staffos.migration.tasks.deleteHint'], { ns: 'common' })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancelButton>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              disabled={removal.isPending}
              onClick={() => deleting && removal.mutate(deleting.id)}
            >
              {t(($) => $['operation.delete'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
