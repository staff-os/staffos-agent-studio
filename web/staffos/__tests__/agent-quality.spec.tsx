import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vite-plus/test'
import { StaffOSAgentEvaluation } from '../agent-quality'
import { formatRate, splitLines } from '../agent-quality/api'
import {
  formatAssertion,
  limitDraft,
  parseAssertions,
  parseLimitDraft,
} from '../agent-quality/model'

/**
 * [staffos] Agent quality in the console: the one-line assertion syntax, the run limits form's
 * fields, and that an upstream build sees upstream's evaluation page and nothing else.
 */

describe('process assertions', () => {
  it('reads one rule per line and skips blank lines', () => {
    expect(
      parseAssertions(
        'must_call: search_orders\n\n  must_not_call:delete_order \nmax_tool_calls: 8',
      ),
    ).toEqual({
      ok: true,
      rules: [
        { type: 'must_call', tool: 'search_orders' },
        { type: 'must_not_call', tool: 'delete_order' },
        { type: 'max_tool_calls', value: 8 },
      ],
    })
  })

  it('names the lines that are not a rule', () => {
    expect(parseAssertions('must_call: a\ncall: b\nmax_tool_calls: many')).toEqual({
      ok: false,
      badLines: [2, 3],
    })
  })

  it('writes a rule back the way it is typed', () => {
    expect(formatAssertion({ type: 'must_call', tool: 'x' })).toBe('must_call: x')
    expect(formatAssertion({ type: 'max_tool_calls', value: 3 })).toBe('max_tool_calls: 3')
  })
})

describe('run limits form', () => {
  it('round-trips values, blank meaning no limit of its own', () => {
    const draft = limitDraft({
      max_steps: 40,
      max_tool_calls: null,
      max_total_tokens: 200000,
      max_duration_seconds: null,
    })
    expect(draft).toEqual({
      max_steps: '40',
      max_tool_calls: '',
      max_total_tokens: '200000',
      max_duration_seconds: '',
    })
    expect(parseLimitDraft(draft)).toEqual({
      ok: true,
      values: {
        max_steps: 40,
        max_tool_calls: null,
        max_total_tokens: 200000,
        max_duration_seconds: null,
      },
    })
  })

  it('refuses anything but a whole number', () => {
    expect(
      parseLimitDraft({
        max_steps: '1.5',
        max_tool_calls: '-1',
        max_total_tokens: '',
        max_duration_seconds: '60',
      }),
    ).toEqual({ ok: false, invalid: ['max_steps', 'max_tool_calls'] })
  })
})

describe('formatting', () => {
  it('shows counts below the sample size where a rate means something', () => {
    expect(formatRate(3, 10, true)).toBe('3 / 10')
    expect(formatRate(24, 40, false)).toBe('60%')
    expect(formatRate(0, 0, false)).toBe('0 / 0')
  })

  it('splits lines and drops blanks', () => {
    expect(splitLines(' a \n\n b\n')).toEqual(['a', 'b'])
  })
})

describe('evaluation section', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
  })

  it("renders upstream's evaluation alone on an upstream build", () => {
    render(
      <StaffOSAgentEvaluation agentId="agent-1">
        <div>upstream evaluation</div>
      </StaffOSAgentEvaluation>,
    )
    expect(screen.getByText('upstream evaluation')).toBeInTheDocument()
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
  })
})
