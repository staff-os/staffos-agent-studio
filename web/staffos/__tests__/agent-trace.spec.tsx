import type { AgentTrace, TraceSpan } from '../agent-trace/api'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { AgentTraceRow, LocalTraceRow, MessageTraceRow } from '../agent-trace'
import { localTraceTarget, tracePath, windowPath } from '../agent-trace/api'
import {
  asMessages,
  diagnose,
  formatDuration,
  isChatflowRoot,
  isMessageRoot,
  layoutTrace,
  MANY_LLM_CALLS_THRESHOLD,
  REPEATED_TOOL_THRESHOLD,
  stepName,
  summarizeStep,
  toolDefinitions,
} from '../agent-trace/model'

/**
 * [staffos] Local Agent traces in the console: where the row appears (and where it stays out of
 * the way), what the viewer puts on the time axis, and the rule-based pointers it lists first.
 */

const { get, put, del, params } = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  params: {} as { appId?: string },
}))

vi.mock('@/service/base', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/base')>()),
  get,
  put,
  del,
}))

vi.mock('@/service/console', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/console')>()
  const { withConsoleResponses } = await import('@/test/console/service-responses')
  const { createAgentFixture } = await import('@/test/fixtures/agent')
  return {
    ...actual,
    consoleQuery: withConsoleResponses(actual.consoleQuery, {
      'agent.byAgentId.get': async () => createAgentFixture({ id: 'agent-1', name: 'Research Agent' }),
    }),
  }
})

vi.mock('@/app/notifications', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

vi.mock('@/next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/next/navigation')>()),
  useParams: () => params,
}))

const span = (overrides: Partial<TraceSpan> & Pick<TraceSpan, 'id'>): TraceSpan => ({
  parent_id: 'root',
  name: overrides.id,
  kind: 'chain',
  status: 'ok',
  error: null,
  start_offset_ms: 0,
  duration_ms: 100,
  metadata: {},
  inputs: null,
  outputs: null,
  ...overrides,
})

const trace = (spans: TraceSpan[], overrides: Partial<AgentTrace> = {}): AgentTrace => ({
  id: 'run-1',
  trace_id: 'f'.repeat(32),
  app_id: 'app-1',
  agent_id: 'agent-1',
  source_kind: 'message',
  source_id: 'message-1',
  status: 'ok',
  error: null,
  started_at: '2026-11-07T00:00:00Z',
  duration_ms: 3000,
  content_captured: false,
  summary: {
    spans: spans.length,
    llm_calls: spans.filter((item) => item.kind === 'llm').length,
    tool_calls: spans.filter((item) => item.kind === 'tool').length,
    tool_errors: spans.filter((item) => item.kind === 'tool' && item.status === 'error').length,
    prompt_tokens: 250,
    completion_tokens: 50,
    total_tokens: 300,
    total_price: '0.0030000',
    currency: 'USD',
  },
  focus_span_id: null,
  spans,
  ...overrides,
})

const agentTurn = () =>
  trace([
    span({ id: 'root', parent_id: null, name: 'Agent turn', duration_ms: 3000 }),
    span({
      id: 'agent',
      name: 'Agent execution',
      kind: 'agent',
      start_offset_ms: 1000,
      duration_ms: 1500,
    }),
    span({
      id: 'chat-2',
      parent_id: 'agent',
      name: 'chat',
      kind: 'llm',
      start_offset_ms: 2000,
      duration_ms: 400,
      metadata: {
        model_name: 'model-one',
        total_tokens: 180,
        prompt_tokens: 150,
        completion_tokens: 30,
      },
    }),
    span({
      id: 'chat-1',
      parent_id: 'agent',
      name: 'chat',
      kind: 'llm',
      start_offset_ms: 1100,
      duration_ms: 300,
      metadata: { model_name: 'model-one', total_tokens: 120 },
    }),
    span({
      id: 'search',
      parent_id: 'agent',
      name: 'execute_tool search',
      kind: 'tool',
      status: 'error',
      error: 'Agent operation failed',
      start_offset_ms: 1500,
      duration_ms: 400,
      metadata: { 'gen_ai.tool.name': 'search' },
    }),
  ])

