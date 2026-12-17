/**
 * [staffos] Which of an Agent's knowledge bindings each configure section lists.
 *
 * Both sections edit one `knowledgeRetrievals` list; Classic Knowledge Base bindings are the
 * items without a `controlSpaceId`, KnowledgeFS bindings the items with one.
 */

import type { AgentKnowledgeRetrievalItem } from '@/features/agent-v2/agent-composer/form-state'
import { enterpriseModeEnabled } from '@/staffos/enterprise-flags'

export const isClassicKnowledgeBinding = (item: AgentKnowledgeRetrievalItem) => !item.controlSpaceId

/**
 * The rows upstream's "Agent Knowledge Base" section should list. Upstream lists every binding
 * there; in enterprise mode the Classic ones are listed by their own section instead.
 *
 * For rendering only: that section's picker writes the whole list back on confirm, so it must
 * still be handed every binding.
 */
export const kfsSectionRows = (retrievals: AgentKnowledgeRetrievalItem[]) =>
  enterpriseModeEnabled()
    ? retrievals.filter((item) => !isClassicKnowledgeBinding(item))
    : retrievals
