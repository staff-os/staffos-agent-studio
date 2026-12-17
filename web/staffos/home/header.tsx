'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { AppListCreationDialog } from '@/app/components/apps/app-list-creation-modals'
import { AppListCreationModals } from '@/app/components/apps/app-list-creation-modals'
import { workspacePermissionKeysAtom } from '@/context/permission-state'
import { userProfileQueryOptions } from '@/features/account-profile/client'
import { consoleQuery } from '@/service/console'
import { hasPermission } from '@/utils/permission'

/**
 * [staffos] Greeting, one line of what is waiting, and the two ways to start something new.
 *
 * The greeting is by wall-clock hour on the viewer's machine, not by workspace timezone: it is a
 * pleasantry addressed to the person reading it, and getting it from their own clock is both
 * simpler and likelier to be right than deriving it from a server-side setting they never set.
 *
 * The modals are upstream's, mounted the way `app/components/apps/app-list-creation-modals.tsx`
 * mounts them -- including the blank/template round trip between them, which is what makes the
 * template dialog's "start from blank" go somewhere.
 */

/** Boundaries chosen to match how 早上 / 下午 / 晚上 are used, not astronomical noon. */
const MORNING_UNTIL = 12
const AFTERNOON_UNTIL = 18

const greetingKey = (hour: number) => {
  if (hour < MORNING_UNTIL) return 'staffos.home.greeting.morning' as const
  if (hour < AFTERNOON_UNTIL) return 'staffos.home.greeting.afternoon' as const
  return 'staffos.home.greeting.evening' as const
}

type HomeHeaderProps = {
  /** Undefined while the todo list is still loading or failed; the line then just omits a count. */
  pendingCount?: number
}

export function HomeHeader({ pendingCount }: HomeHeaderProps) {
  const { t } = useTranslation(['app', 'common'])
  const { data: profile } = useSuspenseQuery({
    ...userProfileQueryOptions(),
    select: (data) => data.profile,
  })
  // 1.17.1 replaced the workspace-role atoms with the permission key set: an editor is
  // whoever may create an app, which is the only thing this header does with the answer.
  const workspacePermissionKeys = useAtomValue(workspacePermissionKeysAtom)
  const canCreateApp = hasPermission(workspacePermissionKeys, 'app.create_and_management')
  const [creationDialog, setCreationDialog] = useState<AppListCreationDialog>(null)
  const queryClient = useQueryClient()
  // Read once, in a state initialiser: the clock is not a pure value, and a greeting that
  // rewrote itself at 18:00 under a reader who never reloaded would be a distraction anyway.
  const [key] = useState(() => greetingKey(new Date().getHours()))

  // Blank while the count is unknown. Saying "nothing is waiting on you" and then replacing it a
  // moment later with "6 items are" would be worse than a line that arrives late.
  const summary = () => {
    if (pendingCount === undefined) return null
    if (pendingCount === 0) return t(($) => $['staffos.home.summary.clear'], { ns: 'common' })

    return t(($) => $['staffos.home.summary.pending'], { ns: 'common', total: pendingCount })
  }

  return (
    <header className="flex items-end justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1.5">
        <h1 className="truncate title-4xl-semi-bold text-text-primary">
          {t(($) => $[key], { ns: 'common', name: profile.name })}
        </h1>
        {/* The min-height holds the line's space so the buttons beside it do not jump. */}
        <p className="min-h-5 body-md-regular text-text-secondary">{summary()}</p>
      </div>

      {canCreateApp && (
        <div className="flex shrink-0 items-center gap-2.5">
          <Button variant="secondary" size="large" onClick={() => setCreationDialog({ type: 'dsl' })}>
            <span aria-hidden className="me-1 i-ri-file-upload-line size-4" />
            {t(($) => $['staffos.home.actions.importDSL'], { ns: 'common' })}
          </Button>
          <Button variant="primary" size="large" onClick={() => setCreationDialog({ type: 'blank' })}>
            <span aria-hidden className="me-1 i-ri-add-line size-4" />
            {t(($) => $['staffos.home.actions.createApp'], { ns: 'common' })}
          </Button>
        </div>
      )}

      <AppListCreationModals
        canCreateApp={canCreateApp}
        defaultMode="workflow"
        dialog={creationDialog}
        onOpenBlank={() => setCreationDialog({ type: 'blank' })}
        onOpenTemplate={() => setCreationDialog({ type: 'template' })}
        onOpenChange={(open) => {
          if (open) return
          setCreationDialog(null)
          if (creationDialog?.type === 'dsl')
            void queryClient.invalidateQueries({ queryKey: consoleQuery.apps.recent.get.key() })
        }}
      />
    </header>
  )
}
