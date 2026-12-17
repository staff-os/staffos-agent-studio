import type { ManagedSession, ManagedSessionEvent } from '../managed/api'
import type { StreamOptions } from '../managed/sse'
import { renderHook, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { replayEvents } from '../managed/api'
import ManagedSessionsPage from '../managed/sessions'
import { useSessionEventFeed } from '../managed/sessions/use-event-feed'
import { createSseParser, SessionStreamRefused } from '../managed/sse'

/**
 * [staffos] The session list, and the two pieces of the event feed that fail silently.
 *
 * The parser is tested against split chunks because that is the failure mode that only shows up
 * under load: a frame cut in half by a chunk boundary is dropped by anything that parses each
 * chunk on its own, and the reader sees a ledger with a hole in it rather than an error.
 *
 * The feed is tested for where it resumes, because resuming from the wrong cursor is equally
 * quiet -- too far forward and events vanish, too far back and they appear twice, and both look
 * like backend bugs from the console.
 */

const get = vi.hoisted(() => vi.fn())
const streamSessionEvents = vi.hoisted(() => vi.fn())

vi.mock('@/service/base', () => ({ get, post: vi.fn(), del: vi.fn() }))

vi.mock('@/next/navigation', () => ({ usePathname: () => '/managed-agents/sessions' }))

vi.mock('../managed/sse', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../managed/sse')>()),
  streamSessionEvents,
}))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.mainNav.managedAgents': 'Managed Agents',
    'staffos.managed.tabs.tokens': 'Tokens',
    'staffos.managed.tabs.webhooks': 'Webhooks',
    'staffos.managed.tabs.environments': 'Environments',
    'staffos.managed.tabs.triggers': 'Triggers',
    'staffos.managed.tabs.sessions': 'Sessions',
    'staffos.managed.sessions.title': 'Sessions',
    'staffos.managed.sessions.subtitle': 'Every turn a managed agent has run lands here',
    'staffos.managed.sessions.showArchived': 'Show archived',
    'staffos.managed.sessions.empty': 'No sessions yet',
    'staffos.managed.sessions.emptyHint': 'Sessions are created by an integration',
    'staffos.managed.sessions.noneMatching': 'No sessions in this state',
    'staffos.managed.sessions.noneMatchingHint': 'Try another state',
    'staffos.managed.sessions.failed': 'The session list did not load',
    'staffos.managed.sessions.failedHint': 'Refresh and try again',
    'staffos.managed.tokens.disabled': 'Managed Agents is not enabled',
    'staffos.managed.tokens.disabledHint': 'Ask an administrator',
    'staffos.managed.sessions.status.all': 'All',
    'staffos.managed.sessions.status.idle': 'Idle',
    'staffos.managed.sessions.status.running': 'Running',
    'staffos.managed.sessions.status.rescheduling': 'Rescheduling',
    'staffos.managed.sessions.status.terminated': 'Terminated',
    'staffos.managed.sessions.column.title': 'Session',
    'staffos.managed.sessions.column.agent': 'Agent',
    'staffos.managed.sessions.column.status': 'Status',
    'staffos.managed.sessions.column.events': 'Events',
    'staffos.managed.sessions.column.updated': 'Last activity',
    'staffos.managed.sessions.untitled': 'Untitled session',
    'staffos.managed.sessions.archivedBadge': 'Archived',
    'staffos.managed.sessions.view': 'View events',
    'staffos.managed.sessions.cancel': 'Interrupt',
    'staffos.managed.sessions.archive': 'Archive',
    'staffos.managed.sessions.feed.replaying': 'Replaying history',
    'staffos.managed.sessions.feed.live': 'Live',
    'staffos.managed.sessions.feed.ended': 'Ended',
    'staffos.managed.sessions.feed.failed': 'Disconnected',
    'staffos.managed.sessions.feed.failedHint': 'The event stream dropped',
    'staffos.managed.sessions.feed.noEvents': 'This session has no events yet',
    'operation.close': 'Close',
    loading: 'Loading',
  }),
)

const session = (overrides: Partial<ManagedSession> = {}): ManagedSession => ({
  id: 'ses-1',
  object: 'session',
  agent: { id: 'agent-1', version_id: null, version_kind: null },
  environment_id: null,
  status: 'idle',
  stop_reason: null,
  title: 'Nightly alert triage',
  metadata: {},
  budget: null,
  usage: {},
  event_seq: 12,
  archived_at: null,
  created_at: '2026-09-01T00:00:00+00:00',
  updated_at: '2026-09-16T01:00:00+00:00',
  ...overrides,
})

const event = (seq: number, type = 'message'): ManagedSessionEvent => ({
  id: `evt-${seq}`,
  seq,
  type,
  created_at: '2026-09-16T01:00:00+00:00',
})

const answerWith = (rows: ManagedSession[]) =>
  get.mockImplementation(() => Promise.resolve({ data: rows }))

