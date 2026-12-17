'use client'

import type { CreatedManagedToken } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Field, FieldError, FieldLabel } from '@langgenius/dify-ui/field'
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
import { useMutation, useQueryClient } from '@tanstack/react-query'
import copy from 'copy-to-clipboard'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { createManagedToken, managedTokensQueryKey } from '../api'

/**
 * [staffos] Create a workspace token, then show it once.
 *
 * The dialog has two states rather than two dialogs, because they are one action seen twice: the
 * secret exists only in the response to the form on the other side of the same box. Splitting
 * them would put a moment between "created" and "shown" in which the only copy of the token is
 * in a variable nobody is looking at.
 *
 * Closing is deliberately awkward in the second state -- no backdrop dismissal, no close cross,
 * one button that says the reader saved it. The server cannot show the token again (only its
 * SHA-256 was stored), so an accidental dismissal costs a token, and the cost of the friction is
 * one extra click on a page opened a handful of times a year.
 */

/** Days until expiry; `NEVER` is sent as an omitted field, which the server reads as no expiry. */
const NEVER = 0
const EXPIRY_CHOICES = [30, 90, 365, NEVER] as const

type CreateTokenDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
}

type CreateTokenFormValues = { name: string }

export function CreateTokenDialog({ open, onOpenChange }: CreateTokenDialogProps) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const [expiresInDays, setExpiresInDays] = useState<number>(NEVER)
  const [created, setCreated] = useState<CreatedManagedToken | null>(null)
  const [copied, setCopied] = useState(false)

  const nameLabel = t(($) => $['staffos.managed.tokens.dialog.name'], { ns: 'common' })

  const expiryLabel = (days: number) =>
    days === NEVER
      ? t(($) => $['staffos.managed.tokens.dialog.expiryNever'], { ns: 'common' })
      : t(($) => $['staffos.managed.tokens.dialog.expiryDays'], { ns: 'common', days })

  const createMutation = useMutation({
    mutationFn: createManagedToken,
    onSuccess: (token) => {
      setCreated(token)
      // The list is what the page is; a token that exists but is not listed reads as a failure.
      queryClient.invalidateQueries({ queryKey: managedTokensQueryKey })
    },
  })

  const handleSubmit = ({ name }: CreateTokenFormValues) => {
    createMutation.mutate({
      name: name.trim(),
      ...(expiresInDays === NEVER ? {} : { expires_in_days: expiresInDays }),
    })
  }

  /** Reset here rather than on open, so the next open never flashes the last token. */
  const handleOpenChange = (next: boolean) => {
    if (!next) {
      setCreated(null)
      setCopied(false)
      setExpiresInDays(NEVER)
      createMutation.reset()
    }
    onOpenChange(next)
  }

  const handleCopy = () => {
    if (!created) return
    copy(created.token)
    setCopied(true)
    toast.success(t(($) => $['staffos.managed.tokens.reveal.copied'], { ns: 'common' }))
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent backdropProps={{ forceRender: true }} className="w-140">
        {created ? (
          <>
            <DialogHeader>
              <DialogTitle>
                {t(($) => $['staffos.managed.tokens.reveal.title'], { ns: 'common' })}
              </DialogTitle>
              <DialogDescription>
                {t(($) => $['staffos.managed.tokens.reveal.hint'], { ns: 'common' })}
              </DialogDescription>
            </DialogHeader>

            <DialogBody className="flex flex-col gap-3">
              <div className="flex items-center gap-2 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg-blur p-3">
                <code className="min-w-0 flex-1 font-mono text-sm break-all text-text-secondary">
                  {created.token}
                </code>
                <Button type="button" variant="secondary" onClick={handleCopy}>
                  <span
                    aria-hidden
                    className={copied ? 'i-ri-check-line size-4' : 'i-ri-file-copy-line size-4'}
                  />
                  {t(($) => $['staffos.managed.tokens.reveal.copy'], { ns: 'common' })}
                </Button>
              </div>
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
                {t(($) => $['staffos.managed.tokens.dialog.title'], { ns: 'common' })}
              </DialogTitle>
            </DialogHeader>

            <Form<CreateTokenFormValues> className="contents" onFormSubmit={handleSubmit}>
              <DialogBody className="grid gap-4">
                <Field name="name">
                  <FieldLabel>{nameLabel}</FieldLabel>
                  <Input
                    required
                    maxLength={128}
                    placeholder={
                      t(($) => $['staffos.managed.tokens.dialog.namePlaceholder'], {
                        ns: 'common',
                      }) || ''
                    }
                  />
                  <FieldError match="valueMissing">
                    {t(($) => $['errorMsg.fieldRequired'], { ns: 'common', field: nameLabel })}
                  </FieldError>
                </Field>

                <Field name="expires_in_days">
                  <FieldLabel>
                    {t(($) => $['staffos.managed.tokens.dialog.expiry'], { ns: 'common' })}
                  </FieldLabel>
                  {/* Controlled rather than form-serialized: the value is a number with a
                    presentation-only label, and "no expiry" has to leave the field off the body
                    entirely rather than send a zero the server would have to reinterpret. */}
                  <Select<number>
                    value={expiresInDays}
                    // Base UI can report a cleared selection as null; there is no such choice here,
                    // so it falls back to the default rather than leaving the field unset.
                    onValueChange={(days) => setExpiresInDays(days ?? NEVER)}
                    itemToStringLabel={expiryLabel}
                    itemToStringValue={(days) => String(days)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectPortal>
                      <SelectPositioner>
                        <SelectPopup>
                          <SelectList>
                            {EXPIRY_CHOICES.map((days) => (
                              <SelectItem key={days} value={days}>
                                <SelectItemText>{expiryLabel(days)}</SelectItemText>
                                <SelectItemIndicator />
                              </SelectItem>
                            ))}
                          </SelectList>
                        </SelectPopup>
                      </SelectPositioner>
                    </SelectPortal>
                  </Select>
                </Field>

                {createMutation.isError && (
                  <p className="system-sm-regular text-text-destructive-secondary">
                    {t(($) => $['staffos.managed.tokens.dialog.failed'], { ns: 'common' })}
                  </p>
                )}
              </DialogBody>
              <DialogFooter>
                <Button type="button" onClick={() => handleOpenChange(false)}>
                  {t(($) => $['operation.cancel'], { ns: 'common' })}
                </Button>
                <Button type="submit" variant="primary" disabled={createMutation.isPending}>
                  {t(($) => $['staffos.managed.tokens.create'], { ns: 'common' })}
                </Button>
              </DialogFooter>
            </Form>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
