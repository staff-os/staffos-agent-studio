'use client'

import type { EnvironmentConfig, ManagedEnvironment, ManagedEnvironmentPolicy } from '../api'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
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
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  createManagedEnvironment,
  hostCoveredBy,
  managedEnvironmentsQueryKey,
  normaliseHosts,
  updateManagedEnvironment,
} from '../api'

/**
 * [staffos] The sandbox declaration, as a form rather than a JSON box.
 *
 * `config` is a structured document on the server (`environment_spec.py`) and this is the shape
 * of it, field for field. A textarea of JSON would have been less code and would have pushed
 * every schema mistake to a 400 -- `extra="forbid"` means a typo'd key is refused, so the failure
 * would be frequent and the message would name a pydantic path rather than a control.
 *
 * Two fields are checked against deployment policy before submitting, using the lists the policy
 * endpoint hands over: the image must be one the deployment registered, and every declared host
 * must be reachable under the global egress set. The server checks both again -- it is the
 * authority and this is a convenience -- but doing it here is what turns "that image is not
 * registered" into a list of the ones that are.
 */

/** The deployment's own image, i.e. `image: null`. A sentinel because Select needs a value. */
const DEFAULT_IMAGE = ''

type EnvironmentDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  environment?: ManagedEnvironment | null
  policy: ManagedEnvironmentPolicy | undefined
}

type EnvironmentFormValues = { name: string; description: string }

const numberOrNull = (raw: string): number | null => {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const value = Number(trimmed)

  return Number.isFinite(value) ? value : null
}

