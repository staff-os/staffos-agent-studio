'use client'

import type { CreatedManagedWebhook, DeliverableEvent, ManagedWebhook } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Field, FieldDescription, FieldError, FieldLabel } from '@langgenius/dify-ui/field'
import { Form } from '@langgenius/dify-ui/form'
import { Input } from '@langgenius/dify-ui/input'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import copy from 'copy-to-clipboard'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import {
  createManagedWebhook,
  DELIVERABLE_EVENTS,
  managedWebhooksQueryKey,
  updateManagedWebhook,
} from '../api'

/**
 * [staffos] Register or edit one webhook endpoint.
 *
 * Create has the same two-state shape as the token dialog and for the same reason: the signing
 * secret exists only in the response to this form, and the server cannot show it again. Edit has
 * no second state -- there is no way to re-reveal a secret, and offering a "rotate" button would
 * be promising an endpoint that does not exist.
 */

/** The four deliverable types, each with the label it gets here. See `DELIVERABLE_EVENTS`. */
const EVENT_LABELS: Record<DeliverableEvent, 'running' | 'idle' | 'terminated' | 'error'> = {
  'session.status_running': 'running',
  'session.status_idle': 'idle',
  'session.status_terminated': 'terminated',
  'session.error': 'error',
}

type WebhookDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Absent for a new endpoint; present to edit that one. */
  webhook?: ManagedWebhook | null
}

type WebhookFormValues = { name: string; url: string }

const isAbsoluteHttpUrl = (value: string) => {
  try {
    return ['http:', 'https:'].includes(new URL(value.trim()).protocol)
  } catch {
    return false
  }
}