const refusal = (status: number, code: string) =>
  new Response(JSON.stringify({ code }), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const closedWindow = {
  open: false,
  expires_at: null,
  opened_by: null,
  always_on: false,
  external_destination: false,
  max_hours: 24,
}

describe('trace layout', () => {
  it('puts spans in tree order, children by start time, on a shared time axis', () => {
    const rows = layoutTrace(agentTurn())
    expect(rows.map((row) => [row.span.id, row.depth])).toEqual([
      ['root', 0],
      ['agent', 1],
      ['chat-1', 2],
      ['search', 2],
      ['chat-2', 2],
    ])
    const search = rows.find((row) => row.span.id === 'search')!
    expect(search.left).toBeCloseTo(0.5)
    expect(search.width).toBeCloseTo(400 / 3000)
  })

  it('treats a span whose parent is outside the trace as a root, and draws a cycle once', () => {
    const rows = layoutTrace(
      trace([
        span({ id: 'orphan', parent_id: 'workflow-node' }),
        span({ id: 'a', parent_id: 'b' }),
        span({ id: 'b', parent_id: 'a' }),
      ]),
    )
    expect(rows.map((row) => row.span.id)).toEqual(['orphan'])
  })

  it('runs an unfinished span to the end of the axis', () => {
    const [row] = layoutTrace(
      trace([span({ id: 'open', parent_id: null, start_offset_ms: 1500, duration_ms: null })]),
    )
    expect(row!.left).toBeCloseTo(0.5)
    expect(row!.width).toBeCloseTo(0.5)
  })

  it('formats durations for reading', () => {
    expect(formatDuration(null)).toBe('-')
    expect(formatDuration(850)).toBe('850ms')
    expect(formatDuration(3210)).toBe('3.21s')
    expect(formatDuration(42_000)).toBe('42.0s')
    expect(formatDuration(125_000)).toBe('2m 05s')
  })
})

describe('trace diagnostics', () => {
  it('points at a failed tool first', () => {
    expect(diagnose(agentTurn())).toEqual([
      { kind: 'tool_error', spanId: 'search', tool: 'search' },
    ])
  })

  it('lists a failed run before anything else', () => {
    const findings = diagnose(
      trace([span({ id: 'root', parent_id: null })], { status: 'error', error: 'boom' }),
    )
    expect(findings[0]).toEqual({ kind: 'run_error', message: 'boom' })
  })

  it('flags the same tool called again and again', () => {
    const calls = Array.from({ length: REPEATED_TOOL_THRESHOLD }, (_, index) =>
      span({ id: `call-${index}`, kind: 'tool', metadata: { 'gen_ai.tool.name': 'search' } }),
    )
    expect(diagnose(trace(calls))).toContainEqual({
      kind: 'repeated_tool',
      spanId: 'call-0',
      tool: 'search',
      count: REPEATED_TOOL_THRESHOLD,
    })
    expect(diagnose(trace(calls.slice(1))).some((item) => item.kind === 'repeated_tool')).toBe(
      false,
    )
  })

  it('flags a run that made many model requests', () => {
    const calls = Array.from({ length: MANY_LLM_CALLS_THRESHOLD }, (_, index) =>
      span({ id: `chat-${index}`, kind: 'llm' }),
    )
    expect(diagnose(trace(calls))).toContainEqual({
      kind: 'many_llm_calls',
      count: MANY_LLM_CALLS_THRESHOLD,
    })
  })

  it('flags a step that took most of a long run, and one that never ended', () => {
    const findings = diagnose(
      trace(
        [
          span({ id: 'slow', name: 'chat', kind: 'llm', duration_ms: 20_000 }),
          span({ id: 'quick', kind: 'llm', duration_ms: 5_000 }),
          span({ id: 'hung', name: 'fetch', kind: 'tool', duration_ms: null }),
        ],
        { duration_ms: 30_000 },
      ),
    )
    expect(findings).toContainEqual({
      kind: 'slow_step',
      spanId: 'slow',
      name: 'chat',
      durationMs: 20_000,
    })
    expect(findings).toContainEqual({ kind: 'unfinished', spanId: 'hung', name: 'fetch' })
    expect(findings.some((item) => 'spanId' in item && item.spanId === 'quick')).toBe(false)
  })
})

describe('trace row', () => {
  beforeEach(() => {
    document.documentElement.dataset.enterpriseMode = 'true'
  })

  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    vi.clearAllMocks()
  })

  const source = { kind: 'agent', agentId: 'agent-1', messageId: 'message-1' } as const

  it('renders nothing and asks nothing on an upstream build', () => {
    delete document.documentElement.dataset.enterpriseMode
    const { container } = renderWithConsoleQuery(<AgentTraceRow source={source} />)
    expect(container).toBeEmptyDOMElement()
    expect(get).not.toHaveBeenCalled()
  })

  it('stays out of the way for a run with nothing collected, or with traces switched off', async () => {
    get.mockResolvedValueOnce({ status: 'not_collected', reason: null, trace: null })
    const first = renderWithConsoleQuery(<AgentTraceRow source={source} />)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
    expect(first.container).toBeEmptyDOMElement()
    first.unmount()

    get.mockRejectedValueOnce(refusal(404, 'agent_trace_disabled'))
    const second = renderWithConsoleQuery(
      <AgentTraceRow source={{ ...source, messageId: 'message-2' }} />,
    )
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2))
    expect(second.container).toBeEmptyDOMElement()
  })

  it('says a run is still being collected', async () => {
    get.mockResolvedValue({ status: 'collecting', reason: null, trace: null })
    renderWithConsoleQuery(<AgentTraceRow source={source} />)
    expect(await screen.findByText('common.staffos.agentTrace.row.collecting')).toBeInTheDocument()
  })

  it('summarises a kept trace and opens it on a time axis with the failed tool selected', async () => {
    get.mockImplementation((url: string) =>
      Promise.resolve(
        url === windowPath(source)
          ? closedWindow
          : { status: 'ready', reason: null, trace: agentTurn() },
      ),
    )
    renderWithConsoleQuery(<AgentTraceRow source={source} />)

    expect(await screen.findByText(/common\.staffos\.agentTrace\.row\.ready/)).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith(tracePath(source))
    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.agentTrace.row.view' }))

    const steps = await screen.findByRole('list', {
      name: 'common.staffos.agentTrace.waterfall.label',
    })
    expect(steps.querySelectorAll('li')).toHaveLength(5)
    // The failed tool is where the viewer opens, and the finding points at it.
    expect(screen.getByRole('button', { pressed: true })).toHaveTextContent('search')
    expect(screen.getByText(/common\.staffos\.agentTrace\.findings\.toolError/)).toBeInTheDocument()
    expect(screen.getByText('common.staffos.agentTrace.detail.contentNotKept')).toBeInTheDocument()
    // No content kept and no window open: the bar offers one.
    expect(
      await screen.findByRole('button', {
        name: /common\.staffos\.agentTrace\.window\.openFor.*"count":4/,
      }),
    ).toBeInTheDocument()
  })

  it('opens a content window for the app', async () => {
    get.mockImplementation((url: string) =>
      Promise.resolve(
        url === windowPath(source)
          ? closedWindow
          : { status: 'ready', reason: null, trace: agentTurn() },
      ),
    )
    put.mockResolvedValue({
      ...closedWindow,
      open: true,
      expires_at: '2026-11-07T04:00:00+00:00',
      opened_by: { id: 'account-1', name: '张三' },
    })
    renderWithConsoleQuery(<AgentTraceRow source={source} />)
    fireEvent.click(
      await screen.findByRole('button', { name: 'common.staffos.agentTrace.row.view' }),
    )
    fireEvent.click(
      await screen.findByRole('button', {
        name: /common\.staffos\.agentTrace\.window\.openFor.*"count":4/,
      }),
    )

    await waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        windowPath(source),
        { body: { hours: 4 } },
      ),
    )
    expect(
      await screen.findByText(/common\.staffos\.agentTrace\.window\.open:.*张三/),
    ).toBeInTheDocument()
  })
})

