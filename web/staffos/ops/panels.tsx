'use client'

import type { ReactNode } from 'react'
import type { Component, Live, Summary, Totals } from './api'
import { cn } from '@langgenius/dify-ui/cn'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { useTranslation } from 'react-i18next'
import { useOpsLabels } from './labels'

/**
 * [staffos] The operations overview's panels, apart from the chart and the table.
 *
 * Each takes the data its query returned, or `undefined` while loading, and owns its own empty
 * and error states, so one endpoint failing blanks one panel rather than the page.
 */

export function Panel({
  title,
  hint,
  extra,
  className,
  children,
}: {
  title: ReactNode
  hint?: ReactNode
  extra?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <section
      className={cn(
        'flex min-w-0 flex-col gap-3 rounded-xl border border-divider-subtle bg-components-panel-bg px-4 py-3.5',
        className,
      )}
    >
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h2 className="system-sm-semibold text-text-primary">{title}</h2>
        {hint ? <span className="system-xs-regular text-text-tertiary">{hint}</span> : null}
        {extra ? <div className="ms-auto">{extra}</div> : null}
      </header>
      {children}
    </section>
  )
}

export function LoadFailed() {
  const { t } = useTranslation(['app', 'common'])
  return (
    <p className="system-xs-regular text-text-tertiary">
      {t(($) => $['staffos.ops.loadFailed'], { ns: 'common' })}
    </p>
  )
}

const DOT: Record<string, 'success' | 'warning' | 'error' | 'disabled'> = {
  ok: 'success',
  slow: 'warning',
  down: 'error',
  unknown: 'disabled',
}

export function HealthStrip({ components, failed }: { components?: Component[]; failed: boolean }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()

  return (
    <section className="flex flex-wrap items-center gap-2 rounded-xl border border-divider-subtle bg-components-panel-bg px-4 py-2.5">
      <span className="me-1 system-xs-semibold text-text-tertiary">
        {t(($) => $['staffos.ops.health.title'], { ns: 'common' })}
      </span>
      {failed ? <LoadFailed /> : null}
      {(components ?? []).map((component) => {
        const detail =
          component.component === 'worker' && component.age_s !== undefined
            ? t(($) => $['staffos.ops.health.heartbeat'], {
                ns: 'common',
                duration: labels.duration(component.age_s),
              })
            : component.latency_ms !== null && component.status !== 'unknown'
              ? `${component.latency_ms}ms`
              : labels.componentStatusLabel(component.status)
        return (
          <span
            key={component.component}
            title={labels.componentStatusLabel(component.status)}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 system-xs-regular',
              component.status === 'ok' || component.status === 'unknown'
                ? 'bg-background-section text-text-secondary'
                : component.status === 'slow'
                  ? 'bg-state-warning-hover text-text-warning'
                  : 'bg-state-destructive-hover text-text-destructive',
            )}
          >
            <StatusDot status={DOT[component.status] ?? 'disabled'} size="small" />
            {labels.componentLabel(component.component)}
            <span className="text-text-tertiary tabular-nums">{detail}</span>
          </span>
        )
      })}
    </section>
  )
}

function Delta({
  current,
  previous,
  kind,
  higherIsBetter,
}: {
  current: number | null
  previous: number | null
  kind: 'ratio' | 'points' | 'seconds'
  higherIsBetter: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  if (current === null || previous === null || (kind === 'ratio' && previous === 0)) {
    return (
      <span className="system-xs-regular text-text-quaternary">
        {t(($) => $['staffos.ops.kpi.noPrevious'], { ns: 'common' })}
      </span>
    )
  }
  const diff = current - previous
  const arrow = diff > 0 ? '↑' : diff < 0 ? '↓' : '→'
  const text =
    kind === 'ratio'
      ? labels.percent(Math.abs(diff) / previous)
      : kind === 'points'
        ? t(($) => $['staffos.ops.kpi.points'], {
            ns: 'common',
            value: (Math.abs(diff) * 100).toFixed(1),
          })
        : labels.seconds(Math.abs(diff))
  const good = diff === 0 ? null : diff > 0 === higherIsBetter
  return (
    <span
      className={cn(
        'system-xs-regular tabular-nums',
        good === null ? 'text-text-tertiary' : good ? 'text-text-success' : 'text-text-destructive',
      )}
    >
      {t(($) => $['staffos.ops.kpi.vsPrevious'], { ns: 'common', delta: `${arrow} ${text}` })}
    </span>
  )
}

function Kpi({ label, value, footer }: { label: string; value: ReactNode; footer: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 px-4 py-3.5">
      <span className="system-xs-regular text-text-tertiary">{label}</span>
      <span className="text-[22px] leading-7 font-semibold whitespace-nowrap text-text-primary tabular-nums">
        {value}
      </span>
      {footer}
    </div>
  )
}

export function KpiRow({ summary, failed }: { summary?: Summary; failed: boolean }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const current = summary?.current
  const previous: Totals | undefined = summary?.previous
  const placeholder = failed ? '!' : '—'

  return (
    <section className="grid grid-cols-2 divide-divider-subtle overflow-hidden rounded-xl border border-divider-subtle bg-components-panel-bg md:grid-cols-3 xl:grid-cols-6 xl:divide-x">
      <Kpi
        label={t(($) => $['staffos.ops.kpi.runs'], { ns: 'common' })}
        value={current ? labels.number(current.runs) : placeholder}
        footer={
          <Delta
            current={current?.runs ?? null}
            previous={previous?.runs ?? null}
            kind="ratio"
            higherIsBetter
          />
        }
      />
      <Kpi
        label={t(($) => $['staffos.ops.kpi.successRate'], { ns: 'common' })}
        value={current ? labels.percent(current.success_rate) : placeholder}
        footer={
          <Delta
            current={current?.success_rate ?? null}
            previous={previous?.success_rate ?? null}
            kind="points"
            higherIsBetter
          />
        }
      />
      <Kpi
        label={t(($) => $['staffos.ops.kpi.p95'], { ns: 'common' })}
        value={current ? labels.seconds(current.p95) : placeholder}
        footer={
          <Delta
            current={current?.p95 ?? null}
            previous={previous?.p95 ?? null}
            kind="seconds"
            higherIsBetter={false}
          />
        }
      />
      <Kpi
        label={t(($) => $['staffos.ops.kpi.tokens'], { ns: 'common' })}
        value={current ? labels.compact(current.tokens) : placeholder}
        footer={
          <Delta
            current={current?.tokens ?? null}
            previous={previous?.tokens ?? null}
            kind="ratio"
            higherIsBetter
          />
        }
      />
      <Kpi
        label={t(($) => $['staffos.ops.kpi.activeSubjects'], { ns: 'common' })}
        value={current ? labels.number(current.active_subjects) : placeholder}
        footer={
          <span className="system-xs-regular text-text-tertiary">
            {current
              ? t(($) => $['staffos.ops.kpi.subjectsOf'], {
                  ns: 'common',
                  total: labels.number(current.total_subjects),
                })
              : null}
          </span>
        }
      />
      <Kpi
        label={t(($) => $['staffos.ops.kpi.activeUsers'], { ns: 'common' })}
        value={
          current
            ? current.active_users === null
              ? '—'
              : labels.number(current.active_users)
            : placeholder
        }
        footer={
          <span className="system-xs-regular text-text-tertiary">
            {current?.active_users === null
              ? t(($) => $['staffos.ops.kpi.usersWeekOnly'], { ns: 'common' })
              : null}
          </span>
        }
      />
    </section>
  )
}

function NowTile({
  label,
  value,
  detail,
  tone,
}: {
  label: string
  value: ReactNode
  detail?: ReactNode
  tone?: 'warning'
}) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 rounded-lg bg-background-section px-3 py-2.5">
      <span className="system-xs-regular text-text-tertiary">{label}</span>
      <span className="text-[22px] leading-7 font-semibold text-text-primary tabular-nums">
        {value}
      </span>
      <span
        className={cn(
          'truncate system-xs-regular',
          tone === 'warning' ? 'text-text-warning' : 'text-text-tertiary',
        )}
      >
        {detail ?? ' '}
      </span>
    </div>
  )
}

