'use client'

import type { MarketUpdateCheck } from './api'
import {
  AlertDialog,
  AlertDialogBody,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { cn } from '@langgenius/dify-ui/cn'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  SkillReferencesList,
  SkillReferencesListSkeleton,
} from '@/features/skills/references'
import { useSkillPermissions } from '@/features/skills/permissions'
import { consoleQuery } from '@/service/console'
import {
  invalidateMarketQueries,
  marketUpdatesQueryOptions,
  updateMarketSkill,
  useSkillMarketEnabled,
} from './api'
import { useMarketErrorText } from './errors'

/**
 * [staffos] Where a skill card shows that the skill came from the skill market, and the
 * one-click update when the market has a newer version.
 *
 * The card only reads what the page's update check found (`SkillMarketToolbarEntry` runs it each
 * time the list opens); it never asks the market itself. Updating is always the person's click:
 * an Agent binds the skill, not a version of it, so the new version reaches every Agent that uses
 * the skill at once -- the dialog lists them before it asks.
 */

function UpdateDialog({
  check,
  displayName,
  open,
  onOpenChange,
  onUpdated,
}: {
  check: MarketUpdateCheck
  displayName: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onUpdated: () => void
}) {
  const { t } = useTranslation(['common'])
  const queryClient = useQueryClient()
  const errorText = useMarketErrorText()
  const referencesQuery = useQuery({
    ...consoleQuery.workspaces.current.skills.bySkillId.references.get.queryOptions({
      input: { params: { skill_id: check.skill_id } },
      enabled: open,
    }),
    refetchOnMount: 'always',
  })
  const references = referencesQuery.data?.data ?? []
  const update = useMutation({
    // Changes made here since the install were shown in the dialog; confirming is the consent.
    mutationFn: () =>
      updateMarketSkill(check.skill_id, { confirm_overwrite: check.locally_modified }),
    onSuccess: (result) => {
      toast.success(
        t(($) => $['staffos.skillMarket.update.done'], {
          name: displayName,
          version: result.installed_version,
        }),
      )
      invalidateMarketQueries(queryClient)
      onUpdated()
      onOpenChange(false)
    },
    onError: (error) => {
      toast.error(errorText(error))
    },
  })

  return (
    <AlertDialog open={open} onOpenChange={(next) => !update.isPending && onOpenChange(next)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {t(($) => $['staffos.skillMarket.update.title'], { name: displayName })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {t(($) => $['staffos.skillMarket.update.description'], {
              from: check.installed_version,
              to: check.latest_version ?? '',
            })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogBody className="flex flex-col gap-3">
          {check.changelog && (
            <section className="flex flex-col gap-1">
              <h3 className="system-xs-medium-uppercase text-text-tertiary">
                {t(($) => $['staffos.skillMarket.changelog'])}
              </h3>
              <p className="max-h-32 overflow-y-auto system-sm-regular whitespace-pre-wrap text-text-secondary">
                {check.changelog}
              </p>
            </section>
          )}
          {check.locally_modified && (
            <p
              role="alert"
              className="rounded-lg bg-state-warning-hover px-3 py-2 system-sm-regular text-text-warning"
            >
              {t(($) => $['staffos.skillMarket.update.overwrite'])}
            </p>
          )}
          {referencesQuery.isPending ? (
            <SkillReferencesListSkeleton compact />
          ) : references.length > 0 ? (
            <div className="flex flex-col gap-1">
              <p className="system-sm-regular text-text-secondary">
                {t(($) => $['staffos.skillMarket.update.references'], {
                  count: references.length,
                })}
              </p>
              <SkillReferencesList
                compact
                maxHeight="max-h-[200px]"
                references={references}
                testId="skill-market-update-reference-list"
                visibleLimit={5}
              />
            </div>
          ) : null}
        </AlertDialogBody>
        <AlertDialogFooter>
          <AlertDialogCancelButton disabled={update.isPending}>
            {t(($) => $['operation.cancel'])}
          </AlertDialogCancelButton>
          <AlertDialogConfirmButton
            tone="default"
            loading={update.isPending}
            disabled={referencesQuery.isFetching}
            onClick={() => update.mutate()}
          >
            {t(($) => $['staffos.skillMarket.update.confirm'])}
          </AlertDialogConfirmButton>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export function SkillMarketCardBadge({
  skillId,
  displayName,
  onUpdated,
}: {
  skillId: string
  displayName: string
  onUpdated: () => void
}) {
  const { t } = useTranslation(['common'])
  const enabled = useSkillMarketEnabled()
  const { canEdit, canPublish } = useSkillPermissions(skillId)
  const [open, setOpen] = useState(false)
  const updates = useQuery({
    ...marketUpdatesQueryOptions(),
    enabled,
    // Read only: the page's check decides when the market is asked again.
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnMount: false,
  })
  const check = updates.data?.find((item) => item.skill_id === skillId)
  if (!enabled || !check) return null

  const canUpdate = check.has_update && !!check.latest_version && canEdit && canPublish
  const note = check.installed_yanked
    ? t(($) => $['staffos.skillMarket.badge.yanked'])
    : check.unavailable
      ? t(($) => $['staffos.skillMarket.badge.unavailable'])
      : undefined

  return (
    // Over the card's footer, which is all one link: a button cannot sit inside it.
    <div className="pointer-events-auto absolute inset-e-3 bottom-3 z-2 flex max-w-[60%] min-w-0 items-center justify-end gap-1">
      <span
        title={`@${check.namespace}/${check.slug}`}
        className={cn(
          'inline-flex h-5 shrink-0 items-center rounded-md border-[0.5px] border-divider-deep px-1.5 system-2xs-medium text-text-tertiary',
          note && 'text-text-warning',
        )}
      >
        {note ??
          t(($) => $['staffos.skillMarket.badge.version'], { version: check.installed_version })}
      </span>
      {check.has_update && check.latest_version && (
        <button
          type="button"
          disabled={!canUpdate}
          title={canUpdate ? undefined : t(($) => $['staffos.skillMarket.badge.noPermission'])}
          className="inline-flex h-5 shrink-0 items-center gap-0.5 rounded-md bg-state-accent-hover px-1.5 system-2xs-medium text-text-accent hover:bg-state-accent-hover-alt disabled:cursor-not-allowed disabled:opacity-60"
          onClick={() => setOpen(true)}
        >
          <span aria-hidden className="i-ri-arrow-up-circle-line size-3" />
          {t(($) => $['staffos.skillMarket.badge.update'], { version: check.latest_version })}
        </button>
      )}
      {canUpdate && (
        <UpdateDialog
          check={check}
          displayName={displayName}
          open={open}
          onOpenChange={setOpen}
          onUpdated={onUpdated}
        />
      )}
    </div>
  )
}
