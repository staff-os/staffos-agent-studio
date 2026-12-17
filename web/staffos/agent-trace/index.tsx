'use client'

import type { AgentTraceSource, LocalTraceTarget } from './api'
import type { ExternalTraceSource } from '@/app/components/workflow/run/external-trace-row'
import { Button } from '@langgenius/dify-ui/button'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { MetaDataRow } from '@/app/components/workflow/run/meta'
import { useParams } from '@/next/navigation'
import { enterpriseModeEnabled } from '../enterprise-flags'
import { agentTraceQueryOptions, localTraceTarget } from './api'
import { formatDuration, spanOfNodeExecution, summarizeStep } from './model'
import { AgentTraceDialog } from './viewer'

/**
 * [staffos] Where the console opens a local trace (`api/staffos/traces/`).
 *
 * `LocalTraceRow` rides on upstream's "external trace" row (`ExternalTraceRow`, see the
 * injection-point ledger), so it is on every surface upstream shows a run's trace status: a
 * workflow or chatflow run's detail in the app's logs, the editor's test run and run history,
 * each Agent node in a run's tracing tab, an Agent node's last run, and an Agent's own log. One
 * line with the step counts and a button that opens the viewer. It renders nothing on an
 * upstream build, on a deployment with local traces switched off, and for a run that collected
 * nothing -- so a panel without a local trace reads exactly as it did.
 *
 * `MessageTraceRow` is the row for one message of a chat, agent-chat or completion app, where
 * upstream opens that message's prompt log or agent log -- in the app's logs and its debug preview.
 *
 * `AgentTraceButton` is the same viewer from a row of the invocation log, where asking every row
 * up front would cost twenty requests a page: it asks only once clicked.
 */

export function LocalTraceRow({
  source,
  subject,
}: {
  source: ExternalTraceSource
  /** Names what the button opens when several rows can be on screen, e.g. the node title. */
  subject?: string
}) {
  if (!enterpriseModeEnabled()) return null
  return <TraceRow {...localTraceTarget(source)} subject={subject} />
}

export function MessageTraceRow({
  appId,
  messageId,
  className,
}: {
  /** The app, when the panel has it; otherwise the page's own (`/app/<appId>/...`). */
  appId?: string
  messageId?: string
  className?: string
}) {
  const params = useParams<{ appId?: string }>()
  const app = appId ?? params?.appId
  if (!enterpriseModeEnabled() || !app || !messageId) return null
  return (
    <dl className={className}>
      <TraceRow source={{ kind: 'message', appId: app, sourceId: messageId }} />
    </dl>
  )
}

export function AgentTraceRow({ source }: { source: AgentTraceSource }) {
  if (!enterpriseModeEnabled()) return null
  return <TraceRow source={source} />
}

function TraceRow({
  source,
  focusNodeExecutionId,
  subject,
}: LocalTraceTarget & { subject?: string }) {
  const { t } = useTranslation(['app', 'common'])
  const [open, setOpen] = useState(false)
  const { data } = useQuery(agentTraceQueryOptions(source))

  if (!data || data.status === 'not_collected') return null
  const trace = data.trace
  // A node's row counts what happened inside that node; the run's row, the whole run.
  const focusSpanId = trace
    ? focusNodeExecutionId
      ? spanOfNodeExecution(trace, focusNodeExecutionId)?.id
      : trace.focus_span_id
    : null
  const step = trace && focusSpanId ? summarizeStep(trace, focusSpanId) : null
  // A node this run's tree does not have (yet) gets no row rather than the whole run's numbers.
  if (trace && focusNodeExecutionId && !step) return null
  const counts = step
    ? { llm: step.llmCalls, tools: step.toolCalls, errors: step.toolErrors, ms: step.durationMs }
    : trace
      ? {
          llm: trace.summary.llm_calls,
          tools: trace.summary.tool_calls,
          errors: trace.summary.tool_errors,
          ms: trace.duration_ms,
        }
      : null

  return (
    <MetaDataRow label={t(($) => $['staffos.agentTrace.row.label'], { ns: 'common' })}>
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        {data.status === 'collecting' ? (
          <span>{t(($) => $['staffos.agentTrace.row.collecting'], { ns: 'common' })}</span>
        ) : data.status === 'unavailable' || !trace || !counts ? (
          <span title={data.reason ?? undefined}>
            {t(($) => $['staffos.agentTrace.row.unavailable'], { ns: 'common' })}
          </span>
        ) : (
          <>
            <span className={trace.status === 'error' ? 'text-text-destructive' : undefined}>
              {t(($) => $['staffos.agentTrace.row.ready'], {
                ns: 'common',
                llm: counts.llm,
                tools: counts.tools,
                duration: formatDuration(counts.ms),
              })}
              {counts.errors > 0 &&
                ` · ${t(($) => $['staffos.agentTrace.row.toolErrors'], {
                  ns: 'common',
                  count: counts.errors,
                })}`}
            </span>
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="inline-flex items-center gap-0.5 rounded-sm text-text-accent hover:underline focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
            >
              {t(($) => $['staffos.agentTrace.row.view'], { ns: 'common' })}
              {subject && <span className="sr-only">{` ${subject}`}</span>}
            </button>
          </>
        )}
      </span>
      <AgentTraceDialog
        source={source}
        focusNodeExecutionId={focusNodeExecutionId}
        open={open}
        onOpenChange={setOpen}
      />
    </MetaDataRow>
  )
}

export function AgentTraceButton({ source }: { source: AgentTraceSource }) {
  const { t } = useTranslation(['app', 'common'])
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size="small" variant="ghost-accent" onClick={() => setOpen(true)}>
        {t(($) => $['staffos.agentTrace.row.view'], { ns: 'common' })}
      </Button>
      <AgentTraceDialog source={source} open={open} onOpenChange={setOpen} />
    </>
  )
}
