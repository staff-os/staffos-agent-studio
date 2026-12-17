import type { CaseStatus, ProcessAssertion, RunLimitValues } from './api'

/**
 * [staffos] Pure helpers for the Agent quality panels: the one-line-per-rule assertion syntax,
 * and the run limits form's text fields.
 */

/**
 * Process assertions are typed one per line, the way a reviewer would write them down:
 *
 *     must_call: search_orders
 *     must_not_call: delete_order
 *     max_tool_calls: 8
 *
 * Returns the rules, or the 1-based numbers of the lines that are not one.
 */
export function parseAssertions(
  text: string,
): { ok: true; rules: ProcessAssertion[] } | { ok: false; badLines: number[] } {
  const rules: ProcessAssertion[] = []
  const badLines: number[] = []
  text.split('\n').forEach((raw, index) => {
    const line = raw.trim()
    if (!line) return
    const match = /^(must_call|must_not_call|max_tool_calls)\s*:\s*(\S.*)$/.exec(line)
    if (!match) {
      badLines.push(index + 1)
      return
    }
    const [, type, rawArg] = match
    const arg = rawArg!.trim()
    if (type === 'max_tool_calls') {
      if (!/^\d+$/.test(arg)) {
        badLines.push(index + 1)
        return
      }
      rules.push({ type: 'max_tool_calls', value: Number(arg) })
    } else {
      rules.push({ type: type as 'must_call' | 'must_not_call', tool: arg })
    }
  })
  return badLines.length ? { ok: false, badLines } : { ok: true, rules }
}

export const formatAssertion = (rule: ProcessAssertion): string =>
  rule.type === 'max_tool_calls' ? `${rule.type}: ${rule.value}` : `${rule.type}: ${rule.tool}`

export const LIMIT_FIELDS = [
  'max_steps',
  'max_tool_calls',
  'max_total_tokens',
  'max_duration_seconds',
] as const satisfies ReadonlyArray<keyof RunLimitValues>

export type LimitField = (typeof LIMIT_FIELDS)[number]
export type LimitDraft = Record<LimitField, string>

export const limitDraft = (values: RunLimitValues): LimitDraft =>
  Object.fromEntries(
    LIMIT_FIELDS.map((field) => [field, values[field] == null ? '' : String(values[field])]),
  ) as LimitDraft

/** A blank field is "no limit of its own"; anything else must be a whole number. */
export function parseLimitDraft(
  draft: LimitDraft,
): { ok: true; values: RunLimitValues } | { ok: false; invalid: LimitField[] } {
  const invalid: LimitField[] = []
  const values = {} as RunLimitValues
  for (const field of LIMIT_FIELDS) {
    const text = draft[field].trim()
    if (!text) {
      values[field] = null
      continue
    }
    if (!/^\d+$/.test(text)) {
      invalid.push(field)
      continue
    }
    values[field] = Number(text)
  }
  return invalid.length ? { ok: false, invalid } : { ok: true, values }
}

export const CASE_STATUS_CLASS: Record<CaseStatus, string> = {
  stable_pass: 'bg-util-colors-green-green-50 text-util-colors-green-green-600',
  flaky: 'bg-util-colors-warning-warning-50 text-util-colors-warning-warning-600',
  fail: 'bg-util-colors-red-red-50 text-util-colors-red-red-600',
  pending: 'bg-background-section text-text-tertiary',
  undetermined: 'bg-background-section text-text-tertiary',
}
