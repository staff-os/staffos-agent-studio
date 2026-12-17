import type { AgentTrace, TraceSpan } from './api'

/**
 * [staffos] What the viewer does with a trace before drawing it: put the spans in tree order,
 * place each on the time axis, and point at the steps worth a second look.
 *
 * Pure functions over the server's document, so the rules are tested without rendering.
 */

export type TraceRow = {
  span: TraceSpan
  depth: number
  /** Left edge and width on the time axis, as fractions of the trace's duration (0..1). */
  left: number
  width: number
}

/**
 * Spans in depth-first order, children by start time. A span whose parent is not in the trace --
 * the agent backend's root sits under a workflow node the tree does not carry -- is a root.
 */
export function layoutTrace(trace: Pick<AgentTrace, 'spans' | 'duration_ms'>): TraceRow[] {
  const ids = new Set(trace.spans.map((span) => span.id))
  const children = new Map<string | null, TraceSpan[]>()
  for (const span of trace.spans) {
    const parent = span.parent_id && ids.has(span.parent_id) ? span.parent_id : null
    const siblings = children.get(parent)
    if (siblings) siblings.push(span)
    else children.set(parent, [span])
  }
  for (const siblings of children.values())
    siblings.sort((a, b) => a.start_offset_ms - b.start_offset_ms)

  const total = Math.max(
    trace.duration_ms,
    ...trace.spans.map((span) => span.start_offset_ms + (span.duration_ms ?? 0)),
    1,
  )
  const rows: TraceRow[] = []
  const seen = new Set<string>()
  const visit = (span: TraceSpan, depth: number) => {
    // A malformed tree with a cycle is drawn once rather than forever.
    if (seen.has(span.id)) return
    seen.add(span.id)
    const left = Math.min(1, span.start_offset_ms / total)
    // An unfinished span runs to the end of the axis; a zero-length one stays visible.
    const width =
      span.duration_ms === null
        ? 1 - left
        : Math.max(0.004, Math.min(1 - left, span.duration_ms / total))
    rows.push({ span, depth, left, width })
    for (const child of children.get(span.id) ?? []) visit(child, depth + 1)
  }
  for (const root of children.get(null) ?? []) visit(root, 0)
  return rows
}

/**
 * The title a workflow node was given, for a span upstream built from a node execution: it names
 * such a span `<node type>_<title>`.
 */
export function nodeTitle(span: TraceSpan): string | null {
  const type = span.metadata.node_type
  if (typeof type !== 'string' || !type || typeof span.metadata.node_execution_id !== 'string')
    return null
  const prefix = `${type}_`
  return span.name.startsWith(prefix) && span.name.length > prefix.length
    ? span.name.slice(prefix.length)
    : null
}

/** The tool a TOOL span ran: the OpenTelemetry attribute, else the tool node's title, else the name. */
export function toolName(span: TraceSpan): string {
  const name = span.metadata['gen_ai.tool.name']
  return typeof name === 'string' && name ? name : (nodeTitle(span) ?? span.name)
}

/** What a step is called in the viewer: its tool, its node's title, or its own name. */
export function stepName(span: TraceSpan): string {
  return span.kind === 'tool' ? toolName(span) : (nodeTitle(span) ?? span.name)
}

/**
 * Whether a span is a workflow run's own root. Upstream names it after the run's id, which its
 * metadata carries -- the span's own id is re-derived for the trace and is not the run's.
 */
export function isWorkflowRoot(span: TraceSpan): boolean {
  const run = span.metadata.workflow_run_id
  return typeof run === 'string' && span.name === `workflow_${run}`
}

/** Whether a span is the chatflow message a workflow run answers -- upstream names it so too. */
export const isChatflowRoot = (span: TraceSpan): boolean =>
  span.metadata.trace_entity_type === 'message' && span.name.startsWith('chatflow_')

/** Whether a span is a message's own root: an Agent's, a chat assistant's or a text generator's. */
export const isMessageRoot = (span: TraceSpan): boolean =>
  span.metadata.trace_entity_type === 'message' && span.name === 'message'

/**
 * The span of one workflow node execution: the node's own span, which an Agent node's model
 * requests and tool calls hang under.
 */
export function spanOfNodeExecution(
  trace: Pick<AgentTrace, 'spans'>,
  nodeExecutionId: string,
): TraceSpan | null {
  return trace.spans.find((span) => span.metadata.node_execution_id === nodeExecutionId) ?? null
}

export type StepSummary = {
  llmCalls: number
  toolCalls: number
  toolErrors: number
  durationMs: number | null
}

