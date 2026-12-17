import type { QueryClient } from '@tanstack/react-query'
import type { HomeTodoItem } from '../home/api'
import { screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { consoleQuery } from '@/service/console'
import { createConsoleQueryClient, renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { homeItemHref } from '../home/api'
import { enterpriseHomeEnabled } from '../home/flag'
import { HomeRecentAgents } from '../home/recent-agents'
import { HomeRecentlyUsed } from '../home/recently-used'
import { HomeTodos } from '../home/todos'

/** The roster block is behind the same deployment switch as the navigation entry. */
const agentV2Enabled = vi.hoisted(() => ({ current: true }))

vi.mock('@/features/agent-v2/feature-flag', () => ({
  isAgentV2Enabled: () => agentV2Enabled.current,
}))

/**
 * The overlay keys these components use are merged in at runtime by `applyI18nOverlay`, so a test
 * rendering against the real i18next would only ever see raw keys. Declaring the handful under
 * test here is also what lets the assertions read as sentences rather than as key names.
 */
vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.home.todos.title': 'For me to handle',
    'staffos.home.todos.total': '{{total}} items',
    'staffos.home.todos.empty': 'Nothing waiting on you',
    'staffos.home.todos.failed': 'Could not load your todos',
    'staffos.home.todos.humanInputPending': '{{app}} has {{total}} step(s) waiting on you',
    'staffos.home.todos.commentMention': '{{actor}} mentioned you in {{app}}: {{detail}}',
    'staffos.home.todos.commentMentionPlain': '{{actor}} mentioned you in {{app}}',
    'staffos.home.todos.annotationPending': '{{app}} has {{total}} answer(s) to annotate',
    'staffos.home.todos.documentError': '{{dataset}} failed to index {{total}} document(s)',
    'staffos.home.todos.action.fill': 'Fill in',
    'staffos.home.todos.action.view': 'View',
    'staffos.home.todos.action.annotate': 'Annotate',
    'staffos.home.todos.action.handle': 'Handle',
    'staffos.home.recentlyUsed.title': 'Recently used',
    'staffos.home.recentlyUsed.subtitle': 'What you have been talking to',
    'staffos.home.recentlyUsed.all': 'All agents',
    'staffos.home.recentlyUsed.pinned': 'Pinned',
    'staffos.home.recentAgents.title': 'Recent agents',
    'staffos.home.recentAgents.subtitle': 'What you created or edited recently',
    'staffos.home.recentAgents.all': 'Agent roster',
    'staffos.home.recentAgents.editedAt': 'Edited {{time}}',
    'staffos.home.unknownActor': 'A teammate',
  }),
)

const todo = (overrides: Partial<HomeTodoItem> = {}): HomeTodoItem => ({
  kind: 'human_input_pending',
  key: 'human_input_pending:app-1',
  subject_kind: 'app',
  subject_id: 'app-1',
  subject_name: 'Shift report',
  count: 2,
  actor_name: null,
  detail: null,
  happened_at: null,
  ...overrides,
})

const renderTodos = (items: HomeTodoItem[], state: { isError?: boolean } = {}) =>
  renderWithConsoleQuery(
    <HomeTodos items={items} isError={state.isError ?? false} isPending={false} />,
  )

const installedApp = (id: string, name: string, isPinned = false) => ({
  id,
  is_pinned: isPinned,
  uninstallable: true,
  last_used_at: 1_756_000_000,
  // Unused here, but the query key is typed by the generated contract rather than by the
  // normalised row `useGetInstalledApps` actually stores under it.
  app_owner_tenant_id: 'tenant-1',
  editable: true,
  app: {
    id: `${id}-app`,
    name,
    mode: 'chat' as const,
    icon_type: 'emoji' as const,
    icon: '🤖',
    icon_background: '#FFEAD5',
    icon_url: '',
    description: '',
    use_icon_as_answer_icon: false,
  },
})

const seedInstalledApps = (queryClient: QueryClient, apps: ReturnType<typeof installedApp>[]) => {
  // Same input the block asks with -- 1.17.1 made this endpoint cursor-paginated, so the
  // limit is part of the key and a bare `{}` seeds an entry nothing reads.
  queryClient.setQueryData(
    consoleQuery.installedApps.get.queryKey({ input: { query: { limit: 4 } } }),
    { installed_apps: apps, has_more: false, next_cursor: null },
  )
}

