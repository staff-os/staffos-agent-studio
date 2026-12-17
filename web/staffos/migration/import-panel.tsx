'use client'

import type {
  ImportPlan,
  MigrationTaskDetail,
  PlanResource,
  ResourceSettings,
  Strategy,
} from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { Input } from '@langgenius/dify-ui/input'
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
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { formatFileSize } from '@/utils/format'
import {
  cancelImport,
  confirmImport,
  hasInputs,
  migrationKeys,
  taskQueryOptions,
  tasksQueryOptions,
  uploadErrorMessage,
  uploadPackage,
} from './api'
import { Tag } from './badges'
import { Notice } from './export-panel'
import { formatTimestamp, useMigrationLabels } from './labels'

/**
 * [staffos] The import side: upload a package, read what it would do here, choose, then run.
 *
 * Nothing is written on upload. The server opens the package, matches every resource against
 * this workspace and returns a plan (`staffos/migration/planner.py`); the task sits as "analyzed"
 * until somebody confirms it, so a plan can be left and picked up again from the list below the
 * upload box. Confirming sends one strategy per resource, limited to what the plan allowed.
 *
 * The defaults are the server's suggestion. The page only adds a way to set every resource that
 * already exists here in one go, because that is the decision a person actually makes about a
 * whole package -- "bring my changes over" or "leave what is there alone".
 *
 * Some resources take input as well (`PlanResource.inputs`): an MCP server's URL and header values
 * for this environment, which a package exported without secrets does not have and which often
 * differ between environments anyway, and the secret fields (an API key, typically) of a model
 * credential exported without secrets. They are sent with the confirmation and stored encrypted.
 */

/** Strategies that write a resource here, and so read what was typed in for it. */
const WRITING_STRATEGIES: Strategy[] = ['create', 'copy', 'overwrite']

const needsServerUrl = (resource: PlanResource, strategy: Strategy, settings?: ResourceSettings) =>
  resource.inputs?.server_url === 'required' &&
  (strategy === 'create' || strategy === 'copy') &&
  !settings?.server_url?.trim()

export function ImportPanel({ onStarted }: { onStarted: (taskId: string) => void }) {
  const [taskId, setTaskId] = useState<string | null>(null)

  return taskId ? (
    <PlanLoader
      key={taskId}
      taskId={taskId}
      onClose={() => setTaskId(null)}
      onStarted={(id) => {
        setTaskId(null)
        onStarted(id)
      }}
    />
  ) : (
    <Uploader onAnalyzed={setTaskId} />
  )
}

