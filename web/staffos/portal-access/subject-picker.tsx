'use client'

import type { DirectoryOrg, GrantLevel, GrantSubjectType } from './api'
import type { PickedSubject } from './subjects'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { Input } from '@langgenius/dify-ui/input'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useQuery } from '@tanstack/react-query'
import { useDeferredValue, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DIRECTORY_PAGE_SIZE, directoryOrgsQueryOptions, directoryUsersQueryOptions } from './api'
import { subjectKey } from './subjects'

/**
 * [staffos] Picking portal-access people and organizations to grant something to, several at once.
 *
 * Modelled on SkillHub's enterprise subject picker: people as a paged list that can be browsed
 * without typing, organizations as a tree, both with checkboxes, and the picks gathered as chips
 * above the button that adds them. Everything comes live from portal-access as the grantor sees it
 * (`/directory/users`, `/directory/orgs`); nothing is cached in this database.
 *
 * Subjects that already hold a grant on the resource are shown ticked and greyed with their
 * level, so the picker doubles as the answer to "who has this already".
 */

type OrgNode = DirectoryOrg & { children: OrgNode[] }

function buildTree(orgs: DirectoryOrg[]): OrgNode[] {
  const nodes = new Map<string, OrgNode>(orgs.map((org) => [org.id, { ...org, children: [] }]))
  const roots: OrgNode[] = []
  for (const node of nodes.values()) {
    const parent = node.parent_id ? nodes.get(node.parent_id) : undefined
    if (parent) parent.children.push(node)
    else roots.push(node)
  }
  return roots
}

/** The nodes whose name matches, with the ancestors that lead to them. */
function filterTree(nodes: OrgNode[], query: string): OrgNode[] {
  if (!query) return nodes
  return nodes.flatMap((node) => {
    if (node.name.toLowerCase().includes(query)) return [node]
    const children = filterTree(node.children, query)
    return children.length ? [{ ...node, children }] : []
  })
}