const recentAgentsQueryKey = consoleQuery.agent.get.queryKey({
  // Same shape the block asks with; the key is derived from it.
  input: { query: { page: 1, limit: 4, sort_by: 'last_modified' } },
})

const rosterAgent = (id: string, name: string, overrides: Record<string, unknown> = {}) => ({
  id,
  name,
  mode: 'agent' as const,
  icon_type: 'emoji' as const,
  icon: '🤖',
  icon_background: '#FFEAD5',
  icon_url: null,
  author_name: 'Li Min',
  updated_at: 1_756_000_000,
  role: 'Reviewer',
  active_config_is_published: true,
  hidden_app_backed: false,
  is_starred: false,
  published_reference_count: 0,
  permission_keys: [],
  ...overrides,
})

const seedRecentAgents = (queryClient: QueryClient, agents: ReturnType<typeof rosterAgent>[]) => {
  queryClient.setQueryData(recentAgentsQueryKey, {
    data: agents,
    page: 1,
    limit: 4,
    total: agents.length,
    has_more: false,
    // 1.17.1 added this to the roster response; the block under test never reads it.
    publication_counts: { drafts: 0, published: 0 },
  })
}

describe('homeItemHref', () => {
  it('sends a knowledge-base item to the document list, where the failure is visible', () => {
    expect(
      homeItemHref(todo({ kind: 'document_error', subject_kind: 'dataset', subject_id: 'ds-1' })),
    ).toBe('/datasets/ds-1/documents')
  })

  it('sends each app todo to the page that actually holds the work', () => {
    expect(homeItemHref(todo({ kind: 'human_input_pending' }))).toBe('/app/app-1/logs')
    expect(homeItemHref(todo({ kind: 'comment_mention' }))).toBe('/app/app-1/workflow')
    expect(homeItemHref(todo({ kind: 'annotation_pending' }))).toBe('/app/app-1/annotations')
  })

  it('sends an agent to the composer rather than to the app editor behind it', () => {
    // Creating an Agent writes an Agent App too, and `/app/<id>` would open that app's editor --
    // a page the roster never links to. `subject_id` is the Agent id, not the App id.
    expect(
      homeItemHref({
        ...todo(),
        kind: 'agent_created',
        subject_kind: 'agent',
        subject_id: 'agent-1',
      }),
    ).toBe('/agents/agent-1/configure')
  })

  it('falls back to the app overview for a kind it has no specific page for', () => {
    // Activity items share this helper, and none of their kinds names a sub-page.
    expect(homeItemHref({ ...todo(), kind: 'app_published' })).toBe('/app/app-1/overview')
  })
})

describe('HomeTodos', () => {
  it('phrases each kind in its own words and links it to its own page', () => {
    renderTodos([
      todo({ key: 'a', kind: 'human_input_pending', count: 2 }),
      todo({
        key: 'b',
        kind: 'comment_mention',
        subject_id: 'app-2',
        subject_name: 'Log parser',
        actor_name: 'Li Min',
        detail: 'is this field right?',
      }),
      todo({
        key: 'c',
        kind: 'document_error',
        subject_kind: 'dataset',
        subject_id: 'ds-1',
        subject_name: 'Case library',
        count: 3,
      }),
    ])

    expect(screen.getByText('Shift report has 2 step(s) waiting on you')).toBeInTheDocument()
    expect(
      screen.getByText('Li Min mentioned you in Log parser: is this field right?'),
    ).toBeInTheDocument()
    expect(screen.getByText('Case library failed to index 3 document(s)')).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Fill in' })).toHaveAttribute('href', '/app/app-1/logs')
    expect(screen.getByRole('link', { name: 'View' })).toHaveAttribute(
      'href',
      '/app/app-2/workflow',
    )
    expect(screen.getByRole('link', { name: 'Handle' })).toHaveAttribute(
      'href',
      '/datasets/ds-1/documents',
    )
  })

  it('drops the comment excerpt rather than trailing an empty quote', () => {
    renderTodos([todo({ kind: 'comment_mention', actor_name: 'Li Min', detail: null })])

    expect(screen.getByText('Li Min mentioned you in Shift report')).toBeInTheDocument()
  })

  it('names an unknown actor rather than rendering "null mentioned you"', () => {
    renderTodos([todo({ kind: 'comment_mention', actor_name: null })])

    expect(screen.getByText('A teammate mentioned you in Shift report')).toBeInTheDocument()
  })

  it('says the list is empty, and drops the count that would read "0 items"', () => {
    renderTodos([])

    expect(screen.getByText('Nothing waiting on you')).toBeInTheDocument()
    expect(screen.queryByText('0 items')).not.toBeInTheDocument()
  })

  it('says the endpoint is unreachable instead of claiming there is nothing to do', () => {
    // The distinction matters: the enterprise API layer being off must not read as "all clear".
    renderTodos([], { isError: true })

    expect(screen.getByText('Could not load your todos')).toBeInTheDocument()
    expect(screen.queryByText('Nothing waiting on you')).not.toBeInTheDocument()
  })
})

