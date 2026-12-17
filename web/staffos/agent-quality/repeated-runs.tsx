'use client'

import type {
  CaseStatus,
  ComparedCase,
  EvalGroupDetail,
  EvalGroupHead,
  StartEvalGroupInput,
} from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { Input } from '@langgenius/dify-ui/input'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  agentQualityKeys,
  AgentQualityRequestError,
  evalCompareQueryOptions,
  evalGroupQueryOptions,
  evalGroupsQueryOptions,
  formatRate,
  isEvaluationHidden,
  startEvalGroup,
} from './api'
import { CASE_STATUS_CLASS, formatAssertion, parseAssertions } from './model'
import { Notice } from './notice'

/**
 * [staffos] Repeated evaluation runs of one Agent.
 *
 * Each case is asked k times in one upstream evaluation run, so the report can tell what the
 * Agent *can* do (pass@k: at least one attempt passed) from what it does *reliably* (pass^k:
 * every attempt passed). Two runs can be compared case by case: the regressions list is the
 * cases that went from passing every attempt to not -- what a release review reads first.
 *
 * Starting a run goes through upstream's own Evaluation admission, so it needs the Agent's
 * evaluation settings saved on the "Evaluation" tab first (judge model, metrics, judgment).
 */

type View =
  | { kind: 'list' }
  | { kind: 'detail'; groupId: string }
  | { kind: 'compare'; baseId: string; headId: string }

