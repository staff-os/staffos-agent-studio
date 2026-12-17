'use client'

import type { MarketSkill } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Drawer,
  DrawerBackdrop,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerTitle,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import {
  Select,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectList,
  SelectPopup,
  SelectPortal,
  SelectPositioner,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useDebouncedValue } from 'foxact/use-debounced-value'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/app/components/base/search-input'
import { toast } from '@/app/notifications'
import Link from '@/next/link'
import {
  installMarketSkill,
  invalidateMarketQueries,
  marketSkillDetailQueryOptions,
  marketSkillsQueryOptions,
} from './api'
import { useMarketErrorText } from './errors'

/**
 * [staffos] The skill market: SkillHub's skills, searched and installed from the skills page.
 *
 * What the list shows is what the person may see in SkillHub -- the backend asks with their
 * portal session. Installing makes an ordinary workspace skill (tagged「技能市场」), so everything
 * after that -- editing, publishing, binding to Agents -- is the skill pages' own.
 */

type Coordinate = { namespace: string; slug: string }

const coordinateKey = ({ namespace, slug }: Coordinate) => `${namespace}/${slug}`

function MarketList({
  q,
  selected,
  onSelect,
}: {
  q: string
  selected: Coordinate | null
  onSelect: (skill: MarketSkill) => void
}) {
  const { t } = useTranslation(['common'])
  const errorText = useMarketErrorText()
  const search = useInfiniteQuery(marketSkillsQueryOptions(q))
  const items = search.data?.pages.flatMap((page) => page.items) ?? []

  if (search.isPending)
    return <p className="p-4 system-sm-regular text-text-tertiary">{t(($) => $.loading)}</p>
  if (search.isError)
    return (
      <div className="flex flex-col items-start gap-2 p-4">
        <p role="alert" className="system-sm-regular text-text-destructive-secondary">
          {errorText(search.error)}
        </p>
        <Button size="small" onClick={() => void search.refetch()}>
          {t(($) => $['staffos.skillMarket.retry'])}
        </Button>
      </div>
    )
  if (items.length === 0)
    return (
      <p className="p-4 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.skillMarket.empty'])}
      </p>
    )

  return (
    <ul className="flex flex-col gap-1 p-2">
      {items.map((item) => {
        const active = selected !== null && coordinateKey(selected) === coordinateKey(item)
        return (
          <li key={coordinateKey(item)}>
            <button
              type="button"
              aria-current={active || undefined}
              className={cn(
                'flex w-full flex-col gap-1 rounded-lg px-3 py-2 text-start hover:bg-state-base-hover',
                active && 'bg-state-base-hover',
              )}
              onClick={() => onSelect(item)}
            >
              <span className="flex min-w-0 items-center gap-2">
                <span className="truncate system-sm-semibold text-text-secondary">
                  {item.display_name}
                </span>
                {item.install && (
                  <span className="shrink-0 rounded-md bg-state-success-hover px-1.5 system-2xs-medium text-text-success">
                    {t(($) => $['staffos.skillMarket.installed'])}
                  </span>
                )}
              </span>
              <span className="truncate font-mono text-xs text-text-quaternary">
                @{item.namespace}/{item.slug}
                {item.latest_version ? ` · v${item.latest_version}` : ''}
              </span>
              {item.summary && (
                <span className="line-clamp-2 system-xs-regular text-text-tertiary">
                  {item.summary}
                </span>
              )}
            </button>
          </li>
        )
      })}
      {search.hasNextPage && (
        <li className="p-2">
          <Button
            size="small"
            className="w-full"
            loading={search.isFetchingNextPage}
            onClick={() => void search.fetchNextPage()}
          >
            {t(($) => $['staffos.skillMarket.loadMore'])}
          </Button>
        </li>
      )}
    </ul>
  )
}