export function SubjectPicker({
  selected,
  onChange,
  granted,
  disabled = false,
}: {
  selected: PickedSubject[]
  onChange: (selected: PickedSubject[]) => void
  /** Subject key -> level, for subjects already granted on the resource. */
  granted?: ReadonlyMap<string, GrantLevel>
  disabled?: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const [type, setType] = useState<GrantSubjectType>('user')
  const selectedKeys = new Set(selected.map(subjectKey))

  const toggle = (subject: PickedSubject) =>
    onChange(
      selectedKeys.has(subjectKey(subject))
        ? selected.filter((item) => subjectKey(item) !== subjectKey(subject))
        : [...selected, subject],
    )

  const rowState = (subject: Pick<PickedSubject, 'subject_type' | 'subject_id'>) => {
    const level = granted?.get(subjectKey(subject))
    return {
      level,
      checked: !!level || selectedKeys.has(subjectKey(subject)),
      locked: disabled || !!level,
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <span className="system-sm-medium text-text-secondary">
          {t(($) => $['staffos.portalAccess.subjectType'], { ns: 'common' })}
        </span>
        <SegmentedControl<GrantSubjectType>
          aria-label={t(($) => $['staffos.portalAccess.subjectType'], { ns: 'common' })}
          value={type}
          onValueChange={setType}
        >
          <SegmentedControlItem<GrantSubjectType> value="user">
            {t(($) => $['staffos.portalAccess.subjectUser'], { ns: 'common' })}
          </SegmentedControlItem>
          <SegmentedControlItem<GrantSubjectType> value="org">
            {t(($) => $['staffos.portalAccess.subjectOrg'], { ns: 'common' })}
          </SegmentedControlItem>
        </SegmentedControl>
      </div>

      {type === 'user' ? (
        <UserList rowState={rowState} onToggle={toggle} disabled={disabled} />
      ) : (
        <OrgTree rowState={rowState} onToggle={toggle} disabled={disabled} />
      )}

      {selected.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between system-xs-regular text-text-tertiary">
            <span>
              {t(($) => $['staffos.portalAccess.selectedCount'], {
                ns: 'common',
                count: selected.length,
              })}
            </span>
            <Button size="small" variant="ghost" disabled={disabled} onClick={() => onChange([])}>
              {t(($) => $['staffos.portalAccess.clearSelected'], { ns: 'common' })}
            </Button>
          </div>
          <ul className="flex max-h-28 flex-wrap gap-2 overflow-y-auto">
            {selected.map((subject) => (
              <li key={subjectKey(subject)}>
                <button
                  type="button"
                  disabled={disabled}
                  aria-label={t(($) => $['staffos.portalAccess.removeSelected'], {
                    ns: 'common',
                    name: subject.subject_name,
                  })}
                  className="flex items-center gap-1 rounded-md border border-divider-regular bg-components-badge-bg-gray-soft px-2 py-0.5 system-xs-medium text-text-secondary hover:bg-state-base-hover"
                  onClick={() => toggle(subject)}
                >
                  {subject.subject_name}
                  <span className="i-ri-close-line size-3.5" />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

type RowState = (subject: Pick<PickedSubject, 'subject_type' | 'subject_id'>) => {
  level: GrantLevel | undefined
  checked: boolean
  locked: boolean
}

function GrantedBadge({ level }: { level: GrantLevel }) {
  const { t } = useTranslation(['app', 'common'])
  const levelName =
    level === 'edit'
      ? t(($) => $['staffos.portalAccess.levels.edit'], { ns: 'common' })
      : t(($) => $['staffos.portalAccess.levels.view'], { ns: 'common' })
  return (
    <span className="shrink-0 rounded-md bg-background-section px-1.5 py-0.5 system-2xs-medium text-text-tertiary">
      {t(($) => $['staffos.portalAccess.alreadyGranted'], { ns: 'common', level: levelName })}
    </span>
  )
}

function ListFrame({ busy, children }: { busy: boolean; children: React.ReactNode }) {
  return (
    <div
      className="max-h-64 min-h-24 overflow-y-auto rounded-xl border border-divider-subtle p-1"
      aria-busy={busy}
    >
      {children}
    </div>
  )
}

function ListMessage({ children }: { children: React.ReactNode }) {
  return <p className="p-3 system-sm-regular text-text-tertiary">{children}</p>
}

function UserList({
  rowState,
  onToggle,
  disabled,
}: {
  rowState: RowState
  onToggle: (subject: PickedSubject) => void
  disabled: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const deferred = useDeferredValue(keyword.trim())
  const users = useQuery(directoryUsersQueryOptions(deferred, page))
  const changing = users.isFetching || deferred !== keyword.trim()
  const total = users.data?.total ?? 0

  return (
    <div className="flex flex-col gap-2">
      <Input
        value={keyword}
        disabled={disabled}
        maxLength={64}
        placeholder={t(($) => $['staffos.portalAccess.searchUser'], { ns: 'common' })}
        onChange={(event) => {
          setKeyword(event.target.value)
          setPage(1)
        }}
      />
      <ListFrame busy={changing}>
        {users.isPending ? (
          <ListMessage>
            {t(($) => $['staffos.portalAccess.directoryLoading'], { ns: 'common' })}
          </ListMessage>
        ) : users.isError ? (
          <div
            role="alert"
            className="flex items-center gap-3 p-3 system-sm-regular text-text-destructive"
          >
            {t(($) => $['staffos.portalAccess.directoryFailed'], { ns: 'common' })}
            <Button size="small" onClick={() => void users.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : users.data.data.length === 0 ? (
          <ListMessage>{t(($) => $['staffos.portalAccess.noMatch'], { ns: 'common' })}</ListMessage>
        ) : (
          <ul>
            {users.data.data.map((user) => {
              const subject: PickedSubject = {
                subject_type: 'user',
                subject_id: user.id,
                subject_name: user.name,
              }
              const state = rowState(subject)
              return (
                <li key={user.id}>
                  <label className="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 hover:bg-state-base-hover">
                    <Checkbox
                      checked={state.checked}
                      disabled={state.locked || changing}
                      onCheckedChange={() => onToggle(subject)}
                    />
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate system-sm-medium text-text-primary">
                        {user.name}
                      </span>
                      <span className="truncate system-xs-regular text-text-tertiary">
                        {user.user_name || user.id}
                      </span>
                    </span>
                    {state.level && <GrantedBadge level={state.level} />}
                  </label>
                </li>
              )
            })}
          </ul>
        )}
      </ListFrame>
      {users.data && !users.isError && (
        <div className="flex items-center justify-between system-xs-regular text-text-tertiary">
          <span>{t(($) => $['staffos.portalAccess.pageInfo'], { ns: 'common', page, total })}</span>
          <div className="flex gap-2">
            <Button
              size="small"
              disabled={disabled || changing || page <= 1}
              onClick={() => setPage(page - 1)}
            >
              {t(($) => $['staffos.portalAccess.prevPage'], { ns: 'common' })}
            </Button>
            <Button
              size="small"
              disabled={disabled || changing || page * DIRECTORY_PAGE_SIZE >= total}
              onClick={() => setPage(page + 1)}
            >
              {t(($) => $['staffos.portalAccess.nextPage'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

function OrgTree({
  rowState,
  onToggle,
  disabled,
}: {
  rowState: RowState
  onToggle: (subject: PickedSubject) => void
  disabled: boolean
}) {
  const { t } = useTranslation(['app', 'common'])
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set())
  const orgs = useQuery(directoryOrgsQueryOptions())
  const tree = useMemo(() => buildTree(orgs.data ?? []), [orgs.data])
  const needle = query.trim().toLowerCase()
  const visible = filterTree(tree, needle)

  const renderNodes = (nodes: OrgNode[]) => (
    <ul className="flex flex-col">
      {nodes.map((node) => {
        // Expanded unless collapsed by hand; a search shows every match's path open.
        const expanded = !!needle || !collapsed.has(node.id)
        const subject: PickedSubject = {
          subject_type: 'org',
          subject_id: node.id,
          subject_name: node.name,
        }
        const state = rowState(subject)
        return (
          <li key={node.id}>
            <div className="flex items-center gap-1 rounded-lg pe-2 hover:bg-state-base-hover">
              {node.children.length > 0 ? (
                <button
                  type="button"
                  className="flex size-7 shrink-0 items-center justify-center text-text-tertiary disabled:opacity-50"
                  aria-expanded={expanded}
                  aria-label={
                    expanded
                      ? t(($) => $['staffos.portalAccess.collapseOrg'], {
                          ns: 'common',
                          name: node.name,
                        })
                      : t(($) => $['staffos.portalAccess.expandOrg'], {
                          ns: 'common',
                          name: node.name,
                        })
                  }
                  disabled={!!needle}
                  onClick={() =>
                    setCollapsed((previous) => {
                      const next = new Set(previous)
                      if (next.has(node.id)) next.delete(node.id)
                      else next.add(node.id)
                      return next
                    })
                  }
                >
                  <span
                    className={
                      expanded ? 'i-ri-arrow-down-s-line size-4' : 'i-ri-arrow-right-s-line size-4'
                    }
                  />
                </button>
              ) : (
                <span className="w-7 shrink-0" />
              )}
              <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 py-2">
                <Checkbox
                  checked={state.checked}
                  disabled={state.locked}
                  onCheckedChange={() => onToggle(subject)}
                />
                <span className="min-w-0 flex-1 truncate system-sm-regular text-text-primary">
                  {node.name}
                </span>
                {state.level && <GrantedBadge level={state.level} />}
              </label>
            </div>
            {node.children.length > 0 && expanded && (
              <div className="ps-5">{renderNodes(node.children)}</div>
            )}
          </li>
        )
      })}
    </ul>
  )

  return (
    <div className="flex flex-col gap-2">
      <Input
        value={query}
        disabled={disabled}
        maxLength={64}
        placeholder={t(($) => $['staffos.portalAccess.searchOrg'], { ns: 'common' })}
        onChange={(event) => setQuery(event.target.value)}
      />
      <ListFrame busy={orgs.isFetching}>
        {orgs.isPending ? (
          <ListMessage>
            {t(($) => $['staffos.portalAccess.directoryLoading'], { ns: 'common' })}
          </ListMessage>
        ) : orgs.isError ? (
          <div
            role="alert"
            className="flex items-center gap-3 p-3 system-sm-regular text-text-destructive"
          >
            {t(($) => $['staffos.portalAccess.directoryFailed'], { ns: 'common' })}
            <Button size="small" onClick={() => void orgs.refetch()}>
              {t(($) => $['operation.retry'], { ns: 'common' })}
            </Button>
          </div>
        ) : visible.length === 0 ? (
          <ListMessage>{t(($) => $['staffos.portalAccess.noMatch'], { ns: 'common' })}</ListMessage>
        ) : (
          renderNodes(visible)
        )}
      </ListFrame>
    </div>
  )
}