/**
 * A chatflow run as upstream's workflow terminal builds it: the message, the run, a model node,
 * and an Agent node with the Agent's own model requests and a tool call under it.
 */
const appRun = () =>
  trace(
    [
      span({
        id: 'message-1',
        parent_id: null,
        name: 'chatflow_run-1',
        duration_ms: 3000,
        metadata: { trace_entity_type: 'message' },
      }),
      // Span ids are upstream's re-derived ones; the run's own id is in the metadata.
      span({
        id: 'span-run',
        parent_id: 'message-1',
        name: 'workflow_run-1',
        duration_ms: 3000,
        metadata: { workflow_run_id: 'run-1' },
      }),
      span({
        id: 'llm-node',
        parent_id: 'span-run',
        name: 'llm_Rewrite question',
        kind: 'llm',
        duration_ms: 500,
        metadata: { node_execution_id: 'llm-node', node_type: 'llm' },
      }),
      span({
        id: 'agent-node',
        parent_id: 'span-run',
        name: 'agent_Research',
        kind: 'agent',
        start_offset_ms: 600,
        duration_ms: 2200,
        metadata: { node_execution_id: 'agent-node', node_type: 'agent' },
      }),
      span({ id: 'agent-chat-1', parent_id: 'agent-node', name: 'chat', kind: 'llm' }),
      span({
        id: 'agent-tool',
        parent_id: 'agent-node',
        name: 'execute_tool search',
        kind: 'tool',
        status: 'error',
        metadata: { 'gen_ai.tool.name': 'search' },
      }),
      span({ id: 'agent-chat-2', parent_id: 'agent-node', name: 'chat', kind: 'llm' }),
    ],
    { source_kind: 'workflow', source_id: 'run-1', agent_id: null },
  )