export function EnvironmentDialog({
  open,
  onOpenChange,
  environment,
  policy,
}: EnvironmentDialogProps) {
  const { t } = useTranslation(['app', 'common'])
  const queryClient = useQueryClient()
  const editing = environment ?? null
  const config = editing?.config

  const [image, setImage] = useState<string>(config?.image ?? DEFAULT_IMAGE)
  const [networkType, setNetworkType] = useState<'unrestricted' | 'limited'>(
    config?.networking.type ?? 'limited',
  )
  const [hostsText, setHostsText] = useState((config?.networking.allowed_hosts ?? []).join('\n'))
  const [allowPackageManagers, setAllowPackageManagers] = useState(
    config?.networking.allow_package_managers ?? true,
  )
  const [allowMcpServers, setAllowMcpServers] = useState(
    config?.networking.allow_mcp_servers ?? false,
  )
  const [setupScript, setSetupScript] = useState(config?.setup_script ?? '')
  const [memoryMb, setMemoryMb] = useState(String(config?.resources.memory_mb ?? ''))
  const [cpus, setCpus] = useState(String(config?.resources.cpus ?? ''))
  const [pidsLimit, setPidsLimit] = useState(String(config?.resources.pids_limit ?? ''))

  const hosts = normaliseHosts(hostsText)
  const egressAllowed = policy?.egress_allowed_hosts ?? []
  const rejectedHosts = hosts.filter((host) => !hostCoveredBy(host, egressAllowed))
  const scriptBytes = new TextEncoder().encode(setupScript).length
  const scriptTooLong = policy ? scriptBytes > policy.max_setup_script_bytes : false
  const tooManyHosts = policy ? hosts.length > policy.max_allowed_hosts : false

  const invalidate = () => queryClient.invalidateQueries({ queryKey: managedEnvironmentsQueryKey })

  const resetForm = () => {
    setImage(config?.image ?? DEFAULT_IMAGE)
    setNetworkType(config?.networking.type ?? 'limited')
    setHostsText((config?.networking.allowed_hosts ?? []).join('\n'))
    setAllowPackageManagers(config?.networking.allow_package_managers ?? true)
    setAllowMcpServers(config?.networking.allow_mcp_servers ?? false)
    setSetupScript(config?.setup_script ?? '')
    setMemoryMb(String(config?.resources.memory_mb ?? ''))
    setCpus(String(config?.resources.cpus ?? ''))
    setPidsLimit(String(config?.resources.pids_limit ?? ''))
  }

  const saveMutation = useMutation({
    mutationFn: ({ name, description }: EnvironmentFormValues) => {
      // Sent whole rather than as a patch: the server revalidates the config in full and
      // replaces the stored one, so a partial document would silently drop the fields it omits.
      const nextConfig: EnvironmentConfig = {
        type: 'container',
        image: image === DEFAULT_IMAGE ? null : image,
        setup_script: setupScript.trim() ? setupScript : null,
        networking: {
          type: networkType,
          allowed_hosts: hosts,
          allow_package_managers: allowPackageManagers,
          allow_mcp_servers: allowMcpServers,
        },
        resources: {
          memory_mb: numberOrNull(memoryMb),
          cpus: numberOrNull(cpus),
          pids_limit: numberOrNull(pidsLimit),
        },
      }
      const body = {
        name,
        description: description.trim() || null,
        config: nextConfig,
      }

      return editing ? updateManagedEnvironment(editing.id, body) : createManagedEnvironment(body)
    },
    onSuccess: () => {
      invalidate()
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

  const nameLabel = t(($) => $['staffos.managed.environments.dialog.name'], { ns: 'common' })
  const blocked = rejectedHosts.length > 0 || scriptTooLong || tooManyHosts

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent backdropProps={{ forceRender: true }} className="w-180">
        <DialogHeader>
          <DialogTitle>
            {editing
              ? t(($) => $['staffos.managed.environments.dialog.editTitle'], { ns: 'common' })
              : t(($) => $['staffos.managed.environments.dialog.createTitle'], { ns: 'common' })}
          </DialogTitle>
        </DialogHeader>

        <Form<EnvironmentFormValues>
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

            <Field name="description">
              <FieldLabel>
                {t(($) => $['staffos.managed.environments.dialog.description'], { ns: 'common' })}
              </FieldLabel>
              <Input defaultValue={editing?.description ?? ''} />
            </Field>

            <Field name="image">
              <FieldLabel>
                {t(($) => $['staffos.managed.environments.dialog.image'], { ns: 'common' })}
              </FieldLabel>
              {/* A choice rather than free text, because the server only accepts what an operator
                registered. With nothing registered there is nothing to choose, and saying so is
                more use than an empty dropdown. */}
              {policy && policy.images.length === 0 ? (
                <FieldDescription>
                  {t(($) => $['staffos.managed.environments.dialog.noImages'], { ns: 'common' })}
                </FieldDescription>
              ) : (
                <Select<string>
                  value={image}
                  onValueChange={(next) => setImage(next ?? DEFAULT_IMAGE)}
                  itemToStringLabel={(value) =>
                    value === DEFAULT_IMAGE
                      ? t(($) => $['staffos.managed.environments.dialog.defaultImage'], {
                          ns: 'common',
                        })
                      : value
                  }
                  itemToStringValue={(value) => value}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectPortal>
                    <SelectPositioner>
                      <SelectPopup>
                        <SelectList>
                          <SelectItem value={DEFAULT_IMAGE}>
                            <SelectItemText>
                              {t(($) => $['staffos.managed.environments.dialog.defaultImage'], {
                                ns: 'common',
                              })}
                            </SelectItemText>
                            <SelectItemIndicator />
                          </SelectItem>
                          {(policy?.images ?? []).map((candidate) => (
                            <SelectItem key={candidate} value={candidate}>
                              <SelectItemText>{candidate}</SelectItemText>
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

            <Field name="allowed_hosts">
              <FieldLabel>
                {t(($) => $['staffos.managed.environments.dialog.allowedHosts'], { ns: 'common' })}
              </FieldLabel>
              <Textarea
                rows={4}
                value={hostsText}
                onValueChange={(next) => setHostsText(String(next))}
                placeholder="api.github.com&#10;pypi.org"
              />
              <FieldDescription>
                {egressAllowed.length === 0
                  ? t(($) => $['staffos.managed.environments.dialog.egressUnrestricted'], {
                      ns: 'common',
                    })
                  : t(($) => $['staffos.managed.environments.dialog.egressGlobal'], {
                      ns: 'common',
                      hosts: egressAllowed.join(', '),
                    })}
              </FieldDescription>
              {/* Named individually: "some host is not allowed" sends the author back to re-read
                their own list, which is the work this is supposed to save. */}
              {rejectedHosts.length > 0 && (
                <p className="system-sm-regular text-text-destructive-secondary">
                  {t(($) => $['staffos.managed.environments.dialog.hostsRejected'], {
                    ns: 'common',
                    hosts: rejectedHosts.join(', '),
                  })}
                </p>
              )}
              {tooManyHosts && (
                <p className="system-sm-regular text-text-destructive-secondary">
                  {t(($) => $['staffos.managed.environments.dialog.tooManyHosts'], {
                    ns: 'common',
                    max: policy?.max_allowed_hosts,
                  })}
                </p>
              )}
            </Field>

            <div className="grid gap-2">
              <label className="flex items-center gap-2 system-sm-regular text-text-secondary">
                <Checkbox
                  checked={allowPackageManagers}
                  onCheckedChange={setAllowPackageManagers}
                />
                {t(($) => $['staffos.managed.environments.dialog.allowPackageManagers'], {
                  ns: 'common',
                })}
              </label>
              <label className="flex items-center gap-2 system-sm-regular text-text-secondary">
                <Checkbox checked={allowMcpServers} onCheckedChange={setAllowMcpServers} />
                {t(($) => $['staffos.managed.environments.dialog.allowMcpServers'], {
                  ns: 'common',
                })}
              </label>
              <label className="flex items-center gap-2 system-sm-regular text-text-secondary">
                <Checkbox
                  checked={networkType === 'unrestricted'}
                  onCheckedChange={(checked) =>
                    setNetworkType(checked ? 'unrestricted' : 'limited')
                  }
                />
                {t(($) => $['staffos.managed.environments.dialog.unrestricted'], { ns: 'common' })}
              </label>
            </div>

            <Field name="resources">
              <FieldLabel>
                {t(($) => $['staffos.managed.environments.dialog.resources'], { ns: 'common' })}
              </FieldLabel>
              <div className="grid grid-cols-3 gap-2">
                <Input
                  type="number"
                  min={256}
                  max={65536}
                  value={memoryMb}
                  onChange={(event) => setMemoryMb(event.target.value)}
                  placeholder={t(($) => $['staffos.managed.environments.dialog.memoryMb'], {
                    ns: 'common',
                  })}
                />
                <Input
                  type="number"
                  step="0.5"
                  min={0}
                  max={64}
                  value={cpus}
                  onChange={(event) => setCpus(event.target.value)}
                  placeholder={t(($) => $['staffos.managed.environments.dialog.cpus'], {
                    ns: 'common',
                  })}
                />
                <Input
                  type="number"
                  min={64}
                  max={16384}
                  value={pidsLimit}
                  onChange={(event) => setPidsLimit(event.target.value)}
                  placeholder={t(($) => $['staffos.managed.environments.dialog.pidsLimit'], {
                    ns: 'common',
                  })}
                />
              </div>
              <FieldDescription>
                {t(($) => $['staffos.managed.environments.dialog.resourcesHint'], { ns: 'common' })}
              </FieldDescription>
            </Field>

            <Field name="setup_script">
              <FieldLabel>
                {t(($) => $['staffos.managed.environments.dialog.setupScript'], { ns: 'common' })}
              </FieldLabel>
              <Textarea
                rows={6}
                className="font-mono text-xs"
                value={setupScript}
                onValueChange={(next) => setSetupScript(String(next))}
              />
              <FieldDescription>
                {t(($) => $['staffos.managed.environments.dialog.setupScriptHint'], {
                  ns: 'common',
                })}
              </FieldDescription>
              {scriptTooLong && (
                <p className="system-sm-regular text-text-destructive-secondary">
                  {t(($) => $['staffos.managed.environments.dialog.scriptTooLong'], {
                    ns: 'common',
                    max: policy?.max_setup_script_bytes,
                    actual: scriptBytes,
                  })}
                </p>
              )}
            </Field>

            {saveMutation.isError && (
              <p className="system-sm-regular text-text-destructive-secondary">
                {t(($) => $['staffos.managed.environments.dialog.failed'], { ns: 'common' })}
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