/** Serves history in the pages a real server would, i.e. keyed on the `after` in the URL. */
const serveHistory = (all: ManagedSessionEvent[], pageSize = 100) =>
  get.mockImplementation((url: string) => {
    const after = Number(new URL(url, 'https://console.invalid').searchParams.get('after') ?? 0)

    return Promise.resolve({ data: all.filter((row) => row.seq > after).slice(0, pageSize) })
  })

describe('the SSE frame parser', () => {
  it('keeps a frame that arrives in two chunks', () => {
    const parser = createSseParser()

    // The split lands mid-JSON, which is where TCP happily puts it.
    expect(parser.push('data: {"seq": 1, "ty')).toEqual([])
    expect(parser.push('pe": "message"}\n\n')).toEqual([
      { id: undefined, event: undefined, data: '{"seq": 1, "type": "message"}' },
    ])
  })

  it('keeps a frame whose blank-line separator itself is split', () => {
    const parser = createSseParser()

    expect(parser.push('data: one\n')).toEqual([])
    expect(parser.push('\ndata: two\n\n')).toEqual([
      { id: undefined, event: undefined, data: 'one' },
      { id: undefined, event: undefined, data: 'two' },
    ])
  })

  it('reads several frames out of one chunk and holds the partial tail', () => {
    const parser = createSseParser()

    const frames = parser.push('data: a\n\ndata: b\n\ndata: c')

    expect(frames.map((frame) => frame.data)).toEqual(['a', 'b'])
    // Held rather than emitted: `c` has no separator yet, so it is not a whole frame.
    expect(parser.pending()).toBe('data: c')
  })

  it('ignores keep-alive comments instead of reading them as data', () => {
    const parser = createSseParser()

    expect(parser.push(': keep-alive\n\ndata: real\n\n')).toEqual([
      { id: undefined, event: undefined, data: 'real' },
    ])
  })

  it('joins several data lines and carries the id', () => {
    const parser = createSseParser()

    const [frame] = parser.push('id: 7\nevent: message\ndata: first\ndata: second\n\n')

    expect(frame).toEqual({ id: '7', event: 'message', data: 'first\nsecond' })
  })

  it('strips exactly one space after the colon', () => {
    const parser = createSseParser()

    // Two spaces means the payload starts with one; eating both would corrupt it.
    expect(parser.push('data:  padded\n\n')[0]?.data).toBe(' padded')
  })

  it('handles CRLF line endings', () => {
    const parser = createSseParser()

    expect(parser.push('data: crlf\r\n\r\n')[0]?.data).toBe('crlf')
  })
})

describe('replaying a session history', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('asks for the next page from the last seq it kept, not from an offset', async () => {
    serveHistory([event(1), event(2), event(3), event(4), event(5)], 2)

    const events = await replayEvents('ses-1', 0, 2)

    expect(events.map((row) => row.seq)).toEqual([1, 2, 3, 4, 5])
    expect(get.mock.calls.map((call) => call[0] as string)).toEqual([
      '/staffos/managed/sessions/ses-1/events?after=0&limit=2',
      '/staffos/managed/sessions/ses-1/events?after=2&limit=2',
      '/staffos/managed/sessions/ses-1/events?after=4&limit=2',
    ])
  })

  it('stops on a short page rather than asking once more', async () => {
    serveHistory([event(1), event(2)], 100)

    await replayEvents('ses-1')

    expect(get).toHaveBeenCalledTimes(1)
  })
})

describe('the session event feed', () => {
  beforeEach(() => {
    get.mockReset()
    streamSessionEvents.mockReset()
  })

  it('replays a finished session and does not open a stream on it', async () => {
    serveHistory([event(1), event(2)])

    const { result } = renderHook(() => useSessionEventFeed('ses-1', false))

    await waitFor(() => expect(result.current.phase).toBe('ended'))
    expect(result.current.events.map((row) => row.seq)).toEqual([1, 2])
    // A terminated session has nothing to say; connecting only to be told so is a round trip
    // spent to learn what the list already showed.
    expect(streamSessionEvents).not.toHaveBeenCalled()
  })

  it('resumes from the last event it kept, not from the one the stream last sent', async () => {
    serveHistory([event(1), event(2), event(3)])

    streamSessionEvents
      .mockImplementationOnce(async (_id: string, { onEvent }: StreamOptions) => {
        onEvent(event(4))
        // Dropped after 4 was delivered but while 5 was in flight: the case the cursor exists for.
        throw new Error('network')
      })
      .mockImplementationOnce(async (_id: string, { onEvent }: StreamOptions) => {
        onEvent(event(5))
      })

    const { result } = renderHook(() => useSessionEventFeed('ses-1', true))

    await waitFor(() => expect(result.current.phase).toBe('ended'), { timeout: 3000 })
    expect(streamSessionEvents.mock.calls[0]?.[1].after).toBe(3)
    expect(streamSessionEvents.mock.calls[1]?.[1].after).toBe(4)
    expect(result.current.events.map((row) => row.seq)).toEqual([1, 2, 3, 4, 5])
  })

  it('does not retry a status the server chose', async () => {
    serveHistory([event(1)])
    streamSessionEvents.mockRejectedValue(new SessionStreamRefused(404))

    const { result } = renderHook(() => useSessionEventFeed('ses-1', true))

    await waitFor(() => expect(result.current.phase).toBe('failed'))
    // Five reconnects would not turn a 404 into a stream; they would only delay saying so.
    expect(streamSessionEvents).toHaveBeenCalledTimes(1)
    expect(result.current.events.map((row) => row.seq)).toEqual([1])
  })

  it('keeps what it received when the replay itself fails', async () => {
    get.mockRejectedValue({ status: 500 })

    const { result } = renderHook(() => useSessionEventFeed('ses-1', true))

    await waitFor(() => expect(result.current.phase).toBe('failed'))
    expect(streamSessionEvents).not.toHaveBeenCalled()
  })
})

