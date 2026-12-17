'use client'

import type { ManagedToken } from '../api'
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
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import { managedTokensQueryKey, revokeManagedToken, tokenState } from '../api'

/**
 * [staffos] One token, and the only thing that can be done to it.
 *
 * There is no edit: a credential's name is the only mutable thing about it and renaming one is
 * not worth a second endpoint. Revocation is the whole interaction, and it is irreversible, so
 * it goes behind a confirmation that names the token being revoked -- the rows differ only by a
 * name and a twelve-character prefix, which is exactly the situation where a misclick is likely
 * and expensive.
 */

const STATE_STYLES = {
  active: 'bg-util-colors-green-green-50 text-util-colors-green-green-600',
  revoked: 'bg-components-badge-bg-dimm text-text-tertiary',
  expired: 'bg-components-badge-bg-dimm text-text-tertiary',
} as const

type TokenRowProps = { token: ManagedToken }

export function TokenRow({ token }: TokenRowProps) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)

  const state = tokenState(token)
  const stateLabel = {
    active: t(($) => $['staffos.managed.tokens.state.active'], { ns: 'common' }),
    revoked: t(($) => $['staffos.managed.tokens.state.revoked'], { ns: 'common' }),
    expired: t(($) => $['staffos.managed.tokens.state.expired'], { ns: 'common' }),
  }[state]

  const revokeMutation = useMutation({
    mutationFn: () => revokeManagedToken(token.id),
    onSuccess: () => {
      setConfirming(false)
      toast.success(t(($) => $['staffos.managed.tokens.revoked'], { ns: 'common' }))
      queryClient.invalidateQueries({ queryKey: managedTokensQueryKey })
    },
  })

  /** An absolute instant read as "3 days ago"; absent is a state worth naming, not a blank cell. */
  const relative = (iso: string | null, absentKey: 'unused' | 'never') =>
    iso
      ? formatTimeFromNow(new Date(iso).getTime())
      : absentKey === 'unused'
        ? t(($) => $['staffos.managed.tokens.unused'], { ns: 'common' })
        : t(($) => $['staffos.managed.tokens.never'], { ns: 'common' })

  return (
    <>
      <tr className="border-b-[0.5px] border-divider-subtle last:border-b-0">
        {/* Titled because it truncates, and the name is how somebody tells one row from another
            when deciding which to revoke -- a prefix cannot answer that. */}
        <td
          title={token.name}
          className="max-w-0 truncate py-3 pe-4 system-sm-medium text-text-secondary"
        >
          {token.name}
        </td>
        <td className="py-3 pe-4 font-mono text-xs text-text-tertiary">{token.prefix}&hellip;</td>
        <td className="py-3 pe-4">
          <span
            className={`inline-flex items-center rounded-md px-2 py-0.5 system-2xs-medium-uppercase ${STATE_STYLES[state]}`}
          >
            {stateLabel}
          </span>
        </td>
        <td className="py-3 pe-4 system-sm-regular text-text-tertiary">
          {relative(token.last_used_at, 'unused')}
        </td>
        <td className="py-3 pe-4 system-sm-regular text-text-tertiary">
          {relative(token.expires_at, 'never')}
        </td>
        <td className="py-3 text-end">
          {/* Revoking twice is a no-op on the server, but offering it says the first one failed. */}
          {state !== 'revoked' && (
            <Button size="small" onClick={() => setConfirming(true)}>
              {t(($) => $['staffos.managed.tokens.revoke'], { ns: 'common' })}
            </Button>
          )}
        </td>
      </tr>

      <AlertDialog open={confirming} onOpenChange={(open) => !open && setConfirming(false)}>
        <AlertDialogContent backdropProps={{ forceRender: true }}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['staffos.managed.tokens.revokeTitle'], {
                ns: 'common',
                name: token.name,
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['staffos.managed.tokens.revokeHint'], { ns: 'common' })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancelButton>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              disabled={revokeMutation.isPending}
              onClick={() => revokeMutation.mutate()}
            >
              {t(($) => $['staffos.managed.tokens.revoke'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