export function NowPanel({ live, failed }: { live?: Live; failed: boolean }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const now = live?.generated_at ?? 0
  const waitedFor = (since: number | null) =>
    since === null
      ? undefined
      : t(($) => $['staffos.ops.now.oldest'], {
          ns: 'common',
          duration: labels.duration(now - since),
        })
  const queues = live?.queues
  const longest = Math.max(1, ...(queues ?? []).map((queue) => queue.length))

  return (
    <Panel
      title={t(($) => $['staffos.ops.now.title'], { ns: 'common' })}
      hint={t(($) => $['staffos.ops.now.hint'], { ns: 'common' })}
    >
      {failed && !live ? <LoadFailed /> : null}
      {live ? (
        <>
          <div className="grid grid-cols-2 gap-2.5">
            <NowTile
              label={t(($) => $['staffos.ops.now.running'], { ns: 'common' })}
              value={labels.number(live.workflows.running + live.managed.running)}
              detail={t(($) => $['staffos.ops.now.runningDetail'], {
                ns: 'common',
                workflows: live.workflows.running,
                managed: live.managed.running,
              })}
            />
            <NowTile
              label={t(($) => $['staffos.ops.now.queued'], { ns: 'common' })}
              value={labels.number(live.managed.queued_turns)}
              detail={waitedFor(live.managed.oldest_queued_at)}
            />
            <NowTile
              label={t(($) => $['staffos.ops.now.humanInput'], { ns: 'common' })}
              value={labels.number(live.human_input.waiting)}
              detail={waitedFor(live.human_input.oldest_at)}
              tone={live.human_input.waiting ? 'warning' : undefined}
            />
            <NowTile
              label={t(($) => $['staffos.ops.now.stuck'], { ns: 'common' })}
              value={labels.number(live.workflows.stuck_total)}
              detail={
                live.workflows.paused
                  ? t(($) => $['staffos.ops.now.paused'], {
                      ns: 'common',
                      count: live.workflows.paused,
                    })
                  : t(($) => $['staffos.ops.now.stuckHint'], { ns: 'common' })
              }
              tone={live.workflows.stuck_total ? 'warning' : undefined}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <span className="system-xs-medium text-text-tertiary">
              {t(($) => $['staffos.ops.now.queues'], { ns: 'common' })}
            </span>
            {queues === null ? (
              <span className="system-xs-regular text-text-quaternary">
                {t(($) => $['staffos.ops.now.queuesUnavailable'], { ns: 'common' })}
              </span>
            ) : (
              (queues ?? []).map((queue) => (
                <div
                  key={queue.queue}
                  className="grid grid-cols-[minmax(0,9rem)_1fr_3rem] items-center gap-2"
                >
                  <span className="truncate font-mono text-xs text-text-secondary">
                    {queue.queue}
                  </span>
                  <span className="h-1.5 overflow-hidden rounded-full bg-divider-subtle">
                    <span
                      className="block h-1.5 rounded-full bg-text-accent"
                      style={{ width: `${(queue.length / longest) * 100}%` }}
                    />
                  </span>
                  <span className="text-end system-xs-regular text-text-secondary tabular-nums">
                    {labels.number(queue.length)}
                  </span>
                </div>
              ))
            )}
          </div>
        </>
      ) : null}
    </Panel>
  )
}
