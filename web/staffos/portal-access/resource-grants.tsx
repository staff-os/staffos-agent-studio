'use client'

import type { GrantLevel, GrantResourceKind, ResourceGrant, ResourceGrantsResponse } from './api'
import type { PickedSubject } from './subjects'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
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
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  errorStatus,
  GRANT_LEVELS,
  isNoPortalIdentity,
  managedResourcesQueryKey,
  resourceAccessQueryKey,
  resourceGrantsQueryKey,
  resourceGrantsQueryOptions,
  saveResourceGrants,
} from './api'
import { SubjectPicker } from './subject-picker'
import { levelLabel, subjectKey, subjectLabel, useOrgPaths } from './subjects'
import { WebAppAccessSection } from './webapp-access'

/**
 * [staffos] Who may see or change one App, Agent, Skill or knowledge base, when portal-access
 * manages access.
 *
 * Stands in for upstream's RBAC access-rules editor, which edits enterprise RBAC policies this
 * deployment does not run. Here the subjects are portal-access people and organizations, and each
 * carries one level: "can view" or "can edit" (what each means is the server's `LEVEL_KEYS`).
 *
 * Every change is saved at once, as SkillHub's grant panel does: the whole list goes back with
 * the version it was loaded at, and when somebody else saved in between the server refuses and
 * the list reloads instead of overwriting them. Only owners and workspace administrators reach
 * it -- the server refuses everyone else, and the entry points only show for them.
 *
 * Two shells around the same panel: a page (the access section of apps, agents and knowledge
 * bases) and a dialog (skills, and the resource access page). Apps and agents also show who may
 * open their published web app (`./webapp-access`), below the grants.
 */

const toDateInput = (iso: string | null) => {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** A date picked in the browser means "through the end of that day", in the browser's zone. */
const fromDateInput = (value: string) =>
  value ? new Date(`${value}T23:59:59`).toISOString() : null

type ResourceRef = { kind: GrantResourceKind; resourceId: string }

function GrantsIntro({ kind }: { kind: GrantResourceKind }) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <>
      {t(($) => $['staffos.portalAccess.description'], { ns: 'common' })}
      {kind === 'agents' && ` ${t(($) => $['staffos.portalAccess.agentHint'], { ns: 'common' })}`}
    </>
  )
}

export function PortalAccessResourceGrantsPage({ kind, resourceId }: ResourceRef) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-background-default-subtle">
      <header className="flex min-h-15.5 shrink-0 flex-col justify-center px-6 py-3">
        <h1 className="system-xl-semibold text-text-primary">
          {t(($) => $['staffos.portalAccess.title'], { ns: 'common' })}
        </h1>
        <p className="mt-0.5 system-sm-regular text-text-tertiary">
          <GrantsIntro kind={kind} />
        </p>
      </header>
      <main className="flex min-h-0 w-full max-w-240 flex-1 flex-col overflow-y-auto px-6 pt-6 pb-10 sm:ps-12.5 sm:pe-20">
        <GrantsPanel kind={kind} resourceId={resourceId} />
        <WebAppAccessSection kind={kind} resourceId={resourceId} />
      </main>
    </div>
  )
}

