import type {
  Alert,
  ComponentStatus,
  OpsRange,
  Severity,
  SilenceMinutes,
  SubjectStatus,
} from './api'
import { useTranslation } from 'react-i18next'

/**
 * [staffos] Words and number formats the operations overview shares.
 *
 * One switch per vocabulary rather than template keys, as in `staffos/migration/labels.ts`, so
 * every key is spelled out where the type checker and the overlay's key check can see it.
 */

/** A round axis maximum: 1, 2 or 5 times a power of ten, at or above `value`. */
export const niceCeiling = (value: number) => {
  if (value <= 0) return 1
  const power = 10 ** Math.floor(Math.log10(value))
  for (const step of [1, 2, 5, 10]) {
    if (step * power >= value) return step * power
  }
  return 10 * power
}

const SECOND = 1
const MINUTE = 60 * SECOND
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

export function useOpsLabels() {
  const { t, i18n } = useTranslation(['common'])
  const locale = i18n.language

  const number = (value: number) => new Intl.NumberFormat(locale).format(value)

  /** 18.2M / 1.2K for token counts, which run to eight digits on a busy month. */
  const compact = (value: number) =>
    new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(value)

  const percent = (value: number | null) =>
    value === null
      ? '—'
      : new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 1 }).format(value)

  const seconds = (value: number | null) => {
    if (value === null) return '—'
    if (value < 1) return `${Math.round(value * 1000)}ms`
    if (value < MINUTE) return `${value < 10 ? value.toFixed(1) : Math.round(value)}s`
    if (value < HOUR) return `${Math.round(value / MINUTE)}min`
    return `${(value / HOUR).toFixed(1)}h`
  }

  const duration = (totalSeconds: number) => {
    const s = Math.max(0, Math.round(totalSeconds))
    if (s < MINUTE) return t(($) => $['staffos.ops.duration.seconds'], { ns: 'common', s })
    if (s < HOUR)
      return t(($) => $['staffos.ops.duration.minutes'], {
        ns: 'common',
        m: Math.floor(s / MINUTE),
      })
    if (s < DAY)
      return t(($) => $['staffos.ops.duration.hours'], {
        ns: 'common',
        h: Math.floor(s / HOUR),
        m: Math.floor((s % HOUR) / MINUTE),
      })
    return t(($) => $['staffos.ops.duration.days'], {
      ns: 'common',
      d: Math.floor(s / DAY),
      h: Math.floor((s % DAY) / HOUR),
    })
  }

  const clock = (epochSeconds: number, withDate = false) =>
    new Intl.DateTimeFormat(locale, {
      ...(withDate ? { month: '2-digit', day: '2-digit' } : {}),
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(epochSeconds * 1000))

  const day = (epochSeconds: number) =>
    new Intl.DateTimeFormat(locale, { month: '2-digit', day: '2-digit' }).format(
      new Date(epochSeconds * 1000),
    )

  const rangeLabel = (range: OpsRange) => {
    switch (range) {
      case '7d':
        return t(($) => $['staffos.ops.range.7d'], { ns: 'common' })
      case '30d':
        return t(($) => $['staffos.ops.range.30d'], { ns: 'common' })
      default:
        return t(($) => $['staffos.ops.range.24h'], { ns: 'common' })
    }
  }

  const componentLabel = (component: string) => {
    switch (component) {
      case 'api':
        return t(($) => $['staffos.ops.health.component.api'], { ns: 'common' })
      case 'database':
        return t(($) => $['staffos.ops.health.component.database'], { ns: 'common' })
      case 'redis':
        return t(($) => $['staffos.ops.health.component.redis'], { ns: 'common' })
      case 'worker':
        return t(($) => $['staffos.ops.health.component.worker'], { ns: 'common' })
      case 'plugin_daemon':
        return t(($) => $['staffos.ops.health.component.pluginDaemon'], { ns: 'common' })
      case 'code_sandbox':
        return t(($) => $['staffos.ops.health.component.codeSandbox'], { ns: 'common' })
      case 'agent_backend':
        return t(($) => $['staffos.ops.health.component.agentBackend'], { ns: 'common' })
      default:
        return component
    }
  }

  const componentStatusLabel = (status: ComponentStatus) => {
    switch (status) {
      case 'ok':
        return t(($) => $['staffos.ops.health.status.ok'], { ns: 'common' })
      case 'slow':
        return t(($) => $['staffos.ops.health.status.slow'], { ns: 'common' })
      case 'down':
        return t(($) => $['staffos.ops.health.status.down'], { ns: 'common' })
      default:
        return t(($) => $['staffos.ops.health.status.unknown'], { ns: 'common' })
    }
  }

  const severityLabel = (severity: Severity) => {
    switch (severity) {
      case 'critical':
        return t(($) => $['staffos.ops.alerts.severity.critical'], { ns: 'common' })
      case 'warning':
        return t(($) => $['staffos.ops.alerts.severity.warning'], { ns: 'common' })
      default:
        return t(($) => $['staffos.ops.alerts.severity.info'], { ns: 'common' })
    }
  }

  const statusLabel = (status: SubjectStatus) => {
    switch (status) {
      case 'critical':
        return t(($) => $['staffos.ops.subjects.status.critical'], { ns: 'common' })
      case 'warning':
        return t(($) => $['staffos.ops.subjects.status.warning'], { ns: 'common' })
      case 'info':
        return t(($) => $['staffos.ops.subjects.status.info'], { ns: 'common' })
      case 'idle':
        return t(($) => $['staffos.ops.subjects.status.idle'], { ns: 'common' })
      default:
        return t(($) => $['staffos.ops.subjects.status.ok'], { ns: 'common' })
    }
  }

  const modeLabel = (mode: string) => {
    switch (mode) {
      case 'agent':
        return t(($) => $['staffos.ops.mode.agent'], { ns: 'common' })
      case 'workflow':
        return t(($) => $['staffos.ops.mode.workflow'], { ns: 'common' })
      case 'advanced-chat':
        return t(($) => $['staffos.ops.mode.advancedChat'], { ns: 'common' })
      case 'chat':
        return t(($) => $['staffos.ops.mode.chat'], { ns: 'common' })
      case 'agent-chat':
        return t(($) => $['staffos.ops.mode.agentChat'], { ns: 'common' })
      case 'completion':
        return t(($) => $['staffos.ops.mode.completion'], { ns: 'common' })
      default:
        return mode
    }
  }

  const silenceLabel = (minutes: SilenceMinutes) => {
    switch (minutes) {
      case 60:
        return t(($) => $['staffos.ops.alerts.silenceFor.hour'], { ns: 'common' })
      case 240:
        return t(($) => $['staffos.ops.alerts.silenceFor.fourHours'], { ns: 'common' })
      case 1440:
        return t(($) => $['staffos.ops.alerts.silenceFor.day'], { ns: 'common' })
      default:
        return t(($) => $['staffos.ops.alerts.silenceFor.week'], { ns: 'common' })
    }
  }

  /** `langgenius/openai_api_compatible/openai_api_compatible` reads as `openai_api_compatible`. */
  const providerLabel = (provider: string) => provider.split('/').filter(Boolean).at(-1) ?? provider

  /** One sentence per alert, from its kind and values. */
  const alertText = (alert: Pick<Alert, 'kind' | 'subject' | 'values'>) => {
    const v = alert.values
    const name =
      alert.subject?.name ?? t(($) => $['staffos.ops.alerts.unknownSubject'], { ns: 'common' })
    const num = (key: string) => Number(v[key] ?? 0)
    switch (alert.kind) {
      case 'failure_spike':
        return t(($) => $['staffos.ops.alerts.kind.failureSpike'], {
          ns: 'common',
          name,
          rate: percent(num('runs') ? num('failed') / num('runs') : null),
          failed: number(num('failed')),
          runs: number(num('runs')),
        })
      case 'latency_regression':
        return t(($) => $['staffos.ops.alerts.kind.latencyRegression'], {
          ns: 'common',
          name,
          p95: seconds(num('p95')),
          baseline: seconds(num('baseline')),
        })
      case 'stuck_run':
        return t(($) => $['staffos.ops.alerts.kind.stuckRun'], {
          ns: 'common',
          name,
          duration: duration(num('minutes') * MINUTE),
        })
      case 'human_input_backlog':
        return t(($) => $['staffos.ops.alerts.kind.humanInputBacklog'], {
          ns: 'common',
          name,
          count: num('count'),
          duration: duration(num('waited_s')),
        })
      case 'queue_backlog':
        return t(($) => $['staffos.ops.alerts.kind.queueBacklog'], {
          ns: 'common',
          queue: String(v.queue ?? ''),
          length: number(num('length')),
        })
      case 'turn_backlog':
        return t(($) => $['staffos.ops.alerts.kind.turnBacklog'], {
          ns: 'common',
          count: num('count'),
          duration: duration(num('waited_s')),
        })
      case 'budget_stopped':
        return t(($) => $['staffos.ops.alerts.kind.budgetStopped'], {
          ns: 'common',
          title: String(v.title || alert.subject?.name || v.session_id || ''),
        })
      case 'component_down':
        return t(($) => $['staffos.ops.alerts.kind.componentDown'], {
          ns: 'common',
          component: componentLabel(String(v.component ?? '')),
        })
      default:
        return t(($) => $['staffos.ops.alerts.kind.componentSlow'], {
          ns: 'common',
          component: componentLabel(String(v.component ?? '')),
        })
    }
  }

  return {
    number,
    compact,
    percent,
    seconds,
    duration,
    clock,
    day,
    rangeLabel,
    componentLabel,
    componentStatusLabel,
    severityLabel,
    statusLabel,
    modeLabel,
    silenceLabel,
    providerLabel,
    alertText,
  }
}
