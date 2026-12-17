'use client'

import type { ManagedEnvironment } from '../api'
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
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { archiveManagedEnvironment, managedEnvironmentsQueryKey } from '../api'

/**
 * [staffos] One environment, summarised by the three things that decide whether a session built
 * from it will behave: which image, what it can reach, and how much of the host it may use.
 *
 * There is no delete, only archive, and that is the server's shape rather than a UI choice:
 * sessions created against an environment keep naming it, so a deleted row would leave them
 * pointing at nothing. Archiving refuses new sessions and keeps answering reads.
 */

type EnvironmentRowProps = {
  environment: ManagedEnvironment
  onEdit: (environment: ManagedEnvironment) => void
}

export function EnvironmentRow({ environment, onEdit }: EnvironmentRowProps) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)

  const archived = environment.archived_at !== null
  const { image, networking, resources } = environment.config

  const archiveMutation = useMutation({
    mutationFn: () => archiveManagedEnvironment(environment.id),
    onSuccess: () => {
      setConfirming(false)
      toast.success(t(($) => $['staffos.managed.environments.archived'], { ns: 'common' }))
      queryClient.invalidateQueries({ queryKey: managedEnvironmentsQueryKey })
    },
  })

  const imageLabel =
    image ?? t(($) => $['staffos.managed.environments.defaultImage'], { ns: 'common' })

  /** Unrestricted is worth saying outright; it is the setting somebody audits the page for. */
  const egressLabel =
    networking.type === 'unrestricted'
      ? t(($) => $['staffos.managed.environments.egressUnrestricted'], { ns: 'common' })
      : networking.allowed_hosts.length === 0
        ? t(($) => $['staffos.managed.environments.egressNone'], { ns: 'common' })
        : t(($) => $['staffos.managed.environments.egressHosts'], {
            ns: 'common',
            total: networking.allowed_hosts.length,
          })

  /** Absent means the deployment default, never unlimited -- so a blank cell would mislead. */
  const resourceLabel =
    [
      resources.memory_mb === null ? null : `${resources.memory_mb} MiB`,
      resources.cpus === null ? null : `${resources.cpus} CPU`,
      resources.pids_limit === null ? null : `${resources.pids_limit} PID`,
    ]
      .filter(Boolean)
      .join(' · ') || t(($) => $['staffos.managed.environments.defaultResources'], { ns: 'common' })

  return (
    <>
      <tr className="border-b-[0.5px] border-divider-subtle last:border-b-0">
        <td
          title={environment.description ?? environment.name}
          className="max-w-0 truncate py-3 pe-4 system-sm-medium text-text-secondary"
        >
          {environment.name}
          {archived && (
            <span className="ms-2 rounded-md bg-components-badge-bg-dimm px-1.5 py-0.5 system-2xs-medium-uppercase text-text-tertiary">
              {t(($) => $['staffos.managed.environments.archivedBadge'], { ns: 'common' })}
            </span>
          )}
        </td>
        <td
          title={imageLabel}
          className="max-w-0 truncate py-3 pe-4 font-mono text-xs text-text-tertiary"
        >
          {imageLabel}
        </td>
        <td
          title={networking.allowed_hosts.join(', ') || undefined}
          className={`py-3 pe-4 system-sm-regular ${
            networking.type === 'unrestricted' ? 'text-text-warning' : 'text-text-tertiary'
          }`}
        >
          {egressLabel}
        </td>
        <td className="py-3 pe-4 system-sm-regular text-text-tertiary">{resourceLabel}</td>
        <td className="py-3">
          <div className="flex items-center justify-end gap-2">
            <Button size="small" onClick={() => onEdit(environment)}>
              {t(($) => $['staffos.managed.environments.edit'], { ns: 'common' })}
            </Button>
            {/* Archiving twice is meaningless; the row already says it is retired. */}
            {!archived && (
              <Button size="small" onClick={() => setConfirming(true)}>
                {t(($) => $['staffos.managed.environments.archive'], { ns: 'common' })}
              </Button>
            )}
          </div>
        </td>
      </tr>

      <AlertDialog open={confirming} onOpenChange={(open) => !open && setConfirming(false)}>
        <AlertDialogContent backdropProps={{ forceRender: true }}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['staffos.managed.environments.archiveTitle'], {
                ns: 'common',
                name: environment.name,
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['staffos.managed.environments.archiveHint'], { ns: 'common' })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancelButton>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              disabled={archiveMutation.isPending}
              onClick={() => archiveMutation.mutate()}
            >
              {t(($) => $['staffos.managed.environments.archive'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
