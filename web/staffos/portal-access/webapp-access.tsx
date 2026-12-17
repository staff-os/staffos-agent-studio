'use client'

import type { TFunction } from 'i18next'
import type {
  GrantResourceKind,
  WebAppAccessKind,
  WebAppAccessMode,
  WebAppAccessResponse,
  WebAppAccessSubject,
} from './api'
import type { PickedSubject } from './subjects'
import { Button } from '@langgenius/dify-ui/button'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  errorStatus,
  saveWebAppAccess,
  webAppAccessQueryKey,
  webAppAccessQueryOptions,
} from './api'
import { SubjectPicker } from './subject-picker'
import { subjectKey, subjectLabel, useOrgPaths } from './subjects'

/**
 * [staffos] Who may open an App's published web app, under portal-access.
 *
 * Shown under the grants in the access dialog of apps and agents, and only where the backend holds
 * web apps to the portal (`STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED`, which the load answers as
 * `enforced`). Anything else -- the feature off, a local administrator, a load that failed --
 * renders nothing: the grants above already say what there is to say.
 *
 * Saved at once, like the grants: the mode and the list go back whole with the version they were
 * loaded at. The list is kept whatever the mode, and takes effect only under "specific".
 */
export function WebAppAccessSection({
  kind,
  resourceId,
}: {
  kind: GrantResourceKind
  resourceId: string
}) {
  if (kind !== 'apps' && kind !== 'agents') return null
  return <WebAppAccessLoader kind={kind} resourceId={resourceId} />
}

function WebAppAccessLoader({ kind, resourceId }: { kind: WebAppAccessKind; resourceId: string }) {
  const loaded = useQuery(webAppAccessQueryOptions(kind, resourceId))
  if (!loaded.data?.enforced) return null
  return <WebAppAccessEditor kind={kind} resourceId={resourceId} loaded={loaded.data} />
}

type Change = { mode?: WebAppAccessMode; subjects?: WebAppAccessSubject[]; done: string }

