'use client'

import type { Notification, OpsSettings, Severity, Thresholds } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { Switch } from '@langgenius/dify-ui/switch'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { opsKeys, saveSettings, settingsQueryOptions } from './api'
import { useOpsLabels } from './labels'
import { LoadFailed } from './panels'

/**
 * [staffos] Alert thresholds and email notifications for the workspace.
 *
 * Every threshold shows its default beside it, and the server stores only what differs from the
 * defaults (`api/staffos/ops/settings.py`), so "put it back" is typing the default in. Ranges are
 * enforced on the server; the inputs carry the same bounds so the browser says so first.
 *
 * Notifications are off until somebody turns them on: an alert email nobody asked for is the
 * fastest way to teach people to ignore alert emails.
 */

type Field = {
  key: keyof Thresholds
  min: number
  max: number
  step?: number
  /** Shown and typed as a percentage, stored as a fraction. */
  percent?: boolean
}

type Rule = { title: string; fields: (Field & { label: string })[] }

export function SettingsButton() {
  const { t } = useTranslation(['app', 'common'])
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>
        {t(($) => $['staffos.ops.settings.button'], { ns: 'common' })}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent backdropProps={{ forceRender: true }} className="w-160">
          <DialogHeader>
            <DialogTitle>{t(($) => $['staffos.ops.settings.title'], { ns: 'common' })}</DialogTitle>
          </DialogHeader>
          {open ? <SettingsBody onDone={() => setOpen(false)} /> : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

function SettingsBody({ onDone }: { onDone: () => void }) {
  const settings = useQuery(settingsQueryOptions())
  if (settings.isError)
    return (
      <DialogBody>
        <LoadFailed />
      </DialogBody>
    )
  if (!settings.data) return null
  return <SettingsForm settings={settings.data} onDone={onDone} />
}

function SettingsForm({ settings, onDone }: { settings: OpsSettings; onDone: () => void }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const queryClient = useQueryClient()
  const [thresholds, setThresholds] = useState<Thresholds>(settings.thresholds)
  const [notification, setNotification] = useState<Notification>(settings.notification)

  const save = useMutation({
    mutationFn: () => saveSettings({ thresholds, notification }),
    onSuccess: (saved) => {
      queryClient.setQueryData(opsKeys.plain('settings'), saved)
      void queryClient.invalidateQueries({ queryKey: opsKeys.all })
      toast.success(t(($) => $['staffos.ops.settings.saved'], { ns: 'common' }))
      onDone()
    },
    onError: () => toast.error(t(($) => $['staffos.ops.settings.saveFailed'], { ns: 'common' })),
  })

  const rules: Rule[] = [
    {
      title: t(($) => $['staffos.ops.settings.rule.failureSpike'], { ns: 'common' }),
      fields: [
        {
          key: 'failure_min',
          min: 1,
          max: 100_000,
          label: t(($) => $['staffos.ops.settings.field.failureMin'], { ns: 'common' }),
        },
        {
          key: 'failure_rate',
          min: 1,
          max: 100,
          percent: true,
          label: t(($) => $['staffos.ops.settings.field.failureRate'], { ns: 'common' }),
        },
      ],
    },
    {
      title: t(($) => $['staffos.ops.settings.rule.latencyRegression'], { ns: 'common' }),
      fields: [
        {
          key: 'latency_min_runs',
          min: 1,
          max: 100_000,
          label: t(($) => $['staffos.ops.settings.field.latencyMinRuns'], { ns: 'common' }),
        },
        {
          key: 'latency_factor',
          min: 1.1,
          max: 50,
          step: 0.1,
          label: t(($) => $['staffos.ops.settings.field.latencyFactor'], { ns: 'common' }),
        },
      ],
    },
    {
      title: t(($) => $['staffos.ops.settings.rule.stuckRun'], { ns: 'common' }),
      fields: [
        {
          key: 'stuck_minutes',
          min: 5,
          max: 10_080,
          label: t(($) => $['staffos.ops.settings.field.stuckMinutes'], { ns: 'common' }),
        },
        {
          key: 'stuck_factor',
          min: 1,
          max: 50,
          step: 0.1,
          label: t(($) => $['staffos.ops.settings.field.stuckFactor'], { ns: 'common' }),
        },
      ],
    },
    {
      title: t(($) => $['staffos.ops.settings.rule.backlogs'], { ns: 'common' }),
      fields: [
        {
          key: 'human_input_wait_minutes',
          min: 5,
          max: 43_200,
          label: t(($) => $['staffos.ops.settings.field.humanInputWait'], { ns: 'common' }),
        },
        {
          key: 'queue_backlog',
          min: 1,
          max: 10_000_000,
          label: t(($) => $['staffos.ops.settings.field.queueBacklog'], { ns: 'common' }),
        },
        {
          key: 'turn_wait_minutes',
          min: 1,
          max: 1440,
          label: t(($) => $['staffos.ops.settings.field.turnWait'], { ns: 'common' }),
        },
      ],
    },
  ]

  const shown = (field: Field, value: number) =>
    field.percent ? Math.round(value * 1000) / 10 : value
  const setField = (field: Field, raw: string) => {
    const value = Number(raw)
    if (!Number.isFinite(value)) return
    setThresholds((current) => ({ ...current, [field.key]: field.percent ? value / 100 : value }))
  }
  const chosen = notification.recipients
  const toggleRecipient = (id: string, on: boolean) => {
    const current = chosen ?? []
    setNotification({
      ...notification,
      recipients: on ? [...current, id] : current.filter((value) => value !== id),
    })
  }

  return (
    <>
      <DialogBody className="flex flex-col gap-6">
        <section className="flex flex-col gap-4">
          <h3 className="system-md-semibold text-text-primary">
            {t(($) => $['staffos.ops.settings.thresholds'], { ns: 'common' })}
          </h3>
          {rules.map((rule) => (
            <div key={rule.title} className="flex flex-col gap-2">
              <span className="system-sm-medium text-text-secondary">{rule.title}</span>
              {rule.fields.map((field) => (
                <label
                  key={field.key}
                  className="grid grid-cols-[1fr_7rem_auto] items-center gap-3 system-sm-regular text-text-secondary"
                >
                  <span>{field.label}</span>
                  <Input
                    type="number"
                    min={field.min}
                    max={field.max}
                    step={field.step ?? 1}
                    value={String(shown(field, thresholds[field.key]))}
                    onChange={(event) => setField(field, event.target.value)}
                  />
                  <span className="system-xs-regular whitespace-nowrap text-text-tertiary">
                    {t(($) => $['staffos.ops.settings.default'], {
                      ns: 'common',
                      value: shown(field, settings.defaults[field.key]),
                    })}
                  </span>
                </label>
              ))}
            </div>
          ))}
        </section>

        <section className="flex flex-col gap-3">
          <h3 className="system-md-semibold text-text-primary">
            {t(($) => $['staffos.ops.settings.notification'], { ns: 'common' })}
          </h3>
          <label className="flex items-center gap-3 system-sm-regular text-text-secondary">
            <Switch
              checked={notification.enabled}
              onCheckedChange={(enabled) => setNotification({ ...notification, enabled })}
            />
            {t(($) => $['staffos.ops.settings.notifyEnabled'], { ns: 'common' })}
          </label>
          {!settings.mail_ready ? (
            <p className="system-xs-regular text-text-warning">
              {t(($) => $['staffos.ops.settings.mailNotReady'], { ns: 'common' })}
            </p>
          ) : null}
          {notification.enabled ? (
            <>
              <div className="flex items-center gap-3 system-sm-regular text-text-secondary">
                <span>{t(($) => $['staffos.ops.settings.minSeverity'], { ns: 'common' })}</span>
                <SegmentedControl<Severity>
                  value={notification.min_severity}
                  onValueChange={(min_severity) =>
                    setNotification({ ...notification, min_severity })
                  }
                >
                  {(['critical', 'warning', 'info'] as const).map((severity) => (
                    <SegmentedControlItem<Severity> key={severity} value={severity}>
                      {labels.severityLabel(severity)}
                    </SegmentedControlItem>
                  ))}
                </SegmentedControl>
              </div>
              <div className="flex flex-col gap-2 system-sm-regular text-text-secondary">
                <label className="flex items-center gap-2">
                  <Checkbox
                    checked={chosen === null}
                    onCheckedChange={(all) =>
                      setNotification({
                        ...notification,
                        recipients: all ? null : settings.admins.map((admin) => admin.id),
                      })
                    }
                  />
                  {t(($) => $['staffos.ops.settings.allAdmins'], { ns: 'common' })}
                </label>
                {chosen !== null ? (
                  <ul className="flex flex-col gap-1.5 ps-6">
                    {settings.admins.map((admin) => (
                      <li key={admin.id}>
                        <label className="flex items-center gap-2">
                          <Checkbox
                            checked={chosen.includes(admin.id)}
                            onCheckedChange={(on) => toggleRecipient(admin.id, on)}
                          />
                          <span className="text-text-primary">{admin.name}</span>
                          <span className="system-xs-regular text-text-tertiary">
                            {admin.email}
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </>
          ) : null}
        </section>
      </DialogBody>
      <DialogFooter>
        <Button onClick={onDone}>{t(($) => $['operation.cancel'], { ns: 'common' })}</Button>
        <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>
          {t(($) => $['operation.save'], { ns: 'common' })}
        </Button>
      </DialogFooter>
    </>
  )
}
