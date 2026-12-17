import type { ManagedWebhook } from '../managed/api'
import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { deliveryState } from '../managed/api'
import ManagedWebhooksPage from '../managed/webhooks'

/**
 * [staffos] What the webhook page tells you about an endpoint.
 *
 * The delivery column is the reason the page exists: a webhook that has been quietly failing
 * looks identical to a working one from the outside. So most of this is about that column
 * telling apart the four things it can mean, and about the row not offering a destructive
 * action where a reversible one is meant.
 */

const get = vi.hoisted(() => vi.fn())

vi.mock('@/service/base', () => ({ get, post: vi.fn(), del: vi.fn() }))

vi.mock('@/next/navigation', () => ({ usePathname: () => '/managed-agents/webhooks' }))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.mainNav.managedAgents': 'Managed Agents',
    'staffos.managed.tabs.tokens': 'Tokens',
    'staffos.managed.tabs.webhooks': 'Webhooks',
    'staffos.managed.webhooks.title': 'Outbound webhooks',
    'staffos.managed.webhooks.subtitle': 'Signed notifications',
    'staffos.managed.webhooks.create': 'New webhook',
    'staffos.managed.webhooks.empty': 'No webhooks yet',
    'staffos.managed.webhooks.emptyHint': 'Register a URL',
    'staffos.managed.webhooks.failed': 'The webhook list did not load',
    'staffos.managed.webhooks.failedHint': 'Reload to try again',
    'staffos.managed.tokens.disabled': 'Managed Agents is not enabled',
    'staffos.managed.tokens.disabledHint': 'Ask an administrator',
    'staffos.managed.webhooks.column.name': 'Name',
    'staffos.managed.webhooks.column.url': 'URL',
    'staffos.managed.webhooks.column.events': 'Events',
    'staffos.managed.webhooks.column.delivery': 'Last delivery',
    'staffos.managed.webhooks.allEvents': 'All events',
    'staffos.managed.webhooks.eventCount': '{{total}} event types',
    'staffos.managed.webhooks.delivery.never': 'Not delivered yet',
    'staffos.managed.webhooks.delivery.ok': 'OK · {{time}}',
    'staffos.managed.webhooks.delivery.failed': 'Failed ({{status}}) · {{time}}',
    'staffos.managed.webhooks.delivery.failedNoStatus': 'Failed · {{time}}',
    'staffos.managed.webhooks.delivery.disabled': 'Disabled',
    'staffos.managed.webhooks.edit': 'Edit',
    'staffos.managed.webhooks.delete': 'Delete',
    'staffos.managed.webhooks.enabledLabel': 'Enabled',
  }),
)

const webhook = (overrides: Partial<ManagedWebhook> = {}): ManagedWebhook => ({
  id: 'wh-1',
  object: 'webhook',
  name: 'Ticketing system',
  url: 'https://example.test/hooks/staffos',
  event_types: [],
  enabled: true,
  last_delivered_at: null,
  last_status: null,
  last_error: null,
  created_at: '2026-09-01T00:00:00+00:00',
  updated_at: '2026-09-01T00:00:00+00:00',
  ...overrides,
})

const renderPage = () => renderWithConsoleQuery(<ManagedWebhooksPage />)

describe('the managed webhook page', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('explains a 404 as the feature being off, not as a failure', async () => {
    get.mockRejectedValue({ status: 404 })

    renderPage()

    expect(await screen.findByText('Managed Agents is not enabled')).toBeInTheDocument()
    expect(screen.queryByText('The webhook list did not load')).toBeNull()
    expect(screen.queryByRole('button', { name: /New webhook/ })).toBeNull()
  })

  it('reports any other failure as a failure, so an outage does not read as "no webhooks"', async () => {
    get.mockRejectedValue({ status: 500 })

    renderPage()

    expect(await screen.findByText('The webhook list did not load')).toBeInTheDocument()
    expect(screen.queryByText('No webhooks yet')).toBeNull()
  })

  it('reads an empty subscription as every event rather than none', async () => {
    get.mockResolvedValue({ data: [webhook()] })

    renderPage()

    // The server stores "all" as null, which arrives as []. Rendering that as "0 events" would
    // describe a webhook that fires constantly as one that never fires.
    expect(await screen.findByText('All events')).toBeInTheDocument()
  })

  it('counts a partial subscription', async () => {
    get.mockResolvedValue({
      data: [webhook({ event_types: ['session.status_idle', 'session.error'] })],
    })

    renderPage()

    expect(await screen.findByText('2 event types')).toBeInTheDocument()
  })

  it('keeps "never delivered" apart from "delivered and failed"', async () => {
    get.mockResolvedValue({
      data: [
        webhook({ id: 'wh-fresh' }),
        webhook({
          id: 'wh-broken',
          name: 'Broken',
          last_delivered_at: '2026-09-15T00:00:00+00:00',
          last_status: 500,
        }),
      ],
    })

    renderPage()

    // One asks the reader to wait, the other to go fix their endpoint.
    expect(await screen.findByText('Not delivered yet')).toBeInTheDocument()
    expect(screen.getByText(/Failed \(500\)/)).toBeInTheDocument()
  })

  it('says a switched-off webhook is off rather than reporting its last delivery', async () => {
    get.mockResolvedValue({
      data: [
        webhook({
          enabled: false,
          last_delivered_at: '2026-09-15T00:00:00+00:00',
          last_status: 200,
        }),
      ],
    })

    renderPage()

    // A green "OK" on an endpoint that is no longer being called would be true and misleading.
    expect(await screen.findByText('Disabled')).toBeInTheDocument()
    expect(screen.queryByText(/^OK/)).toBeNull()
  })

  it('offers the reversible action next to the destructive one', async () => {
    get.mockResolvedValue({ data: [webhook()] })

    renderPage()

    await waitFor(() => expect(screen.getByText('Ticketing system')).toBeInTheDocument())
    // Pausing must be reachable without going through the dialog that voids the signing secret.
    expect(screen.getByRole('switch', { name: 'Enabled' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
  })

  it('links to the section’s other pages and marks the current one', async () => {
    get.mockResolvedValue({ data: [] })

    renderPage()

    const current = await screen.findByRole('link', { name: 'Webhooks' })
    expect(current).toHaveAttribute('aria-current', 'page')
    // The main nav points at tokens only; without this tab there is no way back to it.
    expect(screen.getByRole('link', { name: 'Tokens' })).toHaveAttribute(
      'href',
      '/managed-agents/tokens',
    )
  })
})

describe('deliveryState', () => {
  it('reads a 2xx as a success', () => {
    expect(deliveryState(webhook({ last_status: 204, last_delivered_at: 'x' }))).toBe('ok')
  })

  it('reads a non-2xx as a failure even with no transport error recorded', () => {
    // The receiver answered; it just refused. That is still something to go and fix.
    expect(
      deliveryState(webhook({ last_status: 410, last_delivered_at: 'x', last_error: null })),
    ).toBe('failed')
  })

  it('reads an attempt that never got a status as a failure', () => {
    expect(deliveryState(webhook({ last_delivered_at: 'x', last_status: null }))).toBe('failed')
  })

  it('reads an untouched webhook as never delivered', () => {
    expect(deliveryState(webhook())).toBe('never')
  })

  it('reports disabled ahead of whatever the last attempt did', () => {
    expect(deliveryState(webhook({ enabled: false, last_status: 200 }))).toBe('disabled')
  })
})
