'use client'

import type { ManagedEnvironment } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { Switch } from '@langgenius/dify-ui/switch'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonContainer, SkeletonRectangle, SkeletonRow } from '@/app/components/base/skeleton'
import {
  isSurfaceDisabled,
  managedEnvironmentPolicyQueryOptions,
  managedEnvironmentsQueryOptions,
} from '../api'
import { ManagedNotice, ManagedSection } from '../section'
import { EnvironmentDialog } from './environment-dialog'
import { EnvironmentRow } from './environment-row'

/**
 * [staffos] Sandbox environments: the reusable templates a session is created against.
 *
 * What this page is for is the thing the fork could not do before P2 -- two agents wanting
 * different images, different preinstalled dependencies and different declared egress, in one
 * deployment, without an operator editing compose between them.
 *
 * The egress column carries a warning colour when an environment declares `unrestricted`,
 * because that is the setting somebody opens this page to audit. It is worth being honest about
 * what that column means: per §5.6 the shared Squid is still the only enforcement point, so
 * `allowed_hosts` is a declaration that fails loudly at write time, not a per-environment
 * network boundary. The page says what was declared; it cannot say what is enforced.
 */

function EnvironmentListSkeleton() {
  const { t } = useTranslation(['app', 'common'])

  return (
    <div
      role="status"
      aria-label={t(($) => $.loading, { ns: 'common' })}
      className="space-y-2 pt-2"
    >
      {Array.from({ length: 3 }, (_, index) => (
        <SkeletonContainer key={index} className="h-10">
          <SkeletonRow>
            <SkeletonRectangle className="h-4 w-1/4 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/3 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
          </SkeletonRow>
        </SkeletonContainer>
      ))}
    </div>
  )
}

export default function ManagedEnvironmentsPage() {
  const { t } = useTranslation(['app', 'common'])
  const [includeArchived, setIncludeArchived] = useState(false)
  const [editing, setEditing] = useState<ManagedEnvironment | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)

  const {
    data: environments,
    isPending,
    isError,
    error,
  } = useQuery(managedEnvironmentsQueryOptions(includeArchived))
  // Fetched alongside rather than inside the dialog, so opening the form does not begin with a
  // spinner over the two fields that need it most.
  const { data: policy } = useQuery(managedEnvironmentPolicyQueryOptions())

  const disabled = isError && isSurfaceDisabled(error)

  const openCreate = () => {
    setEditing(null)
    setDialogOpen(true)
  }

  const openEdit = (environment: ManagedEnvironment) => {
    setEditing(environment)
    setDialogOpen(true)
  }

  const columnKeys = ['name', 'image', 'egress', 'resources'] as const
  const columnLabel = {
    name: t(($) => $['staffos.managed.environments.column.name'], { ns: 'common' }),
    image: t(($) => $['staffos.managed.environments.column.image'], { ns: 'common' }),
    egress: t(($) => $['staffos.managed.environments.column.egress'], { ns: 'common' }),
    resources: t(($) => $['staffos.managed.environments.column.resources'], { ns: 'common' }),
  }

  return (
    <ManagedSection
      title={t(($) => $['staffos.managed.environments.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.managed.environments.subtitle'], { ns: 'common' })}
      action={
        disabled ? undefined : (
          <div className="flex shrink-0 items-center gap-3">
            <label className="flex items-center gap-2 system-sm-regular text-text-tertiary">
              <Switch
                checked={includeArchived}
                onCheckedChange={setIncludeArchived}
                aria-label={t(($) => $['staffos.managed.environments.showArchived'], {
                  ns: 'common',
                })}
              />
              {t(($) => $['staffos.managed.environments.showArchived'], { ns: 'common' })}
            </label>
            <Button variant="primary" onClick={openCreate}>
              <span aria-hidden className="i-ri-add-line size-4" />
              {t(($) => $['staffos.managed.environments.create'], { ns: 'common' })}
            </Button>
          </div>
        )
      }
    >
      {isPending && <EnvironmentListSkeleton />}

      {disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.disabled'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.disabledHint'], { ns: 'common' })}
        />
      )}

      {isError && !disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.environments.failed'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.environments.failedHint'], { ns: 'common' })}
        />
      )}

      {environments?.length === 0 && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.environments.empty'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.environments.emptyHint'], { ns: 'common' })}
        />
      )}

      {!!environments?.length && (
        <div className="overflow-x-auto rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-4">
          <table className="w-full table-fixed">
            <thead>
              <tr className="border-b-[0.5px] border-divider-subtle">
                {columnKeys.map((key) => (
                  <th
                    key={key}
                    scope="col"
                    className={`py-2.5 pe-4 text-start system-xs-medium-uppercase text-text-tertiary ${
                      key === 'name' ? 'w-1/4' : ''
                    }`}
                  >
                    {columnLabel[key]}
                  </th>
                ))}
                <th scope="col" className="w-36" />
              </tr>
            </thead>
            <tbody>
              {environments.map((environment) => (
                <EnvironmentRow key={environment.id} environment={environment} onEdit={openEdit} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Keyed so switching rows remounts the form: several fields seed their state from the
          environment being edited, and a reused instance would keep the previous one's values. */}
      <EnvironmentDialog
        key={editing?.id ?? 'new'}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        environment={editing}
        policy={policy}
      />
    </ManagedSection>
  )
}
