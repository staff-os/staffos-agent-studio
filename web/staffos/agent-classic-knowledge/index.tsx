'use client'

/**
 * [staffos] The "Knowledge Retrieval" section of the Agent v2 configure panel: binds the
 * workspace's own (Classic) Knowledge Bases to an Agent.
 *
 * Upstream hid this section in #40679 and then, in #44165, replaced it with an "Agent Knowledge
 * Base" section that only offers KnowledgeFS spaces -- a separate service most deployments do
 * not run, so the section shows "unavailable" and its add button stays disabled. The runtime
 * still executes Classic bindings (`knowledge.sets` → the Agent backend's knowledge-base layer,
 * reported as `supported_by_legacy_retrieval`), and the composer still round-trips them, so the
 * only thing missing was a way to create and edit them. This is that, mounted next to
 * upstream's section and only in enterprise mode.
 *
 * Both sections edit the same `knowledgeRetrievals` list: Classic bindings are the items
 * without a `controlSpaceId`. This one only ever touches those; upstream's KnowledgeFS picker
 * passes the items it does not own through unchanged, and `kfsSectionRows` keeps it from also
 * listing them (its edit button would open the KnowledgeFS picker on a Classic binding).
 */

import type { TFunction } from 'i18next'
import type { AgentKnowledgeRetrievalItem } from '@/features/agent-v2/agent-composer/form-state'
import { useAtomValue, useSetAtom } from 'jotai'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'
import {
  agentComposerKnowledgeRetrievalsAtom,
  removeKnowledgeRetrievalAtom,
} from '@/features/agent-v2/agent-composer/store-modules/knowledge'
import { ConfigureSectionAddButton } from '@/features/agent-v2/agent-editor/configuration/common/add-button'
import { ConfigureSectionConfigurableItem } from '@/features/agent-v2/agent-editor/configuration/common/configurable-item'
import { ConfigureSectionEmpty } from '@/features/agent-v2/agent-editor/configuration/common/empty'
import { ConfigureSection } from '@/features/agent-v2/agent-editor/configuration/common/section'
import { AgentConfigureTipContent } from '@/features/agent-v2/agent-editor/configuration/common/tip-content'
import { useAgentOrchestrateReadOnly } from '@/features/agent-v2/agent-editor/configuration/read-only-context'
import { StaffOSClassicKnowledgeDialog } from './dialog'
import { isClassicKnowledgeBinding } from './rows'

function ClassicKnowledgeIcon() {
  return (
    <span className="flex size-5 shrink-0 items-center justify-center rounded-md border-[0.5px] border-divider-subtle bg-util-colors-green-green-500 p-0.75 text-text-primary-on-surface shadow-xs shadow-shadow-shadow-3">
      <span aria-hidden className="i-ri-book-open-line size-3.5" />
    </span>
  )
}

const getBindingName = (item: AgentKnowledgeRetrievalItem, t: TFunction<['agentV2']>) => {
  const nameKey = item.nameKey
  return item.name ?? (nameKey ? t(($) => $[nameKey]) : item.id)
}

function ClassicKnowledgeSection() {
  const { t } = useTranslation(['agentV2'])
  const retrievals = useAtomValue(agentComposerKnowledgeRetrievalsAtom)
  const setRetrievals = useSetAtom(agentComposerKnowledgeRetrievalsAtom)
  const removeRetrieval = useSetAtom(removeKnowledgeRetrievalAtom)
  const readOnly = useAgentOrchestrateReadOnly()
  const [isAddDialogOpen, setIsAddDialogOpen] = useState(false)
  const [addDialogName, setAddDialogName] = useState<string>()
  const [editingId, setEditingId] = useState<string | null>(null)
  const listId = useId()

  const bindings = retrievals.filter(isClassicKnowledgeBinding)
  // Looked up by id on every render so the dialog always edits the stored binding.
  const editing = editingId ? bindings.find((item) => item.id === editingId) : undefined

  const getDefaultName = (index: number) => {
    if (index === 1) return t(($) => $['agentDetail.configure.knowledgeRetrieval.retrievalOne'])
    if (index === 2) return t(($) => $['agentDetail.configure.knowledgeRetrieval.retrievalTwo'])
    return `${t(($) => $['agentDetail.configure.knowledgeRetrieval.label'])} ${index}`
  }
  const openAddDialog = () => {
    if (readOnly) return
    setAddDialogName(getDefaultName(bindings.length + 1))
    setIsAddDialogOpen(true)
  }
  // The dialog creates the binding as soon as its first Knowledge Base is picked, then keeps
  // editing that binding in place.
  const createBinding = (item: AgentKnowledgeRetrievalItem) => {
    setRetrievals((current) => [...current, item])
    setEditingId(item.id)
    setIsAddDialogOpen(false)
  }
  const updateBinding = (item: AgentKnowledgeRetrievalItem) => {
    setRetrievals((current) =>
      current.map((existing) => (existing.id === item.id ? item : existing)),
    )
  }

  return (
    <>
      <ConfigureSection
        label={t(($) => $['agentDetail.configure.knowledgeRetrieval.label'])}
        labelId={`${listId}-label`}
        panelId={listId}
        tip={<AgentConfigureTipContent type="knowledge" />}
        panelContentClassName="flex flex-col gap-1"
        actions={
          <ConfigureSectionAddButton
            ariaLabel={t(($) => $['agentDetail.configure.knowledgeRetrieval.add'])}
            onClick={openAddDialog}
            disabled={readOnly}
          />
        }
      >
        {bindings.length === 0 ? (
          <ConfigureSectionEmpty
            title={t(($) => $['agentDetail.configure.knowledgeRetrieval.empty.title'])}
            description={t(($) => $['agentDetail.configure.knowledgeRetrieval.empty.description'])}
          />
        ) : (
          bindings.map((item) => {
            const name = getBindingName(item, t)
            return (
              <ConfigureSectionConfigurableItem
                key={item.id}
                icon={<ClassicKnowledgeIcon />}
                label={name}
                editAriaLabel={t(($) => $['agentDetail.configure.knowledgeRetrieval.edit'], {
                  name,
                })}
                removeAriaLabel={t(($) => $['agentDetail.configure.knowledgeRetrieval.remove'], {
                  name,
                })}
                onEdit={() => {
                  if (!readOnly) setEditingId(item.id)
                }}
                onRemove={() => removeRetrieval(item.id)}
              />
            )
          })
        )}
      </ConfigureSection>
      {/* Its form state is seeded once per opening: the content unmounts on close, and stays
          mounted across create → edit so the half-filled form is not reset. */}
      <StaffOSClassicKnowledgeDialog
        item={editing}
        initialName={editing ? getBindingName(editing, t) : addDialogName}
        onItemCreate={createBinding}
        onItemChange={updateBinding}
        open={isAddDialogOpen || !!editing}
        onOpenChange={(open) => {
          if (open) return
          setIsAddDialogOpen(false)
          setEditingId(null)
        }}
      />
    </>
  )
}

/** Renders nothing outside enterprise mode, so upstream builds keep upstream's panel. */
export function StaffOSClassicKnowledgeRetrieval() {
  if (!enterpriseModeEnabled()) return null
  return <ClassicKnowledgeSection />
}
