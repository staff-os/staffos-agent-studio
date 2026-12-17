'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { marketUpdatesQueryOptions, useSkillMarketEnabled } from './api'
import { SkillMarketDrawer } from './market-drawer'

/**
 * [staffos] The skill market's part of the skills page toolbar: the button that opens the market,
 * and the update check that runs every time the skill list is opened.
 *
 * The check lives here because the toolbar is mounted once per visit to the list; the cards read
 * its result (`SkillMarketCardBadge`). It runs for everyone who sees the list -- knowing a newer
 * version exists needs no edit right -- while the button is for those who may add skills.
 */
export function SkillMarketToolbarEntry({
  canEdit,
  onInstalled,
}: {
  canEdit: boolean
  onInstalled: () => void
}) {
  const { t } = useTranslation(['common'])
  const enabled = useSkillMarketEnabled()
  const [open, setOpen] = useState(false)
  useQuery({ ...marketUpdatesQueryOptions(), enabled, refetchOnMount: 'always' })
  if (!enabled || !canEdit) return null

  return (
    <>
      <Button className="h-8 gap-1 px-3" onClick={() => setOpen(true)}>
        <span aria-hidden className="i-ri-store-2-line size-4" />
        <span className="px-0.5 system-sm-medium">{t(($) => $['staffos.skillMarket.title'])}</span>
      </Button>
      <SkillMarketDrawer
        open={open}
        canEdit={canEdit}
        onOpenChange={setOpen}
        onInstalled={onInstalled}
      />
    </>
  )
}