export function PortalAccessResourceGrantsDialog({
  kind,
  resourceId,
  resourceName,
  open,
  onOpenChange,
}: ResourceRef & {
  resourceName: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-200 max-w-[calc(100vw-2rem)]">
        <DialogHeader>
          <DialogTitle>
            {t(($) => $['staffos.portalAccess.title'], { ns: 'common' })}
            <span className="ms-2 system-md-regular text-text-tertiary">{resourceName}</span>
          </DialogTitle>
          <DialogDescription>
            <GrantsIntro kind={kind} />
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          {/* No footer below, so the content carries the bottom gutter itself. */}
          <div className="pb-3">
            {open && (
              <>
                <GrantsPanel kind={kind} resourceId={resourceId} />
                <WebAppAccessSection kind={kind} resourceId={resourceId} />
              </>
            )}
          </div>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}

/** A local administrator has no portal identity, and grants are read and given as one. */
export function NoPortalIdentityNotice() {
  const { t } = useTranslation(['app', 'common'])
  return (
    <p role="alert" className="py-8 system-sm-regular text-text-tertiary">
      {t(($) => $['staffos.portalAccess.noPortalIdentity'], { ns: 'common' })}
    </p>
  )
}

function GrantsPanel({ kind, resourceId }: ResourceRef) {
  const { t } = useTranslation(['app', 'common'])
  const grants = useQuery(resourceGrantsQueryOptions(kind, resourceId))

  if (grants.isPending) {
    return (
      <p className="system-sm-regular text-text-tertiary">
        {t(($) => $.loading, { ns: 'common' })}
      </p>
    )
  }
  if (isNoPortalIdentity(grants.error)) return <NoPortalIdentityNotice />
  if (grants.isError) {
    return (
      <div role="alert" className="flex items-center gap-3 py-8">
        <span>{t(($) => $['staffos.portalAccess.failed'], { ns: 'common' })}</span>
        <Button onClick={() => void grants.refetch()}>
          {t(($) => $['operation.retry'], { ns: 'common' })}
        </Button>
      </div>
    )
  }
  return <GrantsEditor kind={kind} resourceId={resourceId} loaded={grants.data} />
}

/** What a saved change answers with on failure: the server's message, or a generic one. */
async function failureMessage(error: unknown): Promise<string | undefined> {
  if (!(error instanceof Response)) return undefined
  return error
    .clone()
    .json()
    .then((body: { message?: string }) => body.message)
    .catch(() => undefined)
}

function GrantsEditor({
  kind,
  resourceId,
  loaded,
}: ResourceRef & { loaded: ResourceGrantsResponse }) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const queryKey = resourceGrantsQueryKey(kind, resourceId)
  const orgPaths = useOrgPaths()

  const save = useMutation({
    mutationFn: ({ grants }: { grants: ResourceGrant[]; done: string }) =>
      saveResourceGrants(kind, resourceId, { grants, version: loaded.version }),
    onSuccess: (saved, { done }) => {
      queryClient.setQueryData(queryKey, saved)
      void queryClient.invalidateQueries({ queryKey: resourceAccessQueryKey(kind, resourceId) })
      void queryClient.invalidateQueries({ queryKey: managedResourcesQueryKey() })
      toast.success(done)
    },
    onError: async (error) => {
      if (errorStatus(error) === 412) {
        toast.error(t(($) => $['staffos.portalAccess.conflict'], { ns: 'common' }))
        await queryClient.invalidateQueries({ queryKey })
        return
      }
      toast.error(
        (await failureMessage(error)) ||
          t(($) => $['staffos.portalAccess.saveFailed'], { ns: 'common' }),
      )
    },
  })
  const saved = t(($) => $['staffos.portalAccess.saved'], { ns: 'common' })

  const change = (index: number, update: Partial<ResourceGrant>) =>
    save.mutate({
      grants: loaded.grants.map((row, i) => (i === index ? { ...row, ...update } : row)),
      done: saved,
    })

  const granted = new Map(loaded.grants.map((row) => [subjectKey(row), row.level]))

  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-col gap-3">
        <h2 className="system-md-semibold text-text-primary">
          {t(($) => $['staffos.portalAccess.granted'], { ns: 'common', count: loaded.grants.length })}
        </h2>
        {loaded.grants.length === 0 ? (
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.portalAccess.empty'], { ns: 'common' })}
          </p>
        ) : (
          <ul className="flex flex-col gap-3">
            {loaded.grants.map((row, index) => (
              <li
                key={subjectKey(row)}
                className="flex flex-wrap items-center gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-4"
              >
                <span className="rounded-md bg-background-section px-1.5 py-0.5 system-xs-medium text-text-tertiary">
                  {row.subject_type === 'org'
                    ? t(($) => $['staffos.portalAccess.subjectOrg'], { ns: 'common' })
                    : t(($) => $['staffos.portalAccess.subjectUser'], { ns: 'common' })}
                </span>
                <span className="min-w-0 flex-1 truncate system-md-semibold text-text-primary">
                  {subjectLabel(row, orgPaths)}
                </span>
                <SegmentedControl<GrantLevel>
                  aria-label={t(($) => $['staffos.portalAccess.level'], { ns: 'common' })}
                  value={row.level}
                  disabled={save.isPending}
                  onValueChange={(level) => change(index, { level })}
                >
                  {GRANT_LEVELS.map((level) => (
                    <SegmentedControlItem<GrantLevel> key={level} value={level}>
                      {levelLabel(t, level)}
                    </SegmentedControlItem>
                  ))}
                </SegmentedControl>
                {row.subject_type === 'org' && (
                  <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
                    <Checkbox
                      checked={row.include_descendants}
                      disabled={save.isPending}
                      onCheckedChange={(checked) =>
                        change(index, { include_descendants: checked === true })
                      }
                    />
                    {t(($) => $['staffos.portalAccess.includeDescendants'], { ns: 'common' })}
                  </label>
                )}
                <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
                  {t(($) => $['staffos.portalAccess.expiresAt'], { ns: 'common' })}
                  <Input
                    type="date"
                    className="w-40"
                    disabled={save.isPending}
                    value={toDateInput(row.expires_at)}
                    onChange={(event) =>
                      change(index, { expires_at: fromDateInput(event.target.value) })
                    }
                  />
                </label>
                <Button
                  variant="ghost"
                  disabled={save.isPending}
                  onClick={() =>
                    save.mutate({
                      grants: loaded.grants.filter((_, i) => i !== index),
                      done: saved,
                    })
                  }
                >
                  {t(($) => $['staffos.portalAccess.remove'], { ns: 'common' })}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <AddGrants
        granted={granted}
        busy={save.isPending}
        onAdd={(picked, options) =>
          save.mutateAsync({
            grants: [
              ...loaded.grants,
              ...picked.map((subject) => ({
                ...subject,
                include_descendants: subject.subject_type === 'org' && options.includeDescendants,
                expires_at: options.expiresAt,
                level: options.level,
              })),
            ],
            done: t(($) => $['staffos.portalAccess.added'], { ns: 'common', count: picked.length }),
          })
        }
      />
    </div>
  )
}

export type AddOptions = {
  level: GrantLevel
  includeDescendants: boolean
  expiresAt: string | null
}

/** The picker with the options that apply to everything picked, and the button that adds them. */
export function AddGrants({
  granted,
  busy,
  onAdd,
}: {
  granted?: ReadonlyMap<string, GrantLevel>
  busy: boolean
  /** Resolves when the picks are saved; the picks are then cleared. */
  onAdd: (picked: PickedSubject[], options: AddOptions) => Promise<unknown>
}) {
  const { t } = useTranslation(['app', 'common'])
  const [picked, setPicked] = useState<PickedSubject[]>([])
  const [level, setLevel] = useState<GrantLevel>('view')
  const [includeDescendants, setIncludeDescendants] = useState(false)
  const [expires, setExpires] = useState('')

  return (
    <section className="flex flex-col gap-4 border-t border-divider-subtle pt-6">
      <h2 className="system-md-semibold text-text-primary">
        {t(($) => $['staffos.portalAccess.addTitle'], { ns: 'common' })}
      </h2>
      <SubjectPicker selected={picked} onChange={setPicked} granted={granted} disabled={busy} />
      <div className="flex flex-wrap items-center gap-4">
        <SegmentedControl<GrantLevel>
          aria-label={t(($) => $['staffos.portalAccess.level'], { ns: 'common' })}
          value={level}
          onValueChange={setLevel}
        >
          {GRANT_LEVELS.map((value) => (
            <SegmentedControlItem<GrantLevel> key={value} value={value}>
              {levelLabel(t, value)}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>
        {picked.some((subject) => subject.subject_type === 'org') && (
          <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
            <Checkbox
              checked={includeDescendants}
              onCheckedChange={(checked) => setIncludeDescendants(checked === true)}
            />
            {t(($) => $['staffos.portalAccess.includeDescendants'], { ns: 'common' })}
          </label>
        )}
        <label className="flex items-center gap-1.5 system-sm-regular text-text-secondary">
          {t(($) => $['staffos.portalAccess.expiresOptional'], { ns: 'common' })}
          <Input
            type="date"
            className="w-40"
            value={expires}
            onChange={(event) => setExpires(event.target.value)}
          />
        </label>
      </div>
      <div>
        <Button
          variant="primary"
          loading={busy}
          disabled={busy || picked.length === 0}
          onClick={() =>
            void onAdd(picked, { level, includeDescendants, expiresAt: fromDateInput(expires) })
              .then(() => {
                setPicked([])
                setIncludeDescendants(false)
                setExpires('')
              })
              .catch(() => undefined)
          }
        >
          {t(($) => $['staffos.portalAccess.addSelected'], { ns: 'common', count: picked.length })}
        </Button>
      </div>
    </section>
  )
}