export function WebhookDialog({ open, onOpenChange, webhook }: WebhookDialogProps) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const editing = webhook ?? null
  const [selected, setSelected] = useState<string[]>(editing?.event_types ?? [])
  const [created, setCreated] = useState<CreatedManagedWebhook | null>(null)
  const [copied, setCopied] = useState(false)

  const nameLabel = t(($) => $['staffos.managed.webhooks.dialog.name'], { ns: 'common' })
  const urlLabel = t(($) => $['staffos.managed.webhooks.dialog.url'], { ns: 'common' })

  const eventLabel = (event: DeliverableEvent) =>
    ({
      running: t(($) => $['staffos.managed.webhooks.events.running'], { ns: 'common' }),
      idle: t(($) => $['staffos.managed.webhooks.events.idle'], { ns: 'common' }),
      terminated: t(($) => $['staffos.managed.webhooks.events.terminated'], { ns: 'common' }),
      error: t(($) => $['staffos.managed.webhooks.events.error'], { ns: 'common' }),
    })[EVENT_LABELS[event]]

  const invalidate = () => queryClient.invalidateQueries({ queryKey: managedWebhooksQueryKey })

  /**
   * The form's own state, without the mutation's. Split out so that the success path can close
   * the dialog without reaching forward to a mutation that is not declared yet -- the two paths
   * want different things anyway: a save that succeeded has nothing to reset, and a dialog the
   * reader dismissed should not reopen still showing the last attempt's error.
   */
  const resetForm = () => {
    setCreated(null)
    setCopied(false)
    setSelected(editing?.event_types ?? [])
  }

  const saveMutation = useMutation({
    mutationFn: ({ name, url }: WebhookFormValues) => {
      // Everything selected is sent as "everything" rather than as the four names: the server
      // stores that as null, so the subscription keeps meaning "all" when a fifth type is added
      // instead of freezing to the list that existed on the day it was saved.
      const event_types = selected.length === DELIVERABLE_EVENTS.length ? [] : selected

      return editing
        ? updateManagedWebhook(editing.id, { name, url, event_types })
        : createManagedWebhook({ name, url, event_types })
    },
    onSuccess: (saved) => {
      invalidate()
      // Editing ends here; creating stays open to show the secret, which exists nowhere else.
      if (editing) {
        resetForm()
        onOpenChange(false)
        return
      }
      setCreated(saved as CreatedManagedWebhook)
    },
  })

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      resetForm()
      saveMutation.reset()
    }
    onOpenChange(next)
  }

  const handleCopy = () => {
    if (!created) return
    copy(created.secret)
    setCopied(true)
    toast.success(t(($) => $['staffos.managed.tokens.reveal.copied'], { ns: 'common' }))
  }

  const toggleEvent = (event: DeliverableEvent, checked: boolean) =>
    setSelected((current) =>
      checked ? [...current, event] : current.filter((item) => item !== event),
    )

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent backdropProps={{ forceRender: true }} className="w-160">
        {created ? (
          <>
            <DialogHeader>
              <DialogTitle>
                {t(($) => $['staffos.managed.webhooks.reveal.title'], { ns: 'common' })}
              </DialogTitle>
              <DialogDescription>
                {t(($) => $['staffos.managed.webhooks.reveal.hint'], { ns: 'common' })}
              </DialogDescription>
            </DialogHeader>

            <DialogBody className="flex flex-col gap-3">
              <div className="flex items-center gap-2 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg-blur p-3">
                <code className="min-w-0 flex-1 font-mono text-sm break-all text-text-secondary">
                  {created.secret}
                </code>
                <Button type="button" variant="secondary" onClick={handleCopy}>
                  <span
                    aria-hidden
                    className={copied ? 'i-ri-check-line size-4' : 'i-ri-file-copy-line size-4'}
                  />
                  {t(($) => $['staffos.managed.tokens.reveal.copy'], { ns: 'common' })}
                </Button>
              </div>

              {/* The receiver has to be written against this; saying it here saves a docs round-trip. */}
              <p className="font-mono text-xs break-all text-text-quaternary">
                {t(($) => $['staffos.managed.webhooks.reveal.signature'], { ns: 'common' })}
              </p>
            </DialogBody>
            <DialogFooter>
              <Button type="button" variant="primary" onClick={() => handleOpenChange(false)}>
                {t(($) => $['staffos.managed.tokens.reveal.done'], { ns: 'common' })}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>
                {editing
                  ? t(($) => $['staffos.managed.webhooks.dialog.editTitle'], { ns: 'common' })
                  : t(($) => $['staffos.managed.webhooks.dialog.createTitle'], { ns: 'common' })}
              </DialogTitle>
            </DialogHeader>

            <Form<WebhookFormValues>
              className="contents"
              onFormSubmit={(values) => saveMutation.mutate(values)}
            >
              <DialogBody className="grid gap-4">
                <Field name="name">
                  <FieldLabel>{nameLabel}</FieldLabel>
                  <Input
                    required
                    maxLength={255}
                    defaultValue={editing?.name ?? ''}
                    placeholder={
                      t(($) => $['staffos.managed.webhooks.dialog.namePlaceholder'], {
                        ns: 'common',
                      }) || ''
                    }
                  />
                  <FieldError match="valueMissing">
                    {t(($) => $['errorMsg.fieldRequired'], { ns: 'common', field: nameLabel })}
                  </FieldError>
                </Field>

                <Field
                  name="url"
                  // Checked here as well as on the server, which refuses anything that is not an
                  // absolute http(s) URL. Catching it before the round-trip is what turns a generic
                  // 400 into a message pointing at the field that caused it.
                  validate={(value) =>
                    typeof value === 'string' && value.length > 0 && !isAbsoluteHttpUrl(value)
                      ? t(($) => $['staffos.managed.webhooks.dialog.urlInvalid'], { ns: 'common' })
                      : null
                  }
                >
                  <FieldLabel>{urlLabel}</FieldLabel>
                  <Input
                    required
                    maxLength={2048}
                    defaultValue={editing?.url ?? ''}
                    placeholder={
                      t(($) => $['staffos.managed.webhooks.dialog.urlPlaceholder'], {
                        ns: 'common',
                      }) || ''
                    }
                  />
                  <FieldError match="valueMissing">
                    {t(($) => $['errorMsg.fieldRequired'], { ns: 'common', field: urlLabel })}
                  </FieldError>
                  <FieldError match="customError" />
                </Field>

                <Field name="event_types">
                  <FieldLabel>
                    {t(($) => $['staffos.managed.webhooks.dialog.events'], { ns: 'common' })}
                  </FieldLabel>
                  <div className="grid gap-2 pt-1">
                    {DELIVERABLE_EVENTS.map((event) => (
                      <label
                        key={event}
                        className="flex items-center gap-2 system-sm-regular text-text-secondary"
                      >
                        <Checkbox
                          checked={selected.includes(event)}
                          onCheckedChange={(checked) => toggleEvent(event, checked)}
                        />
                        {eventLabel(event)}
                      </label>
                    ))}
                  </div>
                  <FieldDescription>
                    {t(($) => $['staffos.managed.webhooks.dialog.eventsHint'], { ns: 'common' })}
                  </FieldDescription>
                </Field>

                {saveMutation.isError && (
                  <p className="system-sm-regular text-text-destructive-secondary">
                    {t(($) => $['staffos.managed.webhooks.dialog.failed'], { ns: 'common' })}
                  </p>
                )}
              </DialogBody>
              <DialogFooter>
                <Button type="button" onClick={() => handleOpenChange(false)}>
                  {t(($) => $['operation.cancel'], { ns: 'common' })}
                </Button>
                <Button type="submit" variant="primary" disabled={saveMutation.isPending}>
                  {t(($) => $['operation.save'], { ns: 'common' })}
                </Button>
              </DialogFooter>
            </Form>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
