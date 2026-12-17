'use client'

import type { EvalCase, EvalCaseInput } from './api'
import { Button } from '@langgenius/dify-ui/button'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  agentQualityKeys,
  createEvalCase,
  deleteEvalCase,
  evalCasesQueryOptions,
  isEvaluationHidden,
  splitLines,
  updateEvalCase,
} from './api'
import { Notice } from './notice'

/**
 * [staffos] An Agent's evaluation case set: the questions a repeated run asks, each with what a
 * good answer looks like. Kept on the platform rather than in a spreadsheet each run, so a case
 * added from a bad turn in the logs stays in every later run -- that is what makes the set a
 * regression suite rather than a one-off sample.
 */

type Draft = { id: string | null; query: string; expected: string; criteria: string }

const EMPTY: Draft = { id: null, query: '', expected: '', criteria: '' }

const toDraft = (item: EvalCase): Draft => ({
  id: item.id,
  query: item.query,
  expected: item.expected_output ?? '',
  criteria: item.success_criteria.join('\n'),
})

const toInput = (draft: Draft): EvalCaseInput => ({
  query: draft.query.trim(),
  expected_output: draft.expected.trim() || null,
  success_criteria: splitLines(draft.criteria),
})

export function EvalCaseSet({ agentId, canWrite }: { agentId: string; canWrite: boolean }) {
  const { t } = useTranslation(['common'])
  const queryClient = useQueryClient()
  const casesQuery = useQuery(evalCasesQueryOptions(agentId))
  const [draft, setDraft] = useState<Draft | null>(null)

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: agentQualityKeys.cases(agentId) })
  const saveMutation = useMutation({
    mutationFn: (value: Draft) =>
      value.id
        ? updateEvalCase(agentId, value.id, toInput(value))
        : createEvalCase(agentId, toInput(value)),
    onSuccess: () => {
      setDraft(null)
      void invalidate()
    },
    onError: (error: Error) =>
      toast.error(
        t(($) => $['staffos.agentQuality.saveFailed'], { ns: 'common', reason: error.message }),
      ),
  })
  const deleteMutation = useMutation({
    mutationFn: (caseId: string) => deleteEvalCase(agentId, caseId),
    onSuccess: () => void invalidate(),
    onError: (error: Error) =>
      toast.error(
        t(($) => $['staffos.agentQuality.saveFailed'], { ns: 'common', reason: error.message }),
      ),
  })

  if (casesQuery.isPending)
    return <Notice>{t(($) => $['staffos.agentQuality.loading'], { ns: 'common' })}</Notice>
  if (casesQuery.isError)
    return (
      <Notice>
        {isEvaluationHidden(casesQuery.error)
          ? t(($) => $['staffos.agentQuality.unavailable'], { ns: 'common' })
          : t(($) => $['staffos.agentQuality.loadFailed'], { ns: 'common' })}
      </Notice>
    )

  const cases = casesQuery.data
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['staffos.agentQuality.cases.description'], { ns: 'common', n: cases.length })}
        </p>
        {canWrite && !draft && (
          <Button variant="secondary" size="small" onClick={() => setDraft(EMPTY)}>
            {t(($) => $['staffos.agentQuality.cases.add'], { ns: 'common' })}
          </Button>
        )}
      </div>

      {draft && (
        <CaseEditor
          draft={draft}
          saving={saveMutation.isPending}
          onChange={setDraft}
          onCancel={() => setDraft(null)}
          onSave={() => saveMutation.mutate(draft)}
        />
      )}

      {cases.length === 0 ? (
        <Notice>{t(($) => $['staffos.agentQuality.cases.empty'], { ns: 'common' })}</Notice>
      ) : (
        <ul className="flex flex-col gap-2">
          {cases.map((item, index) => (
            <li
              key={item.id}
              className="rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-on-panel-item-bg px-4 py-3"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="system-xs-medium text-text-tertiary">
                    #{index + 1}
                    {item.source === 'message' &&
                      ` · ${t(($) => $['staffos.agentQuality.cases.fromLogs'], { ns: 'common' })}`}
                  </div>
                  <div className="mt-1 system-sm-regular break-words whitespace-pre-wrap text-text-primary">
                    {item.query}
                  </div>
                  {item.expected_output && (
                    <div className="mt-1 system-xs-regular break-words whitespace-pre-wrap text-text-secondary">
                      {t(($) => $['staffos.agentQuality.cases.expectedShort'], { ns: 'common' })}{' '}
                      {item.expected_output}
                    </div>
                  )}
                  {item.success_criteria.length > 0 && (
                    <ul className="mt-1 list-disc ps-4 system-xs-regular text-text-secondary">
                      {item.success_criteria.map((criterion) => (
                        <li key={criterion}>{criterion}</li>
                      ))}
                    </ul>
                  )}
                </div>
                {canWrite && (
                  <div className="flex shrink-0 gap-1">
                    <Button variant="ghost" size="small" onClick={() => setDraft(toDraft(item))}>
                      {t(($) => $['operation.edit'], { ns: 'common' })}
                    </Button>
                    <Button
                      variant="ghost"
                      tone="destructive"
                      size="small"
                      disabled={deleteMutation.isPending}
                      onClick={() => deleteMutation.mutate(item.id)}
                    >
                      {t(($) => $['operation.delete'], { ns: 'common' })}
                    </Button>
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function CaseEditor({
  draft,
  saving,
  onChange,
  onCancel,
  onSave,
}: {
  draft: Draft
  saving: boolean
  onChange: (draft: Draft) => void
  onCancel: () => void
  onSave: () => void
}) {
  const { t } = useTranslation(['common'])
  return (
    <div className="flex flex-col gap-2 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg px-4 py-3">
      <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
        {t(($) => $['staffos.agentQuality.cases.query'], { ns: 'common' })}
        <Textarea
          rows={3}
          value={draft.query}
          onValueChange={(value) => onChange({ ...draft, query: String(value) })}
        />
      </label>
      <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
        {t(($) => $['staffos.agentQuality.cases.expected'], { ns: 'common' })}
        <Textarea
          rows={2}
          value={draft.expected}
          onValueChange={(value) => onChange({ ...draft, expected: String(value) })}
        />
      </label>
      <label className="flex flex-col gap-1 system-xs-medium text-text-secondary">
        {t(($) => $['staffos.agentQuality.cases.criteria'], { ns: 'common' })}
        <Textarea
          rows={2}
          value={draft.criteria}
          placeholder={t(($) => $['staffos.agentQuality.cases.criteriaHint'], { ns: 'common' })}
          onValueChange={(value) => onChange({ ...draft, criteria: String(value) })}
        />
      </label>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" size="small" onClick={onCancel}>
          {t(($) => $['operation.cancel'], { ns: 'common' })}
        </Button>
        <Button
          variant="primary"
          size="small"
          disabled={saving || !draft.query.trim()}
          onClick={onSave}
        >
          {t(($) => $['operation.save'], { ns: 'common' })}
        </Button>
      </div>
    </div>
  )
}