/** The model requests and tool calls under one span, the span itself included. */
export function summarizeStep(trace: Pick<AgentTrace, 'spans'>, spanId: string): StepSummary {
  const children = new Map<string, TraceSpan[]>()
  for (const span of trace.spans) {
    if (!span.parent_id) continue
    const siblings = children.get(span.parent_id)
    if (siblings) siblings.push(span)
    else children.set(span.parent_id, [span])
  }
  const root = trace.spans.find((span) => span.id === spanId)
  const summary: StepSummary = {
    llmCalls: 0,
    toolCalls: 0,
    toolErrors: 0,
    durationMs: root?.duration_ms ?? null,
  }
  const seen = new Set<string>()
  const visit = (span: TraceSpan) => {
    if (seen.has(span.id)) return
    seen.add(span.id)
    if (span.kind === 'llm') summary.llmCalls += 1
    if (span.kind === 'tool') {
      summary.toolCalls += 1
      if (span.status === 'error') summary.toolErrors += 1
    }
    for (const child of children.get(span.id) ?? []) visit(child)
  }
  if (root) visit(root)
  return summary
}

export function modelName(span: TraceSpan): string | null {
  const name = span.metadata.model_name
  return typeof name === 'string' && name ? name : null
}

const numberOf = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

export function spanTokens(span: TraceSpan): number | null {
  return (
    numberOf(span.metadata.total_tokens) ?? numberOf(span.metadata.aggregate_total_tokens) ?? null
  )
}

/** A tool called this many times or more in one run is listed: the usual sign of a loop. */
export const REPEATED_TOOL_THRESHOLD = 3
/** A run with this many model requests or more is listed: the agent took a long way round. */
export const MANY_LLM_CALLS_THRESHOLD = 10
/**
 * A model request or tool call is "slow" when it took at least this long *and* at least
 * `SLOW_SHARE` of the whole run -- a long step in a long run is just the run.
 */
export const SLOW_STEP_MS = 10_000
export const SLOW_SHARE = 0.5

export type TraceFinding =
  | { kind: 'tool_error'; spanId: string; tool: string }
  | { kind: 'repeated_tool'; spanId: string; tool: string; count: number }
  | { kind: 'many_llm_calls'; count: number }
  | { kind: 'slow_step'; spanId: string; name: string; durationMs: number }
  | { kind: 'unfinished'; spanId: string; name: string }
  | { kind: 'run_error'; message: string | null }

/** A step of the workflow graph itself rather than a choice an Agent made at run time. */
const isGraphStep = (span: TraceSpan): boolean =>
  typeof span.metadata.node_execution_id === 'string'

/**
 * Rule-based pointers at the steps worth opening first. Not a verdict: a repeated tool can be a
 * legitimate batch, and a slow model request can be a long answer. Ordered so the most likely
 * cause of a bad run comes first.
 *
 * "Repeated tool" and "many model requests" are about an Agent going round in circles, so they
 * count only what Agents chose to do: a workflow's own model and tool nodes run as often as the
 * graph says, an iteration over fifty items included.
 */
export function diagnose(trace: AgentTrace): TraceFinding[] {
  const findings: TraceFinding[] = []
  if (trace.status === 'error') findings.push({ kind: 'run_error', message: trace.error })

  const tools = trace.spans.filter((span) => span.kind === 'tool')
  for (const span of tools) {
    if (span.status === 'error')
      findings.push({ kind: 'tool_error', spanId: span.id, tool: toolName(span) })
  }

  const byTool = new Map<string, TraceSpan[]>()
  for (const span of tools.filter((span) => !isGraphStep(span))) {
    const name = toolName(span)
    const calls = byTool.get(name)
    if (calls) calls.push(span)
    else byTool.set(name, [span])
  }
  for (const [tool, calls] of byTool) {
    if (calls.length >= REPEATED_TOOL_THRESHOLD)
      findings.push({ kind: 'repeated_tool', spanId: calls[0]!.id, tool, count: calls.length })
  }

  const llmCalls = trace.spans.filter((span) => span.kind === 'llm' && !isGraphStep(span)).length
  if (llmCalls >= MANY_LLM_CALLS_THRESHOLD)
    findings.push({ kind: 'many_llm_calls', count: llmCalls })

  for (const span of trace.spans) {
    if (span.kind !== 'llm' && span.kind !== 'tool') continue
    if (span.duration_ms === null) {
      findings.push({ kind: 'unfinished', spanId: span.id, name: stepName(span) })
      continue
    }
    if (span.duration_ms >= SLOW_STEP_MS && span.duration_ms >= trace.duration_ms * SLOW_SHARE)
      findings.push({
        kind: 'slow_step',
        spanId: span.id,
        name: stepName(span),
        durationMs: span.duration_ms,
      })
  }
  return findings
}

