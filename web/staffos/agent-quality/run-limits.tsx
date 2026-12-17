'use client'

import type { LimitDraft, LimitField } from './model'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogHeaderCloseButton,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { useAgentPermissions } from '@/features/agent-v2/permissions'
import { enterpriseModeEnabled } from '../enterprise-flags'
import { agentQualityKeys, runLimitsQueryOptions, saveRunLimits } from './api'
import { LIMIT_FIELDS, limitDraft, parseLimitDraft } from './model'

/**
 * [staffos] An Agent's run limits, from its monitoring page.
 *
 * Upstream stops a turn at 500 model requests and nothing else. Here an operator can hold one
 * Agent tighter -- model requests, tool calls, tokens, seconds -- under the deployment's caps
 * (`STAFFOS_AGENT_*_CAP`). The turn that hits one ends with the limit named in its error, and
 * the same layer stops a turn that keeps calling one tool with the same arguments.
 *
 * Renders nothing on an upstream build or for a reader who may not monitor the Agent.
 */
export function AgentRunLimitsButton({ agentId }: { agentId: string }) {
  if (!enterpriseModeEnabled()) return null
  return <RunLimitsEntry agentId={agentId} />
}

function RunLimitsEntry({ agentId }: { agentId: string }) {
  const { t } = useTranslation(['common'])
  const { canMonitor, canEdit } = useAgentPermissions(agentId)
  const [open, setOpen] = useState(false)
  if (!canMonitor) return null
  return (
    <>
      <Button variant="secondary" size="medium" onClick={() => setOpen(true)}>
        {t(($) => $['staffos.agentQuality.limits.open'], { ns: 'common' })}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="w-140 max-w-[calc(100vw-2rem)]">
          {open && (
            <RunLimitsForm agentId={agentId} readOnly={!canEdit} onClose={() => setOpen(false)} />
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}

const FIELD_LABEL: Record<
  LimitField,
  'maxSteps' | 'maxToolCalls' | 'maxTotalTokens' | 'maxDuration'
> = {
  max_steps: 'maxSteps',
  max_tool_calls: 'maxToolCalls',
  max_total_tokens: 'maxTotalTokens',
  max_duration_seconds: 'maxDuration',
}

function RunLimitsForm({
  agentId,
  readOnly,
  onClose,
}: {
  agentId: string
  readOnly: boolean
  onClose: () => void
}) {
  const { t } = useTranslation(['common'])
  const baseId = useId()
  const queryClient = useQueryClient()
  const query = useQuery(runLimitsQueryOptions(agentId))
  const [draft, setDraft] = useState<LimitDraft | null>(null)
  const mutation = useMutation({
    mutationFn: (values: Parameters<typeof saveRunLimits>[1]) => saveRunLimits(agentId, values),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQualityKeys.limits(agentId), data)
      toast.success(t(($) => $['staffos.agentQuality.limits.saved'], { ns: 'common' }))
      onClose()
    },
    onError: (error: Error) =>
      toast.error(
        t(($) => $['staffos.agentQuality.saveFailed'], { ns: 'common', reason: error.message }),
      ),
  })

  const data = query.data
  const current = draft ?? (data ? limitDraft(data.own) : null)
  const parsed = current ? parseLimitDraft(current) : null
  const ready = !query.isPending && !query.isError && data && current

  return (
    <form
      className="contents"
      onSubmit={(event) => {
        event.preventDefault()
        if (!readOnly && parsed?.ok) mutation.mutate(parsed.values)
      }}
    >
      <DialogHeader>
        <DialogTitle>
          {t(($) => $['staffos.agentQuality.limits.title'], { ns: 'common' })}
        </DialogTitle>
        {ready && (
          <DialogDescription>
            {data.enabled
              ? t(($) => $['staffos.agentQuality.limits.description'], { ns: 'common' })
              : t(($) => $['staffos.agentQuality.limits.disabled'], { ns: 'common' })}
          </DialogDescription>
        )}
        <DialogHeaderCloseButton aria-label={t(($) => $['operation.close'], { ns: 'common' })} />
      </DialogHeader>
      <DialogBody>
        {query.isPending ? (
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.agentQuality.loading'], { ns: 'common' })}
          </p>
        ) : !ready ? (
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.agentQuality.loadFailed'], { ns: 'common' })}
          </p>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-1 gap-3">
              {LIMIT_FIELDS.map((field) => {
                const invalid = parsed && !parsed.ok && parsed.invalid.includes(field)
                const cap = data.caps[field]
                const inputId = `${baseId}-${field}`
                const hintId = `${inputId}-hint`
                return (
                  <div key={field} className="grid grid-cols-[1fr_9rem] items-center gap-3">
                    <div className="flex flex-col">
                      <label htmlFor={inputId} className="system-sm-medium text-text-secondary">
                        {t(($) => $[`staffos.agentQuality.limits.${FIELD_LABEL[field]}`], {
                          ns: 'common',
                        })}
                      </label>
                      <span id={hintId} className="system-xs-regular text-text-tertiary">
                        {t(($) => $['staffos.agentQuality.limits.effective'], {
                          ns: 'common',
                          value: data.effective[field] ?? '∞',
                          cap: cap ?? '∞',
                        })}
                      </span>
                    </div>
                    <Input
                      id={inputId}
                      inputMode="numeric"
                      disabled={readOnly}
                      value={current[field]}
                      aria-describedby={hintId}
                      aria-invalid={invalid || undefined}
                      placeholder={t(($) => $['staffos.agentQuality.limits.none'], {
                        ns: 'common',
                      })}
                      onChange={(event) => setDraft({ ...current, [field]: event.target.value })}
                    />
                  </div>
                )
              })}
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {t(($) => $['staffos.agentQuality.limits.loopGuard'], {
                ns: 'common',
                warn: data.effective.loop_warn_threshold,
                stop: data.effective.loop_stop_threshold,
              })}
            </p>
          </div>
        )}
      </DialogBody>
      {ready && !readOnly && (
        <DialogFooter>
          <Button type="button" variant="secondary" size="medium" onClick={onClose}>
            {t(($) => $['operation.cancel'], { ns: 'common' })}
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="medium"
            disabled={!parsed?.ok || mutation.isPending}
          >
            {t(($) => $['operation.save'], { ns: 'common' })}
          </Button>
        </DialogFooter>
      )}
    </form>
  )
}
