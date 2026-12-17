'use client'

import type { ExportVersion, MigrationTaskDetail, Resolution, ResourceType } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { Input } from '@langgenius/dify-ui/input'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useDeferredValue, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  createExport,
  migrationKeys,
  resolutionQueryOptions,
  resourceTreeQueryOptions,
} from './api'
import { Tag } from './badges'
import { useMigrationLabels } from './labels'

/**
 * [staffos] The export side: every app, agent and skill in this workspace as a tree, a selection,
 * and -- next to it -- what the selection will actually carry.
 *
 * The right-hand column is the server's own closure (`POST /migration/resolve`), not a guess made
 * here: what a resource needs is read from its DSL, its bindings and its tools, and only the
 * server has those. So what is listed there is exactly what the package will hold.
 *
 * Knowledge bases are shown, disabled, because they are part of the tree a person expects to see
 * and leaving them out reads as "forgotten". They are not migrated (documents would have to be
 * re-indexed), and a selection that references one says so on the right.
 */

type Group = 'apps' | 'agents' | 'skills'

type Row = {
  key: string
  name: string
  hint: string
  published: boolean
}

const GROUP_TYPES: Record<Group, ResourceType> = { apps: 'app', agents: 'agent', skills: 'skill' }

export function ExportPanel({ onCreated }: { onCreated: (task: MigrationTaskDetail) => void }) {
  const { t } = useTranslation(['app', 'common'])
  const { typeLabel } = useMigrationLabels()
  const queryClient = useQueryClient()
  const [version, setVersion] = useState<ExportVersion>('published')
  const [includeSecrets, setIncludeSecrets] = useState(false)
  // On by default: in a fresh environment a knowledge base matched by name is one that is not there.
  const [includeDatasets, setIncludeDatasets] = useState(true)
  const [keyword, setKeyword] = useState('')
  const [collapsed, setCollapsed] = useState<ReadonlySet<Group>>(() => new Set())
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set())
  const deferredKeyword = useDeferredValue(keyword.trim().toLowerCase())

  const tree = useQuery(resourceTreeQueryOptions(version))
  const keys = useMemo(() => [...selected], [selected])
  const resolution = useQuery(resolutionQueryOptions(version, keys, includeDatasets))

  const groups = useMemo(() => {
    const data = tree.data
    const rows: Record<Group, Row[]> = {
      apps: (data?.apps ?? []).map((app) => ({
        key: app.key,
        name: app.name,
        hint: app.mode,
        published: app.published,
      })),
      agents: (data?.agents ?? []).map((agent) => ({
        key: agent.key,
        name: agent.name,
        hint: agent.role,
        published: agent.published,
      })),
      skills: (data?.skills ?? []).map((skill) => ({
        key: skill.key,
        name: skill.name,
        hint: skill.skill_name,
        published: skill.published,
      })),
    }
    return rows
  }, [tree.data])

  const matches = (row: Row) =>
    !deferredKeyword ||
    row.name.toLowerCase().includes(deferredKeyword) ||
    row.hint.toLowerCase().includes(deferredKeyword)

  const exporting = useMutation({
    mutationFn: createExport,
    onSuccess: (task) => {
      void queryClient.invalidateQueries({ queryKey: migrationKeys.all })
      toast.success(t(($) => $['staffos.migration.export.started'], { ns: 'common' }))
      setSelected(new Set())
      onCreated(task)
    },
    onError: () =>
      toast.error(t(($) => $['staffos.migration.export.startFailed'], { ns: 'common' })),
  })

  const toggle = (key: string) =>
    setSelected((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  const toggleGroup = (rows: Row[], all: boolean) =>
    setSelected((previous) => {
      const next = new Set(previous)
      for (const row of rows) {
        if (all) next.delete(row.key)
        else next.add(row.key)
      }
      return next
    })

  const groupTitle = (group: Group) => typeLabel(GROUP_TYPES[group])

  return (
    <div className="flex min-h-0 flex-col gap-4 lg:flex-row">
      <section className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <SegmentedControl<ExportVersion>
            value={version}
            onValueChange={(value) => {
              setVersion(value)
              setSelected(new Set())
            }}
          >
            <SegmentedControlItem<ExportVersion> value="published">
              {t(($) => $['staffos.migration.export.published'], { ns: 'common' })}
            </SegmentedControlItem>
            <SegmentedControlItem<ExportVersion> value="draft">
              {t(($) => $['staffos.migration.export.draft'], { ns: 'common' })}
            </SegmentedControlItem>
          </SegmentedControl>
          <Input
            className="w-60"
            value={keyword}
            maxLength={64}
            placeholder={t(($) => $['staffos.migration.export.search'], { ns: 'common' })}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <span className="ms-auto system-xs-regular text-text-tertiary">
            {t(($) => $['staffos.migration.export.selectedCount'], {
              ns: 'common',
              count: selected.size,
            })}
          </span>
        </div>

        <div className="overflow-hidden rounded-xl border border-divider-subtle bg-components-panel-bg">
          {tree.isPending ? (
            <p className="p-4 system-sm-regular text-text-tertiary">
              {t(($) => $.loading, { ns: 'common' })}
            </p>
          ) : tree.isError ? (
            <div role="alert" className="flex items-center gap-3 p-4 system-sm-regular">
              {t(($) => $['staffos.migration.loadFailed'], { ns: 'common' })}
              <Button size="small" onClick={() => void tree.refetch()}>
                {t(($) => $['operation.retry'], { ns: 'common' })}
              </Button>
            </div>
          ) : (
            <ul role="tree" aria-multiselectable>
              {(Object.keys(groups) as Group[]).map((group) => {
                const rows = groups[group].filter(matches)
                const picked = rows.filter((row) => selected.has(row.key)).length
                const all = rows.length > 0 && picked === rows.length
                const open = !collapsed.has(group) || !!deferredKeyword
                return (
                  <li key={group} role="treeitem" aria-expanded={open} aria-selected={all}>
                    <div className="flex items-center gap-2 border-b border-divider-subtle bg-background-section-burn px-3 py-2">
                      <button
                        type="button"
                        className="flex size-5 items-center justify-center rounded text-text-tertiary hover:bg-state-base-hover"
                        aria-label={groupTitle(group)}
                        onClick={() =>
                          setCollapsed((previous) => {
                            const next = new Set(previous)
                            if (next.has(group)) next.delete(group)
                            else next.add(group)
                            return next
                          })
                        }
                      >
                        <span
                          aria-hidden
                          className={
                            open
                              ? 'i-ri-arrow-down-s-line size-4'
                              : 'i-ri-arrow-right-s-line size-4'
                          }
                        />
                      </button>
                      <Checkbox
                        aria-label={groupTitle(group)}
                        checked={all}
                        indeterminate={picked > 0 && !all}
                        disabled={rows.length === 0}
                        onCheckedChange={() => toggleGroup(rows, all)}
                      />
                      <span className="system-sm-semibold text-text-secondary">
                        {groupTitle(group)}
                      </span>
                      <span className="system-xs-regular text-text-quaternary">
                        {picked > 0 ? `${picked} / ${rows.length}` : rows.length}
                      </span>
                    </div>
                    {open && (
                      <ul role="group">
                        {rows.length === 0 ? (
                          <li className="px-12 py-3 system-xs-regular text-text-quaternary">
                            {t(($) => $['staffos.migration.export.groupEmpty'], { ns: 'common' })}
                          </li>
                        ) : (
                          rows.map((row) => (
                            <li
                              key={row.key}
                              role="treeitem"
                              aria-selected={selected.has(row.key)}
                              className="flex items-center gap-2 border-b border-divider-subtle py-2 ps-10 pe-3 last:border-b-0 hover:bg-state-base-hover"
                            >
                              <Checkbox
                                aria-label={row.name}
                                checked={selected.has(row.key)}
                                onCheckedChange={() => toggle(row.key)}
                              />
                              <span className="min-w-0 truncate system-sm-medium text-text-primary">
                                {row.name}
                              </span>
                              {row.hint && (
                                <span className="truncate system-xs-regular text-text-quaternary">
                                  {row.hint}
                                </span>
                              )}
                              {version === 'published' && !row.published && (
                                <span className="ms-auto">
                                  <Tag tone="warning">
                                    {t(($) => $['staffos.migration.export.unpublished'], {
                                      ns: 'common',
                                    })}
                                  </Tag>
                                </span>
                              )}
                            </li>
                          ))
                        )}
                      </ul>
                    )}
                  </li>
                )
              })}
              <li role="treeitem" aria-disabled aria-selected={false}>
                <div className="flex items-center gap-2 bg-background-section-burn px-3 py-2 opacity-60">
                  <span
                    aria-hidden
                    className="i-ri-arrow-right-s-line size-4 text-text-quaternary"
                  />
                  <Checkbox aria-label="datasets" checked={false} disabled />
                  <span className="system-sm-semibold text-text-secondary">
                    {t(($) => $['staffos.migration.type.dataset'], { ns: 'common' })}
                  </span>
                  <Tag>
                    {t(($) => $['staffos.migration.export.datasetPending'], { ns: 'common' })}
                  </Tag>
                </div>
              </li>
            </ul>
          )}
        </div>
      </section>

      <aside className="flex w-full shrink-0 flex-col gap-3 lg:w-96">
        <div className="flex flex-col gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-4">
          <h2 className="system-md-semibold text-text-primary">
            {t(($) => $['staffos.migration.export.contents'], { ns: 'common' })}
          </h2>
          {selected.size === 0 ? (
            <p className="system-sm-regular text-text-tertiary">
              {t(($) => $['staffos.migration.export.nothingSelected'], { ns: 'common' })}
            </p>
          ) : resolution.isError ? (
            <p role="alert" className="system-sm-regular text-text-destructive-secondary">
              {t(($) => $['staffos.migration.export.resolveFailed'], { ns: 'common' })}
            </p>
          ) : !resolution.data ? (
            <p className="system-sm-regular text-text-tertiary">
              {t(($) => $.loading, { ns: 'common' })}
            </p>
          ) : (
            <ResolutionSummary resolution={resolution.data} busy={resolution.isFetching} />
          )}
        </div>

        <div className="flex flex-col gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-4">
          <label className="flex items-start gap-2 system-sm-regular text-text-secondary">
            <Checkbox
              className="mt-0.5"
              checked={includeDatasets}
              onCheckedChange={(checked) => setIncludeDatasets(checked === true)}
            />
            <span className="flex flex-col gap-0.5">
              {t(($) => $['staffos.migration.export.includeDatasets'], { ns: 'common' })}
              <span className="system-xs-regular text-text-tertiary">
                {includeDatasets
                  ? t(($) => $['staffos.migration.export.includeDatasetsHint'], { ns: 'common' })
                  : t(($) => $['staffos.migration.export.excludeDatasetsHint'], { ns: 'common' })}
              </span>
            </span>
          </label>
          <label className="flex items-start gap-2 system-sm-regular text-text-secondary">
            <Checkbox
              className="mt-0.5"
              checked={includeSecrets}
              onCheckedChange={(checked) => setIncludeSecrets(checked === true)}
            />
            <span className="flex flex-col gap-0.5">
              {t(($) => $['staffos.migration.export.includeSecrets'], { ns: 'common' })}
              <span className="system-xs-regular text-text-tertiary">
                {includeSecrets
                  ? t(($) => $['staffos.migration.export.includeSecretsWarning'], { ns: 'common' })
                  : t(($) => $['staffos.migration.export.includeSecretsHint'], { ns: 'common' })}
              </span>
            </span>
          </label>
          <Button
            variant="primary"
            disabled={selected.size === 0 || exporting.isPending}
            loading={exporting.isPending}
            onClick={() =>
              exporting.mutate({
                keys,
                version,
                include_secrets: includeSecrets,
                include_datasets: includeDatasets,
              })
            }
          >
            {t(($) => $['staffos.migration.export.start'], { ns: 'common' })}
          </Button>
        </div>
      </aside>
    </div>
  )
}

function ResolutionSummary({ resolution, busy }: { resolution: Resolution; busy: boolean }) {
  const { t } = useTranslation(['app', 'common'])
  const { typeLabel } = useMigrationLabels()
  const names = new Map(resolution.resources.map((resource) => [resource.key, resource.name]))
  const nameOf = (key: string) => names.get(key) ?? key
  const cascaded = resolution.resources.filter((resource) => !resource.selected)

  return (
    <div className="flex flex-col gap-3" aria-busy={busy}>
      <p className="system-sm-regular text-text-secondary">
        {t(($) => $['staffos.migration.export.closure'], {
          ns: 'common',
          selected: resolution.resources.length - cascaded.length,
          cascaded: cascaded.length,
        })}
      </p>
      {cascaded.length > 0 && (
        <ul className="flex max-h-72 flex-col gap-1.5 overflow-y-auto">
          {cascaded.map((resource) => (
            <li
              key={resource.key}
              className="flex flex-col gap-0.5 rounded-lg bg-background-section px-2.5 py-1.5"
            >
              <span className="flex items-center gap-1.5">
                <Tag tone="accent">{typeLabel(resource.type)}</Tag>
                <span className="truncate system-sm-medium text-text-primary">{resource.name}</span>
              </span>
              {resource.required_by.length > 0 && (
                <span className="truncate system-xs-regular text-text-tertiary">
                  {t(($) => $['staffos.migration.export.requiredBy'], {
                    ns: 'common',
                    names: resource.required_by.map(nameOf).join('、'),
                  })}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {resolution.resources
        .flatMap((resource) => resource.warnings.map((warning) => ({ key: resource.key, warning })))
        .map(({ key, warning }) => (
          <p
            key={`${key}:${warning}`}
            className="system-xs-regular text-util-colors-warning-warning-600"
          >
            {nameOf(key)}：{warning}
          </p>
        ))}
      {resolution.missing.length > 0 && (
        <Notice
          tone="warning"
          title={t(($) => $['staffos.migration.export.missing'], { ns: 'common' })}
        >
          {resolution.missing.map((item) => (
            <li key={item.key}>
              {item.key}
              {' ← '}
              {item.referenced_by.map(nameOf).join('、')}
            </li>
          ))}
        </Notice>
      )}
      {resolution.datasets.length > 0 && (
        <Notice title={t(($) => $['staffos.migration.export.datasets'], { ns: 'common' })}>
          {resolution.datasets.map((dataset) => (
            <li key={dataset.id}>
              {dataset.name || dataset.id}
              {' ← '}
              {dataset.referenced_by.map(nameOf).join('、')}
            </li>
          ))}
        </Notice>
      )}
      {resolution.mcp_providers.length > 0 && (
        <Notice title={t(($) => $['staffos.migration.export.mcp'], { ns: 'common' })}>
          {resolution.mcp_providers.map((provider) => (
            <li key={provider.id}>{provider.name || provider.id}</li>
          ))}
        </Notice>
      )}
    </div>
  )
}

export function Notice({
  title,
  tone = 'info',
  children,
}: {
  title: string
  tone?: 'info' | 'warning'
  children: React.ReactNode
}) {
  return (
    <div
      className={`rounded-lg p-3 ${
        tone === 'warning' ? 'bg-util-colors-warning-warning-50' : 'bg-background-section'
      }`}
    >
      <p
        className={`mb-1 system-xs-semibold ${
          tone === 'warning' ? 'text-util-colors-warning-warning-600' : 'text-text-secondary'
        }`}
      >
        {title}
      </p>
      <ul className="flex list-inside list-disc flex-col gap-0.5 system-xs-regular text-text-tertiary">
        {children}
      </ul>
    </div>
  )
}
