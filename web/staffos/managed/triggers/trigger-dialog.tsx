'use client'

import type { AgentAppPartial } from '@dify/contracts/api/console/agent/types.gen'
import type { ManagedTrigger } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Field, FieldDescription, FieldError, FieldLabel } from '@langgenius/dify-ui/field'
import { Form } from '@langgenius/dify-ui/form'
import { Input } from '@langgenius/dify-ui/input'
import {
  Select,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectList,
  SelectPopup,
  SelectPortal,
  SelectPositioner,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { consoleQuery } from '@/service/console'
import {
  createManagedTrigger,
  managedEnvironmentsQueryOptions,
  managedTriggersQueryKey,
  promptEvent,
  toMajorUnits,
  toMinorUnits,
  triggerPrompt,
  updateManagedTrigger,
} from '../api'

/**
 * [staffos] Schedule a session: which agent, how often, and what to say to it.
 *
 * The prompt box is the interesting decision. `events` on the wire is a list of arbitrary event
 * documents, but a cron trigger almost always says one thing to an agent, so the form offers that
 * one thing. A trigger whose stored events are *not* a single text message keeps them: the box is
 * replaced by a note and the original list is sent back untouched on save. The alternative --
 * flattening whatever is there into a textarea -- would quietly discard the rest of it, and the
 * author would find out from a run that no longer does what it used to.
 */

const NO_ENVIRONMENT = ''
const DEFAULT_CURRENCY = 'USD'
const AGENT_PAGE = { query: { page: 1, limit: 100, sort_by: 'last_modified' } } as const

type TriggerDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  trigger?: ManagedTrigger | null
}

type TriggerFormValues = { name: string; cron_expression: string; timezone: string }

