'use client'

import type {
  BatchOutcome,
  GrantLevel,
  GrantResourceKind,
  ManagedResource,
  SubjectHolding,
} from './api'
import type { AddOptions } from './resource-grants'
import type { PickedSubject } from './subjects'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { useAdminPageLayout } from '../admin-settings/embed'
import {
  changeGrantsInBatch,
  GRANT_LEVELS,
  GRANT_RESOURCE_KINDS,
  isNoPortalIdentity,
  MANAGED_RESOURCES_PAGE_SIZE,
  managedResourcesQueryKey,
  managedResourcesQueryOptions,
  resourceGrantsQueryKey,
  subjectHoldingsQueryKey,
  subjectHoldingsQueryOptions,
  portalAccessMeQueryOptions,
  usePortalAccessEnabled,
} from './api'
import {
  AddGrants,
  NoPortalIdentityNotice,
  PortalAccessResourceGrantsDialog,
} from './resource-grants'
import { SubjectPicker } from './subject-picker'
import { levelLabel, subjectKey, subjectLabel, useOrgPaths } from './subjects'

/**
 * [staffos] Resource access: every app, agent, skill and knowledge base whose access the signed-in
 * person manages, with who holds what on each, in one place.
 *
 * Two ways in. "By resource" lists one type at a time with the grants on each row -- the echo of
 * what has been granted -- opens any row's own grant panel, and grants the same people to several
 * rows at once. "By person or organization" answers the reverse question for one subject, and
 * changes or revokes it right there.
 *
 * The rules are the server's (`api/staffos/portal_access/catalog.py`, `grants.change_many`): only
 * resources the person owns are listed -- all of them for a workspace administrator -- and each
 * resource in a batch succeeds or fails on its own.
 */

type KindLabel = (kind: GrantResourceKind) => string

function useKindLabel(): KindLabel {
  const { t } = useTranslation(['app', 'common'])
  return (kind) => {
    switch (kind) {
      case 'apps':
        return t(($) => $['staffos.portalAccess.kinds.apps'], { ns: 'common' })
      case 'agents':
        return t(($) => $['staffos.portalAccess.kinds.agents'], { ns: 'common' })
      case 'skills':
        return t(($) => $['staffos.portalAccess.kinds.skills'], { ns: 'common' })
      default:
        return t(($) => $['staffos.portalAccess.kinds.datasets'], { ns: 'common' })
    }
  }
}

type View = 'resources' | 'subjects'

export default function ResourceAccessCenter() {
  const { t } = useTranslation(['app', 'common'])
  const enabled = usePortalAccessEnabled()
  const [view, setView] = useState<View>('resources')
  // Asked first so a local administrator reads why, not a list that failed to load.
  const me = useQuery({ ...portalAccessMeQueryOptions(), enabled })
  const layout = useAdminPageLayout()
  const Main = layout.Main

  return (
    <div className={layout.root}>
      {!layout.embedded && (
        <header className="flex shrink-0 flex-col gap-1 px-12 pt-8 pb-4">
          <h1 className="system-xl-semibold text-text-primary">
            {t(($) => $['staffos.mainNav.resourceAccess'], { ns: 'common' })}
          </h1>
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.portalAccess.center.description'], { ns: 'common' })}
          </p>
        </header>
      )}
      {enabled && isNoPortalIdentity(me.error) && (
        <Main className={cn('pb-10', layout.inset)}>
          <NoPortalIdentityNotice />
        </Main>
      )}
      {enabled && !me.isPending && !isNoPortalIdentity(me.error) && (
        <>
          <div className={cn('shrink-0 pb-4', layout.inset)}>
            <SegmentedControl<View> value={view} onValueChange={setView}>
              <SegmentedControlItem<View> value="resources">
                {t(($) => $['staffos.portalAccess.center.byResource'], { ns: 'common' })}
              </SegmentedControlItem>
              <SegmentedControlItem<View> value="subjects">
                {t(($) => $['staffos.portalAccess.center.bySubject'], { ns: 'common' })}
              </SegmentedControlItem>
            </SegmentedControl>
          </div>
          <Main className={cn('pb-10', layout.scroll, layout.inset)}>
            {view === 'resources' ? <ByResource /> : <BySubject />}
          </Main>
        </>
      )}
    </div>
  )
}

const refKey = (kind: GrantResourceKind, id: string) => `${kind}:${id}`