describe('HomeRecentlyUsed', () => {
  it('links each app to the web app, not to its studio page', () => {
    const queryClient = createConsoleQueryClient()
    seedInstalledApps(queryClient, [installedApp('installed-1', 'Threat intel Q&A')])

    renderWithConsoleQuery(<HomeRecentlyUsed />, { queryClient })

    expect(screen.getByRole('link', { name: /Threat intel Q&A/ })).toHaveAttribute(
      'href',
      '/explore/installed/installed-1',
    )
  })

  it('shows four apps at most, so the block stays a shortcut rather than a list', () => {
    const queryClient = createConsoleQueryClient()
    seedInstalledApps(
      queryClient,
      Array.from({ length: 6 }, (_, index) => installedApp(`installed-${index}`, `App ${index}`)),
    )

    renderWithConsoleQuery(<HomeRecentlyUsed />, { queryClient })

    // The "All agents" link is the fifth; the cards are the rest.
    expect(screen.getAllByRole('link')).toHaveLength(5)
  })

  it('renders nothing when the workspace has installed no apps', () => {
    const queryClient = createConsoleQueryClient()
    seedInstalledApps(queryClient, [])

    const { container } = renderWithConsoleQuery(<HomeRecentlyUsed />, { queryClient })

    expect(container).toBeEmptyDOMElement()
  })
})

describe('HomeRecentAgents', () => {
  afterEach(() => {
    agentV2Enabled.current = true
  })

  it('links each agent to the composer, keyed by agent id rather than app id', () => {
    const queryClient = createConsoleQueryClient()
    seedRecentAgents(queryClient, [rosterAgent('agent-1', 'Alert triage')])

    renderWithConsoleQuery(<HomeRecentAgents />, { queryClient })

    expect(screen.getByRole('link', { name: /Alert triage/ })).toHaveAttribute(
      'href',
      '/agents/agent-1/configure',
    )
  })

  it('renders nothing when the deployment has Agent V2 switched off', () => {
    agentV2Enabled.current = false
    const queryClient = createConsoleQueryClient()
    seedRecentAgents(queryClient, [rosterAgent('agent-1', 'Alert triage')])

    const { container } = renderWithConsoleQuery(<HomeRecentAgents />, { queryClient })

    expect(container).toBeEmptyDOMElement()
  })

  it('renders nothing when the roster is still empty', () => {
    const queryClient = createConsoleQueryClient()
    seedRecentAgents(queryClient, [])

    const { container } = renderWithConsoleQuery(<HomeRecentAgents />, { queryClient })

    expect(container).toBeEmptyDOMElement()
  })
})

describe('enterpriseHomeEnabled', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseHome
    delete document.documentElement.dataset.enterpriseMode
  })

  it("leaves `/` on upstream's template gallery when nothing is configured", () => {
    expect(enterpriseHomeEnabled()).toBe(false)
  })

  it('serves the overview from the one enterprise switch', () => {
    document.documentElement.dataset.enterpriseMode = 'true'

    expect(enterpriseHomeEnabled()).toBe(true)
  })
})