export function TriggerDialog({ open, onOpenChange, trigger }: TriggerDialogProps) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const editing = trigger ?? null

  const { data: agents } = useQuery(
    consoleQuery.agent.get.queryOptions({
      input: AGENT_PAGE,
      select: (response): AgentAppPartial[] => response.data,
    }),
  )
  // Reuses the environment list this section already has a page for, so the picker offers the
  // same rows somebody just created next door.
  const { data: environments } = useQuery(managedEnvironmentsQueryOptions(false))

  const storedPrompt = editing ? triggerPrompt(editing.events) : ''
  /** Null means the stored events are not a plain prompt, so they are shown rather than edited. */
  const structuredEvents = editing !== null && storedPrompt === null

  const [agentId, setAgentId] = useState(editing?.agent.id ?? '')
  const [environmentId, setEnvironmentId] = useState(editing?.environment_id ?? NO_ENVIRONMENT)
  const [prompt, setPrompt] = useState(storedPrompt ?? '')
  const [budgetAmount, setBudgetAmount] = useState(() =>
    editing?.budget ? toMajorUnits(editing.budget.max_list_cost.amount) : '',
  )
  const [currency] = useState(editing?.budget?.max_list_cost.currency ?? DEFAULT_CURRENCY)

  const budgetMinor = budgetAmount.trim() ? toMinorUnits(budgetAmount) : null
  const budgetInvalid = budgetAmount.trim().length > 0 && budgetMinor === null

  const resetForm = () => {
    setAgentId(editing?.agent.id ?? '')
    setEnvironmentId(editing?.environment_id ?? NO_ENVIRONMENT)
    setPrompt(storedPrompt ?? '')
    setBudgetAmount(editing?.budget ? toMajorUnits(editing.budget.max_list_cost.amount) : '')
  }

  const saveMutation = useMutation({
    mutationFn: ({ name, cron_expression, timezone }: TriggerFormValues) => {
      const budget = budgetMinor
        ? ({
            type: 'limit',
            max_list_cost: { amount: budgetMinor, currency },
          } as const)
        : null
      // Kept whole when the stored document is not a plain prompt -- see the note at the top.
      const events = structuredEvents ? editing.events : [promptEvent(prompt)]

      return editing
        ? updateManagedTrigger(editing.id, {
            name,
            cron_expression,
            timezone,
            events,
            budget,
          })
        : createManagedTrigger({
            name,
            agent_id: agentId,
            cron_expression,
            timezone,
            events,
            environment_id: environmentId === NO_ENVIRONMENT ? null : environmentId,
            budget,
          })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: managedTriggersQueryKey })
      resetForm()
      onOpenChange(false)
    },
  })

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      resetForm()
      saveMutation.reset()
    }
    onOpenChange(next)
  }

  const nameLabel = t(($) => $['staffos.managed.triggers.dialog.name'], { ns: 'common' })
  const cronLabel = t(($) => $['staffos.managed.triggers.dialog.cron'], { ns: 'common' })
  const agentName = (id: string) => agents?.find((agent) => agent.id === id)?.name ?? id
  const environmentName = (id: string) =>
    id === NO_ENVIRONMENT
      ? t(($) => $['staffos.managed.triggers.dialog.defaultEnvironment'], { ns: 'common' })
      : (environments?.find((item) => item.id === id)?.name ?? id)

  const blocked = budgetInvalid || (!editing && !agentId) || (!structuredEvents && !prompt.trim())

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent backdropProps={{ forceRender: true }} className="w-180">
        <DialogHeader>
          <DialogTitle>
            {editing
              ? t(($) => $['staffos.managed.triggers.dialog.editTitle'], { ns: 'common' })
              : t(($) => $['staffos.managed.triggers.dialog.createTitle'], { ns: 'common' })}
          </DialogTitle>
        </DialogHeader>

        <Form<TriggerFormValues>
          className="contents"
          onFormSubmit={(values) => saveMutation.mutate(values)}
        >
          <DialogBody className="grid gap-4">
            <Field name="name">
              <FieldLabel>{nameLabel}</FieldLabel>
              <Input required maxLength={255} defaultValue={editing?.name ?? ''} />
              <FieldError match="valueMissing">
                {t(($) => $['errorMsg.fieldRequired'], { ns: 'common', field: nameLabel })}
              </FieldError>
            </Field>

            <Field name="agent">
              <FieldLabel>
                {t(($) => $['staffos.managed.triggers.dialog.agent'], { ns: 'common' })}
              </FieldLabel>
              {/* Fixed after creation: the server does not accept a new agent on update, and a
                control that silently does nothing is worse than one that is not offered. */}
              {editing ? (
                <p className="system-sm-regular text-text-secondary">
                  {agentName(editing.agent.id)}
                </p>
              ) : (
                <Select<string>
                  value={agentId}
                  onValueChange={(next) => setAgentId(next ?? '')}
                  itemToStringLabel={agentName}
                  itemToStringValue={(value) => value}
                >
                  <SelectTrigger>
                    <SelectValue
                      placeholder={t(($) => $['staffos.managed.triggers.dialog.pickAgent'], {
                        ns: 'common',
                      })}
                    />
                  </SelectTrigger>
                  <SelectPortal>
                    <SelectPositioner>
                      <SelectPopup>
                        <SelectList className="max-h-70">
                          {(agents ?? []).map((agent) => (
                            <SelectItem key={agent.id} value={agent.id}>
                              <SelectItemText>{agent.name}</SelectItemText>
                              <SelectItemIndicator />
                            </SelectItem>
                          ))}
                        </SelectList>
                      </SelectPopup>
                    </SelectPositioner>
                  </SelectPortal>
                </Select>
              )}
            </Field>

            <div className="grid grid-cols-[2fr_1fr] gap-2">
              <Field name="cron_expression">
                <FieldLabel>{cronLabel}</FieldLabel>
                <Input
                  required
                  maxLength={255}
                  className="font-mono"
                  defaultValue={editing?.cron_expression ?? '0 9 * * *'}
                />
                <FieldDescription>
                  {t(($) => $['staffos.managed.triggers.dialog.cronHint'], { ns: 'common' })}
                </FieldDescription>
                <FieldError match="valueMissing">
                  {t(($) => $['errorMsg.fieldRequired'], { ns: 'common', field: cronLabel })}
                </FieldError>
              </Field>

              <Field name="timezone">
                <FieldLabel>
                  {t(($) => $['staffos.managed.triggers.dialog.timezone'], { ns: 'common' })}
                </FieldLabel>
                {/* Seeded from the reader's own zone on a new trigger: "every day at 9" almost
                  never means 9 UTC to the person typing it. */}
                <Input
                  maxLength={64}
                  defaultValue={
                    editing?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone ?? 'UTC'
                  }
                />
              </Field>
            </div>

            {!editing && (
              <Field name="environment">
                <FieldLabel>
                  {t(($) => $['staffos.managed.triggers.dialog.environment'], { ns: 'common' })}
                </FieldLabel>
                <Select<string>
                  value={environmentId}
                  onValueChange={(next) => setEnvironmentId(next ?? NO_ENVIRONMENT)}
                  itemToStringLabel={environmentName}
                  itemToStringValue={(value) => value}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectPortal>
                    <SelectPositioner>
                      <SelectPopup>
                        <SelectList className="max-h-70">
                          <SelectItem value={NO_ENVIRONMENT}>
                            <SelectItemText>{environmentName(NO_ENVIRONMENT)}</SelectItemText>
                            <SelectItemIndicator />
                          </SelectItem>
                          {(environments ?? []).map((environment) => (
                            <SelectItem key={environment.id} value={environment.id}>
                              <SelectItemText>{environment.name}</SelectItemText>
                              <SelectItemIndicator />
                            </SelectItem>
                          ))}
                        </SelectList>
                      </SelectPopup>
                    </SelectPositioner>
                  </SelectPortal>
                </Select>
              </Field>
            )}

            <Field name="prompt">
              <FieldLabel>
                {t(($) => $['staffos.managed.triggers.dialog.prompt'], { ns: 'common' })}
              </FieldLabel>
              {structuredEvents ? (
                <>
                  <pre className="max-h-40 overflow-auto rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg-blur p-3 font-mono text-xs text-text-tertiary">
                    {JSON.stringify(editing.events, null, 2)}
                  </pre>
                  <FieldDescription>
                    {t(($) => $['staffos.managed.triggers.dialog.structuredEvents'], {
                      ns: 'common',
                    })}
                  </FieldDescription>
                </>
              ) : (
                <>
                  <Textarea
                    rows={4}
                    value={prompt}
                    onValueChange={(next) => setPrompt(String(next))}
                    placeholder={
                      t(($) => $['staffos.managed.triggers.dialog.promptPlaceholder'], {
                        ns: 'common',
                      }) || ''
                    }
                  />
                  <FieldDescription>
                    {t(($) => $['staffos.managed.triggers.dialog.promptHint'], { ns: 'common' })}
                  </FieldDescription>
                </>
              )}
            </Field>

            <Field name="budget">
              <FieldLabel>
                {t(($) => $['staffos.managed.triggers.dialog.budget'], { ns: 'common' })}
              </FieldLabel>
              <div className="flex items-center gap-2">
                <Input
                  className="w-40"
                  inputMode="decimal"
                  value={budgetAmount}
                  onValueChange={(next) => setBudgetAmount(String(next))}
                  placeholder="25.00"
                />
                <span className="system-sm-regular text-text-tertiary">{currency}</span>
              </div>
              <FieldDescription>
                {t(($) => $['staffos.managed.triggers.dialog.budgetHint'], { ns: 'common' })}
              </FieldDescription>
              {budgetInvalid && (
                <p className="system-sm-regular text-text-destructive-secondary">
                  {t(($) => $['staffos.managed.triggers.dialog.budgetInvalid'], { ns: 'common' })}
                </p>
              )}
            </Field>

            {saveMutation.isError && (
              <p className="system-sm-regular text-text-destructive-secondary">
                {t(($) => $['staffos.managed.triggers.dialog.failed'], { ns: 'common' })}
              </p>
            )}
          </DialogBody>
          <DialogFooter>
            <Button type="button" onClick={() => handleOpenChange(false)}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </Button>
            <Button type="submit" variant="primary" disabled={saveMutation.isPending || blocked}>
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
          </DialogFooter>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
