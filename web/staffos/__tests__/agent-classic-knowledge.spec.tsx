import type { AgentKnowledgeRetrievalItem } from '@/features/agent-v2/agent-composer/form-state'
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useAtomValue } from 'jotai'
import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { formStateToAgentSoulConfig } from '@/features/agent-v2/agent-composer/conversions'
import { defaultAgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import { AgentComposerProvider } from '@/features/agent-v2/agent-composer/provider'
import { agentComposerDraftAtom } from '@/features/agent-v2/agent-composer/store'
import { AgentKnowledgeRetrieval } from '@/features/agent-v2/agent-editor/configuration/knowledge'
import { AgentOrchestrateReadOnlyContext } from '@/features/agent-v2/agent-editor/configuration/read-only-context'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { StaffOSClassicKnowledgeRetrieval } from '../agent-classic-knowledge'
import { kfsSectionRows } from '../agent-classic-knowledge/rows'

/**
 * [staffos] Classic Knowledge Base bindings for Agent v2: upstream only offers KnowledgeFS
 * spaces, so enterprise mode adds back a section for the workspace's own Knowledge Bases.
 */

// The editor's own dependencies, stubbed as upstream's spec for it did before #44165 removed it.
vi.mock('@/context/workspace-state', async () => {
  const { createWorkspaceStateModuleMock } = await import('@/test/console/state-fixture')
  return createWorkspaceStateModuleMock(() => ({ currentWorkspace: { id: 'workspace-1' } }))
})

vi.mock('@/context/permission-state', async () => {
  const { createPermissionStateModuleMock } = await import('@/test/console/state-fixture')
  return createPermissionStateModuleMock(() => ({ workspacePermissionKeys: [] }))
})

vi.mock('@/app/components/header/account-setting/model-provider-page/hooks', () => ({
  useModelListAndDefaultModelAndCurrentProviderAndModel: vi.fn(() => ({
    modelList: [{ provider: 'rerank-provider', models: [{ model: 'rerank-model' }] }],
    defaultModel: { provider: { provider: 'rerank-provider' }, model: 'rerank-model' },
  })),
  useCurrentProviderAndModel: vi.fn(() => ({
    currentProvider: { provider: 'rerank-provider' },
    currentModel: { model: 'rerank-model' },
  })),
}))

vi.mock('@/app/components/workflow/nodes/knowledge-retrieval/components/add-dataset', () => ({
  default: function MockAddKnowledge({ onChange }: { onChange: (datasets: unknown[]) => void }) {
    return (
      <button
        type="button"
        onClick={() =>
          onChange([
            {
              id: 'dataset-2',
              name: 'Release Docs',
              indexing_technique: 'high_quality',
              provider: 'internal',
              embedding_model_provider: 'openai',
              embedding_model: 'text-embedding-3',
              retrieval_model_dict: { search_method: 'semantic' },
              is_multimodal: false,
            },
          ])
        }
      >
        Add mock knowledge
      </button>
    )
  },
}))

const classic: AgentKnowledgeRetrievalItem = {
  id: 'manual-set',
  name: 'Manual',
  queryMode: 'agent',
  datasetRefs: [{ id: 'dataset-1', name: 'Product manual' }],
}
const space: AgentKnowledgeRetrievalItem = {
  id: 'docs',
  controlSpaceId: '00000000-0000-4000-8000-000000000001',
  name: 'Engineering space',
}

function Snapshot() {
  const draft = useAtomValue(agentComposerDraftAtom)
  return (
    <output aria-label="snapshot">
      {JSON.stringify(formStateToAgentSoulConfig({ formState: draft }).knowledge)}
    </output>
  )
}
const snapshot = () => JSON.parse(screen.getByLabelText('snapshot').textContent ?? '{}')

const setup = (
  bindings: AgentKnowledgeRetrievalItem[] = [classic, space],
  { readOnly = false } = {},
) =>
  renderWithConsoleQuery(
    <AgentComposerProvider
      initialDraft={{ ...defaultAgentSoulConfigFormState, knowledgeRetrievals: bindings }}
    >
      <AgentOrchestrateReadOnlyContext value={readOnly}>
        <StaffOSClassicKnowledgeRetrieval />
        <AgentKnowledgeRetrieval />
      </AgentOrchestrateReadOnlyContext>
      <Snapshot />
    </AgentComposerProvider>,
    // The deployment runs no KnowledgeFS -- the case this section exists for.
    { knowledgeFsFeatures: { agent_enabled: false } },
  )

afterEach(() => {
  delete document.documentElement.dataset.enterpriseMode
})

describe('upstream build', () => {
  it('adds no section and leaves the KnowledgeFS section listing every binding', () => {
    setup()
    expect(screen.getByRole('button', { name: /knowledgeRetrieval\.add/ })).toBeEnabled()
    expect(screen.getByText('Manual')).toBeInTheDocument()
    expect(screen.queryByText('Engineering space')).not.toBeInTheDocument()
    expect(kfsSectionRows([classic, space])).toEqual([classic, space])
  })
})

describe('enterprise mode', () => {
  const enable = () => {
    document.documentElement.dataset.enterpriseMode = 'true'
  }

  it('lists Classic bindings in their own section, with adding available without KnowledgeFS', () => {
    enable()
    setup()
    expect(screen.getByRole('button', { name: /knowledgeRetrieval\.add/ })).toBeEnabled()
    expect(screen.getByRole('button', { name: /knowledgeFs\.select/ })).toBeDisabled()
    // Each binding appears once: the Classic one is no longer listed by the KnowledgeFS section.
    expect(screen.getAllByText('Manual')).toHaveLength(1)
    expect(screen.getAllByText('Engineering space')).toHaveLength(1)
    expect(kfsSectionRows([classic, space])).toEqual([space])
  })

  it('adds a Classic binding once a Knowledge Base is picked', async () => {
    enable()
    const user = userEvent.setup()
    setup([space])
    await user.click(screen.getByRole('button', { name: /knowledgeRetrieval\.add/ }))
    const dialog = await screen.findByRole('dialog')
    expect(snapshot().sets).toEqual([])

    await user.click(within(dialog).getByRole('button', { name: 'Add mock knowledge' }))

    expect(snapshot().sets).toEqual([
      expect.objectContaining({
        name: expect.stringMatching(/knowledgeRetrieval\.retrievalOne/),
        datasets: [expect.objectContaining({ id: 'dataset-2', name: 'Release Docs' })],
        query: expect.objectContaining({ mode: 'generated_query' }),
      }),
    ])
    expect(snapshot().spaces).toEqual([expect.objectContaining({ id: 'docs' })])
    // The dialog stays open on the new binding for the rest of its settings.
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('edits a Classic binding in the Classic editor and keeps KnowledgeFS bindings', async () => {
    enable()
    const user = userEvent.setup()
    setup()
    await user.click(screen.getByRole('button', { name: /knowledgeRetrieval\.edit.*Manual/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Product manual')).toBeInTheDocument()

    await user.click(
      within(dialog).getByRole('radio', { name: /knowledgeRetrieval\.dialog\.query\.custom/ }),
    )
    await user.type(
      within(dialog).getByRole('textbox', {
        name: /knowledgeRetrieval\.dialog\.query\.customInputLabel/,
      }),
      'refund policy',
    )

    expect(snapshot().sets).toEqual([
      expect.objectContaining({
        id: 'manual-set',
        datasets: [expect.objectContaining({ id: 'dataset-1' })],
        query: { mode: 'user_query', value: 'refund policy' },
      }),
    ])
    expect(snapshot().spaces).toEqual([expect.objectContaining({ id: 'docs' })])
  })

  it('removes only the Classic binding', async () => {
    enable()
    const user = userEvent.setup()
    setup()
    await user.click(screen.getByRole('button', { name: /knowledgeRetrieval\.remove.*Manual/ }))
    expect(snapshot().sets).toEqual([])
    expect(snapshot().spaces).toEqual([expect.objectContaining({ id: 'docs' })])
  })

  it('offers no additions while read-only', () => {
    enable()
    setup([], { readOnly: true })
    expect(screen.getByRole('button', { name: /knowledgeRetrieval\.add/ })).toBeDisabled()
  })
})