function Uploader({ onAnalyzed }: { onAnalyzed: (taskId: string) => void }) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const inputRef = useRef<HTMLInputElement>(null)
  const [progress, setProgress] = useState<number | null>(null)
  const [dragging, setDragging] = useState(false)
  // Analysed but unconfirmed imports, so a plan left half-read is one click away.
  const pending = useQuery(tasksQueryOptions('import', 1))
  const waiting = (pending.data?.data ?? []).filter((task) => task.status === 'analyzed')

  const send = async (file: File) => {
    if (!file.name.toLowerCase().endsWith('.zip')) {
      toast.error(t(($) => $['staffos.migration.import.notZip'], { ns: 'common' }))
      return
    }
    setProgress(0)
    try {
      const task = await uploadPackage(file, setProgress)
      void queryClient.invalidateQueries({ queryKey: migrationKeys.all })
      onAnalyzed(task.id)
    } catch (error) {
      toast.error(
        uploadErrorMessage(error) ??
          t(($) => $['staffos.migration.import.uploadFailed'], { ns: 'common' }),
      )
    } finally {
      setProgress(null)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div
        role="button"
        tabIndex={0}
        aria-disabled={progress !== null}
        className={`flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-6 py-12 text-center transition-colors ${
          dragging
            ? 'border-components-dropzone-border-accent bg-components-dropzone-bg-accent'
            : 'border-components-dropzone-border bg-components-dropzone-bg'
        }`}
        onClick={() => progress === null && inputRef.current?.click()}
        onKeyDown={(event) => {
          if ((event.key === 'Enter' || event.key === ' ') && progress === null)
            inputRef.current?.click()
        }}
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          const file = event.dataTransfer.files[0]
          if (file && progress === null) void send(file)
        }}
      >
        <span aria-hidden className="i-ri-upload-cloud-2-line size-8 text-text-tertiary" />
        {progress === null ? (
          <>
            <p className="system-md-medium text-text-secondary">
              {t(($) => $['staffos.migration.import.drop'], { ns: 'common' })}
            </p>
            <p className="system-xs-regular text-text-tertiary">
              {t(($) => $['staffos.migration.import.dropHint'], { ns: 'common' })}
            </p>
          </>
        ) : (
          <div className="flex w-72 flex-col gap-2">
            <p className="system-sm-regular text-text-secondary">
              {progress < 100
                ? t(($) => $['staffos.migration.import.uploading'], { ns: 'common', progress })
                : t(($) => $['staffos.migration.import.analyzing'], { ns: 'common' })}
            </p>
            <ProgressBar value={progress} />
          </div>
        )}
        <input
          ref={inputRef}
          type="file"
          accept=".zip,application/zip"
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void send(file)
          }}
        />
      </div>

      {waiting.length > 0 && (
        <div className="rounded-xl border border-divider-subtle bg-components-panel-bg">
          <p className="border-b border-divider-subtle px-4 py-2 system-xs-medium-uppercase text-text-tertiary">
            {t(($) => $['staffos.migration.import.waiting'], { ns: 'common' })}
          </p>
          <ul>
            {waiting.map((task) => (
              <li
                key={task.id}
                className="flex items-center gap-3 border-b border-divider-subtle px-4 py-2.5 last:border-b-0"
              >
                <span className="min-w-0 flex-1 truncate system-sm-medium text-text-primary">
                  {task.package_name || task.title}
                </span>
                <span className="system-xs-regular text-text-tertiary">
                  {formatTimestamp(task.created_at)}
                </span>
                <Button size="small" onClick={() => onAnalyzed(task.id)}>
                  {t(($) => $['staffos.migration.import.resume'], { ns: 'common' })}
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export function ProgressBar({ value }: { value: number }) {
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
      className="h-1.5 w-full overflow-hidden rounded-full bg-components-progress-bar-bg"
    >
      <div
        className="h-full rounded-full bg-components-progress-bar-progress-solid transition-[width]"
        style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
      />
    </div>
  )
}

function PlanLoader({
  taskId,
  onClose,
  onStarted,
}: {
  taskId: string
  onClose: () => void
  onStarted: (taskId: string) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const task = useQuery(taskQueryOptions(taskId))

  if (task.isPending)
    return (
      <p className="system-sm-regular text-text-tertiary">
        {t(($) => $.loading, { ns: 'common' })}
      </p>
    )
  if (task.isError || task.data.status !== 'analyzed' || !task.data.plan.resources) {
    return (
      <div role="alert" className="flex items-center gap-3 system-sm-regular text-text-secondary">
        {t(($) => $['staffos.migration.import.planGone'], { ns: 'common' })}
        <Button size="small" onClick={onClose}>
          {t(($) => $['operation.back'], { ns: 'common' })}
        </Button>
      </div>
    )
  }
  return (
    <PlanView
      task={task.data}
      plan={task.data.plan as ImportPlan}
      onClose={onClose}
      onStarted={onStarted}
    />
  )
}

/** Strategies a bulk choice may set; `create` and `auto` are never a choice to make in bulk. */
type BulkStrategy = 'overwrite' | 'copy' | 'skip'

function PlanView({
  task,
  plan,
  onClose,
  onStarted,
}: {
  task: MigrationTaskDetail
  plan: ImportPlan
  onClose: () => void
  onStarted: (taskId: string) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const { strategyLabel } = useMigrationLabels()
  const queryClient = useQueryClient()
  const [strategies, setStrategies] = useState<Record<string, Strategy>>(() =>
    Object.fromEntries(plan.resources.map((resource) => [resource.key, resource.suggested])),
  )
  const publishable = plan.package.options.version === 'published'
  // Off unless asked for: an import lands as drafts, so nothing live changes until somebody
  // publishes -- here, or later in the app itself.
  const [publish, setPublish] = useState(false)
  const names = new Map(plan.resources.map((resource) => [resource.key, resource.name]))
  const existing = plan.resources.filter((resource) => resource.match !== null)
  const overwritten = plan.resources
    .filter((resource) => strategies[resource.key] === 'overwrite')
    .map((resource) => resource.key)
  const overwriting = overwritten.length
  // The confirmation is for one set of resources: changing which ones are overwritten asks again.
  const overwriteSet = [...overwritten].sort().join(',')
  const [confirmedSet, setConfirmedSet] = useState<string | null>(null)
  const overwriteConfirmed = overwriting > 0 && confirmedSet === overwriteSet
  const source = plan.package.source
  const [settings, setSettings] = useState<Record<string, ResourceSettings>>({})
  const strategyOf = (resource: PlanResource) => strategies[resource.key] ?? resource.suggested
  const urlMissing = plan.resources.filter((resource) =>
    needsServerUrl(resource, strategyOf(resource), settings[resource.key]),
  )
  const updateSettings = (key: string, next: ResourceSettings) =>
    setSettings((previous) => ({ ...previous, [key]: { ...previous[key], ...next } }))

  const confirm = useMutation({
    mutationFn: () =>
      confirmImport(task.id, {
        strategies,
        publish: publishable && publish,
        confirm_overwrite: overwriteConfirmed,
        // Only what applies: typed-in values for a server that is reused here would go nowhere.
        settings: Object.fromEntries(
          plan.resources
            .filter(
              (resource) =>
                resource.inputs &&
                WRITING_STRATEGIES.includes(strategyOf(resource)) &&
                settings[resource.key],
            )
            .map((resource) => [resource.key, settings[resource.key]!]),
        ),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: migrationKeys.all })
      toast.success(t(($) => $['staffos.migration.import.started'], { ns: 'common' }))
      onStarted(task.id)
    },
    onError: () =>
      toast.error(t(($) => $['staffos.migration.import.startFailed'], { ns: 'common' })),
  })
  const cancel = useMutation({
    mutationFn: () => cancelImport(task.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: migrationKeys.all })
      onClose()
    },
  })

  const applyBulk = (strategy: BulkStrategy) =>
    setStrategies((previous) => {
      const next = { ...previous }
      for (const resource of existing) {
        if (resource.allowed.includes(strategy)) next[resource.key] = strategy
      }
      return next
    })

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start gap-4 rounded-xl border border-divider-subtle bg-components-panel-bg p-4">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <h2 className="truncate system-md-semibold text-text-primary">{task.package_name}</h2>
          <p className="system-xs-regular text-text-tertiary">
            {t(($) => $['staffos.migration.import.source'], {
              ns: 'common',
              workspace: source.tenant_name || source.tenant_id,
              by: source.exported_by || '-',
              at: new Date(source.exported_at).toLocaleString(),
            })}
          </p>
          <p className="flex flex-wrap items-center gap-1.5 system-xs-regular text-text-tertiary">
            <Tag tone="accent">
              {publishable
                ? t(($) => $['staffos.migration.export.published'], { ns: 'common' })
                : t(($) => $['staffos.migration.export.draft'], { ns: 'common' })}
            </Tag>
            {plan.package.options.include_secrets && (
              <Tag tone="warning">
                {t(($) => $['staffos.migration.import.withSecrets'], { ns: 'common' })}
              </Tag>
            )}
            {t(($) => $['staffos.migration.import.packageCounts'], {
              ns: 'common',
              resources: plan.package.resource_count,
              files: plan.package.file_count,
              size: formatFileSize(task.package_size ?? 0),
            })}
          </p>
        </div>
      </div>

      {plan.warnings.length > 0 && (
        <Notice
          tone="warning"
          title={t(($) => $['staffos.migration.import.warnings'], { ns: 'common' })}
        >
          {plan.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </Notice>
      )}
      {plan.plugins.missing.length > 0 && (
        <Notice
          tone="warning"
          title={t(($) => $['staffos.migration.import.missingPlugins'], { ns: 'common' })}
        >
          {plan.plugins.missing.map((dependency) => {
            const label =
              dependency.value.marketplace_plugin_unique_identifier ??
              dependency.value.plugin_unique_identifier ??
              dependency.value.github_plugin_unique_identifier ??
              dependency.value.repo ??
              dependency.type
            return <li key={`${dependency.type}:${label}`}>{label}</li>
          })}
        </Notice>
      )}
      {!plan.plugins.checked && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.migration.import.pluginsUnchecked'], { ns: 'common' })}
        </p>
      )}
      {plan.datasets.length > 0 && (
        <Notice title={t(($) => $['staffos.migration.import.datasets'], { ns: 'common' })}>
          {plan.datasets.map((dataset) => (
            <li key={dataset.id}>
              {dataset.name || dataset.id}
              {' → '}
              {dataset.target_name ? (
                dataset.target_name
              ) : (
                <span className="text-util-colors-warning-warning-600">
                  {t(($) => $['staffos.migration.import.datasetUnmatched'], { ns: 'common' })}
                </span>
              )}
            </li>
          ))}
        </Notice>
      )}
      {plan.mcp_providers.length > 0 && (
        <Notice title={t(($) => $['staffos.migration.export.mcp'], { ns: 'common' })}>
          {plan.mcp_providers.map((provider) => (
            <li key={provider.id}>{provider.name || provider.id}</li>
          ))}
        </Notice>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <span className="system-sm-medium text-text-secondary">
          {t(($) => $['staffos.migration.import.bulk'], { ns: 'common', count: existing.length })}
        </span>
        {(['overwrite', 'copy', 'skip'] as const).map((strategy) => (
          <Button
            key={strategy}
            size="small"
            disabled={existing.length === 0}
            onClick={() => applyBulk(strategy)}
          >
            {strategyLabel(strategy, true)}
          </Button>
        ))}
      </div>

      <div className="overflow-x-auto rounded-xl border border-divider-subtle bg-components-panel-bg">
        <table className="w-full min-w-200 system-sm-regular">
          <thead>
            <tr className="border-b border-divider-subtle text-start system-xs-medium-uppercase text-text-tertiary">
              <th className="px-4 py-2 font-medium">
                {t(($) => $['staffos.migration.import.resource'], { ns: 'common' })}
              </th>
              <th className="px-4 py-2 font-medium">
                {t(($) => $['staffos.migration.import.here'], { ns: 'common' })}
              </th>
              <th className="w-56 px-4 py-2 font-medium">
                {t(($) => $['staffos.migration.import.strategy'], { ns: 'common' })}
              </th>
            </tr>
          </thead>
          <tbody>
            {plan.resources.map((resource) => (
              <tr
                key={resource.key}
                className="border-b border-divider-subtle align-top last:border-b-0"
              >
                <td className="px-4 py-2.5">
                  {hasInputs(resource.inputs) &&
                  WRITING_STRATEGIES.includes(strategyOf(resource)) ? (
                    <div className="flex flex-col gap-2">
                      <ResourceHeading resource={resource} names={names} />
                      <SettingsInputs
                        resource={resource}
                        strategy={strategyOf(resource)}
                        value={settings[resource.key]}
                        onChange={(next) => updateSettings(resource.key, next)}
                      />
                    </div>
                  ) : (
                    <ResourceHeading resource={resource} names={names} />
                  )}
                </td>
                <td className="px-4 py-2.5">
                  <MatchCell resource={resource} />
                </td>
                <td className="px-4 py-2.5">
                  <StrategySelect
                    resource={resource}
                    value={strategyOf(resource)}
                    onChange={(value) =>
                      setStrategies((previous) => ({ ...previous, [resource.key]: value }))
                    }
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {urlMissing.length > 0 && (
        <p role="alert" className="system-xs-regular text-util-colors-warning-warning-600">
          {t(($) => $['staffos.migration.import.urlMissing'], {
            ns: 'common',
            names: urlMissing.map((resource) => resource.name).join('、'),
          })}
        </p>
      )}

      <div className="flex flex-col gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-4">
        <label className="flex items-start gap-2 system-sm-regular text-text-secondary">
          <Checkbox
            className="mt-0.5"
            checked={publishable && publish}
            disabled={!publishable}
            onCheckedChange={(checked) => setPublish(checked === true)}
          />
          <span className="flex flex-col gap-0.5">
            {t(($) => $['staffos.migration.import.publish'], { ns: 'common' })}
            <span className="system-xs-regular text-text-tertiary">
              {publishable
                ? t(($) => $['staffos.migration.import.publishHint'], { ns: 'common' })
                : t(($) => $['staffos.migration.import.publishDraft'], { ns: 'common' })}
            </span>
          </span>
        </label>
        {overwriting > 0 && (
          <label
            aria-label={t(($) => $['staffos.migration.import.confirmOverwrite'], {
              ns: 'common',
              count: overwriting,
            })}
            className="flex items-start gap-2 rounded-lg bg-util-colors-warning-warning-50 p-3 system-sm-regular text-text-secondary"
          >
            <Checkbox
              className="mt-0.5"
              checked={overwriteConfirmed}
              onCheckedChange={(checked) => setConfirmedSet(checked === true ? overwriteSet : null)}
            />
            <span className="flex flex-col gap-0.5">
              <span className="system-sm-medium text-util-colors-warning-warning-600">
                {t(($) => $['staffos.migration.import.confirmOverwrite'], {
                  ns: 'common',
                  count: overwriting,
                })}
              </span>
              <span className="system-xs-regular text-text-tertiary">
                {t(($) => $['staffos.migration.import.keepNote'], { ns: 'common' })}
              </span>
            </span>
          </label>
        )}
        <div className="flex justify-end gap-2">
          <Button disabled={cancel.isPending || confirm.isPending} onClick={() => cancel.mutate()}>
            {t(($) => $['staffos.migration.import.discard'], { ns: 'common' })}
          </Button>
          <Button onClick={onClose}>
            {t(($) => $['staffos.migration.import.later'], { ns: 'common' })}
          </Button>
          <Button
            variant="primary"
            loading={confirm.isPending}
            disabled={(overwriting > 0 && !overwriteConfirmed) || urlMissing.length > 0}
            onClick={() => confirm.mutate()}
          >
            {t(($) => $['staffos.migration.import.start'], { ns: 'common' })}
          </Button>
        </div>
      </div>
    </div>
  )
}

function ResourceHeading({
  resource,
  names,
}: {
  resource: PlanResource
  names: Map<string, string>
}) {
  const { t } = useTranslation(['app', 'common'])
  const { typeLabel } = useMigrationLabels()
  return (
    <div>
      <div className="flex items-center gap-1.5">
        <Tag tone="accent">{typeLabel(resource.type)}</Tag>
        <span className="truncate system-sm-medium text-text-primary">{resource.name}</span>
        {!resource.selected && (
          <Tag>{t(($) => $['staffos.migration.import.dependency'], { ns: 'common' })}</Tag>
        )}
      </div>
      {resource.required_by.length > 0 && (
        <p className="mt-0.5 truncate system-xs-regular text-text-quaternary">
          {t(($) => $['staffos.migration.export.requiredBy'], {
            ns: 'common',
            names: resource.required_by.map((key) => names.get(key) ?? key).join('、'),
          })}
        </p>
      )}
    </div>
  )
}

/**
 * An MCP server's URL and header values for this environment, or the missing secrets of a model
 * credential or custom tool; empty fields keep the package's (or, on overwrite, the target's) values.
 */
function SettingsInputs({
  resource,
  strategy,
  value,
  onChange,
}: {
  resource: PlanResource
  strategy: Strategy
  value: ResourceSettings | undefined
  onChange: (next: ResourceSettings) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  const inputs = resource.inputs ?? {}
  const required = needsServerUrl(resource, strategy, undefined)
  return (
    <div className="flex flex-col gap-2 rounded-lg bg-background-section p-3">
      {inputs.server_url && (
        <label className="flex flex-col gap-1">
          <span className="system-xs-medium text-text-secondary">
            {t(($) => $['staffos.migration.import.serverUrl'], { ns: 'common' })}
            {required && <span className="text-text-destructive-secondary"> *</span>}
          </span>
          <Input
            type="url"
            inputMode="url"
            autoComplete="off"
            maxLength={2048}
            value={value?.server_url ?? ''}
            aria-required={required}
            placeholder={
              inputs.server_url === 'required'
                ? t(($) => $['staffos.migration.import.serverUrlRequired'], { ns: 'common' })
                : t(($) => $['staffos.migration.import.serverUrlOptional'], { ns: 'common' })
            }
            onChange={(event) => onChange({ server_url: event.target.value })}
          />
        </label>
      )}
      {(inputs.headers ?? []).map((name) => (
        <label key={name} className="flex flex-col gap-1">
          <span className="system-xs-medium text-text-secondary">
            {t(($) => $['staffos.migration.import.headerValue'], { ns: 'common', name })}
          </span>
          <Input
            type="password"
            autoComplete="off"
            maxLength={4096}
            value={value?.headers?.[name] ?? ''}
            placeholder={t(($) => $['staffos.migration.import.headerOptional'], { ns: 'common' })}
            onChange={(event) =>
              onChange({ headers: { ...value?.headers, [name]: event.target.value } })
            }
          />
        </label>
      ))}
      {(inputs.credentials ?? []).map((name) => (
        <label key={name} className="flex flex-col gap-1">
          <span className="system-xs-medium text-text-secondary">
            {t(($) => $['staffos.migration.import.credentialValue'], { ns: 'common', name })}
          </span>
          <Input
            type="password"
            autoComplete="new-password"
            maxLength={4096}
            value={value?.credentials?.[name] ?? ''}
            placeholder={t(($) => $['staffos.migration.import.credentialPlaceholder'], {
              ns: 'common',
            })}
            onChange={(event) =>
              onChange({ credentials: { ...value?.credentials, [name]: event.target.value } })
            }
          />
        </label>
      ))}
    </div>
  )
}

function MatchCell({ resource }: { resource: PlanResource }) {
  const { t } = useTranslation(['app', 'common'])
  if (!resource.match) {
    return (
      <span className="system-xs-regular text-text-tertiary">
        {t(($) => $['staffos.migration.import.statusNew'], { ns: 'common' })}
      </span>
    )
  }
  const by = {
    lineage: t(($) => $['staffos.migration.import.byLineage'], { ns: 'common' }),
    id: t(($) => $['staffos.migration.import.byId'], { ns: 'common' }),
    name: t(($) => $['staffos.migration.import.byName'], { ns: 'common' }),
    provider: t(($) => $['staffos.migration.import.byProvider'], { ns: 'common' }),
  }[resource.match.by]
  return (
    <div className="flex flex-col gap-0.5">
      <span className="flex items-center gap-1.5">
        <Tag tone={resource.status === 'conflict' ? 'warning' : 'accent'}>{by}</Tag>
        <span className="truncate system-sm-regular text-text-secondary">
          {resource.match.target_name}
        </span>
      </span>
      {resource.match.updated_at && (
        <span className="system-xs-regular text-text-quaternary">
          {t(($) => $['staffos.migration.import.updatedAt'], {
            ns: 'common',
            at: formatTimestamp(resource.match.updated_at),
          })}
        </span>
      )}
      {resource.match.incompatible && (
        <span className="system-xs-regular text-util-colors-warning-warning-600">
          {resource.match.incompatible}
        </span>
      )}
      {resource.notes.map((note) => (
        <span key={note} className="system-xs-regular text-text-tertiary">
          {note}
        </span>
      ))}
    </div>
  )
}

function StrategySelect({
  resource,
  value,
  onChange,
}: {
  resource: PlanResource
  value: Strategy
  onChange: (value: Strategy) => void
}) {
  const { strategyLabel } = useMigrationLabels()
  const matched = resource.match !== null
  if (resource.allowed.length === 1) {
    return (
      <span className="system-sm-regular text-text-secondary">
        {strategyLabel(resource.allowed[0]!, matched)}
      </span>
    )
  }
  return (
    <Select<Strategy>
      value={value}
      onValueChange={(next) => next && onChange(next)}
      itemToStringLabel={(item) => strategyLabel(item, matched)}
      itemToStringValue={(item) => item}
    >
      <SelectTrigger aria-label={resource.name}>
        <SelectValue />
      </SelectTrigger>
      <SelectPortal>
        <SelectPositioner>
          <SelectPopup>
            <SelectList>
              {resource.allowed.map((strategy) => (
                <SelectItem key={strategy} value={strategy}>
                  <SelectItemText>{strategyLabel(strategy, matched)}</SelectItemText>
                  <SelectItemIndicator />
                </SelectItem>
              ))}
            </SelectList>
          </SelectPopup>
        </SelectPositioner>
      </SelectPortal>
    </Select>
  )
}