function MarketDetail({
  coordinate,
  canEdit,
  onInstalled,
}: {
  coordinate: Coordinate
  canEdit: boolean
  onInstalled: () => void
}) {
  const { t } = useTranslation(['common'])
  const queryClient = useQueryClient()
  const errorText = useMarketErrorText()
  const detail = useQuery(marketSkillDetailQueryOptions(coordinate.namespace, coordinate.slug))
  const [chosen, setChosen] = useState<string | null>(null)
  const install = useMutation({
    mutationFn: (version: string | undefined) => installMarketSkill({ ...coordinate, version }),
    onSuccess: (result) => {
      toast.success(
        t(($) => $['staffos.skillMarket.install.done'], {
          name: result.display_name,
          version: result.installed_version,
        }),
      )
      invalidateMarketQueries(queryClient)
      onInstalled()
    },
    onError: (error) => {
      toast.error(errorText(error))
    },
  })

  if (detail.isPending)
    return <p className="p-4 system-sm-regular text-text-tertiary">{t(($) => $.loading)}</p>
  if (detail.isError)
    return (
      <p role="alert" className="p-4 system-sm-regular text-text-destructive-secondary">
        {errorText(detail.error)}
      </p>
    )

  const skill = detail.data
  const versions = skill.versions.filter((version) => version.download_available)
  const version = chosen ?? skill.latest_version ?? versions[0]?.version ?? null
  const changelog = skill.versions.find((item) => item.version === version)?.changelog

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
      <header className="flex flex-col gap-1">
        <h3 className="title-md-semi-bold text-text-primary">{skill.display_name}</h3>
        <p className="font-mono text-xs text-text-quaternary">
          @{skill.namespace}/{skill.slug}
        </p>
        {skill.summary && <p className="system-sm-regular text-text-secondary">{skill.summary}</p>}
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.skillMarket.downloads'], { count: skill.download_count })}
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        {skill.install ? (
          <>
            <span className="rounded-md bg-state-success-hover px-2 py-1 system-xs-medium text-text-success">
              {t(($) => $['staffos.skillMarket.installedVersion'], {
                version: skill.install.installed_version,
              })}
            </span>
            <Link
              href={`/skills/${skill.install.skill_id}`}
              className="system-sm-medium text-text-accent hover:underline"
            >
              {t(($) => $['staffos.skillMarket.open'])}
            </Link>
          </>
        ) : (
          <>
            <Select<string>
              value={version ?? ''}
              onValueChange={(next) => next && setChosen(next)}
              disabled={versions.length === 0}
            >
              <SelectTrigger
                className="w-40"
                aria-label={t(($) => $['staffos.skillMarket.version'])}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectPortal>
                <SelectPositioner>
                  <SelectPopup>
                    <SelectList>
                      {versions.map((item) => (
                        <SelectItem key={item.version} value={item.version}>
                          <SelectItemText>v{item.version}</SelectItemText>
                          <SelectItemIndicator />
                        </SelectItem>
                      ))}
                    </SelectList>
                  </SelectPopup>
                </SelectPositioner>
              </SelectPortal>
            </Select>
            {canEdit && (
              <Button
                variant="primary"
                size="small"
                disabled={!version}
                loading={install.isPending}
                onClick={() => install.mutate(version ?? undefined)}
              >
                {t(($) => $['staffos.skillMarket.install.action'])}
              </Button>
            )}
          </>
        )}
      </div>

      {changelog && (
        <section className="flex flex-col gap-1">
          <h4 className="system-xs-medium-uppercase text-text-tertiary">
            {t(($) => $['staffos.skillMarket.changelog'])}
          </h4>
          <p className="system-sm-regular whitespace-pre-wrap text-text-secondary">{changelog}</p>
        </section>
      )}

      <section className="flex min-h-40 flex-col gap-1">
        <h4 className="system-xs-medium-uppercase text-text-tertiary">SKILL.md</h4>
        {skill.readme ? (
          <pre className="max-h-120 overflow-auto rounded-lg bg-background-section px-3 py-2 font-mono text-xs leading-5 whitespace-pre-wrap text-text-secondary">
            {skill.readme}
          </pre>
        ) : (
          <p className="system-sm-regular text-text-quaternary">
            {t(($) => $['staffos.skillMarket.noReadme'])}
          </p>
        )}
      </section>
    </div>
  )
}

export function SkillMarketDrawer({
  open,
  canEdit,
  onOpenChange,
  onInstalled,
}: {
  open: boolean
  canEdit: boolean
  onOpenChange: (open: boolean) => void
  onInstalled: () => void
}) {
  const { t } = useTranslation(['common'])
  const [keyword, setKeyword] = useState('')
  const q = useDebouncedValue(keyword.trim(), 300)
  const [selected, setSelected] = useState<Coordinate | null>(null)

  return (
    <Drawer open={open} modal swipeDirection="right" onOpenChange={onOpenChange}>
      <DrawerPortal>
        <DrawerBackdrop />
        <DrawerViewport>
          <DrawerPopup className="data-[swipe-direction=right]:top-16 data-[swipe-direction=right]:right-2 data-[swipe-direction=right]:bottom-3 data-[swipe-direction=right]:h-auto data-[swipe-direction=right]:w-240 data-[swipe-direction=right]:max-w-[calc(100vw-1rem)] data-[swipe-direction=right]:rounded-xl data-[swipe-direction=right]:border-r-[0.5px] data-[swipe-direction=right]:border-divider-subtle">
            <DrawerContent className="flex min-h-0 flex-1 flex-col p-0 pb-0">
              <div className="flex items-start justify-between gap-4 border-b-[0.5px] border-divider-subtle p-4">
                <div className="min-w-0">
                  <DrawerTitle className="truncate title-md-semi-bold text-text-primary">
                    {t(($) => $['staffos.skillMarket.title'])}
                  </DrawerTitle>
                  <p className="mt-0.5 system-xs-regular text-text-tertiary">
                    {t(($) => $['staffos.skillMarket.description'])}
                  </p>
                </div>
                <Button size="small" className="shrink-0" onClick={() => onOpenChange(false)}>
                  {t(($) => $['operation.close'])}
                </Button>
              </div>
              <div className="border-b-[0.5px] border-divider-subtle px-4 py-3">
                <SearchInput
                  aria-label={t(($) => $['staffos.skillMarket.searchPlaceholder'])}
                  className="h-8 w-full"
                  placeholder={t(($) => $['staffos.skillMarket.searchPlaceholder'])}
                  value={keyword}
                  onValueChange={setKeyword}
                />
              </div>
              <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
                <div className="min-h-0 overflow-y-auto border-e-[0.5px] border-divider-subtle">
                  <MarketList
                    q={q}
                    selected={selected}
                    onSelect={(item) => setSelected({ namespace: item.namespace, slug: item.slug })}
                  />
                </div>
                <div className="flex min-h-0 flex-col">
                  {selected ? (
                    <MarketDetail
                      key={coordinateKey(selected)}
                      coordinate={selected}
                      canEdit={canEdit}
                      onInstalled={onInstalled}
                    />
                  ) : (
                    <p className="p-4 system-sm-regular text-text-quaternary">
                      {t(($) => $['staffos.skillMarket.pick'])}
                    </p>
                  )}
                </div>
              </div>
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}