describe('the managed session page', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('explains a 404 as the feature being off, not as a failure', async () => {
    get.mockRejectedValue({ status: 404 })

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('Managed Agents is not enabled')).toBeInTheDocument()
    expect(screen.queryByText('The session list did not load')).toBeNull()
  })

  it('reports any other failure as a failure', async () => {
    get.mockRejectedValue({ status: 500 })

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('The session list did not load')).toBeInTheDocument()
  })

  it('offers interrupt while a turn is running and archive only once it is not', async () => {
    answerWith([session({ id: 'ses-1', status: 'running', title: 'Running one' })])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('Running one')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Interrupt' })).toBeInTheDocument()
    // Archiving a session mid-turn would mark a row retired while it is still writing events.
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
  })

  it('offers archive on a finished session and nothing to interrupt', async () => {
    answerWith([session({ status: 'terminated', title: 'Finished one' })])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByRole('button', { name: 'Archive' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Interrupt' })).toBeNull()
  })

  it('says why a session stopped next to the status that says it did', async () => {
    answerWith([session({ status: 'terminated', stop_reason: 'budget_exhausted' })])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('budget_exhausted')).toBeInTheDocument()
  })

  it('names an untitled session rather than leaving the row blank', async () => {
    answerWith([session({ title: null })])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('Untitled session')).toBeInTheDocument()
  })

  it('marks an archived session as archived', async () => {
    answerWith([session({ archived_at: '2026-09-16T02:00:00+00:00' })])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('Archived')).toBeInTheDocument()
    // Already archived, so there is nothing left to archive.
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
  })

  it('reaches every page in the section from its tab strip', async () => {
    answerWith([session()])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    // The tabs are the section's only internal navigation, so a page missing from them is a page
    // nobody can get to -- the main nav points at the first tab and nothing else.
    const tabs = ['Tokens', 'Webhooks', 'Environments', 'Triggers', 'Sessions']
    for (const tab of tabs)
      expect(await screen.findByRole('link', { name: tab })).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute(
      'href',
      '/managed-agents/sessions',
    )
  })

  it('opens the ledger from the row and shows the events it replayed', async () => {
    const user = userEvent.setup()
    get.mockImplementation((url: string) =>
      url.includes('/events')
        ? Promise.resolve({ data: [event(1, 'session.status_running'), event(2, 'message')] })
        : Promise.resolve({ data: [session({ status: 'terminated' })] }),
    )

    renderWithConsoleQuery(<ManagedSessionsPage />)

    await user.click(await screen.findByRole('button', { name: 'View events' }))

    // The whole point of the drawer: the ledger, by cursor, in the order it was written.
    expect(await screen.findByText('session.status_running')).toBeInTheDocument()
    expect(screen.getByText('#1')).toBeInTheDocument()
    expect(screen.getByText('#2')).toBeInTheDocument()
    // Finished session, so the feed replays and stops rather than opening a stream.
    expect(await screen.findByText('Ended')).toBeInTheDocument()
    expect(streamSessionEvents).not.toHaveBeenCalled()
  })

  it('says so rather than showing an empty ledger when a session has no events', async () => {
    const user = userEvent.setup()
    get.mockImplementation((url: string) =>
      url.includes('/events')
        ? Promise.resolve({ data: [] })
        : Promise.resolve({ data: [session({ status: 'terminated' })] }),
    )

    renderWithConsoleQuery(<ManagedSessionsPage />)

    await user.click(await screen.findByRole('button', { name: 'View events' }))

    expect(await screen.findByText('This session has no events yet')).toBeInTheDocument()
  })

  it('has no way to start a session from here', async () => {
    answerWith([session()])

    renderWithConsoleQuery(<ManagedSessionsPage />)

    expect(await screen.findByText('Nightly alert triage')).toBeInTheDocument()
    // A session started by hand from an admin console would belong to no integration and no
    // trigger; it is created by the thing that needs it or not at all.
    expect(screen.queryByRole('button', { name: /New session/i })).toBeNull()
  })
})
