'use client'

import type { AgentTrace, AgentTraceSource, ContentWindowState, TraceSpan } from './api'
import type { MessagePart, TraceFinding, TraceMessage, TraceRow } from './model'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeaderCloseButton,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { AddToEvalCasesButton } from '../agent-quality/add-from-message'
import {
  agentTraceKeys,
  agentTraceQueryOptions,
  AgentTraceRequestError,
  closeContentWindow,
  contentWindowQueryOptions,
  openContentWindow,
} from './api'
import {
  asMessages,
  diagnose,
  extraMetadata,
  formatContent,
  formatDuration,
  isChatflowRoot,
  isMessageRoot,
  isWorkflowRoot,
  layoutTrace,
  modelName,
  spanOfNodeExecution,
  spanTokens,
  stepName,
  toolDefinitions,
} from './model'

/**
 * [staffos] The local trace of one run -- an Agent's turn, or a workflow run with every node and
 * the Agents inside it: each step on one time axis, the rule-based pointers at what to open
 * first, and the detail of the step selected.
 *
 * The tree comes from `api/staffos/traces/` and is the same one upstream would send to a tracing
 * provider -- here it is kept and read in the console, with or without one configured.
 */

const BAR_CLASS: Record<string, string> = {
  llm: 'bg-util-colors-blue-blue-500',
  tool: 'bg-util-colors-orange-orange-500',
  agent: 'bg-util-colors-violet-violet-500',
  retriever: 'bg-util-colors-green-green-500',
}
const barClass = (span: TraceSpan) =>
  span.status === 'error'
    ? 'bg-util-colors-red-red-500'
    : (BAR_CLASS[span.kind] ?? 'bg-util-colors-gray-gray-400')

const WINDOW_HOURS = [1, 4, 24] as const

/**
 * Clicks inside the viewer stay inside it. The viewer opens from panels that close on any click
 * outside them, heard on the document -- a chatflow message's run log (`useClickAway` in
 * `message-log-modal`) -- and it is portalled out of their DOM, so every click in it would read as
 * outside and close the panel underneath, taking the viewer it renders down with it.
 */
const keepClickInside = (event: React.MouseEvent) => event.stopPropagation()

export function AgentTraceDialog({
  source,
  focusNodeExecutionId,
  open,
  onOpenChange,
}: {
  source: AgentTraceSource
  /** Opens on this node of a workflow run rather than where the trace itself points. */
  focusNodeExecutionId?: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="h-[85vh] w-300 max-w-[calc(100vw-2rem)]" onClick={keepClickInside}>
        {open && <TraceViewer source={source} focusNodeExecutionId={focusNodeExecutionId} />}
      </DialogContent>
    </Dialog>
  )
}

function TraceViewer({
  source,
  focusNodeExecutionId,
}: {
  source: AgentTraceSource
  focusNodeExecutionId?: string
}) {
  const { t } = useTranslation(['app', 'common'])
  const query = useQuery(agentTraceQueryOptions(source))
  const lookup = query.data

  return (
    <>
      <div className="relative flex shrink-0 flex-col gap-1 border-b border-divider-subtle px-6 pe-14 pt-5 pb-3">
        <DialogTitle>{t(($) => $['staffos.agentTrace.title'], { ns: 'common' })}</DialogTitle>
        {lookup?.trace && <Summary trace={lookup.trace} />}
        {source.kind === 'agent' && (
          <AddToEvalCasesButton agentId={source.agentId} messageId={source.messageId} />
        )}
        <DialogHeaderCloseButton aria-label={t(($) => $['operation.close'], { ns: 'common' })} />
      </div>
      {lookup?.trace && <ContentWindowBar source={source} trace={lookup.trace} />}
      <div className="min-h-0 flex-1">
        {query.isPending ? (
          <Notice>{t(($) => $['staffos.agentTrace.loading'], { ns: 'common' })}</Notice>
        ) : query.isError || !lookup ? (
          <Notice>{t(($) => $['staffos.agentTrace.loadFailed'], { ns: 'common' })}</Notice>
        ) : lookup.status === 'collecting' ? (
          <Notice>{t(($) => $['staffos.agentTrace.collecting'], { ns: 'common' })}</Notice>
        ) : lookup.status === 'not_collected' ? (
          <Notice>{t(($) => $['staffos.agentTrace.notCollected'], { ns: 'common' })}</Notice>
        ) : lookup.status === 'unavailable' || !lookup.trace ? (
          <Notice>
            {t(($) => $['staffos.agentTrace.unavailable'], {
              ns: 'common',
              reason: lookup.reason ?? '-',
            })}
          </Notice>
        ) : (
          <TraceBody trace={lookup.trace} focusNodeExecutionId={focusNodeExecutionId} />
        )}
      </div>
    </>
  )
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <p className="flex h-full items-center justify-center p-6 text-center system-sm-regular text-text-tertiary">
      {children}
    </p>
  )
}