describe('app runs', () => {
  beforeEach(() => {
    document.documentElement.dataset.enterpriseMode = 'true'
  })

  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    vi.clearAllMocks()
  })

  it('reads every source upstream shows a trace row for', () => {
    expect(localTraceTarget({ kind: 'agent', agentId: 'a', messageId: 'm' })).toEqual({
      source: { kind: 'agent', agentId: 'a', messageId: 'm' },
    })
    expect(localTraceTarget({ kind: 'node', appId: 'app', nodeExecutionId: 'n' })).toEqual({
      source: { kind: 'node', appId: 'app', sourceId: 'n' },
    })
    // A node of a workflow run is asked for as the run: one request for the whole run panel.
    expect(
      localTraceTarget({
        kind: 'workflow',
        appId: 'app',
        workflowRunId: 'r',
        nodeExecutionId: 'n',
      }),
    ).toEqual({
      source: { kind: 'workflow', appId: 'app', sourceId: 'r' },
      focusNodeExecutionId: 'n',
    })
  })

  it('counts what happened inside one step', () => {
    expect(summarizeStep(appRun(), 'agent-node')).toEqual({
      llmCalls: 2,
      toolCalls: 1,
      toolErrors: 1,
      durationMs: 2200,
    })
    expect(summarizeStep(appRun(), 'llm-node')).toMatchObject({ llmCalls: 1, toolCalls: 0 })
    expect(summarizeStep(appRun(), 'missing')).toMatchObject({ llmCalls: 0, durationMs: null })
  })

  it("names a workflow's nodes by their titles", () => {
    const spans = appRun().spans
    expect(spans.map(stepName)).toEqual([
      'chatflow_run-1',
      'workflow_run-1',
      'Rewrite question',
      'Research',
      'chat',
      'search',
      'chat',
    ])
    // A tool node without the OpenTelemetry attribute is named by its title too.
    expect(
      stepName(
        span({
          id: 't',
          name: 'tool_Search web',
          kind: 'tool',
          metadata: { node_execution_id: 't', node_type: 'tool' },
        }),
      ),
    ).toBe('Search web')
  })

  it("does not take a workflow's own repeated nodes for an Agent going round in circles", () => {
    const iteration = Array.from(
      { length: Math.max(MANY_LLM_CALLS_THRESHOLD, REPEATED_TOOL_THRESHOLD) },
      (_, index) => [
        span({
          id: `llm-${index}`,
          kind: 'llm',
          metadata: { node_execution_id: `llm-${index}`, node_type: 'llm' },
        }),
        span({
          id: `tool-${index}`,
          name: 'tool_Fetch',
          kind: 'tool',
          metadata: { node_execution_id: `tool-${index}`, node_type: 'tool' },
        }),
      ],
    ).flat()
    const kinds = diagnose(trace(iteration)).map((finding) => finding.kind)
    expect(kinds).not.toContain('many_llm_calls')
    expect(kinds).not.toContain('repeated_tool')
  })

  it("shows an Agent node's own counts in the tracing tab and opens the run on that node", async () => {
    const source = { kind: 'workflow', appId: 'app-1', workflowRunId: 'run-1' } as const
    get.mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('trace-content-window')
          ? closedWindow
          : { status: 'ready', reason: null, trace: appRun() },
      ),
    )
    renderWithConsoleQuery(
      <dl>
        <LocalTraceRow source={source} />
        <LocalTraceRow source={{ ...source, nodeExecutionId: 'agent-node' }} subject="Research" />
        <LocalTraceRow source={{ ...source, nodeExecutionId: 'not-in-this-tree' }} />
      </dl>,
    )

    // The run's row, the Agent node's row; the node the tree does not have gets none.
    expect(
      await screen.findByText(/row\.ready:\{"llm":3,"tools":1,"duration":"3\.00s"\}/),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/row\.ready:\{"llm":2,"tools":1,"duration":"2\.20s"\}/),
    ).toBeInTheDocument()
    const views = screen.getAllByRole('button', { name: /common\.staffos\.agentTrace\.row\.view/ })
    expect(views).toHaveLength(2)
    // One request for every row of the run.
    expect(
      get.mock.calls.filter(([url]) => url === '/staffos/apps/app-1/traces/workflow/run-1'),
    ).toHaveLength(1)

    fireEvent.click(
      screen.getByRole('button', { name: 'common.staffos.agentTrace.row.view Research' }),
    )
    expect(await screen.findByRole('button', { pressed: true })).toHaveTextContent('Research')
    // The run's roots are named for what they are.
    expect(screen.getAllByText('common.staffos.agentTrace.span.workflow').length).toBeGreaterThan(0)
    expect(screen.getAllByText('common.staffos.agentTrace.span.chatflow').length).toBeGreaterThan(0)
  })

  it('keeps a click in the viewer from closing the run log it was opened from', async () => {
    // The run log of a chatflow message closes on any click it hears on the document outside
    // itself (`useClickAway`); the viewer is portalled out of it, so its clicks must stop short.
    const heardOutside = vi.fn()
    document.addEventListener('click', heardOutside)
    try {
      get.mockImplementation((url: string) =>
        Promise.resolve(
          url.endsWith('trace-content-window')
            ? closedWindow
            : { status: 'ready', reason: null, trace: appRun() },
        ),
      )
      renderWithConsoleQuery(
        <dl>
          <LocalTraceRow source={{ kind: 'workflow', appId: 'app-1', workflowRunId: 'run-1' }} />
        </dl>,
      )
      fireEvent.click(
        await screen.findByRole('button', { name: 'common.staffos.agentTrace.row.view' }),
      )
      heardOutside.mockClear()

      fireEvent.click(await screen.findByRole('button', { name: /Rewrite question/ }))

      expect(heardOutside).not.toHaveBeenCalled()
      expect(screen.getByRole('button', { name: /Rewrite question/ })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
    } finally {
      document.removeEventListener('click', heardOutside)
    }
  })

  it("reads a workflow model node's saved prompts as the messages it sent", () => {
    const messages = asMessages([
      { role: 'system', text: 'Answer in one line.', files: [] },
      {
        role: 'assistant',
        text: '',
        tool_calls: [
          { id: '1', type: 'function', function: { name: 'lookup', arguments: '{"q":"x"}' } },
        ],
      },
      {
        role: 'user',
        text: 'What is in it?',
        files: [{ type: 'image', data: 'abc...[TRUNCATED]...xyz' }],
      },
    ])
    expect(messages?.map((message) => message.role)).toEqual(['system', 'assistant', 'user'])
    expect(messages?.[0]!.parts).toEqual([
      { id: 'm0p0', kind: 'text', text: 'Answer in one line.' },
    ])
    expect(messages?.[1]!.parts).toEqual([
      { id: 'm1p0', kind: 'tool_call', name: 'lookup', content: '{"q":"x"}' },
    ])
    expect(messages?.[2]!.parts.map((part) => part.kind)).toEqual(['text', 'other'])
    // Neither shape: not messages.
    expect(asMessages([{ role: 'user', content: 'hi' }])).toBeNull()
  })
})

