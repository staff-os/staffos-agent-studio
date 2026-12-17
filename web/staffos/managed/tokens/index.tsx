'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonContainer, SkeletonRectangle, SkeletonRow } from '@/app/components/base/skeleton'
import { isSurfaceDisabled, managedTokensQueryOptions } from '../api'
import { ManagedNotice, ManagedSection } from '../section'
import { CreateTokenDialog } from './create-dialog'
import { TokenRow } from './token-row'

/**
 * [staffos] Workspace tokens for the Managed Agents API.
 *
 * These are the credentials for `/v1/managed` -- the surface in
 * `api/controllers/staffos/public_api.py` that an external program calls to run an agent. They
 * are workspace-scoped rather than per-user, because the caller is usually a pipeline rather
 * than a person, and they are minted and revoked here because there is nowhere else: the
 * endpoint that consumes them has no console of its own.
 *
 * Three empty-ish states, and they mean different things, so each says so rather than sharing
 * one "nothing here":
 *
 * - **Switched off.** `managed_agents_required` answers 404 when the feature is not enabled, on
 *   purpose: a deployment without it should be indistinguishable from one that never had it.
 *   That is a configuration fact to state, not an error to retry, which is why the query does
 *   not retry and why this branch is checked before the generic failure.
 * - **Nothing minted yet.** The surface is on and the list is empty -- the one state where the
 *   create button is the whole page.
 * - **Failed.** Anything else, which is worth naming as a failure rather than rendering as an
 *   empty list that quietly implies no tokens exist.
 */

function TokenListSkeleton() {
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
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
            <SkeletonRectangle className="h-4 w-1/6 animate-pulse" />
          </SkeletonRow>
        </SkeletonContainer>
      ))}
    </div>
  )
}

export default function ManagedTokensPage() {
  const { t } = useTranslation(['app', 'common'])
  const [creating, setCreating] = useState(false)
  const { data: tokens, isPending, isError, error } = useQuery(managedTokensQueryOptions())

  const disabled = isError && isSurfaceDisabled(error)

  const columnKeys = ['name', 'prefix', 'state', 'lastUsed', 'expires'] as const
  const columnLabel = {
    name: t(($) => $['staffos.managed.tokens.column.name'], { ns: 'common' }),
    prefix: t(($) => $['staffos.managed.tokens.column.prefix'], { ns: 'common' }),
    state: t(($) => $['staffos.managed.tokens.column.state'], { ns: 'common' }),
    lastUsed: t(($) => $['staffos.managed.tokens.column.lastUsed'], { ns: 'common' }),
    expires: t(($) => $['staffos.managed.tokens.column.expires'], { ns: 'common' }),
  }

  return (
    <ManagedSection
      title={t(($) => $['staffos.managed.tokens.title'], { ns: 'common' })}
      subtitle={t(($) => $['staffos.managed.tokens.subtitle'], { ns: 'common' })}
      action={
        // Hidden rather than disabled while the surface is off: a button that cannot ever work
        // is a question the page has already answered just below it.
        disabled ? undefined : (
          <Button variant="primary" className="shrink-0" onClick={() => setCreating(true)}>
            <span aria-hidden className="i-ri-add-line size-4" />
            {t(($) => $['staffos.managed.tokens.create'], { ns: 'common' })}
          </Button>
        )
      }
    >
      {isPending && <TokenListSkeleton />}

      {disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.disabled'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.disabledHint'], { ns: 'common' })}
        />
      )}

      {isError && !disabled && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.failed'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.failedHint'], { ns: 'common' })}
        />
      )}

      {tokens?.length === 0 && (
        <ManagedNotice
          title={t(($) => $['staffos.managed.tokens.empty'], { ns: 'common' })}
          hint={t(($) => $['staffos.managed.tokens.emptyHint'], { ns: 'common' })}
        />
      )}

      {!!tokens?.length && (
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
                <th scope="col" className="w-24" />
              </tr>
            </thead>
            <tbody>
              {tokens.map((token) => (
                <TokenRow key={token.id} token={token} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <CreateTokenDialog open={creating} onOpenChange={setCreating} />
    </ManagedSection>
  )
}