/** `850ms`, `3.2s`, `2m 05s`. */
export function formatDuration(ms: number | null): string {
  if (ms === null) return '-'
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)}s`
  const minutes = Math.floor(ms / 60_000)
  const seconds = Math.round((ms % 60_000) / 1000)
  return `${minutes}m ${String(seconds).padStart(2, '0')}s`
}

/** Content as the detail pane shows it: strings as they are, anything else as indented JSON. */
export function formatContent(value: unknown): string {
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

export type MessagePart =
  | { kind: 'text' | 'thinking'; text: string }
  | { kind: 'tool_call' | 'tool_result'; name: string; content: string }
  | { kind: 'other'; content: string }

export type TraceMessage = {
  /** Position in the list -- the list is never reordered, so it is a stable key. */
  id: string
  role: string
  parts: (MessagePart & { id: string })[]
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function readPart(part: unknown): MessagePart {
  if (!isRecord(part)) return { kind: 'other', content: formatContent(part) }
  const name = typeof part.name === 'string' ? part.name : ''
  if ((part.type === 'text' || part.type === 'thinking') && typeof part.content === 'string')
    return { kind: part.type, text: part.content }
  if (part.type === 'tool_call')
    return { kind: 'tool_call', name, content: formatContent(part.arguments ?? null) }
  if (part.type === 'tool_call_response')
    return { kind: 'tool_result', name, content: formatContent(part.result ?? null) }
  return { kind: 'other', content: formatContent(part) }
}

/**
 * The parts of a message upstream saved for a workflow's model node: `{ role, text, files,
 * tool_calls }`, with each tool call in the model API's `{ function: { name, arguments } }` form.
 */
function readSavedParts(item: Record<string, unknown>): MessagePart[] {
  const parts: MessagePart[] = []
  if (typeof item.text === 'string' && item.text) parts.push({ kind: 'text', text: item.text })
  for (const call of Array.isArray(item.tool_calls) ? item.tool_calls : []) {
    const fn = isRecord(call) && isRecord(call.function) ? call.function : null
    parts.push(
      fn
        ? {
            kind: 'tool_call',
            name: typeof fn.name === 'string' ? fn.name : '',
            content: formatContent(fn.arguments ?? null),
          }
        : { kind: 'other', content: formatContent(call) },
    )
  }
  for (const file of Array.isArray(item.files) ? item.files : [])
    parts.push({ kind: 'other', content: formatContent(file) })
  return parts
}

/**
 * A model request's input or reply read as messages, or `null` for anything else, which the pane
 * shows as JSON instead. Two shapes are messages:
 *
 * - `[{ role, parts }]`, OpenTelemetry's GenAI shape, which is how an Agent's requests are kept (a
 *   request's input is what the model was sent, system prompt first);
 * - `[{ role, text }]`, what upstream saves for a workflow's model node -- also what it sent.
 */
export function asMessages(value: unknown): TraceMessage[] | null {
  if (!Array.isArray(value) || value.length === 0) return null
  const messages: TraceMessage[] = []
  for (const [index, item] of value.entries()) {
    if (!isRecord(item) || typeof item.role !== 'string') return null
    const parts = Array.isArray(item.parts)
      ? item.parts.map(readPart)
      : typeof item.text === 'string'
        ? readSavedParts(item)
        : null
    if (!parts) return null
    messages.push({
      id: `m${index}`,
      role: item.role,
      parts: parts.map((part, at) => ({ id: `m${index}p${at}`, ...part })),
    })
  }
  return messages
}

/** The tool definitions a model request was sent, when content was kept. */
export function toolDefinitions(span: TraceSpan): unknown[] | null {
  let value = span.metadata['gen_ai.tool.definitions']
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      return null
    }
  }
  return Array.isArray(value) && value.length > 0 ? value : null
}

/** Metadata keys the detail pane shows in its own fields rather than in the attribute list. */
const SHOWN_ELSEWHERE = new Set([
  'model_name',
  'prompt_tokens',
  'completion_tokens',
  'total_tokens',
  'total_price',
  'currency',
  'gen_ai.tool.definitions',
])

export function extraMetadata(span: TraceSpan): [string, string][] {
  return Object.entries(span.metadata)
    .filter(([key, value]) => !SHOWN_ELSEWHERE.has(key) && value !== null && value !== '')
    .map(([key, value]) => [key, typeof value === 'string' ? value : JSON.stringify(value)])
}