const SYSTEM_PROMPT = 'You can run commands in an isolated shell workspace.\nBe brief.'

/** A model request kept with content: what it was sent, system prompt first, and what it said. */
const modelRequest = () =>
  trace(
    [
      span({ id: 'root', parent_id: null, name: 'Agent turn', duration_ms: 3000 }),
      span({
        id: 'chat-1',
        name: 'chat qwen3',
        kind: 'llm',
        metadata: {
          model_name: 'qwen3',
          'gen_ai.tool.definitions': [{ name: 'shell_run' }, { name: 'shell_wait' }],
        },
        inputs: [
          { role: 'system', parts: [{ type: 'text', content: SYSTEM_PROMPT }] },
          { role: 'user', parts: [{ type: 'text', content: 'run it' }] },
          {
            role: 'assistant',
            parts: [
              { type: 'thinking', content: 'one script will do' },
              { type: 'tool_call', id: '1', name: 'shell_run', arguments: { script: 'echo 1' } },
            ],
          },
          {
            role: 'tool',
            parts: [{ type: 'tool_call_response', id: '1', name: 'shell_run', result: '1' }],
          },
        ],
        outputs: [{ role: 'assistant', parts: [{ type: 'text', content: 'It printed 1.' }] }],
      }),
    ],
    { content_captured: true, focus_span_id: 'chat-1' },
  )

