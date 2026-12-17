'use client'

import { DialogTrigger } from '@langgenius/dify-ui/dialog'
import { Kbd } from '@langgenius/dify-ui/kbd'
import { detectPlatform, formatForDisplay } from '@tanstack/react-hotkeys'
import { useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { gotoAnythingDialogHandle } from '@/app/components/goto-anything/handles'
import { GOTO_ANYTHING_HOTKEY } from '@/app/components/goto-anything/hotkeys'

/**
 * [staffos] The one entry point both audiences share.
 *
 * Someone building an app uses it to jump to the one they were editing; someone who only wants a
 * job done uses it to find an agent that does it. Rather than build a second search, this opens
 * the command palette the console already ships -- so it searches apps, knowledge bases and
 * commands, and stays correct as upstream adds sources to it.
 *
 * It is a full-width bar rather than the navigation's 32px button because on this page it is the
 * page's own affordance, not a utility tucked into the chrome. The hotkey is rendered from
 * `GOTO_ANYTHING_HOTKEY` rather than typed out, so it follows the palette if that ever moves.
 */

function noopSubscribe() {
  return () => {}
}

function getPlatformSnapshot() {
  return detectPlatform()
}

function getServerPlatformSnapshot(): ReturnType<typeof detectPlatform> {
  return 'linux'
}

export function HomeSearchBar() {
  const { t } = useTranslation(['app', 'common'])
  const displayPlatform = useSyncExternalStore(
    noopSubscribe,
    getPlatformSnapshot,
    getServerPlatformSnapshot,
  )
  const placeholder = t(($) => $['staffos.home.search.placeholder'], { ns: 'common' })

  return (
    <DialogTrigger
      handle={gotoAnythingDialogHandle}
      render={
        <button
          type="button"
          aria-label={placeholder}
          className="flex h-12 w-full items-center gap-3 rounded-xl border border-components-input-border-active bg-components-panel-bg px-4 text-start shadow-xs transition-colors hover:border-components-input-border-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        />
      }
    >
      <span aria-hidden className="i-ri-search-line size-5 shrink-0 text-text-tertiary" />
      <span className="min-w-0 flex-1 truncate body-md-regular text-text-placeholder">
        {placeholder}
      </span>
      <Kbd className="h-5 shrink-0 rounded-md border border-divider-deep bg-components-badge-bg-dimm px-1.5 py-0.5 system-2xs-medium-uppercase text-text-tertiary">
        {formatForDisplay(GOTO_ANYTHING_HOTKEY, { platform: displayPlatform, parts: true }).map(
          (key) => (
            <span key={key}>{key}</span>
          ),
        )}
      </Kbd>
    </DialogTrigger>
  )
}
