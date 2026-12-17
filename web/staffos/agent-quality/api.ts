import { queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- enterprise routes have no generated contract
import { del, get, post } from '@/service/base'

/**
 * [staffos] Client for `api/controllers/staffos/agent_quality_api.py`: an Agent's evaluation case
 * set, repeated evaluation runs (pass@k / pass^k, paired comparison) and its run limits.
 *
 * `service/base` rather than `consoleQuery` for the same reason as `staffos/agent-trace/api.ts`:
 * the generated contracts come from upstream's OpenAPI schema, which has no enterprise routes.
 * The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/quality/`
 * holds the server to it.
 */

export type EvalCase = {
  id: string
  query: string
  expected_output: string | null
  success_criteria: string[]
  source: 'manual' | 'message'
  source_ref: string | null
  created_at: string
}

export type EvalCaseInput = {
  query: string
  expected_output?: string | null
  success_criteria?: string[]
}

export type ProcessAssertion =
  | { type: 'must_call'; tool: string }
  | { type: 'must_not_call'; tool: string }
  | { type: 'max_tool_calls'; value: number }

export type EvalGroupRunStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'missing'
  | (string & {})

export type EvalGroupHead = {
  id: string
  name: string
  evaluation_run_id: string
  agent_config_snapshot_id: string | null
  repeats: number
  dataset_source: 'cases' | 'upstream_run'
  dataset_digest: string
  case_count: number
  assertions: ProcessAssertion[]
  run_status: EvalGroupRunStatus
  progress: { total: number; completed: number; failed: number }
  /** Null until the run has finished and its report is kept. */
  pass_at_k: number | null
  pass_hat_k: number | null
  created_at: string
}

export type AttemptOutcome = 'pending' | 'passed' | 'failed' | 'undetermined'

export type AssertionResult = {
  type: ProcessAssertion['type']
  target: string
  passed: boolean
  detail: string | null
}

export type EvalAttempt = {
  item_index: number
  attempt: number
  outcome: AttemptOutcome
  error: string | null
  judgment_passed: boolean | null
  overall_score: number | null
  tool_call_count: number | null
  assertions: AssertionResult[]
}

export type CaseStatus = 'stable_pass' | 'flaky' | 'fail' | 'pending' | 'undetermined'

export type EvalCaseReport = {
  case_index: number
  label: string
  status: CaseStatus
  passed_attempts: number
  attempts: EvalAttempt[]
}

export type EvalGroupSummary = {
  repeats: number
  case_count: number
  /** Below 30 cases a percentage says more than the data does: show counts only. */
  small_sample: boolean
  pass_at_k: number
  pass_hat_k: number
  pending: number
  undetermined: number
  failed_all: number
  attempts_decided: number
  attempts_passed: number
  mean_overall_score: number | null
  cases: EvalCaseReport[]
}

export type EvalGroupDetail = EvalGroupHead & {
  summary: EvalGroupSummary
  error: string | null
}

export type ComparedCase = {
  key: number | string
  label: string
  base_status: CaseStatus
  head_status: CaseStatus
  base_passed_attempts: number
  head_passed_attempts: number
}

type ComparedTotals = Pick<EvalGroupSummary, 'case_count' | 'pass_at_k' | 'pass_hat_k' | 'repeats'>

export type EvalGroupComparison = {
  /** Paired by case position on the same dataset, by case text otherwise. */
  same_dataset: boolean
  paired: number
  only_in_base: number
  only_in_head: number
  regressions: ComparedCase[]
  improvements: ComparedCase[]
  unsettled: ComparedCase[]
  unchanged: number
  base: ComparedTotals
  head: ComparedTotals
  base_group: EvalGroupHead
  head_group: EvalGroupHead
}

export type StartEvalGroupInput = {
  name?: string
  repeats: number
  source: 'cases' | 'upstream_run'
  upstream_run_id?: string
  assertions: ProcessAssertion[]
}

export type RunLimitValues = {
  max_steps: number | null
  max_tool_calls: number | null
  max_total_tokens: number | null
  max_duration_seconds: number | null
}

export type RunLimits = {
  /** `STAFFOS_AGENT_LIMITS_ENABLED`: off, nothing here reaches a run. */
  enabled: boolean
  own: RunLimitValues
  caps: RunLimitValues
  effective: RunLimitValues & { loop_warn_threshold: number; loop_stop_threshold: number }
}

/** The server's `{code}` on a refusal, kept so "not on here" can be told from a failure. */
export class AgentQualityRequestError extends Error {
  readonly status: number
  readonly code: string | undefined
  readonly detail: string | undefined

  constructor(status: number, code: string | undefined, detail: string | undefined) {
    super(detail ?? code ?? `HTTP ${status}`)
    this.name = 'AgentQualityRequestError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

async function request<T>(
  method: 'GET' | 'POST' | 'DELETE',
  path: string,
  body?: object,
): Promise<T> {
  try {
    if (method === 'POST')
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      return await post<T>(path, { body: body ?? {} })
    if (method === 'DELETE')
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      return await del<T>(path)
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    return await get<T>(path)
  } catch (error) {
    if (!(error instanceof Response)) throw error
    const payload = (await error
      .clone()
      .json()
      .catch(() => null)) as { code?: unknown; message?: unknown } | null
    throw new AgentQualityRequestError(
      error.status,
      typeof payload?.code === 'string' ? payload.code : undefined,
      typeof payload?.message === 'string' ? payload.message : undefined,
    )
  }
}

/** Upstream's Evaluation is not served on this deployment, or the reader may not see it. */
export const isEvaluationHidden = (error: unknown): boolean =>
  error instanceof AgentQualityRequestError &&
  (error.code === 'evaluation_unavailable' || error.status === 403 || error.status === 404)

const base = (agentId: string) => `/staffos/agent/${agentId}`

export const agentQualityKeys = {
  all: ['staffos', 'agent-quality'] as const,
  cases: (agentId: string) => ['staffos', 'agent-quality', agentId, 'cases'] as const,
  groups: (agentId: string) => ['staffos', 'agent-quality', agentId, 'groups'] as const,
  group: (agentId: string, groupId: string) =>
    ['staffos', 'agent-quality', agentId, 'groups', groupId] as const,
  compare: (agentId: string, baseId: string, headId: string) =>
    ['staffos', 'agent-quality', agentId, 'compare', baseId, headId] as const,
  limits: (agentId: string) => ['staffos', 'agent-quality', agentId, 'limits'] as const,
}

/** How often a list or report with a run still going is asked for again. */
export const RUNNING_POLL_MS = 5000

const isSettled = (status: EvalGroupRunStatus) =>
  status === 'completed' || status === 'failed' || status === 'cancelled' || status === 'missing'

export const evalCasesQueryOptions = (agentId: string) =>
  queryOptions({
    queryKey: agentQualityKeys.cases(agentId),
    queryFn: () => request<{ data: EvalCase[] }>('GET', `${base(agentId)}/eval-cases`),
    select: (data) => data.data,
    retry: false,
  })

export const evalGroupsQueryOptions = (agentId: string) =>
  queryOptions({
    queryKey: agentQualityKeys.groups(agentId),
    queryFn: () => request<{ data: EvalGroupHead[] }>('GET', `${base(agentId)}/eval-groups`),
    select: (data) => data.data,
    refetchInterval: (query) =>
      query.state.data?.data.some((group) => !isSettled(group.run_status))
        ? RUNNING_POLL_MS
        : false,
    retry: false,
  })

export const evalGroupQueryOptions = (agentId: string, groupId: string) =>
  queryOptions({
    queryKey: agentQualityKeys.group(agentId, groupId),
    queryFn: () => request<EvalGroupDetail>('GET', `${base(agentId)}/eval-groups/${groupId}`),
    refetchInterval: (query) =>
      query.state.data && !isSettled(query.state.data.run_status) ? RUNNING_POLL_MS : false,
    retry: false,
  })

export const evalCompareQueryOptions = (agentId: string, baseId: string, headId: string) =>
  queryOptions({
    queryKey: agentQualityKeys.compare(agentId, baseId, headId),
    queryFn: () =>
      request<EvalGroupComparison>(
        'GET',
        `${base(agentId)}/eval-groups/compare?base=${encodeURIComponent(baseId)}&head=${encodeURIComponent(headId)}`,
      ),
    retry: false,
  })

export const runLimitsQueryOptions = (agentId: string) =>
  queryOptions({
    queryKey: agentQualityKeys.limits(agentId),
    queryFn: () => request<RunLimits>('GET', `${base(agentId)}/run-limits`),
    retry: false,
  })

export const createEvalCase = (agentId: string, input: EvalCaseInput) =>
  request<EvalCase>('POST', `${base(agentId)}/eval-cases`, input)

export const updateEvalCase = (agentId: string, caseId: string, input: EvalCaseInput) =>
  request<EvalCase>('POST', `${base(agentId)}/eval-cases/${caseId}`, input)

export const deleteEvalCase = (agentId: string, caseId: string) =>
  request<{ result: 'success' }>('DELETE', `${base(agentId)}/eval-cases/${caseId}`)

export const evalCaseFromMessage = (agentId: string, messageId: string, keepAnswer: boolean) =>
  request<EvalCase>('POST', `${base(agentId)}/eval-cases/from-message/${messageId}`, {
    keep_answer: keepAnswer,
  })

export const startEvalGroup = (agentId: string, input: StartEvalGroupInput) =>
  request<EvalGroupHead>('POST', `${base(agentId)}/eval-groups`, input)

export const saveRunLimits = (agentId: string, input: RunLimitValues) =>
  request<RunLimits>('POST', `${base(agentId)}/run-limits`, input)

/** Lines of a textarea as a list, blanks dropped. */
export const splitLines = (text: string): string[] =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

/** `3 / 10`, or `30%` once the sample is large enough for a rate to mean something. */
export const formatRate = (count: number, total: number, smallSample: boolean): string =>
  smallSample || total === 0 ? `${count} / ${total}` : `${Math.round((count / total) * 100)}%`