export function RepeatedRuns({ agentId, canWrite }: { agentId: string; canWrite: boolean }) {
  const { t } = useTranslation(['common'])
  const groupsQuery = useQuery(evalGroupsQueryOptions(agentId))
  const [view, setView] = useState<View>({ kind: 'list' })
  const [selected, setSelected] = useState<string[]>([])
  const [starting, setStarting] = useState(false)

  if (view.kind === 'detail')
    return (
      <GroupReport
        agentId={agentId}
        groupId={view.groupId}
        onBack={() => setView({ kind: 'list' })}
      />
    )
  if (view.kind === 'compare')
    return (
      <Comparison
        agentId={agentId}
        baseId={view.baseId}
        headId={view.headId}
        onBack={() => setView({ kind: 'list' })}
      />
    )

  if (groupsQuery.isPending)
    return <Notice>{t(($) => $['staffos.agentQuality.loading'], { ns: 'common' })}</Notice>
  if (groupsQuery.isError)
    return (
      <Notice>
        {isEvaluationHidden(groupsQuery.error)
          ? t(($) => $['staffos.agentQuality.unavailable'], { ns: 'common' })
          : t(($) => $['staffos.agentQuality.loadFailed'], { ns: 'common' })}
      </Notice>
    )

  const groups = groupsQuery.data
  const toggle = (id: string, checked: boolean) =>
    setSelected((current) =>
      checked
        ? [...current.filter((item) => item !== id), id].slice(-2)
        : current.filter((item) => item !== id),
    )
  const compare = () => {
    // Older one is the base: the list is newest first, so the later index is older.
    const ordered = groups.filter((group) => selected.includes(group.id))
    if (ordered.length !== 2) return
    setView({ kind: 'compare', baseId: ordered[1]!.id, headId: ordered[0]!.id })
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.agentQuality.runs.description'], { ns: 'common' })}
        </p>
        <div className="flex shrink-0 gap-2">
          <Button
            variant="secondary"
            size="small"
            disabled={selected.length !== 2}
            onClick={compare}
          >
            {t(($) => $['staffos.agentQuality.runs.compareSelected'], { ns: 'common' })}
          </Button>
          {canWrite && !starting && (
            <Button variant="primary" size="small" onClick={() => setStarting(true)}>
              {t(($) => $['staffos.agentQuality.runs.start'], { ns: 'common' })}
            </Button>
          )}
        </div>
      </div>

      {starting && (
        <StartForm
          agentId={agentId}
          onDone={(group) => {
            setStarting(false)
            if (group) setView({ kind: 'detail', groupId: group.id })
          }}
        />
      )}

      {groups.length === 0 ? (
        <Notice>{t(($) => $['staffos.agentQuality.runs.empty'], { ns: 'common' })}</Notice>
      ) : (
        <table className="w-full table-fixed border-collapse system-xs-regular text-text-secondary">
          <thead>
            <tr className="border-b border-divider-subtle text-start system-xs-medium-uppercase text-text-tertiary">
              <th className="w-8 py-2" />
              <th className="py-2 text-start">
                {t(($) => $['staffos.agentQuality.runs.name'], { ns: 'common' })}
              </th>
              <th className="w-24 py-2 text-start">
                {t(($) => $['staffos.agentQuality.runs.status'], { ns: 'common' })}
              </th>
              <th className="w-20 py-2 text-end">
                {t(($) => $['staffos.agentQuality.runs.cases'], { ns: 'common' })}
              </th>
              <th className="w-24 py-2 text-end">pass^k</th>
              <th className="w-24 py-2 text-end">pass@k</th>
              <th className="w-36 py-2 text-end">
                {t(($) => $['staffos.agentQuality.runs.createdAt'], { ns: 'common' })}
              </th>
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <tr
                key={group.id}
                className="border-b border-divider-subtle hover:bg-state-base-hover"
              >
                <td className="py-2">
                  <Checkbox
                    checked={selected.includes(group.id)}
                    onCheckedChange={(checked) => toggle(group.id, Boolean(checked))}
                    aria-label={t(($) => $['staffos.agentQuality.runs.select'], { ns: 'common' })}
                  />
                </td>
                <td className="truncate py-2">
                  <button
                    type="button"
                    className="truncate text-start text-text-accent hover:underline"
                    onClick={() => setView({ kind: 'detail', groupId: group.id })}
                  >
                    {group.name || dayjs(group.created_at).format('YYYY-MM-DD HH:mm')}
                  </button>
                  <span className="ms-2 text-text-quaternary">k={group.repeats}</span>
                </td>
                <td className="py-2">
                  <RunStatus group={group} />
                </td>
                <td className="py-2 text-end">{group.case_count}</td>
                <td className="py-2 text-end">
                  {group.pass_hat_k == null
                    ? '-'
                    : formatRate(group.pass_hat_k, group.case_count, group.case_count < 30)}
                </td>
                <td className="py-2 text-end">
                  {group.pass_at_k == null
                    ? '-'
                    : formatRate(group.pass_at_k, group.case_count, group.case_count < 30)}
                </td>
                <td className="py-2 text-end text-text-tertiary">
                  {dayjs(group.created_at).format('YYYY-MM-DD HH:mm')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function RunStatus({ group }: { group: EvalGroupHead }) {
  const { t } = useTranslation(['common'])
  if (group.run_status === 'running' || group.run_status === 'pending')
    return (
      <span>
        {t(($) => $['staffos.agentQuality.runs.progress'], {
          ns: 'common',
          done: group.progress.completed + group.progress.failed,
          total: group.progress.total,
        })}
      </span>
    )
  return <span>{group.run_status}</span>
}

function StartForm({
  agentId,
  onDone,
}: {
  agentId: string
  onDone: (group: EvalGroupHead | null) => void
}) {
  const { t } = useTranslation(['common'])
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [repeats, setRepeats] = useState('3')
  const [source, setSource] = useState<'cases' | 'upstream_run'>('cases')
  const [upstreamRunId, setUpstreamRunId] = useState('')
  const [assertionText, setAssertionText] = useState('')
  const parsed = parseAssertions(assertionText)
  const repeatCount = Number(repeats)
  const repeatsValid = /^\d+$/.test(repeats) && repeatCount >= 1 && repeatCount <= 10
  const ready = repeatsValid && parsed.ok && (source === 'cases' || upstreamRunId.trim().length > 0)

  const mutation = useMutation({
    mutationFn: (input: StartEvalGroupInput) => startEvalGroup(agentId, input),
    onSuccess: (group) => {
      void queryClient.invalidateQueries({ queryKey: agentQualityKeys.groups(agentId) })
      onDone(group)
    },
    onError: (error: Error) => {
      const code = error instanceof AgentQualityRequestError ? error.code : undefined
      const message =
        code === 'evaluation_not_configured'
          ? t(($) => $['staffos.agentQuality.runs.notConfigured'], { ns: 'common' })
          : code === 'too_many_evaluation_runs'
            ? t(($) => $['staffos.agentQuality.runs.tooMany'], { ns: 'common' })
            : t(($) => $['staffos.agentQuality.saveFailed'], {
                ns: 'common',
                reason: error.message,
              })
      toast.error(message)
    },
  })

  return (
    <div className="flex flex-col gap-3 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg px-4 py-3">
      <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_8rem]">
        <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
          {t(($) => $['staffos.agentQuality.runs.name'], { ns: 'common' })}
          <Input value={name} onChange={(event) => setName(event.target.value)} maxLength={255} />
        </label>
        <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
          {t(($) => $['staffos.agentQuality.runs.repeats'], { ns: 'common' })}
          <Input
            inputMode="numeric"
            value={repeats}
            aria-invalid={!repeatsValid || undefined}
            onChange={(event) => setRepeats(event.target.value)}
          />
        </label>
      </div>
      <fieldset className="flex flex-col gap-1 system-xs-medium text-text-secondary">
        <legend className="mb-1">
          {t(($) => $['staffos.agentQuality.runs.source'], { ns: 'common' })}
        </legend>
        <label className="flex items-center gap-2 system-sm-regular">
          <input type="radio" checked={source === 'cases'} onChange={() => setSource('cases')} />
          {t(($) => $['staffos.agentQuality.runs.sourceCases'], { ns: 'common' })}
        </label>
        <label className="flex items-center gap-2 system-sm-regular">
          <input
            type="radio"
            checked={source === 'upstream_run'}
            onChange={() => setSource('upstream_run')}
          />
          {t(($) => $['staffos.agentQuality.runs.sourceUpstream'], { ns: 'common' })}
        </label>
        {source === 'upstream_run' && (
          <Input
            value={upstreamRunId}
            placeholder={t(($) => $['staffos.agentQuality.runs.upstreamRunId'], { ns: 'common' })}
            onChange={(event) => setUpstreamRunId(event.target.value)}
          />
        )}
      </fieldset>
      <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
        {t(($) => $['staffos.agentQuality.runs.assertions'], { ns: 'common' })}
        <Textarea
          rows={3}
          value={assertionText}
          placeholder={'must_call: search_orders\nmust_not_call: delete_order\nmax_tool_calls: 8'}
          onValueChange={(value) => setAssertionText(String(value))}
        />
        <span className="system-xs-regular text-text-tertiary">
          {parsed.ok
            ? t(($) => $['staffos.agentQuality.runs.assertionsHint'], { ns: 'common' })
            : t(($) => $['staffos.agentQuality.runs.assertionsInvalid'], {
                ns: 'common',
                lines: parsed.badLines.join(', '),
              })}
        </span>
      </label>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" size="small" onClick={() => onDone(null)}>
          {t(($) => $['operation.cancel'], { ns: 'common' })}
        </Button>
        <Button
          variant="primary"
          size="small"
          disabled={!ready || mutation.isPending}
          onClick={() => {
            if (!parsed.ok) return
            mutation.mutate({
              name: name.trim(),
              repeats: repeatCount,
              source,
              upstream_run_id: source === 'upstream_run' ? upstreamRunId.trim() : undefined,
              assertions: parsed.rules,
            })
          }}
        >
          {t(($) => $['staffos.agentQuality.runs.start'], { ns: 'common' })}
        </Button>
      </div>
    </div>
  )
}

function StatusChip({ status }: { status: CaseStatus }) {
  const { t } = useTranslation(['common'])
  return (
    <span
      className={`inline-flex rounded-md px-1.5 py-0.5 system-2xs-medium-uppercase ${CASE_STATUS_CLASS[status]}`}
    >
      {t(($) => $[`staffos.agentQuality.status.${status}`], { ns: 'common' })}
    </span>
  )
}

function BackBar({ onBack, title }: { onBack: () => void; title: string }) {
  const { t } = useTranslation(['common'])
  return (
    <div className="flex items-center gap-2">
      <Button variant="ghost" size="small" onClick={onBack}>
        {t(($) => $['staffos.agentQuality.back'], { ns: 'common' })}
      </Button>
      <h3 className="min-w-0 system-md-semibold break-words text-text-primary">{title}</h3>
    </div>
  )
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-on-panel-item-bg px-4 py-3">
      <div className="system-xs-medium text-text-tertiary">{label}</div>
      <div className="mt-1 system-xl-semibold text-text-primary">{value}</div>
    </div>
  )
}

function GroupReport({
  agentId,
  groupId,
  onBack,
}: {
  agentId: string
  groupId: string
  onBack: () => void
}) {
  const { t } = useTranslation(['common'])
  const query = useQuery(evalGroupQueryOptions(agentId, groupId))
  const group = query.data
  const title = group ? group.name || dayjs(group.created_at).format('YYYY-MM-DD HH:mm') : ''

  return (
    <div className="flex flex-col gap-3">
      <BackBar onBack={onBack} title={title} />
      {query.isPending ? (
        <Notice>{t(($) => $['staffos.agentQuality.loading'], { ns: 'common' })}</Notice>
      ) : query.isError || !group ? (
        <Notice>{t(($) => $['staffos.agentQuality.loadFailed'], { ns: 'common' })}</Notice>
      ) : (
        <ReportBody group={group} />
      )}
    </div>
  )
}

function ReportBody({ group }: { group: EvalGroupDetail }) {
  const { t } = useTranslation(['common'])
  const summary = group.summary
  const small = summary.small_sample
  return (
    <>
      <div className="flex flex-wrap gap-x-4 gap-y-1 system-xs-regular text-text-tertiary">
        <span>k = {group.repeats}</span>
        <span>
          {t(($) => $['staffos.agentQuality.runs.status'], { ns: 'common' })}: {group.run_status}
        </span>
        {group.assertions.length > 0 && (
          <span>
            {t(($) => $['staffos.agentQuality.runs.assertions'], { ns: 'common' })}:{' '}
            {group.assertions.map(formatAssertion).join('; ')}
          </span>
        )}
      </div>
      {group.error && <div className="system-xs-regular text-text-destructive">{group.error}</div>}
      {small && (
        <div className="system-xs-regular text-text-warning">
          {t(($) => $['staffos.agentQuality.report.smallSample'], {
            ns: 'common',
            n: summary.case_count,
          })}
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Tile label="pass^k" value={formatRate(summary.pass_hat_k, summary.case_count, small)} />
        <Tile label="pass@k" value={formatRate(summary.pass_at_k, summary.case_count, small)} />
        <Tile
          label={t(($) => $['staffos.agentQuality.report.attempts'], { ns: 'common' })}
          value={`${summary.attempts_passed} / ${summary.attempts_decided}`}
        />
        <Tile
          label={t(($) => $['staffos.agentQuality.report.meanScore'], { ns: 'common' })}
          value={summary.mean_overall_score == null ? '-' : summary.mean_overall_score.toFixed(2)}
        />
      </div>
      {summary.undetermined > 0 && (
        <div className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.agentQuality.report.undetermined'], {
            ns: 'common',
            n: summary.undetermined,
          })}
        </div>
      )}
      <table className="w-full table-fixed border-collapse system-xs-regular text-text-secondary">
        <thead>
          <tr className="border-b border-divider-subtle system-xs-medium-uppercase text-text-tertiary">
            <th className="w-12 py-2 text-start">#</th>
            <th className="py-2 text-start">
              {t(($) => $['staffos.agentQuality.cases.query'], { ns: 'common' })}
            </th>
            <th className="w-28 py-2 text-start">
              {t(($) => $['staffos.agentQuality.runs.status'], { ns: 'common' })}
            </th>
            <th className="w-40 py-2 text-start">
              {t(($) => $['staffos.agentQuality.report.attemptsColumn'], { ns: 'common' })}
            </th>
          </tr>
        </thead>
        <tbody>
          {summary.cases.map((item) => (
            <tr key={item.case_index} className="border-b border-divider-subtle align-top">
              <td className="py-2">{item.case_index}</td>
              <td className="py-2 break-words whitespace-pre-wrap">{item.label}</td>
              <td className="py-2">
                <StatusChip status={item.status} />
              </td>
              <td className="py-2">
                <div className="flex flex-wrap gap-1">
                  {item.attempts.map((attempt) => (
                    <span
                      key={attempt.attempt}
                      title={[
                        attempt.error,
                        ...attempt.assertions
                          .filter((check) => !check.passed)
                          .map((check) => `${check.type}: ${check.target} (${check.detail ?? ''})`),
                      ]
                        .filter(Boolean)
                        .join('\n')}
                      className={`inline-block size-3 rounded-sm ${
                        attempt.outcome === 'passed'
                          ? 'bg-util-colors-green-green-500'
                          : attempt.outcome === 'failed'
                            ? 'bg-util-colors-red-red-500'
                            : 'bg-util-colors-gray-gray-400'
                      }`}
                    />
                  ))}
                  <span className="ms-1 text-text-tertiary">
                    {item.passed_attempts}/{group.repeats}
                  </span>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

function Comparison({
  agentId,
  baseId,
  headId,
  onBack,
}: {
  agentId: string
  baseId: string
  headId: string
  onBack: () => void
}) {
  const { t } = useTranslation(['common'])
  const query = useQuery(evalCompareQueryOptions(agentId, baseId, headId))
  const result = query.data
  return (
    <div className="flex flex-col gap-3">
      <BackBar
        onBack={onBack}
        title={t(($) => $['staffos.agentQuality.compare.title'], { ns: 'common' })}
      />
      {query.isPending ? (
        <Notice>{t(($) => $['staffos.agentQuality.loading'], { ns: 'common' })}</Notice>
      ) : query.isError || !result ? (
        <Notice>{t(($) => $['staffos.agentQuality.loadFailed'], { ns: 'common' })}</Notice>
      ) : (
        <>
          <div className="flex flex-wrap gap-x-4 gap-y-1 system-xs-regular text-text-tertiary">
            <span>
              {t(($) => $['staffos.agentQuality.compare.base'], { ns: 'common' })}:{' '}
              {result.base_group.name ||
                dayjs(result.base_group.created_at).format('YYYY-MM-DD HH:mm')}{' '}
              (pass^k {result.base.pass_hat_k}/{result.base.case_count})
            </span>
            <span>
              {t(($) => $['staffos.agentQuality.compare.head'], { ns: 'common' })}:{' '}
              {result.head_group.name ||
                dayjs(result.head_group.created_at).format('YYYY-MM-DD HH:mm')}{' '}
              (pass^k {result.head.pass_hat_k}/{result.head.case_count})
            </span>
            <span>
              {result.same_dataset
                ? t(($) => $['staffos.agentQuality.compare.sameDataset'], { ns: 'common' })
                : t(($) => $['staffos.agentQuality.compare.byText'], { ns: 'common' })}
            </span>
            <span>
              {t(($) => $['staffos.agentQuality.compare.counts'], {
                ns: 'common',
                paired: result.paired,
                unchanged: result.unchanged,
                onlyBase: result.only_in_base,
                onlyHead: result.only_in_head,
              })}
            </span>
          </div>
          <CaseList
            title={t(($) => $['staffos.agentQuality.compare.regressions'], {
              ns: 'common',
              n: result.regressions.length,
            })}
            items={result.regressions}
            emphasis
          />
          <CaseList
            title={t(($) => $['staffos.agentQuality.compare.improvements'], {
              ns: 'common',
              n: result.improvements.length,
            })}
            items={result.improvements}
          />
          <CaseList
            title={t(($) => $['staffos.agentQuality.compare.unsettled'], {
              ns: 'common',
              n: result.unsettled.length,
            })}
            items={result.unsettled}
          />
        </>
      )}
    </div>
  )
}

function CaseList({
  title,
  items,
  emphasis,
}: {
  title: string
  items: ComparedCase[]
  emphasis?: boolean
}) {
  return (
    <section>
      <h4
        className={`system-sm-semibold ${emphasis && items.length ? 'text-text-destructive' : 'text-text-secondary'}`}
      >
        {title}
      </h4>
      {items.length > 0 && (
        <ul className="mt-1 flex flex-col gap-1">
          {items.map((item) => (
            <li
              key={String(item.key)}
              className="flex items-start gap-3 rounded-md bg-components-panel-on-panel-item-bg px-3 py-2 system-xs-regular text-text-secondary"
            >
              <span className="min-w-0 flex-1 break-words whitespace-pre-wrap">{item.label}</span>
              <span className="flex shrink-0 items-center gap-1">
                <StatusChip status={item.base_status} />
                <span className="text-text-quaternary">→</span>
                <StatusChip status={item.head_status} />
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
