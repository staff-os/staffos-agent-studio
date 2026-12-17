import type { ExternalTraceSource } from '@/app/components/workflow/run/external-trace-row'
import { queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- enterprise routes have no generated contract
import { del, get, put } from '@/service/base'

/**
 * [staffos] Client for `api/controllers/staffos/agent_traces_api.py`: the local tree of one Agent
 * run, and the per-app window during which runs keep their content.
 *
 * `service/base` rather than `consoleQuery` for the same reason as `staffos/invocations/api.ts`:
 * the generated contracts come from upstream's OpenAPI schema, which has no enterprise routes.
 * The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/traces/`
 * holds the server to it.
 */

/** Upstream's canonical span kinds (`CanonicalSpanKind`). */
export type TraceSpanKind = 'llm' | 'tool' | 'agent' | 'chain' | 'retriever' | (string & {})

export type TraceSpan = {
  id: string
  parent_id: string | null
  name: string
  kind: TraceSpanKind
  status: 'ok' | 'error' | (string & {})
  /** Upstream's generic "Agent operation failed" unless content was kept. */
  error: string | null
  /** Milliseconds from the start of the trace. */
  start_offset_ms: number
  /** Null for a span that never ended. */
  duration_ms: number | null
  metadata: Record<string, unknown>
  /** Null unless the run kept its content. */
  inputs: unknown
  outputs: unknown
}

export type AgentTraceSummary = {
  spans: number
  llm_calls: number
  tool_calls: number
  tool_errors: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  /** A decimal string, so a price is never rounded on the way. */
  total_price: string | null
  currency: string | null
}

export type AgentTrace = {
  id: string
  trace_id: string
  app_id: string
  agent_id: string | null
  source_kind: string
  source_id: string
  status: 'ok' | 'error'
  error: string | null
  started_at: string
  duration_ms: number
  content_captured: boolean
  summary: AgentTraceSummary
  /** The node execution's own span, when the trace was asked for from a workflow node. */
  focus_span_id: string | null
  spans: TraceSpan[]
}

/**
 * - `ready`: the tree is kept.
 * - `collecting`: the run is going, or its last spans are on their way -- ask again shortly.
 * - `not_collected`: there was never anything to collect. Shown as nothing at all.
 * - `unavailable`: collection started and did not finish; `reason` is upstream's code for why.
 */
export type TraceLookupStatus = 'ready' | 'collecting' | 'not_collected' | 'unavailable'

export type TraceLookup = {
  status: TraceLookupStatus
  reason: string | null
  trace: AgentTrace | null
}

/** Where a trace is asked for from: an Agent's own log, or any run of an app. */
export type AgentTraceSource =
  | { kind: 'agent'; agentId: string; messageId: string }
  | { kind: 'message' | 'workflow' | 'node'; appId: string; sourceId: string }

export type LocalTraceTarget = {
  source: AgentTraceSource
  /** The node to count and open on, when the row stands for one node of a workflow run. */
  focusNodeExecutionId?: string
}

/**
 * Upstream's source as the local one. A node inside a workflow run is asked for as that run, so
 * every row of one run panel -- the run's own and each Agent node's -- shares one request, and
 * the node is found in the tree here. A node on its own (a single-step run, an Agent's log line
 * from a workflow) is asked for as the node, and the server says which span it is.
 */
export function localTraceTarget(source: ExternalTraceSource): LocalTraceTarget {
  switch (source.kind) {
    case 'agent':
      return { source: { kind: 'agent', agentId: source.agentId, messageId: source.messageId } }
    case 'node':
      return { source: { kind: 'node', appId: source.appId, sourceId: source.nodeExecutionId } }
    case 'workflow':
      return {
        source: { kind: 'workflow', appId: source.appId, sourceId: source.workflowRunId },
        focusNodeExecutionId: source.nodeExecutionId,
      }
  }
}

export type ContentWindowState = {
  open: boolean
  expires_at: string | null
  opened_by: { id: string; name: string } | null
  /** Content is kept for every run on this deployment; there is no window to open. */
  always_on: boolean
  /** The app sends traces to a provider, whose own content setting applies instead. */
  external_destination: boolean
  max_hours: number
}

/** The server's `{code}` on a refusal, kept so "switched off" can be told from a failure. */
export class AgentTraceRequestError extends Error {
  readonly status: number
  readonly code: string | undefined

  constructor(status: number, code: string | undefined) {
    super(code ?? `HTTP ${status}`)
    this.name = 'AgentTraceRequestError'
    this.status = status
    this.code = code
  }
}

/**
 * Every request of this module, with the server's `{code}` read off a rejection. One place for the
 * `service/base` calls: upstream deprecates them for console routes that have a generated
 * contract, and enterprise routes have none (same as `staffos/skill-market/api.ts`).
 */
async function request<T>(
  method: 'GET' | 'PUT' | 'DELETE',
  path: string,
  body?: object,
): Promise<T> {
  try {
    if (method === 'PUT')
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      return await put<T>(path, body ? { body } : {})
    if (method === 'DELETE')
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      return await del<T>(path)
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    return await get<T>(path)
  } catch (error) {
    if (!(error instanceof Response)) throw error
    const body = (await error
      .clone()
      .json()
      .catch(() => null)) as { code?: unknown } | null
    throw new AgentTraceRequestError(
      error.status,
      typeof body?.code === 'string' ? body.code : undefined,
    )
  }
}

/** Local traces are off on this deployment, or the source is not one this reader may open. */
export const isAgentTraceHidden = (error: unknown): boolean =>
  error instanceof AgentTraceRequestError &&
  (error.code === 'agent_trace_disabled' || error.status === 403 || error.status === 404)

export const tracePath = (source: AgentTraceSource) =>
  source.kind === 'agent'
    ? `/staffos/agent/${source.agentId}/traces/${source.messageId}`
    : `/staffos/apps/${source.appId}/traces/${source.kind}/${source.sourceId}`

export const windowPath = (source: AgentTraceSource) =>
  source.kind === 'agent'
    ? `/staffos/agent/${source.agentId}/trace-content-window`
    : `/staffos/apps/${source.appId}/trace-content-window`

export const agentTraceKeys = {
  all: ['staffos', 'agent-trace'] as const,
  trace: (source: AgentTraceSource) => ['staffos', 'agent-trace', tracePath(source)] as const,
  window: (source: AgentTraceSource) => ['staffos', 'agent-trace', windowPath(source)] as const,
}

/** How often a trace still being collected is asked for again. */
export const COLLECTING_POLL_MS = 3000

export const agentTraceQueryOptions = (source: AgentTraceSource) =>
  queryOptions({
    queryKey: agentTraceKeys.trace(source),
    queryFn: () => request<TraceLookup>('GET', tracePath(source)),
    refetchInterval: (query) =>
      query.state.data?.status === 'collecting' ? COLLECTING_POLL_MS : false,
    retry: false,
    staleTime: 30_000,
  })

export const contentWindowQueryOptions = (source: AgentTraceSource) =>
  queryOptions({
    queryKey: agentTraceKeys.window(source),
    queryFn: () => request<ContentWindowState>('GET', windowPath(source)),
    retry: false,
  })

export const openContentWindow = (source: AgentTraceSource, hours: number) =>
  request<ContentWindowState>('PUT', windowPath(source), { hours })

export const closeContentWindow = (source: AgentTraceSource) =>
  request<ContentWindowState>('DELETE', windowPath(source))