describe('messages of chat, agent-chat and completion apps', () => {
  beforeEach(() => {
    document.documentElement.dataset.enterpriseMode = 'true'
  })

  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    delete params.appId
    vi.clearAllMocks()
  })

  /** A chat message as collected: the message, and the model request at its end. */
  const chatMessage = () =>
    trace(
      [
        span({
          id: 'root',
          parent_id: null,
          name: 'message',
          duration_ms: 4000,
          metadata: { trace_entity_type: 'message' },
        }),
        span({
          id: 'request',
          name: 'chat model-one',
          kind: 'llm',
          start_offset_ms: 2500,
          duration_ms: 1500,
          metadata: { model_name: 'model-one', prompt_tokens: 40, completion_tokens: 3 },
        }),
      ],
      { agent_id: null, duration_ms: 4000 },
    )

  const answer = (body: object) =>
    get.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith('trace-content-window') ? closedWindow : body),
    )

  it("asks for the message in the page's app and opens it named as a message", async () => {
    params.appId = 'app-9'
    answer({ status: 'ready', reason: null, trace: chatMessage() })
    renderWithConsoleQuery(<MessageTraceRow messageId="message-1" />)

    expect(await screen.findByText(/common\.staffos\.agentTrace\.row\.ready/)).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith(
      tracePath({ kind: 'message', appId: 'app-9', sourceId: 'message-1' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'common.staffos.agentTrace.row.view' }))
    expect(
      await screen.findByRole('button', { name: /common\.staffos\.agentTrace\.span\.message/ }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /chat model-one/ })).toBeInTheDocument()
  })

  it('prefers the app the panel names over the page', async () => {
    params.appId = 'page-app'
    answer({ status: 'collecting', reason: null, trace: null })
    renderWithConsoleQuery(<MessageTraceRow appId="panel-app" messageId="message-1" />)

    expect(await screen.findByText('common.staffos.agentTrace.row.collecting')).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith(
      tracePath({ kind: 'message', appId: 'panel-app', sourceId: 'message-1' }),
    )
  })

  it('renders nothing and asks nothing without an app, a message or the enterprise build', () => {
    const without = [
      <MessageTraceRow key="app" messageId="message-1" />,
      <MessageTraceRow key="message" appId="app-1" />,
    ]
    for (const row of without) {
      const { container, unmount } = renderWithConsoleQuery(row)
      expect(container).toBeEmptyDOMElement()
      unmount()
    }
    delete document.documentElement.dataset.enterpriseMode
    const { container } = renderWithConsoleQuery(
      <MessageTraceRow appId="app-1" messageId="message-1" />,
    )
    expect(container).toBeEmptyDOMElement()
    expect(get).not.toHaveBeenCalled()
  })

  it("tells a message's own root from a chatflow's", () => {
    const root = (name: string) =>
      span({ id: name, parent_id: null, name, metadata: { trace_entity_type: 'message' } })
    expect(isMessageRoot(root('message'))).toBe(true)
    expect(isChatflowRoot(root('message'))).toBe(false)
    expect(isMessageRoot(root('chatflow_run-1'))).toBe(false)
    expect(isMessageRoot(span({ id: 'message', name: 'message' }))).toBe(false)
  })
})