function Summary({ trace }: { trace: AgentTrace }) {
  const { t } = useTranslation(['app', 'common'])
  const { summary } = trace
  const items: [string, string][] = [
    [
      t(($) => $['staffos.agentTrace.summary.status'], { ns: 'common' }),
      trace.status === 'error'
        ? t(($) => $['staffos.agentTrace.status.error'], { ns: 'common' })
        : t(($) => $['staffos.agentTrace.status.ok'], { ns: 'common' }),
    ],
    [
      t(($) => $['staffos.agentTrace.summary.duration'], { ns: 'common' }),
      formatDuration(trace.duration_ms),
    ],
    [
      t(($) => $['staffos.agentTrace.summary.llmCalls'], { ns: 'common' }),
      String(summary.llm_calls),
    ],
    [
      t(($) => $['staffos.agentTrace.summary.toolCalls'], { ns: 'common' }),
      summary.tool_errors > 0
        ? t(($) => $['staffos.agentTrace.summary.toolCallsWithErrors'], {
            ns: 'common',
            count: summary.tool_calls,
            errors: summary.tool_errors,
          })
        : String(summary.tool_calls),
    ],
    [
      t(($) => $['staffos.agentTrace.summary.tokens'], { ns: 'common' }),
      `${summary.total_tokens.toLocaleString()} (${summary.prompt_tokens.toLocaleString()} / ${summary.completion_tokens.toLocaleString()})`,
    ],
  ]
  if (summary.total_price !== null)
    items.push([
      t(($) => $['staffos.agentTrace.summary.price'], { ns: 'common' }),
      `${summary.total_price} ${summary.currency ?? ''}`.trim(),
    ])
  return (
    <dl className="flex flex-wrap gap-x-5 gap-y-1 system-xs-regular" aria-label={trace.trace_id}>
      {items.map(([label, value]) => (
        <div key={label} className="flex items-center gap-1.5">
          <dt className="text-text-tertiary">{label}</dt>
          <dd
            className={
              label === items[0]![0] && trace.status === 'error'
                ? 'system-xs-medium text-text-destructive'
                : 'system-xs-medium text-text-secondary tabular-nums'
            }
          >
            {value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function TraceBody({
  trace,
  focusNodeExecutionId,
}: {
  trace: AgentTrace
  focusNodeExecutionId?: string
}) {
  const rows = useMemo(() => layoutTrace(trace), [trace])
  const findings = useMemo(() => diagnose(trace), [trace])
  const [selectedId, setSelectedId] = useState<string | null>(
    () =>
      (focusNodeExecutionId ? spanOfNodeExecution(trace, focusNodeExecutionId)?.id : undefined) ??
      trace.focus_span_id ??
      trace.spans.find((span) => span.status === 'error' && span.kind !== 'chain')?.id ??
      rows[0]?.span.id ??
      null,
  )
  const selected = rows.find((row) => row.span.id === selectedId)?.span ?? null

  return (
    <div className="flex h-full min-h-0">
      <div className="flex min-w-0 flex-1 flex-col overflow-y-auto">
        {findings.length > 0 && <Findings findings={findings} onSelect={setSelectedId} />}
        <Waterfall
          rows={rows}
          total={trace.duration_ms}
          selectedId={selectedId}
          onSelect={setSelectedId}
        />
      </div>
      <div className="w-96 shrink-0 overflow-y-auto border-s border-divider-subtle bg-background-section">
        <SpanDetail span={selected} contentCaptured={trace.content_captured} />
      </div>
    </div>
  )
}

/** A step's name as the viewer shows it: a workflow run's root by what it is, the rest by name. */
function spanLabel(span: TraceSpan, t: ReturnType<typeof useTranslation<['app', 'common']>>['t']) {
  if (isWorkflowRoot(span)) return t(($) => $['staffos.agentTrace.span.workflow'], { ns: 'common' })
  if (isChatflowRoot(span)) return t(($) => $['staffos.agentTrace.span.chatflow'], { ns: 'common' })
  if (isMessageRoot(span)) return t(($) => $['staffos.agentTrace.span.message'], { ns: 'common' })
  return stepName(span)
}

function findingText(
  finding: TraceFinding,
  t: ReturnType<typeof useTranslation<['app', 'common']>>['t'],
) {
  switch (finding.kind) {
    case 'run_error':
      return t(($) => $['staffos.agentTrace.findings.runError'], {
        ns: 'common',
        message: finding.message ?? '-',
      })
    case 'tool_error':
      return t(($) => $['staffos.agentTrace.findings.toolError'], {
        ns: 'common',
        tool: finding.tool,
      })
    case 'repeated_tool':
      return t(($) => $['staffos.agentTrace.findings.repeatedTool'], {
        ns: 'common',
        tool: finding.tool,
        count: finding.count,
      })
    case 'many_llm_calls':
      return t(($) => $['staffos.agentTrace.findings.manyLlmCalls'], {
        ns: 'common',
        count: finding.count,
      })
    case 'slow_step':
      return t(($) => $['staffos.agentTrace.findings.slowStep'], {
        ns: 'common',
        name: finding.name,
        duration: formatDuration(finding.durationMs),
      })
    case 'unfinished':
      return t(($) => $['staffos.agentTrace.findings.unfinished'], {
        ns: 'common',
        name: finding.name,
      })
  }
}

function Findings({
  findings,
  onSelect,
}: {
  findings: TraceFinding[]
  onSelect: (spanId: string) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <section className="border-b border-divider-subtle px-6 py-3">
      <h3 className="mb-1.5 system-xs-medium-uppercase text-text-tertiary">
        {t(($) => $['staffos.agentTrace.findings.title'], { ns: 'common' })}
      </h3>
      <ul className="flex flex-col gap-1">
        {findings.map((finding) => {
          const text = findingText(finding, t)
          const spanId = 'spanId' in finding ? finding.spanId : null
          return (
            <li
              key={`${finding.kind}:${spanId ?? ''}`}
              className="flex items-start gap-1.5 system-sm-regular"
            >
              <span
                aria-hidden
                className={`mt-0.5 size-4 shrink-0 ${
                  finding.kind === 'run_error' || finding.kind === 'tool_error'
                    ? 'i-ri-error-warning-line text-text-destructive'
                    : 'i-ri-lightbulb-line text-text-warning'
                }`}
              />
              {spanId ? (
                <button
                  type="button"
                  className="text-start text-text-secondary hover:text-text-accent hover:underline"
                  onClick={() => onSelect(spanId)}
                >
                  {text}
                </button>
              ) : (
                <span className="text-text-secondary">{text}</span>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function kindLabel(kind: string, t: ReturnType<typeof useTranslation<['app', 'common']>>['t']) {
  switch (kind) {
    case 'llm':
      return t(($) => $['staffos.agentTrace.kind.llm'], { ns: 'common' })
    case 'tool':
      return t(($) => $['staffos.agentTrace.kind.tool'], { ns: 'common' })
    case 'agent':
      return t(($) => $['staffos.agentTrace.kind.agent'], { ns: 'common' })
    case 'retriever':
      return t(($) => $['staffos.agentTrace.kind.retriever'], { ns: 'common' })
    default:
      return t(($) => $['staffos.agentTrace.kind.chain'], { ns: 'common' })
  }
}

function Waterfall({
  rows,
  total,
  selectedId,
  onSelect,
}: {
  rows: TraceRow[]
  total: number
  selectedId: string | null
  onSelect: (spanId: string) => void
}) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <section className="px-6 py-3">
      <div className="mb-1 flex items-center system-xs-medium-uppercase text-text-tertiary">
        <span className="w-72 shrink-0">
          {t(($) => $['staffos.agentTrace.waterfall.step'], { ns: 'common' })}
        </span>
        <span className="flex flex-1 justify-between">
          <span>0</span>
          <span>{formatDuration(total)}</span>
        </span>
        <span className="w-18 shrink-0" />
      </div>
      <ul aria-label={t(($) => $['staffos.agentTrace.waterfall.label'], { ns: 'common' })}>
        {rows.map(({ span, depth, left, width }) => {
          const label = spanLabel(span, t)
          return (
            <li key={span.id}>
              <button
                type="button"
                aria-pressed={span.id === selectedId}
                onClick={() => onSelect(span.id)}
                className={`flex w-full items-center rounded-md py-1 text-start hover:bg-state-base-hover ${
                  span.id === selectedId ? 'bg-state-accent-active' : ''
                }`}
              >
                <span
                  className="flex w-72 shrink-0 items-center gap-1.5 pe-2"
                  style={{ paddingLeft: `${Math.min(depth, 12) * 14 + 4}px` }}
                >
                  <span className="shrink-0 rounded-sm border border-divider-regular px-1 system-2xs-medium-uppercase text-text-tertiary">
                    {kindLabel(span.kind, t)}
                  </span>
                  <span
                    className={`truncate system-xs-regular ${
                      span.status === 'error' ? 'text-text-destructive' : 'text-text-secondary'
                    }`}
                    title={label}
                  >
                    {label}
                  </span>
                </span>
                <span className="relative h-3 flex-1 rounded-xs bg-components-progress-bar-bg">
                  <span
                    className={`absolute top-0 h-3 rounded-xs ${barClass(span)}`}
                    style={{ left: `${left * 100}%`, width: `${width * 100}%` }}
                  />
                </span>
                <span className="w-18 shrink-0 pe-1 text-end system-xs-regular text-text-tertiary tabular-nums">
                  {formatDuration(span.duration_ms)}
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2 py-1">
      <dt className="w-24 shrink-0 system-xs-regular text-text-tertiary">{label}</dt>
      <dd className="min-w-0 grow system-xs-regular wrap-break-word text-text-secondary">
        {children}
      </dd>
    </div>
  )
}

const CONTENT_BOX =
  'max-h-72 overflow-auto rounded-lg bg-components-panel-bg p-2 code-xs-regular wrap-break-word whitespace-pre-wrap text-text-secondary'
const SUMMARY = 'cursor-pointer system-xs-medium text-text-tertiary'

type Translate = ReturnType<typeof useTranslation<['app', 'common']>>['t']

function roleLabel(role: string, t: Translate) {
  switch (role) {
    case 'user':
      return t(($) => $['staffos.agentTrace.message.role.user'], { ns: 'common' })
    case 'assistant':
      return t(($) => $['staffos.agentTrace.message.role.assistant'], { ns: 'common' })
    case 'tool':
      return t(($) => $['staffos.agentTrace.message.role.tool'], { ns: 'common' })
    default:
      return role
  }
}

function MessagePartView({ part }: { part: MessagePart }) {
  const { t } = useTranslation(['app', 'common'])
  switch (part.kind) {
    case 'text':
      return (
        <p className="system-xs-regular wrap-break-word whitespace-pre-wrap text-text-secondary">
          {part.text}
        </p>
      )
    case 'thinking':
      return (
        <details>
          <summary className={SUMMARY}>
            {t(($) => $['staffos.agentTrace.message.thinking'], { ns: 'common' })}
          </summary>
          <p className="mt-1 system-xs-regular wrap-break-word whitespace-pre-wrap text-text-tertiary">
            {part.text}
          </p>
        </details>
      )
    case 'tool_call':
    case 'tool_result':
      return (
        <div>
          <div className="mb-1 system-xs-medium text-text-tertiary">
            {part.kind === 'tool_call'
              ? t(($) => $['staffos.agentTrace.message.toolCall'], {
                  ns: 'common',
                  name: part.name,
                })
              : t(($) => $['staffos.agentTrace.message.toolResult'], {
                  ns: 'common',
                  name: part.name,
                })}
          </div>
          <pre className={CONTENT_BOX}>{part.content}</pre>
        </div>
      )
    default:
      return <pre className={CONTENT_BOX}>{part.content}</pre>
  }
}

/**
 * A model request as the model received it. The system prompt -- often thousands of characters
 * the same in every request of a run -- starts folded, with its length, so the conversation
 * after it is what the eye lands on.
 */
function MessageList({ messages, raw }: { messages: TraceMessage[]; raw: unknown }) {
  const { t } = useTranslation(['app', 'common'])
  return (
    <>
      <ol className="flex flex-col gap-2">
        {messages.map((message) => (
          <li key={message.id} className="rounded-lg bg-components-panel-bg p-2">
            {message.role === 'system' ? (
              <details>
                <summary className={SUMMARY}>
                  {t(($) => $['staffos.agentTrace.message.systemPrompt'], {
                    ns: 'common',
                    chars: message.parts
                      .reduce((total, part) => total + ('text' in part ? part.text.length : 0), 0)
                      .toLocaleString(),
                  })}
                </summary>
                <div className="mt-1 flex flex-col gap-1">
                  {message.parts.map((part) => (
                    <MessagePartView key={part.id} part={part} />
                  ))}
                </div>
              </details>
            ) : (
              <>
                <div className="mb-1 system-xs-medium-uppercase text-text-tertiary">
                  {roleLabel(message.role, t)}
                </div>
                <div className="flex flex-col gap-1">
                  {message.parts.map((part) => (
                    <MessagePartView key={part.id} part={part} />
                  ))}
                </div>
              </>
            )}
          </li>
        ))}
      </ol>
      <details className="mt-1">
        <summary className={SUMMARY}>
          {t(($) => $['staffos.agentTrace.message.raw'], { ns: 'common' })}
        </summary>
        <pre className={`mt-1 ${CONTENT_BOX}`}>{formatContent(raw)}</pre>
      </details>
    </>
  )
}

function Content({ label, value }: { label: string; value: unknown }) {
  if (value === null || value === undefined) return null
  const messages = asMessages(value)
  return (
    <div className="mt-3">
      <h4 className="mb-1 system-xs-medium-uppercase text-text-tertiary">{label}</h4>
      {messages ? (
        <MessageList messages={messages} raw={value} />
      ) : (
        <pre className={CONTENT_BOX}>{formatContent(value)}</pre>
      )}
    </div>
  )
}

function ToolDefinitions({ span }: { span: TraceSpan }) {
  const { t } = useTranslation(['app', 'common'])
  const definitions = toolDefinitions(span)
  if (!definitions) return null
  return (
    <details className="mt-3">
      <summary className={SUMMARY}>
        {t(($) => $['staffos.agentTrace.detail.toolDefinitions'], {
          ns: 'common',
          count: definitions.length,
        })}
      </summary>
      <pre className={`mt-1 ${CONTENT_BOX}`}>{formatContent(definitions)}</pre>
    </details>
  )
}

function SpanDetail({
  span,
  contentCaptured,
}: {
  span: TraceSpan | null
  contentCaptured: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  if (!span)
    return <Notice>{t(($) => $['staffos.agentTrace.detail.empty'], { ns: 'common' })}</Notice>
  const model = modelName(span)
  const tokens = spanTokens(span)
  const prompt = span.metadata.prompt_tokens
  const completion = span.metadata.completion_tokens
  const price = span.metadata.total_price
  return (
    <div className="p-4">
      <h3 className="mb-2 system-sm-semibold wrap-break-word text-text-primary">
        {spanLabel(span, t)}
      </h3>
      <dl>
        <Field label={t(($) => $['staffos.agentTrace.detail.kind'], { ns: 'common' })}>
          {kindLabel(span.kind, t)}
        </Field>
        <Field label={t(($) => $['staffos.agentTrace.detail.status'], { ns: 'common' })}>
          <span className={span.status === 'error' ? 'text-text-destructive' : undefined}>
            {span.status === 'error'
              ? t(($) => $['staffos.agentTrace.status.error'], { ns: 'common' })
              : t(($) => $['staffos.agentTrace.status.ok'], { ns: 'common' })}
          </span>
        </Field>
        <Field label={t(($) => $['staffos.agentTrace.detail.start'], { ns: 'common' })}>
          {`+${formatDuration(span.start_offset_ms)}`}
        </Field>
        <Field label={t(($) => $['staffos.agentTrace.detail.duration'], { ns: 'common' })}>
          {span.duration_ms === null
            ? t(($) => $['staffos.agentTrace.detail.unfinished'], { ns: 'common' })
            : formatDuration(span.duration_ms)}
        </Field>
        {model && (
          <Field label={t(($) => $['staffos.agentTrace.detail.model'], { ns: 'common' })}>
            {model}
          </Field>
        )}
        {tokens !== null && (
          <Field label={t(($) => $['staffos.agentTrace.detail.tokens'], { ns: 'common' })}>
            {typeof prompt === 'number' && typeof completion === 'number'
              ? `${tokens} (${prompt} / ${completion})`
              : String(tokens)}
          </Field>
        )}
        {(typeof price === 'string' || typeof price === 'number') && (
          <Field label={t(($) => $['staffos.agentTrace.detail.price'], { ns: 'common' })}>
            {`${price} ${typeof span.metadata.currency === 'string' ? span.metadata.currency : ''}`.trim()}
          </Field>
        )}
        {span.error && (
          <Field label={t(($) => $['staffos.agentTrace.detail.error'], { ns: 'common' })}>
            <span className="text-text-destructive">{span.error}</span>
          </Field>
        )}
      </dl>
      {contentCaptured ? (
        <>
          <Content
            label={t(($) => $['staffos.agentTrace.detail.inputs'], { ns: 'common' })}
            value={span.inputs}
          />
          <Content
            label={t(($) => $['staffos.agentTrace.detail.outputs'], { ns: 'common' })}
            value={span.outputs}
          />
          <ToolDefinitions span={span} />
        </>
      ) : (
        <p className="mt-3 rounded-lg bg-components-panel-bg p-2 system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.agentTrace.detail.contentNotKept'], { ns: 'common' })}
        </p>
      )}
      <ExtraMetadata span={span} />
    </div>
  )
}

function ExtraMetadata({ span }: { span: TraceSpan }) {
  const { t } = useTranslation(['app', 'common'])
  const entries = extraMetadata(span)
  if (entries.length === 0) return null
  return (
    <details className="mt-3">
      <summary className="cursor-pointer system-xs-medium-uppercase text-text-tertiary">
        {t(($) => $['staffos.agentTrace.detail.attributes'], { ns: 'common' })}
      </summary>
      <dl className="mt-1">
        {entries.map(([key, value]) => (
          <Field key={key} label={key}>
            {value}
          </Field>
        ))}
      </dl>
    </details>
  )
}

function ContentWindowBar({ source, trace }: { source: AgentTraceSource; trace: AgentTrace }) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const query = useQuery(contentWindowQueryOptions(source))
  const onSettled = (state: ContentWindowState) => {
    queryClient.setQueryData(agentTraceKeys.window(source), state)
  }
  const onError = (error: unknown) =>
    toast.error(
      error instanceof AgentTraceRequestError && error.status === 403
        ? t(($) => $['staffos.agentTrace.window.forbidden'], { ns: 'common' })
        : t(($) => $['staffos.agentTrace.window.failed'], { ns: 'common' }),
    )
  const opening = useMutation({
    mutationFn: (hours: number) => openContentWindow(source, hours),
    onSuccess: onSettled,
    onError,
  })
  const closing = useMutation({
    mutationFn: () => closeContentWindow(source),
    onSuccess: onSettled,
    onError,
  })
  const state = query.data
  // No AGENT_MONITOR / APP_MONITOR, or a failure: the trace is still readable without the bar.
  if (!state) return null
  const busy = opening.isPending || closing.isPending

  let body: React.ReactNode
  if (state.always_on) body = t(($) => $['staffos.agentTrace.window.alwaysOn'], { ns: 'common' })
  else if (state.external_destination)
    body = t(($) => $['staffos.agentTrace.window.external'], { ns: 'common' })
  else if (state.open && state.expires_at)
    body = (
      <>
        <span>
          {t(($) => $['staffos.agentTrace.window.open'], {
            ns: 'common',
            time: new Date(state.expires_at).toLocaleString(),
            name: state.opened_by?.name || '-',
          })}
        </span>
        <Button size="small" disabled={busy} onClick={() => closing.mutate()}>
          {t(($) => $['staffos.agentTrace.window.close'], { ns: 'common' })}
        </Button>
      </>
    )
  else
    body = (
      <>
        <span>
          {trace.content_captured
            ? t(($) => $['staffos.agentTrace.window.closedThisKept'], { ns: 'common' })
            : t(($) => $['staffos.agentTrace.window.closed'], { ns: 'common' })}
        </span>
        <span className="flex items-center gap-1">
          {WINDOW_HOURS.filter((hours) => hours <= state.max_hours).map((hours) => (
            <Button key={hours} size="small" disabled={busy} onClick={() => opening.mutate(hours)}>
              {t(($) => $['staffos.agentTrace.window.openFor'], { ns: 'common', count: hours })}
            </Button>
          ))}
        </span>
      </>
    )

  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-divider-subtle bg-background-section px-6 py-2 system-xs-regular text-text-tertiary">
      <span aria-hidden className="i-ri-lock-line size-3.5 shrink-0" />
      {body}
    </div>
  )
}
