'use client'

import type { ManagedWorkspaceResponse } from '@dify/contracts/api/console/workspaces/types.gen'
import {
  AlertDialog,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { Field, FieldLabel } from '@langgenius/dify-ui/field'
import { Input } from '@langgenius/dify-ui/input'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/app/components/base/search-input'
import { WorkspaceAvatar } from '@/app/components/base/workspace-avatar'
import { consoleQuery } from '@/service/console'
import { basePath } from '@/utils/var'

export default function WorkspacesPage() {
  const { t } = useTranslation(['navigation', 'common'])
  const overview = useQuery(consoleQuery.workspaces.manage.get.queryOptions())
  const createMutation = useMutation(consoleQuery.workspaces.manage.post.mutationOptions())
  const renameMutation = useMutation(
    consoleQuery.workspaces.manage.byWorkspaceId.patch.mutationOptions(),
  )
  const deleteMutation = useMutation(
    consoleQuery.workspaces.manage.byWorkspaceId.delete.mutationOptions(),
  )
  const switchMutation = useMutation(consoleQuery.workspaces.switch.post.mutationOptions())
  const [search, setSearch] = useState('')
  const [editor, setEditor] = useState<{ workspace?: ManagedWorkspaceResponse } | null>(null)
  const [name, setName] = useState('')
  const [deleteTarget, setDeleteTarget] = useState<ManagedWorkspaceResponse | null>(null)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const saving = createMutation.isPending || renameMutation.isPending
  const busy = saving || deleteMutation.isPending || switchMutation.isPending
  const workspaces =
    overview.data?.workspaces.filter((workspace) =>
      workspace.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
    ) ?? []

  if (overview.isPending) return <p role="status">{t(($) => $.loading, { ns: 'common' })}</p>

  if (overview.isError)
    return (
      <Button
        onClick={() => {
          void overview.refetch()
        }}
      >
        {t(($) => $['operation.retry'], { ns: 'common' })}
      </Button>
    )

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-secondary">
        {t(
          ($) =>
            $[overview.data.is_platform_admin ? 'workspaces.scopeAll' : 'workspaces.scopeMine'],
        )}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <SearchInput
          value={search}
          onValueChange={setSearch}
          placeholder={t(($) => $['mainNav.workspace.searchPlaceholder'])}
        />
        {overview.data.can_create && (
          <Button
            variant="primary"
            disabled={busy || editor !== null}
            onClick={() => {
              setName('')
              setEditor({})
            }}
          >
            {t(($) => $['workspaces.create'])}
          </Button>
        )}
      </div>
      {editor && (
        <form
          className="flex flex-col gap-3 rounded-xl border border-divider-regular p-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (!name.trim() || busy) return
            const onSuccess = () => {
              setEditor(null)
              setSearch('')
            }
            if (editor.workspace) {
              renameMutation.mutate(
                { params: { workspace_id: editor.workspace.id }, body: { name: name.trim() } },
                { onSuccess },
              )
            } else {
              createMutation.mutate({ body: { name: name.trim() } }, { onSuccess })
            }
          }}
        >
          <Field name="name">
            <FieldLabel>{t(($) => $['workspaces.name'])}</FieldLabel>
            <Input
              required
              maxLength={255}
              value={name}
              disabled={saving}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <div className="flex gap-2">
            <Button type="submit" variant="primary" loading={saving} disabled={!name.trim()}>
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
            <Button disabled={saving} onClick={() => setEditor(null)}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </Button>
          </div>
        </form>
      )}
      <ul className="flex flex-col gap-2" aria-label={t(($) => $['workspaces.title'])}>
        {workspaces.map((workspace) => (
          <li
            key={workspace.id}
            className="flex flex-wrap items-center gap-3 rounded-xl border border-divider-regular p-4"
          >
            <WorkspaceAvatar name={workspace.name} size="sm" />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium break-words text-text-primary">{workspace.name}</p>
              <p className="text-xs break-all text-text-tertiary">{workspace.id}</p>
            </div>
            {workspace.current ? (
              <span className="text-xs text-text-accent">{t(($) => $['workspaces.current'])}</span>
            ) : (
              workspace.can_switch && (
                <Button
                  disabled={busy || editor !== null}
                  onClick={() =>
                    switchMutation.mutate(
                      { body: { tenant_id: workspace.id } },
                      {
                        onSuccess: () => location.assign(`${location.origin}${basePath}`),
                      },
                    )
                  }
                >
                  {t(($) => $['workspaces.switch'])}
                </Button>
              )
            )}
            {workspace.can_edit && (
              <Button
                disabled={busy || editor !== null}
                onClick={() => {
                  setName(workspace.name)
                  setEditor({ workspace })
                }}
              >
                {t(($) => $['operation.edit'], { ns: 'common' })}
              </Button>
            )}
            {workspace.can_delete && (
              <Button
                tone="destructive"
                disabled={busy || editor !== null}
                onClick={() => {
                  setDeleteTarget(workspace)
                  setDeleteOpen(true)
                }}
              >
                {t(($) => $['operation.delete'], { ns: 'common' })}
              </Button>
            )}
          </li>
        ))}
      </ul>
      {workspaces.length === 0 && <p role="status">{t(($) => $['mainNav.workspace.noResults'])}</p>}
      <AlertDialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!deleteMutation.isPending) setDeleteOpen(open)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t(($) => $['operation.delete'], { ns: 'common' })}: {deleteTarget?.name}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t(($) => $['workspaces.deleteConfirm'])}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancelButton disabled={deleteMutation.isPending}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              loading={deleteMutation.isPending}
              onClick={() => {
                if (!deleteTarget) return
                deleteMutation.mutate(
                  { params: { workspace_id: deleteTarget.id } },
                  { onSuccess: () => setDeleteOpen(false) },
                )
              }}
            >
              {t(($) => $['operation.delete'], { ns: 'common' })}
            </AlertDialogConfirmButton>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