function WebAppAccessEditor({
  kind,
  resourceId,
  loaded,
}: {
  kind: WebAppAccessKind
  resourceId: string
  loaded: WebAppAccessResponse
}) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const queryKey = webAppAccessQueryKey(kind, resourceId)
  const orgPaths = useOrgPaths()
  const [picked, setPicked] = useState<PickedSubject[]>([])

  const save = useMutation({
    mutationFn: ({ mode, subjects }: Change) =>
      saveWebAppAccess(kind, resourceId, {
        access_mode: mode ?? loaded.access_mode,
        subjects: (subjects ?? loaded.subjects).map(
          ({ subject_type, subject_id, include_descendants, expires_at }) => ({
            subject_type,
            subject_id,
            include_descendants,
            expires_at,
          }),
        ),
        version: loaded.version,
      }),
    onSuccess: (saved, { done }) => {
      queryClient.setQueryData(queryKey, saved)
      toast.success(done)
    },
    onError: async (error) => {
      if (errorStatus(error) === 412) {
        toast.error(t(($) => $['staffos.portalAccess.conflict'], { ns: 'common' }))
        await queryClient.invalidateQueries({ queryKey })
        return
      }
      const message =
        error instanceof Response
          ? await error
              .clone()
              .json()
              .then((body: { message?: string }) => body.message)
              .catch(() => undefined)
          : undefined
      toast.error(message || t(($) => $['staffos.portalAccess.saveFailed'], { ns: 'common' }))
    },
  })
  const saved = t(($) => $['staffos.portalAccess.saved'], { ns: 'common' })
  const listed = new Set(loaded.subjects.map(subjectKey))

  return (
    <section className="mt-8 flex flex-col gap-4 border-t border-divider-subtle pt-6">
      <div>
        <h2 className="system-md-semibold text-text-primary">
          {t(($) => $['staffos.portalAccess.webapp.title'], { ns: 'common' })}
        </h2>
        <p className="mt-1 system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.portalAccess.webapp.description'], { ns: 'common' })}
        </p>
      </div>
      <SegmentedControl<WebAppAccessMode>
        aria-label={t(($) => $['staffos.portalAccess.webapp.title'], { ns: 'common' })}
        value={loaded.access_mode}
        disabled={save.isPending}
        onValueChange={(mode) => save.mutate({ mode, done: saved })}
      >
        {loaded.modes.map((mode) => (
          <SegmentedControlItem<WebAppAccessMode> key={mode} value={mode}>
            {modeLabel(t, mode)}
          </SegmentedControlItem>
        ))}
      </SegmentedControl>
      <p className="system-sm-regular text-text-secondary">{modeHint(t, loaded.access_mode)}</p>

      {loaded.access_mode === 'specific' && (
        <>
          {loaded.subjects.length === 0 ? (
            <p className="system-sm-regular text-text-tertiary">
              {t(($) => $['staffos.portalAccess.webapp.empty'], { ns: 'common' })}
            </p>
          ) : (
            <ul className="flex flex-col gap-2">
              {loaded.subjects.map((row) => (
                <li
                  key={subjectKey(row)}
                  className="flex items-center gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg px-4 py-2"
                >
                  <span className="rounded-md bg-background-section px-1.5 py-0.5 system-xs-medium text-text-tertiary">
                    {row.subject_type === 'org'
                      ? t(($) => $['staffos.portalAccess.subjectOrg'], { ns: 'common' })
                      : t(($) => $['staffos.portalAccess.subjectUser'], { ns: 'common' })}
                  </span>
                  <span className="min-w-0 flex-1 truncate system-sm-medium text-text-primary">
                    {subjectLabel(row, orgPaths)}
                  </span>
                  <Button
                    variant="ghost"
                    disabled={save.isPending}
                    onClick={() =>
                      save.mutate({
                        subjects: loaded.subjects.filter(
                          (other) => subjectKey(other) !== subjectKey(row),
                        ),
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
          <SubjectPicker selected={picked} onChange={setPicked} disabled={save.isPending} />
          <div>
            <Button
              variant="primary"
              loading={save.isPending}
              disabled={save.isPending || picked.length === 0}
              onClick={() => {
                const added = picked
                  .filter((subject) => !listed.has(subjectKey(subject)))
                  .map((subject) => ({
                    ...subject,
                    // An organization reaches everyone below it: the list says who may use an
                    // app, and "the department" nearly always means the department as a whole.
                    include_descendants: subject.subject_type === 'org',
                    expires_at: null,
                  }))
                void save
                  .mutateAsync({
                    subjects: [...loaded.subjects, ...added],
                    done: t(($) => $['staffos.portalAccess.added'], {
                      ns: 'common',
                      count: added.length,
                    }),
                  })
                  .then(() => setPicked([]))
                  .catch(() => undefined)
              }}
            >
              {t(($) => $['staffos.portalAccess.addSelected'], {
                ns: 'common',
                count: picked.length,
              })}
            </Button>
          </div>
        </>
      )}
    </section>
  )
}

function modeLabel(t: TFunction<readonly ['app', 'common']>, mode: WebAppAccessMode) {
  if (mode === 'public')
    return t(($) => $['staffos.portalAccess.webapp.modes.public'], { ns: 'common' })
  if (mode === 'specific')
    return t(($) => $['staffos.portalAccess.webapp.modes.specific'], { ns: 'common' })
  return t(($) => $['staffos.portalAccess.webapp.modes.organization'], { ns: 'common' })
}

function modeHint(t: TFunction<readonly ['app', 'common']>, mode: WebAppAccessMode) {
  if (mode === 'public')
    return t(($) => $['staffos.portalAccess.webapp.hints.public'], { ns: 'common' })
  if (mode === 'specific')
    return t(($) => $['staffos.portalAccess.webapp.hints.specific'], { ns: 'common' })
  return t(($) => $['staffos.portalAccess.webapp.hints.organization'], { ns: 'common' })
}