function useBatch() {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: changeGrantsInBatch,
    onSuccess: ({ results }) => {
      void queryClient.invalidateQueries({ queryKey: managedResourcesQueryKey() })
      void queryClient.invalidateQueries({ queryKey: subjectHoldingsQueryKey() })
      for (const result of results)
        void queryClient.invalidateQueries({
          queryKey: resourceGrantsQueryKey(result.kind, result.resource_id),
        })
      reportOutcomes(t, results)
    },
    onError: () => toast.error(t(($) => $['staffos.portalAccess.saveFailed'], { ns: 'common' })),
  })
}

function reportOutcomes(t: ReturnType<typeof useTranslation>['t'], results: BatchOutcome[]) {
  const ok = results.filter((result) => result.ok).length
  const failed = results.length - ok
  if (failed === 0)
    toast.success(t(($) => $['staffos.portalAccess.center.batchDone'], { ns: 'common', count: ok }))
  else
    toast.error(t(($) => $['staffos.portalAccess.center.batchPartial'], { ns: 'common', ok, failed }))
}

function ByResource() {
  const { t } = useTranslation(['app', 'common'])
  const kindLabel = useKindLabel()
  const [kind, setKind] = useState<GrantResourceKind>('apps')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const deferred = useDeferredValue(keyword.trim())
  const resources = useQuery(managedResourcesQueryOptions(kind, deferred, page))
  // Picks survive switching type and page, so one batch can span apps and knowledge bases alike.
  const [picked, setPicked] = useState<Map<string, ManagedResource>>(() => new Map())
  const [managing, setManaging] = useState<ManagedResource | null>(null)
  const [batching, setBatching] = useState(false)
  const orgPaths = useOrgPaths()
  const rows = resources.data?.data ?? []
  const total = resources.data?.total ?? 0

  const toggle = (resource: ManagedResource) =>
    setPicked((previous) => {
      const next = new Map(previous)
      const key = refKey(resource.kind, resource.id)
      if (next.has(key)) next.delete(key)
      else next.set(key, resource)
      return next
    })
  const pageAllPicked = rows.length > 0 && rows.every((row) => picked.has(refKey(row.kind, row.id)))

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <SegmentedControl<GrantResourceKind>
          value={kind}
          onValueChange={(value) => {
            setKind(value)
            setPage(1)
          }}
        >
          {GRANT_RESOURCE_KINDS.map((value) => (
            <SegmentedControlItem<GrantResourceKind> key={value} value={value}>
              {kindLabel(value)}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>
        <Input
          className="w-60"
          value={keyword}
          maxLength={64}
          placeholder={t(($) => $['staffos.portalAccess.center.search'], { ns: 'common' })}
          onChange={(event) => {
            setKeyword(event.target.value)
            setPage(1)
          }}
        />
        <div className="ms-auto">
          <Button variant="primary" disabled={picked.size === 0} onClick={() => setBatching(true)}>
            {t(($) => $['staffos.portalAccess.center.batch'], { ns: 'common', count: picked.size })}
          </Button>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-divider-subtle bg-components-panel-bg">
        <div className="flex items-center gap-3 border-b border-divider-subtle px-4 py-2 system-xs-medium-uppercase text-text-tertiary">
          <Checkbox
            aria-label={t(($) => $['staffos.portalAccess.center.selectAll'], { ns: 'common' })}
            checked={pageAllPicked}
            disabled={rows.length === 0}
            onCheckedChange={() =>
              setPicked((previous) => {
                const next = new Map(previous)
                for (const row of rows) {
                  if (pageAllPicked) next.delete(refKey(row.kind, row.id))
                  else next.set(refKey(row.kind, row.id), row)
                }
                return next
              })
            }
          />
          <span className="w-60 shrink-0">
            {t(($) => $['staffos.portalAccess.center.name'], { ns: 'common' })}
          </span>
          <span className="flex-1">
            {t(($) => $['staffos.portalAccess.center.grants'], { ns: 'common' })}
          </span>
        </div>
        {resources.isPending ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $.loading, { ns: 'common' })}
          </p>
        ) : resources.isError ? (
          <div role="alert" className="flex items-center gap-3 p-4 system-sm-regular">
            {t(($) => $['staffos.portalAccess.failed'], { ns: 'common' })}
            <Button size="small" onClick={() => void resources.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="p-4 system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.portalAccess.center.empty'], { ns: 'common' })}
          </p>
        ) : (
          <ul aria-busy={resources.isFetching}>
            {rows.map((row) => (
              <li
                key={row.id}
                className="flex items-center gap-3 border-b border-divider-subtle px-4 py-3 last:border-b-0"
              >
                <Checkbox
                  aria-label={row.name}
                  checked={picked.has(refKey(row.kind, row.id))}
                  onCheckedChange={() => toggle(row)}
                />
                <span className="w-60 shrink-0 truncate system-sm-medium text-text-primary">
                  {row.name}
                </span>
                <GrantSummary grants={row.grants} orgPaths={orgPaths} />
                <Button size="small" onClick={() => setManaging(row)}>
                  {t(($) => $['staffos.portalAccess.center.manage'], { ns: 'common' })}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {total > MANAGED_RESOURCES_PAGE_SIZE && (
        <div className="flex items-center justify-end gap-2 system-xs-regular text-text-tertiary">
          <Button size="small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            {t(($) => $['staffos.portalAccess.prevPage'], { ns: 'common' })}
          </Button>
          <span>
            {page} / {Math.ceil(total / MANAGED_RESOURCES_PAGE_SIZE)}
          </span>
          <Button
            size="small"
            disabled={page * MANAGED_RESOURCES_PAGE_SIZE >= total}
            onClick={() => setPage(page + 1)}
          >
            {t(($) => $['staffos.portalAccess.nextPage'], { ns: 'common' })}
          </Button>
        </div>
      )}

      {managing && (
        <PortalAccessResourceGrantsDialog
          kind={managing.kind}
          resourceId={managing.id}
          resourceName={managing.name}
          open
          onOpenChange={(open) => !open && setManaging(null)}
        />
      )}
      <BatchDialog
        open={batching}
        resources={[...picked.values()]}
        onOpenChange={setBatching}
        onDone={() => {
          setPicked(new Map())
          setBatching(false)
        }}
      />
    </div>
  )
}

const SUMMARY_LIMIT = 4

/** The echo of what a resource has been granted: who, at which level, at a glance. */
function GrantSummary({
  grants,
  orgPaths,
}: {
  grants: ManagedResource['grants']
  orgPaths: ReadonlyMap<string, string>
}) {
  const { t } = useTranslation(['app', 'common'])
  if (grants.length === 0) {
    return (
      <span className="flex-1 system-sm-regular text-text-quaternary">
        {t(($) => $['staffos.portalAccess.center.noGrants'], { ns: 'common' })}
      </span>
    )
  }
  return (
    <ul className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
      {grants.slice(0, SUMMARY_LIMIT).map((grant) => (
        <li
          key={subjectKey(grant)}
          className="flex max-w-60 items-center gap-1 rounded-md bg-background-section px-1.5 py-0.5 system-xs-regular text-text-secondary"
          title={subjectLabel(grant, orgPaths)}
        >
          <span
            className={
              grant.subject_type === 'org'
                ? 'i-ri-building-line size-3.5'
                : 'i-ri-user-line size-3.5'
            }
          />
          <span className="truncate">{subjectLabel(grant, orgPaths)}</span>
          <span className="shrink-0 text-text-tertiary">· {levelLabel(t, grant.level)}</span>
        </li>
      ))}
      {grants.length > SUMMARY_LIMIT && (
        <li className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.portalAccess.center.more'], {
            ns: 'common',
            count: grants.length - SUMMARY_LIMIT,
          })}
        </li>
      )}
    </ul>
  )
}

function BatchDialog({
  open,
  resources,
  onOpenChange,
  onDone,
}: {
  open: boolean
  resources: ManagedResource[]
  onOpenChange: (open: boolean) => void
  onDone: () => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const batch = useBatch()

  const add = (subjects: PickedSubject[], options: AddOptions) =>
    batch
      .mutateAsync({
        resources: resources.map((resource) => ({ kind: resource.kind, id: resource.id })),
        grants: subjects.map((subject) => ({
          subject_type: subject.subject_type,
          subject_id: subject.subject_id,
          include_descendants: subject.subject_type === 'org' && options.includeDescendants,
          expires_at: options.expiresAt,
          level: options.level,
        })),
      })
      .then(onDone)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-200 max-w-[calc(100vw-2rem)]">
        <DialogHeader>
          <DialogTitle>
            {t(($) => $['staffos.portalAccess.center.batchTitle'], { ns: 'common' })}
          </DialogTitle>
          <DialogDescription>
            {t(($) => $['staffos.portalAccess.center.batchTarget'], {
              ns: 'common',
              count: resources.length,
            })}
          </DialogDescription>
          <ul className="mt-1 flex max-h-20 flex-wrap gap-1.5 overflow-y-auto">
            {resources.map((resource) => (
              <li
                key={refKey(resource.kind, resource.id)}
                className="rounded-md bg-background-section px-1.5 py-0.5 system-xs-regular text-text-secondary"
              >
                {resource.name}
              </li>
            ))}
          </ul>
        </DialogHeader>
        <DialogBody>
          {/* No footer below, so the content carries the bottom gutter itself. */}
          <div className="pb-3">{open && <AddGrants busy={batch.isPending} onAdd={add} />}</div>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}

function BySubject() {
  const { t } = useTranslation(['app', 'common'])
  const [subject, setSubject] = useState<PickedSubject | null>(null)

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <section className="flex flex-col gap-2">
        <p className="system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.portalAccess.center.pickSubject'], { ns: 'common' })}
        </p>
        <SubjectPicker
          selected={subject ? [subject] : []}
          // One subject at a time: the newest pick replaces the last.
          onChange={(selected) => setSubject(selected.at(-1) ?? null)}
        />
      </section>
      <section>{subject && <Holdings subject={subject} />}</section>
    </div>
  )
}

function Holdings({ subject }: { subject: PickedSubject }) {
  const { t } = useTranslation(['app', 'common'])
  const kindLabel = useKindLabel()
  const holdings = useQuery(subjectHoldingsQueryOptions(subject.subject_type, subject.subject_id))
  const batch = useBatch()

  const change = (holding: SubjectHolding, level: GrantLevel) =>
    batch.mutate({
      resources: [{ kind: holding.kind, id: holding.resource_id }],
      grants: [
        {
          subject_type: holding.subject_type,
          subject_id: holding.subject_id,
          include_descendants: holding.include_descendants,
          expires_at: holding.expires_at,
          level,
        },
      ],
    })
  const revoke = (holding: SubjectHolding) =>
    batch.mutate({
      resources: [{ kind: holding.kind, id: holding.resource_id }],
      remove: [{ subject_type: holding.subject_type, subject_id: holding.subject_id }],
    })

  if (holdings.isPending)
    return (
      <p className="system-sm-regular text-text-tertiary">
        {t(($) => $.loading, { ns: 'common' })}
      </p>
    )
  if (holdings.isError)
    return (
      <div role="alert" className="flex items-center gap-3 system-sm-regular">
        {t(($) => $['staffos.portalAccess.failed'], { ns: 'common' })}
        <Button size="small" onClick={() => void holdings.refetch()}>
          {t(($) => $['operation.retry'], { ns: 'common' })}
        </Button>
      </div>
    )

  return (
    <div className="flex flex-col gap-3">
      <h2 className="system-md-semibold text-text-primary">{subject.subject_name}</h2>
      {holdings.data.length === 0 ? (
        <p className="system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.portalAccess.center.holdingsEmpty'], { ns: 'common' })}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {holdings.data.map((holding) => (
            <li
              key={refKey(holding.kind, holding.resource_id)}
              className="flex flex-wrap items-center gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg px-4 py-3"
            >
              <span className="rounded-md bg-background-section px-1.5 py-0.5 system-xs-medium text-text-tertiary">
                {kindLabel(holding.kind)}
              </span>
              <span className="min-w-0 flex-1 truncate system-sm-medium text-text-primary">
                {holding.resource_name}
              </span>
              <SegmentedControl<GrantLevel>
                aria-label={t(($) => $['staffos.portalAccess.level'], { ns: 'common' })}
                value={holding.level}
                disabled={batch.isPending}
                onValueChange={(level) => change(holding, level)}
              >
                {GRANT_LEVELS.map((level) => (
                  <SegmentedControlItem<GrantLevel> key={level} value={level}>
                    {levelLabel(t, level)}
                  </SegmentedControlItem>
                ))}
              </SegmentedControl>
              <Button variant="ghost" disabled={batch.isPending} onClick={() => revoke(holding)}>
                {t(($) => $['staffos.portalAccess.remove'], { ns: 'common' })}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