describe('model messages', () => {
  it('reads a request as messages, part by part, and anything else as not messages', () => {
    const messages = asMessages(modelRequest().spans[1]!.inputs)
    expect(messages?.map((message) => message.role)).toEqual([
      'system',
      'user',
      'assistant',
      'tool',
    ])
    expect(messages?.[2]!.parts.map((part) => part.kind)).toEqual(['thinking', 'tool_call'])
    expect(messages?.[2]!.parts[1]).toMatchObject({
      kind: 'tool_call',
      name: 'shell_run',
      content: JSON.stringify({ script: 'echo 1' }, null, 2),
    })
    expect(messages?.[3]!.parts[0]).toMatchObject({ kind: 'tool_result', content: '1' })

    expect(asMessages({ query: 'hi' })).toBeNull()
    expect(asMessages([])).toBeNull()
    expect(asMessages([{ role: 'user', parts: [] }, 'loose'])).toBeNull()
    expect(
      asMessages([{ role: 'user', parts: [{ type: 'image', url: 'x' }] }])?.[0]!.parts[0]!.kind,
    ).toBe('other')
  })

  it('finds the tool definitions a request was sent, decoded or as JSON text', () => {
    expect(toolDefinitions(modelRequest().spans[1]!)).toHaveLength(2)
    expect(
      toolDefinitions(span({ id: 'x', metadata: { 'gen_ai.tool.definitions': '[{"name":"a"}]' } })),
    ).toEqual([{ name: 'a' }])
    expect(
      toolDefinitions(span({ id: 'y', metadata: { 'gen_ai.tool.definitions': 'nope' } })),
    ).toBeNull()
    expect(toolDefinitions(span({ id: 'z' }))).toBeNull()
  })
})

describe('model request detail', () => {
  beforeEach(() => {
    document.documentElement.dataset.enterpriseMode = 'true'
  })

  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    vi.clearAllMocks()
  })

  const source = { kind: 'agent', agentId: 'agent-1', messageId: 'message-1' } as const

  it('shows what the model was sent, system prompt folded with its length, and the raw JSON', async () => {
    get.mockImplementation((url: string) =>
      Promise.resolve(
        url === windowPath(source)
          ? { ...closedWindow, always_on: true }
          : { status: 'ready', reason: null, trace: modelRequest() },
      ),
    )
    renderWithConsoleQuery(<AgentTraceRow source={source} />)
    fireEvent.click(
      await screen.findByRole('button', { name: 'common.staffos.agentTrace.row.view' }),
    )

    const prompt = await screen.findByText(
      `common.staffos.agentTrace.message.systemPrompt:{"chars":"${SYSTEM_PROMPT.length}"}`,
    )
    // Folded: the summary is there, the prompt text is inside a closed <details>.
    expect(prompt.closest('details')).not.toHaveAttribute('open')
    expect(screen.getByText('run it')).toBeInTheDocument()
    expect(screen.getByText('common.staffos.agentTrace.message.role.user')).toBeInTheDocument()
    expect(screen.getByText('common.staffos.agentTrace.message.role.tool')).toBeInTheDocument()
    expect(
      screen.getByText('common.staffos.agentTrace.message.toolCall:{"name":"shell_run"}'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('common.staffos.agentTrace.message.toolResult:{"name":"shell_run"}'),
    ).toBeInTheDocument()
    expect(screen.getByText('It printed 1.')).toBeInTheDocument()
    // One raw view for the input, one for the output; the tool definitions in their own fold.
    expect(screen.getAllByText('common.staffos.agentTrace.message.raw')).toHaveLength(2)
    expect(
      screen.getByText('common.staffos.agentTrace.detail.toolDefinitions:{"count":2}'),
    ).toBeInTheDocument()
  })
})
